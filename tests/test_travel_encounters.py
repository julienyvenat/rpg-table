"""Carte du monde, lot 3 (CDC « Carte du monde et voyages », MO-10, MO-11) : une rencontre tirée dans une table ou prévue
par le scénario arrête le voyage sur la carte, à sa position et à son heure ; le voyage reprend ensuite et l'horloge totale
reste celle du trajet. Ce qui a été tiré ou prévu reste au MJ tant qu'il ne l'a pas joué."""
import json
from uuid import uuid4

import pytest

from tests.test_agents import bridge  # noqa: F401 - fixture partagée (file des tours)
from tests.test_hidden_rolls import ai_gm, mcp
from tests.test_rooms import auth, live, path, resume  # noqa: F401 - fixture partagée (vrai hub)
from tests.test_scenes import FakeCodex, table  # noqa: F401 - fixture partagée (codex simulé)
from tests.test_travel import DAY, HOUR, clock, seen, travel, trip  # noqa: F401 - fixture partagée (voyage)
from tests.test_world_map import atlas  # noqa: F401 - fixture partagée (cartes du codex)

DRAW = 'draw/' + str(uuid4())


def three_days(live):
    """« 3 jours de marche » : 72 miles au rythme normal (24 miles par jour), validés par le MJ."""
    travel(live, action='place', map_id='map/monde', x=0.1, y=0.4)
    route = travel(live, action='propose', map_id='map/monde', waypoints=[{'x': 0.5, 'y': 0.4}], distance_miles=72)['route']
    travel(live, action='validate', route_id=route['id'])
    return route['id']


def drawn(live, label):
    """Un tirage du MJ dans la table « routes du royaume », tel que le panneau des tables aléatoires le garde."""
    draw = {'id': DRAW, 'operation_id': str(uuid4()), 'actor_sub': 'gm', 'table': 'codex:random-table/routes-du-royaume',
            'name': 'Routes du royaume', 'category': 'encounter', 'mode': 'roll', 'result': {'row': 4, 'label': label},
            'used': False, 'shown': False, 'lang': 'fr'}
    scenes = live.app.state.rooms.random_tables.scenes
    scenes.write(live.session_id, lambda data: data | {'random_draws': [*(data.get('random_draws') or []), draw]})


def test_a_drawn_encounter_on_day_two_stops_the_journey_then_it_resumes_and_the_clock_stays_right(trip):
    """Acceptation : au 2e jour d'un voyage de 3 jours, une rencontre tirée dans « routes du royaume » arrête le voyage
    sur la carte à sa position (la scène commence) ; à la reprise, le voyage finit et l'horloge totale reste juste. Le
    résultat du tirage n'est envoyé à aucun joueur ni à la télé."""
    live = trip.live
    route = three_days(live)
    start = clock(live)
    travel(live, action='advance', route_id=route)
    drawn(live, 'Brigands au gué des Saules')
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(bob)
        travel(live, 'alice', 403, action='halt', route_id=route, at=0.5)  # un joueur n'arrête pas le voyage
        halted = travel(live, action='halt', route_id=route, at=0.5, draw_id=DRAW, reason='Des silhouettes au gué…')
        bob.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        events = []
        while (event := bob.receive_json())['type'] != 'pong':
            events.append(event)
    # Le groupe s'arrête au milieu du 2e jour : 1,5 journée sur 3, l'horloge à midi du 2e jour.
    assert clock(live) == start + DAY + DAY // 2
    assert halted['route']['status'] == 'halted' and halted['route']['day'] == 1
    assert halted['position'] == pytest.approx([0.1 + 0.4 * 1.5 / 3, 0.4], abs=1e-5)
    assert halted['route']['encounter'] == {'source': 'table', 'label': 'Brigands au gué des Saules', 'draw_id': DRAW,
                                            'day': 2, 'at': 0.5}
    moves = [e for e in events if e['type'] == 'travel.updated']
    assert moves and moves[-1]['payload']['route']['status'] == 'halted'
    assert moves[-1]['payload']['route']['halt_reason'] == 'Des silhouettes au gué…'
    for who in ('alice', 'bob'):
        view = seen(live, who)
        assert view['route']['status'] == 'halted' and view['position'] == halted['position']
        assert 'encounter' not in view['route'] and 'Brigands' not in json.dumps(view)
    assert 'Brigands' not in json.dumps(events) and DRAW not in json.dumps(events)
    # La scène se joue ; le voyage ne repart qu'à la reprise, par le MJ.
    travel(live, 'gm', 409, action='advance', route_id=route)
    busy = travel(live, 'alice', 409, action='propose', map_id='map/monde', waypoints=[{'x': 0.2, 'y': 0.2}], distance_miles=10)
    assert busy['error']['code'] == 'travel_in_progress'  # le voyage arrêté n'est pas remplacé
    travel(live, 'alice', 403, action='resume', route_id=route)
    resumed = travel(live, action='resume', route_id=route)
    assert resumed['route']['status'] == 'validated' and clock(live) == start + DAY + DAY // 2
    assert 'encounter' not in seen(live)['route'] or seen(live)['route']['encounter'] is None
    rest = travel(live, action='advance', route_id=route)  # le reste du 2e jour
    assert rest['route']['day'] == 2 and clock(live) == start + 2 * DAY
    assert rest['position'] == pytest.approx([0.1 + 0.4 * 2 / 3, 0.4], abs=1e-5)
    last = travel(live, action='advance', route_id=route)
    assert last['route']['status'] == 'arrived' and last['position'] == [0.5, 0.4]
    assert clock(live) == start + 2 * DAY + 8 * HOUR  # comme sans rencontre
    assert len(last['trail']) == 5  # départ, 1er soir, rencontre, 2e soir, arrivée


