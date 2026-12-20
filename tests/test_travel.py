"""Carte du monde, lot 2 (CDC « Carte du monde et voyages », MO-6 à MO-8) : position du groupe, trajet passé, itinéraire
proposé par un joueur et validé par le MJ, durée estimée par rpg-rules, horloge avancée jour par jour ; un lieu secret
reste hors d'atteinte d'un joueur."""
import json
from uuid import uuid4

import httpx
import pytest

from tests.test_agents import bridge  # noqa: F401 - fixture partagée (file des tours)
from tests.test_battlemap import owned
from tests.test_hidden_rolls import ai_gm, mcp
from tests.test_rooms import auth, live, path  # noqa: F401 - fixture partagée (vrai hub)
from tests.test_scenes import FakeCodex, table  # noqa: F401 - fixture partagée (codex simulé)
from tests.test_world_map import atlas  # noqa: F401 - fixture partagée (cartes du codex)

HOUR, DAY = 3600, 86400
PACES = {'slow': 18, 'normal': 24, 'fast': 30}


class Rules:
    """rpg-rules double : `estimate_duration` d'un voyage comme le paquet 1.12.0 (journées pleines, voie d'eau renvoyée)."""

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        payload = json.loads(request.content)
        self.requests.append(payload)
        action = payload['action']
        envelope = {'contract_version': '1', 'catalog': {'version': '1.12.0', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': None}}
        if action['kind'] == 'estimate_duration':
            activity = action['activity']
            if activity.get('terrain') == 'waterborne':
                data = {'outcome': 'gm_referral', 'referral': {'reason': 'vessel_speed', 'rules': []}}
            else:
                per_day, miles = PACES[activity['pace']], activity['distance_miles']
                if miles < 1:  # sous 1 mile : à la minute, 0 journée (paquet 1.12.0)
                    minutes = round(miles * 5280 / {'slow': 200, 'normal': 300, 'fast': 400}[activity['pace']] * 60)
                    data = {'outcome': 'effects', 'effects': [{'brick': 'time.estimate', 'days': 0, 'seconds': minutes,
                            'elapsed_seconds': minutes, 'pace': activity['pace'], 'distance_miles': miles}]}
                    return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0',
                                                     'attribution': 'SRD'})
                days = max(1, -(-miles // per_day))
                rest = miles - (days - 1) * per_day
                last = round(rest / (per_day / 8) * HOUR)
                data = {'outcome': 'effects', 'effects': [{'brick': 'time.estimate', 'activity': 'travel', 'days': int(days),
                        'seconds': int((days - 1) * 8 * HOUR + last), 'elapsed_seconds': int((days - 1) * DAY + last),
                        'pace': activity['pace'], 'distance_miles': miles, 'miles_per_day': per_day, 'day_seconds': 8 * HOUR,
                        'last_day_miles': rest, 'last_day_seconds': last, 'rules': ['rule:travel_pace']}]}
        elif action['kind'] == 'expire_conditions':
            data = {'outcome': 'effects', 'effects': [], 'conditions': {}}
        else:
            data = {'outcome': 'effects', 'effects': []}
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


@pytest.fixture
def trip(atlas):
    live = atlas.live
    rules = Rules()
    sources = atlas.scenes.sources
    sources.origins = dict(sources.origins, rules='https://rules.test')
    sources.transports = dict(sources.transports, rules=httpx.MockTransport(rules))
    live.app.state.rooms.sources = sources
    atlas.rules = rules
    return atlas


def travel(live, who='gm', status=200, **command):
    response = live.client.post(path(live, 'travel'), headers=auth(live, who),
                                json={'operation_id': str(uuid4()), 'lang': 'fr'} | command if command.get('action') in ('propose', 'advance')
                                else {'operation_id': str(uuid4())} | command)
    assert response.status_code == status, response.text
    return response.json()


def seen(live, who='gm', **params):
    response = live.client.get(path(live, 'travel'), headers=auth(live, who), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def clock(live):
    return live.client.get(path(live, 'state'), headers=auth(live)).json()['clock']['seconds']


def test_a_player_proposes_three_days_on_foot_the_gm_validates_and_the_clock_follows_day_by_day(trip):
    """Acceptation : « 3 jours de marche » estimés par rpg-rules ; un joueur propose, le MJ valide, puis l'horloge avance
    jour par jour jusqu'à l'arrivée ; trajet passé et épingle à jour pour tous."""
    live, rules = trip.live, trip.rules
    travel(live, action='place', map_id='map/monde', x=0.1, y=0.4)
    travel(live, action='scale', map_id='map/monde', miles_across=180)  # 0,4 de largeur = 72 miles
    proposed = travel(live, 'alice', action='propose', map_id='map/monde', waypoints=[{'x': 0.5, 'y': 0.4}], pace='normal')
    route = proposed['route']
    assert route['status'] == 'proposed' and route['by'] == 'player' and route['distance_miles'] == 72
    assert route['estimate']['days'] == 3 and route['points'] == [[0.1, 0.4], [0.5, 0.4]]
    sent = rules.requests[-1]['action']
    assert sent == {'kind': 'estimate_duration', 'activity': {'type': 'travel', 'pace': 'normal', 'distance_miles': 72}}
    # Un joueur ne valide jamais seul, ni le sien ni un autre.
    travel(live, 'alice', 403, action='validate', route_id=route['id'])
    travel(live, 'bob', 403, action='validate', route_id=route['id'])
    travel(live, 'alice', 403, action='advance', route_id=route['id'])
    start = clock(live)
    validated = travel(live, action='validate', route_id=route['id'])
    assert validated['route']['status'] == 'validated' and clock(live) == start
    first = travel(live, action='advance', route_id=route['id'])
    assert clock(live) == start + DAY and first['route']['day'] == 1
    assert first['position'] == pytest.approx([0.1 + 0.4 / 3, 0.4], abs=1e-5)
    travel(live, action='advance', route_id=route['id'])
    assert clock(live) == start + 2 * DAY
    last = travel(live, action='advance', route_id=route['id'])
    assert clock(live) == start + 2 * DAY + 8 * HOUR and last['route']['status'] == 'arrived'
    assert last['position'] == [0.5, 0.4] and last['trail'][0] == [0.1, 0.4] and last['trail'][-1] == [0.5, 0.4]
    assert len(last['trail']) == 4  # départ, deux soirs d'étape, arrivée : les pointillés du trajet passé
    travel(live, 'gm', 409, action='advance', route_id=route['id'])
    for who, params in (('alice', {}), ('bob', {}), ('gm', {})):
        view = seen(live, who, **params)
        assert view['position'] == [0.5, 0.4] and view['trail'] == last['trail'] and view['route']['status'] == 'arrived'


def test_the_travel_belongs_to_the_campaign_and_comes_back_next_session(trip):
    """Le voyage n'est pas dans l'état de la séance : il est rangé par campagne."""
    from sqlmodel import Session, select
    from rpg_table.travel import TravelRecord
    live = trip.live
    travel(live, action='place', map_id='map/val', x=0.3, y=0.3)
    assert 'travel' not in live.client.get(path(live, 'state'), headers=auth(live)).json()
    with Session(live.app.state.rooms.store.engine) as db:
        rows = db.exec(select(TravelRecord)).all()
    assert [(r.campaign_ref.startswith('campaign/'), r.data['position']) for r in rows] == [(True, [0.3, 0.3])]


def test_a_secret_place_does_not_exist_for_a_player(trip):
    """Un itinéraire vers un lieu secret est impossible côté joueur : le lieu n'est pas dans sa projection (404, comme un
    lieu inconnu) ; le MJ, lui, peut y aller, et son itinéraire reste au MJ tant qu'il ne l'a pas validé."""
    live = trip.live
    travel(live, action='place', map_id='map/monde', x=0.5, y=0.4)
    travel(live, action='scale', map_id='map/monde', miles_across=200)
    secret = travel(live, 'alice', 404, action='propose', map_id='map/monde', to_place='location/ruines')
    unknown = travel(live, 'alice', 404, action='propose', map_id='map/monde', to_place='location/nulle-part')
    assert secret['error'] == unknown['error'] and 'LIEU_SECRET' not in json.dumps(secret)
    known = travel(live, 'alice', action='propose', map_id='map/monde', to_place='location/port', waypoints=[{'x': 0.5, 'y': 0.1}])
    assert known['route']['points'][-1] == [0.5, 0.4]
    gm = travel(live, action='propose', map_id='map/monde', to_place='location/ruines')
    assert gm['route']['points'][-1] == [0.2, 0.2] and gm['route']['by'] == 'gm'
    for who, params in (('alice', {}), ('bob', {})):
        assert seen(live, who, **params)['route'] is None
    assert seen(live)['route']['id'] == gm['route']['id']
    travel(live, action='validate', route_id=gm['route']['id'])
    assert seen(live, 'alice')['route']['points'][-1] == [0.2, 0.2]  # le MJ y emmène le groupe : il le voit partir


def test_a_player_cannot_name_a_secret_map_nor_place_the_party(trip):
    live, codex = trip.live, trip.codex
    codex.maps['map/repaire'] = dict(codex.maps['map/val'], id='map/repaire', visibility='gm')
    travel(live, 'alice', 403, action='place', map_id='map/monde', x=0.1, y=0.1)
    travel(live, 'alice', 403, action='scale', map_id='map/monde', miles_across=10)
    travel(live, 'alice', 422, action='propose', map_id='map/monde', waypoints=[{'x': 0.1, 'y': 0.1}],
           destination='location/ruines')  # aucun champ en plus
    travel(live, 'alice', 404, action='propose', map_id='map/repaire', waypoints=[{'x': 0.1, 'y': 0.1}], distance_miles=5)
    # Le MJ ne pose pas le groupe sur une carte cachée aux joueurs : son id leur partirait avec la position.
    refused = travel(live, 'gm', 409, action='place', map_id='map/repaire', x=0.1, y=0.1)
    assert refused['error']['code'] == 'map_hidden_from_players'
    draft = travel(live, action='propose', map_id='map/repaire', waypoints=[{'x': 0.1, 'y': 0.1}, {'x': 0.5, 'y': 0.5}],
                   distance_miles=5)['route']
    travel(live, 'gm', 409, action='validate', route_id=draft['id'])
    assert 'repaire' not in json.dumps(seen(live, 'alice'))


def test_rules_drive_the_estimate_pace_terrain_mount_and_a_boat_goes_to_the_gm(trip):
    live, rules = trip.live, trip.rules
    travel(live, action='place', map_id='map/monde', x=0.1, y=0.4)
    travel(live, 'alice', 422, action='propose', map_id='map/monde', waypoints=[{'x': 0.3, 'y': 0.4}])  # ni échelle ni distance
    mounted = travel(live, 'alice', action='propose', map_id='map/monde', waypoints=[{'x': 0.3, 'y': 0.4}], pace='fast',
                     terrain='forest', road=True, mounted=True, distance_miles=60)
    assert rules.requests[-1]['action']['activity'] == {'type': 'travel', 'pace': 'fast', 'distance_miles': 60,
                                                        'terrain': 'forest', 'road': True, 'mounted': True}
    assert mounted['route']['estimate']['days'] == 2
    boat = travel(live, action='propose', map_id='map/monde', waypoints=[{'x': 0.9, 'y': 0.4}], terrain='waterborne',
                  distance_miles=100)
    assert boat['route']['estimate'] is None and boat['route']['referral'] == 'vessel_speed'
    travel(live, 'gm', 422, action='validate', route_id=boat['route']['id'])
    ok = travel(live, action='validate', route_id=boat['route']['id'], days=2)
    assert ok['route']['days'] == 2
    start = clock(live)
    travel(live, action='advance', route_id=boat['route']['id'])
    travel(live, action='advance', route_id=boat['route']['id'])
    assert clock(live) == start + 2 * DAY and seen(live)['position'] == [0.9, 0.4]


def test_a_retry_is_idempotent_and_a_stop_keeps_the_party_where_it_is(trip):
    live = trip.live
    travel(live, action='place', map_id='map/monde', x=0.1, y=0.4)
    route = travel(live, action='propose', map_id='map/monde', waypoints=[{'x': 0.5, 'y': 0.4}], distance_miles=72)['route']
    travel(live, action='validate', route_id=route['id'])
    start = clock(live)
    command = {'operation_id': str(uuid4()), 'action': 'advance', 'route_id': route['id'], 'lang': 'fr'}
    once = live.client.post(path(live, 'travel'), headers=auth(live), json=command).json()
    again = live.client.post(path(live, 'travel'), headers=auth(live), json=command).json()
    assert once == again and clock(live) == start + DAY
    assert live.client.post(path(live, 'travel'), headers=auth(live), json=command | {'lang': 'en'}).status_code == 409
    stopped = travel(live, action='stop', route_id=route['id'])
    assert stopped['route'] is None and stopped['position'] == once['position']


def test_events_reach_every_screen_without_the_gm_draft(trip):
    live = trip.live
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        from tests.test_rooms import resume
        resume(bob)
        travel(live, action='place', map_id='map/monde', x=0.5, y=0.4)
        travel(live, action='propose', map_id='map/monde', to_place='location/ruines', distance_miles=10)
        bob.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        events = []
        while (event := bob.receive_json())['type'] != 'pong':
            events.append(event)
        moves = [e for e in events if e['type'] == 'travel.updated']
        assert [m['payload']['position'] for m in moves] == [[0.5, 0.4], [0.5, 0.4]]
        assert all(m['payload']['route'] is None and 'gm_payload' not in m for m in moves)
        assert 'ruines' not in json.dumps(events)


def test_the_ai_gm_gets_a_turn_and_decides_through_mcp(trip):
    from tests.test_voice_private import gm_agents_token
    live = trip.live
    ai_gm(live)
    turns = []

    async def enqueue(actor, session_id, command, rid, visibility='public'):
        turns.append((command, visibility))
    live.app.state.rooms.agents.enqueue = enqueue
    proposed = travel(live, 'alice', action='propose', map_id='map/monde', waypoints=[{'x': 0.1, 'y': 0.4}, {'x': 0.5, 'y': 0.4}],
                      distance_miles=48)['route']
    [(turn, visibility)] = turns
    assert visibility == 'gm' and turn.trigger == 'travel_route' and turn.route_id == proposed['id']
    assert turn.character_ref == owned(live) and '48 miles' in turn.text and turn.lang == 'fr'
    travel(live, 'gm', 409, action='validate', route_id=proposed['id'])  # le MJ IA tranche, pas l'hôte
    live.tokens['ai'] = gm_agents_token(live)
    got = mcp(live, 'get_travel', {'session_id': live.session_id}, who='ai')
    assert got['structuredContent']['route']['id'] == proposed['id']
    decided = mcp(live, 'decide_route', {'session_id': live.session_id, 'route_id': proposed['id'], 'decision': 'validate',
                                         'operation_id': str(uuid4())}, who='ai')
    assert not decided.get('isError'), decided
    assert decided['structuredContent']['route']['status'] == 'validated'
    start = clock(live)
    moved = mcp(live, 'advance_travel', {'session_id': live.session_id, 'route_id': proposed['id'],
                                         'operation_id': str(uuid4())}, who='ai')
    assert not moved.get('isError'), moved
    assert clock(live) == start + DAY
    busy = mcp(live, 'propose_route', {'session_id': live.session_id, 'map_id': 'map/monde', 'to_place': 'location/ruines',
                                       'distance_miles': 30, 'operation_id': str(uuid4())}, who='ai')
    assert busy.get('isError') and 'travel_in_progress' in json.dumps(busy)
    mcp(live, 'decide_route', {'session_id': live.session_id, 'route_id': proposed['id'], 'decision': 'stop',
                               'operation_id': str(uuid4())}, who='ai')
    traced = mcp(live, 'propose_route', {'session_id': live.session_id, 'map_id': 'map/monde', 'to_place': 'location/ruines',
                                         'distance_miles': 30, 'operation_id': str(uuid4())}, who='ai')
    assert traced['structuredContent']['route']['by'] == 'ai' and traced['structuredContent']['route']['points'][-1] == [0.2, 0.2]


def test_review_follow_ups_scales_refusal_pending_and_short_trips(trip):
    """Échelle d'une carte cachée jamais envoyée ; la raison d'un refus est montrée à tous ; un joueur n'écrase pas un
    itinéraire en attente ; un trajet de moins d'un mile se valide et avance l'horloge de sa durée."""
    live, codex = trip.live, trip.codex
    codex.maps['map/repaire'] = dict(codex.maps['map/val'], id='map/repaire', visibility='gm')
    travel(live, action='place', map_id='map/monde', x=0.1, y=0.4)
    travel(live, action='scale', map_id='map/repaire', miles_across=10)
    travel(live, action='scale', map_id='map/monde', miles_across=180)
    for who in ('alice', 'bob'):
        view = seen(live, who)
        assert view['scales'] == {'map/monde': 180} and 'repaire' not in json.dumps(view)
    assert seen(live)['scales'] == {'map/repaire': 10, 'map/monde': 180}
    first = travel(live, 'alice', action='propose', map_id='map/monde', waypoints=[{'x': 0.5, 'y': 0.4}])['route']
    assert 'author_sub' not in first and 'author_sub' in seen(live)['route']
    busy = travel(live, 'bob', 409, action='propose', map_id='map/monde', waypoints=[{'x': 0.3, 'y': 0.4}])
    assert busy['error']['code'] == 'route_pending'
    travel(live, action='refuse', route_id=first['id'], reason='Le pont est tombé.')
    refused = seen(live, 'bob')
    assert refused['route'] is None and refused['decision'] == {'route_id': first['id'], 'status': 'refused',
                                                                'reason': 'Le pont est tombé.'}
    short = travel(live, 'bob', action='propose', map_id='map/monde', waypoints=[{'x': 0.1, 'y': 0.4}], distance_miles=0.5)
    assert seen(live, 'alice')['decision'] is None and short['route']['days'] == 1
    travel(live, action='validate', route_id=short['route']['id'])
    start = clock(live)
    done = travel(live, action='advance', route_id=short['route']['id'])
    assert done['route']['status'] == 'arrived' and clock(live) == start + 528


def test_the_author_withdraws_a_proposal_and_a_gm_draft_refusal_stays_with_the_gm(trip):
    live = trip.live
    travel(live, action='place', map_id='map/monde', x=0.1, y=0.4)
    mine = travel(live, 'alice', action='propose', map_id='map/monde', waypoints=[{'x': 0.5, 'y': 0.4}], distance_miles=10)['route']
    travel(live, 'bob', 404, action='withdraw', route_id=mine['id'])  # seul l'auteur retire sa proposition
    gone = travel(live, 'alice', action='withdraw', route_id=mine['id'])
    assert gone['route'] is None and gone['decision'] is None
    draft = travel(live, action='propose', map_id='map/monde', to_place='location/ruines', distance_miles=10)['route']
    travel(live, action='refuse', route_id=draft['id'], reason='Pas vers les ruines.')
    assert seen(live, 'alice')['decision'] is None and 'ruines' not in json.dumps(seen(live, 'alice'))