def test_an_encounter_planned_by_the_scenario_fires_on_its_stretch(trip):
    """Rencontre prévue par le scénario sur un tronçon (le 2e jour, au matin) : le jour 1 passe, le jour 2 s'arrête à son
    heure ; le prévu reste au MJ."""
    live = trip.live
    route = three_days(live)
    start = clock(live)
    travel(live, 'alice', 403, action='plan', route_id=route, day=2, at=0.25, label='x')
    planned = travel(live, action='plan', route_id=route, day=2, at=0.25, label='Embuscade des Brumes',
                     ref='codex:encounter/embuscade-des-brumes')
    assert planned['route']['planned'] == [{'day': 2, 'at': 0.25, 'label': 'Embuscade des Brumes',
                                            'ref': 'codex:encounter/embuscade-des-brumes'}]
    for who in ('alice', 'bob'):
        assert 'Embuscade' not in json.dumps(seen(live, who)) and 'planned' not in seen(live, who)['route']
    first = travel(live, action='advance', route_id=route)
    assert first['route']['status'] == 'validated' and clock(live) == start + DAY
    fired = travel(live, action='advance', route_id=route)
    assert fired['route']['status'] == 'halted' and clock(live) == start + DAY + 6 * HOUR
    assert fired['route']['encounter'] == {'source': 'scenario', 'label': 'Embuscade des Brumes',
                                           'ref': 'codex:encounter/embuscade-des-brumes', 'day': 2, 'at': 0.25}
    assert fired['position'] == pytest.approx([0.1 + 0.4 * 1.25 / 3, 0.4], abs=1e-5)
    assert 'Embuscade' not in json.dumps(seen(live, 'alice'))
    travel(live, action='resume', route_id=route)
    again = travel(live, action='advance', route_id=route)  # la rencontre jouée ne revient pas
    assert again['route']['status'] == 'validated' and again['route']['day'] == 2 and clock(live) == start + 2 * DAY
    travel(live, action='advance', route_id=route)
    assert clock(live) == start + 2 * DAY + 8 * HOUR


def test_halts_are_checked(trip):
    """Arrêt dans la journée en cours seulement, après un arrêt précédent ; tirage inconnu refusé ; un arrêt se rejoue à
    l'identique ; un voyage arrêté peut aussi être abandonné là."""
    live = trip.live
    route = three_days(live)
    travel(live, 'gm', 422, action='halt', route_id=route, at=1)
    travel(live, 'gm', 404, action='halt', route_id=route, at=0.5, draw_id=DRAW)
    travel(live, 'gm', 422, action='plan', route_id=route, day=4, at=0.5, label='Trop loin')
    start = clock(live)
    command = {'operation_id': str(uuid4()), 'action': 'halt', 'route_id': route, 'at': 0.5}
    once = live.client.post(path(live, 'travel'), headers=auth(live), json=command).json()
    again = live.client.post(path(live, 'travel'), headers=auth(live), json=command).json()
    assert once == again and clock(live) == start + DAY // 2 and once['route']['encounter']['source'] == 'gm'
    travel(live, 'gm', 409, action='halt', route_id=route, at=0.6)  # déjà arrêté
    travel(live, action='resume', route_id=route)
    travel(live, 'gm', 409, action='resume', route_id=route)
    travel(live, 'gm', 409, action='halt', route_id=route, at=0.4)  # déjà passé ce moment de la journée
    travel(live, 'gm', 409, action='plan', route_id=route, day=1, at=0.3, label='Passé')
    travel(live, action='halt', route_id=route, at=0.75)
    assert clock(live) == start + 3 * DAY // 4
    # Une rencontre prévue plus tôt que l'arrêt du MJ ce jour-là ne se déclenchera plus : elle est retirée.
    travel(live, action='resume', route_id=route)
    travel(live, action='plan', route_id=route, day=2, at=0.25, label='Dépassée')
    travel(live, action='advance', route_id=route)
    assert seen(live)['route']['planned'] == [{'day': 2, 'at': 0.25, 'label': 'Dépassée'}]
    travel(live, action='halt', route_id=route, at=0.2)
    travel(live, action='resume', route_id=route)
    later = travel(live, action='halt', route_id=route, at=0.5)
    assert later['route']['planned'] == [] and later['route']['encounter']['source'] == 'gm'
    stopped = travel(live, action='stop', route_id=route)
    assert stopped['route'] is None and stopped['decision']['status'] == 'stopped'


def test_the_ai_gm_halts_plans_and_resumes_through_mcp(trip):
    from tests.test_voice_private import gm_agents_token
    live = trip.live
    route = three_days(live)
    ai_gm(live)
    live.tokens['ai'] = gm_agents_token(live)
    planned = mcp(live, 'plan_travel_encounter', {'session_id': live.session_id, 'route_id': route, 'day': 3, 'at': 0.5,
                                                  'label': 'Le pont gardé', 'operation_id': str(uuid4())}, who='ai')
    assert not planned.get('isError'), planned
    start = clock(live)
    halted = mcp(live, 'halt_travel', {'session_id': live.session_id, 'route_id': route, 'at': 0.5, 'label': 'Loups',
                                       'operation_id': str(uuid4())}, who='ai')
    assert not halted.get('isError'), halted
    assert halted['structuredContent']['route']['status'] == 'halted' and clock(live) == start + DAY // 2
    resumed = mcp(live, 'resume_travel', {'session_id': live.session_id, 'route_id': route, 'operation_id': str(uuid4())},
                  who='ai')
    assert resumed['structuredContent']['route']['status'] == 'validated'
