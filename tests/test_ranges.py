"""Mesure des distances, lot 2 : portée quand on vise, cibles hors de portée grisées, « Demander au MJ » (MD-7, MD-12 à MD-14).

Vrai hub, double HTTP de rpg-rules qui répond comme le contrat `check_range` (paquet 1.8.0) : une case par pas, 5 pieds
par case ; fronde 30/120 pieds, Poigne électrique au contact (5 pieds). Le parcours avec le vrai rpg-rules est dans
test_ranges_real.py.
"""
import json
from time import time
from uuid import uuid4

import httpx
import pytest
from sqlmodel import Session, select

from rpg_table.errors import TableError
from rpg_table.store import JournalDelivery
from tests.support.real_hub import StateReferences
from tests.test_battlemap import operation, owned
from tests.test_hidden_rolls import ai_gm, mcp
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_state import body
from tests.test_zones import socket

RANGES = {'equipment/sling': (30, 120), 'spell/shocking-grasp': (5, None), 'spell/chill-touch': (5, None)}


class Rules:
    """rpg-rules double: `check_range` by cells (one per step) and `attack_roll` that records its disadvantage sources."""

    def __init__(self):
        self.requests, self.down = [], False

    def __call__(self, request):
        if self.down:
            raise httpx.ConnectError('down')
        if request.method == 'GET':
            return httpx.Response(503)
        payload = json.loads(request.content)
        self.requests.append(payload)
        action, context = payload['action'], payload['context']
        creatures = {c['id']: c for c in context['creatures']}
        envelope = {'contract_version': '1', 'catalog': {'version': '1.8.0', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': action.get('label')}}
        if action['kind'] == 'check_range':
            normal, long = RANGES[action.get('item') or action.get('spell')]
            user = creatures[action['user']]['position']
            effects = []
            for target in action['targets']:
                where = creatures[target]['position']
                # Height is one more direction of the grid (paquet 1.9.0): 1.5 m = 1 cell.
                up = round(abs(where.get('altitude_m', 0) - user.get('altitude_m', 0)) / 1.5)
                feet = max(abs(where['x'] - user['x']), abs(where['y'] - user['y']), up) * 5
                band = 'normal' if feet <= normal else 'long' if long and feet <= long else 'out_of_range'
                effects.append({'brick': 'outcome.range', 'user': action['user'], 'target': target, 'distance_cells': feet // 5,
                                'distance_feet': feet, 'normal_feet': normal, 'long_feet': long, 'band': band,
                                'disadvantage': band == 'long', 'rules': ['rule:ranges']})
            data = {'outcome': 'effects', 'effects': effects}
        elif action['kind'] == 'attack_roll':
            data = {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'creature': action['user'], 'dice': [12],
                    'total': 15, 'success': True}]}
        else:
            data = {'outcome': 'gm_referral', 'referral': {'reason': 'unknown', 'rules': []}}
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


class Sources(StateReferences):
    def __init__(self, rules):
        self.origins = {'rules': 'https://rules.test', 'characters': 'https://characters.test'}
        self.transports, self.transport = {'rules': httpx.MockTransport(rules)}, None

    async def read(self, service, path, rid, *, params=None):
        raise TableError(503)

    async def npc(self, ref, context, rid, **kwargs):
        raise TableError(422)


@pytest.fixture
def table(live):
    """Alice's hero at (2, 3); a rat 2 cells away, a goblin 8 cells away, a dragon only the GM sees 3 cells away."""
    rules = Rules()
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    hero, dragon = command['state']['tokens']
    hero['source_ref'] = owned(live)
    dragon.update(x=5, y=3)
    rat = {'id': 'token/' + str(uuid4()), 'source_ref': 'codex:monster/rat', 'name': {'fr': 'Rat'}, 'x': 4, 'y': 3, 'visibility': 'public'}
    goblin = {'id': 'token/' + str(uuid4()), 'source_ref': 'codex:monster/goblin', 'name': {'fr': 'Gobelin'}, 'x': 10, 'y': 3,
              'visibility': 'public'}
    command['state']['tokens'] += [rat, goblin]
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return live, rules, {'hero': hero['id'], 'dragon': dragon['id'], 'rat': rat['id'], 'goblin': goblin['id']}


def version(live):
    return live.client.get(path(live, 'state'), headers=auth(live)).json()['version']


def ranges(live, user, who='alice', status=200, **source):
    response = live.client.post(path(live, 'ranges'), headers=auth(live, who), json={'user': user, 'source': source, 'lang': 'fr'})
    assert response.status_code == status, response.text
    return response.json()


def attack(live, user, target, who='alice', status=200, **extra):
    action = {'kind': 'attack_roll', 'user': user, 'rollers': [{'creature': user, 'modifier': 3}], 'target': target}
    response = live.client.post(path(live, 'resolve'), headers=auth(live, who),
                                json=operation(version(live)) | {'action': action, 'lang': 'fr'} | extra)
    assert response.status_code == status, response.text
    return response.json()


def ask(live, user, target, who='alice', status=200, **source):
    response = live.client.post(path(live, 'range-requests'), headers=auth(live, who), json={
        'operation_id': str(uuid4()), 'user': user, 'target': target, 'source': source, 'label': 'Poigne électrique', 'lang': 'fr'})
    assert response.status_code == status, response.text
    return response.json()


def decide(live, ident, accepted, who='gm', status=200, reason=None):
    response = live.client.post(path(live, f'range-requests/{ident.removeprefix("range-request/")}/decision'),
                                headers=auth(live, who), json={'operation_id': str(uuid4()), 'accepted': accepted,
                                                               **({'reason': reason} if reason else {})})
    assert response.status_code == status, response.text
    return response.json()


def journal(live):
    with Session(live.app.state.store.engine) as db:
        return [row.entry for row in db.exec(select(JournalDelivery)).all()]


def checks(rules):
    return [r for r in rules.requests if r['action']['kind'] == 'check_range']


def test_range_bands_for_what_the_player_sees(table):
    """MD-7 : portée de l'arme, bande de chaque cible ; la créature cachée n'est ni envoyée au moteur ni listée."""
    live, rules, t = table
    seen = ranges(live, t['hero'], item='equipment/sling')
    assert seen['approximate'] is False and seen['source'] == {'item': 'equipment/sling'}
    bands = {r['target']: r for r in seen['targets']}
    assert set(bands) == {t['rat'], t['goblin']}
    assert bands[t['rat']]['band'] == 'normal' and bands[t['rat']]['disadvantage'] is False
    assert bands[t['rat']]['distance_meters'] == 3.0 and bands[t['rat']]['normal_meters'] == 9.0
    assert bands[t['goblin']]['band'] == 'long' and bands[t['goblin']]['disadvantage'] is True
    assert bands[t['goblin']]['long_meters'] == 36.0 and bands[t['goblin']]['distance_cells'] == 8
    sent = checks(rules)[-1]
    assert sent['action'] == {'kind': 'check_range', 'user': t['hero'], 'targets': [t['rat'], t['goblin']], 'item': 'equipment/sling'}
    assert t['dragon'] not in json.dumps(sent) and 'GM_SECRET' not in json.dumps(seen)
    # The GM sees every creature; another player may not aim with Alice's hero; a bad source is refused before any call.
    assert {r['target'] for r in ranges(live, t['hero'], who='gm', spell='spell/shocking-grasp')['targets']} == {
        t['rat'], t['goblin'], t['dragon']}
    ranges(live, t['hero'], who='bob', item='equipment/sling', status=403)
    calls = len(rules.requests)
    ranges(live, t['hero'], item='equipment/sling', spell='spell/shocking-grasp', status=422)
    ranges(live, t['hero'], item='../sling', status=422)
    assert len(rules.requests) == calls


def test_range_counts_the_height_of_each_token(table):
    """MD-3, MD-7, HA-11 : la portée tient compte de l'altitude des jetons (le moteur la reçoit dans `position`) ; une
    créature cachée n'est jamais envoyée, son altitude non plus."""
    live, rules, t = table
    from tests.test_altitude import patch
    patch(live, t['rat'], {'altitude_m': 15})  # 10 cells up: 50 feet, long range for the sling
    patch(live, t['dragon'], {'altitude_m': 30})
    bands = {r['target']: r for r in ranges(live, t['hero'], item='equipment/sling')['targets']}
    assert bands[t['rat']]['band'] == 'long' and bands[t['rat']]['distance_meters'] == 15.0
    sent = {c['id']: c for c in checks(rules)[-1]['context']['creatures']}
    assert sent[t['rat']]['position'] == {'x': 4, 'y': 3, 'altitude_m': 15} and t['dragon'] not in sent
    # The flying rat is out of reach of a touch spell: refused before the engine rolls anything.
    attack(live, t['hero'], t['rat'], range={'spell': 'spell/shocking-grasp'}, status=409)


def test_rules_down_flat_distance_approximate_and_never_blocking(table):
    """Moteur indisponible : distance à plat, signalée approximative, aucune cible grisée, aucun refus."""
    live, rules, t = table
    rules.down = True
    seen = ranges(live, t['hero'], spell='spell/shocking-grasp')
    assert seen['approximate'] is True
    assert {r['target']: (r['band'], r['distance_meters'], r['distance_cells']) for r in seen['targets']} == {
        t['rat']: (None, 3.0, 2), t['goblin']: (None, 12.0, 8)}
    # The attack is not refused by the table: it goes on to the engine (here unreachable, so the GM decides).
    assert attack(live, t['hero'], t['goblin'], range={'spell': 'spell/shocking-grasp'})['outcome'] == 'gm_referral'


def test_long_range_is_disadvantage_and_out_of_range_sends_nothing(table):
    """MD-7 : portée longue = désavantage ajouté par la table ; hors de portée, le jet du joueur est refusé, rien ne part ;
    le MJ n'est jamais bloqué."""
    live, rules, t = table
    attack(live, t['hero'], t['goblin'], range={'item': 'equipment/sling'})
    sent = [r for r in rules.requests if r['action']['kind'] == 'attack_roll'][-1]
    assert sent['action']['disadvantage'] == ['portée longue'] and 'range' not in sent['action']
    attack(live, t['hero'], t['rat'], range={'item': 'equipment/sling'})
    assert 'disadvantage' not in [r for r in rules.requests if r['action']['kind'] == 'attack_roll'][-1]['action']
    count = len(rules.requests)
    refused = attack(live, t['hero'], t['goblin'], status=409, range={'spell': 'spell/shocking-grasp'})
    assert refused['error']['code'] == 'out_of_range'
    assert [r['action']['kind'] for r in rules.requests[count:]] == ['check_range']
    attack(live, t['hero'], t['goblin'], who='gm', range={'spell': 'spell/shocking-grasp'})


def test_ask_the_gm_accepted_the_spell_goes_and_the_exception_is_in_the_journal(table):
    """MD-12, MD-13 : la cible grisée reste sélectionnable ; le MJ humain accepte d'un clic, le jet part, l'exception est au
    journal ; l'exception sert une fois. La demande va au MJ et à son auteur, à personne d'autre."""
    live, rules, t = table
    with socket(live, 'gm') as gm, socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        asked = ask(live, t['hero'], t['goblin'], spell='spell/shocking-grasp')
        assert asked['status'] == 'pending' and asked['range']['band'] == 'out_of_range' and asked['range']['distance_meters'] == 12.0
        for screen in (gm, alice):
            assert [e['payload']['id'] for e in updates(screen)] == [asked['id']]
        assert updates(bob) == []
        listed = live.client.get(path(live, 'range-requests'), headers=auth(live)).json()['items']
        assert [r['id'] for r in listed] == [asked['id']]
        assert live.client.get(path(live, 'range-requests'), headers=auth(live, 'bob')).json()['items'] == []
        decide(live, asked['id'], True, who='alice', status=403)
        accepted = decide(live, asked['id'], True)
        assert accepted['status'] == 'accepted' and accepted['decided_by'] == 'gm'
        assert [e['payload']['status'] for e in updates(alice)] == ['accepted']
    entry = next(e for e in journal(live) if e['data'].get('kind') == 'range_exception')
    assert entry['visibility'] == 'public' and 'Gobelin' in entry['text'] and '12 m' in entry['text'] and 'Poigne électrique' in entry['text']
    assert entry['data']['range_request_id'] == asked['id']
    # The real hub accepts the entry: the exception is in the game's journal (MD-13).
    from rpg_hub.core.journal import LogEntry

    async def deliver():
        for row in live.app.state.store.pending(time()):
            await live.app.state.hub.append(row.session_id, row.entry, str(uuid4()))
            live.app.state.store.delivery(row.event_id, sent=True)
    live.client.portal.call(deliver)
    with Session(live.accounts.engine) as db:
        assert [row.text for row in db.exec(select(LogEntry)).all()] == [entry['text']]
    attack(live, t['hero'], t['goblin'], range={'spell': 'spell/shocking-grasp'}, range_exception=asked['id'])
    assert [r for r in rules.requests if r['action']['kind'] == 'attack_roll'][-1]['action']['target'] == t['goblin']
    again = attack(live, t['hero'], t['goblin'], status=409, range={'spell': 'spell/shocking-grasp'}, range_exception=asked['id'])
    assert again['error']['code'] == 'out_of_range'
    # Decided once: a second decision is a conflict.
    decide(live, asked['id'], False, status=409)


def test_refused_nothing_goes_and_another_target_needs_its_own_request(table):
    """MD-13 : refusé, rien ne part ; une exception vaut pour sa cible seulement."""
    live, rules, t = table
    asked = ask(live, t['hero'], t['goblin'], spell='spell/shocking-grasp')
    refused = decide(live, asked['id'], False, reason='Trop loin pour un contact.')
    assert refused['status'] == 'refused' and refused['reason'] == 'Trop loin pour un contact.'
    count = len(rules.requests)
    attack(live, t['hero'], t['goblin'], status=409, range={'spell': 'spell/shocking-grasp'}, range_exception=asked['id'])
    assert all(r['action']['kind'] != 'attack_roll' for r in rules.requests[count:])
    assert not [e for e in journal(live) if e['data'].get('kind') == 'range_exception']
    other = ask(live, t['hero'], t['goblin'], spell='spell/shocking-grasp')
    decide(live, other['id'], True)
    attack(live, t['hero'], t['rat'], status=409, range={'spell': 'spell/shocking-grasp'}, range_exception=other['id'])
    # …and for its spell only: another touch spell on the same goblin needs its own request.
    attack(live, t['hero'], t['goblin'], status=409, range={'spell': 'spell/chill-touch'}, range_exception=other['id'])
    # A player cannot ask about a creature they do not see, nor for a character that is not theirs.
    ask(live, t['hero'], t['dragon'], status=404, spell='spell/shocking-grasp')
    ask(live, t['hero'], t['goblin'], who='bob', status=403, spell='spell/shocking-grasp')


def test_gm_switches_requests_off_for_the_session(table):
    """Risque §11 : le MJ désactive les demandes d'exception pour la séance ; l'état le dit à chaque écran."""
    live, _, t = table
    switch = {'enabled': False} | operation(version(live))
    assert live.client.patch(path(live, 'range-requests'), headers=auth(live, 'alice'), json=switch).status_code == 403
    response = live.client.patch(path(live, 'range-requests'), headers=auth(live), json=switch)
    assert response.status_code == 200, response.text
    assert live.client.get(path(live, 'state'), headers=auth(live, 'alice')).json()['range_requests'] is False
    refused = ask(live, t['hero'], t['goblin'], status=409, spell='spell/shocking-grasp')
    assert refused['error']['code'] == 'range_requests_disabled'


def test_ai_gm_gets_a_turn_and_decides_through_mcp(table):
    """MD-14 : avec le MJ IA, la demande lui part en tour (`range_request`) ; il tranche par MCP avec son explication ;
    l'hôte humain ne tranche pas à sa place."""
    from tests.test_voice_private import gm_agents_token
    live, _, t = table
    ai_gm(live)
    turns = []

    async def enqueue(actor, session_id, command, rid, visibility='public'):
        turns.append((command, visibility))
    live.app.state.rooms.agents.enqueue = enqueue
    asked = ask(live, t['hero'], t['goblin'], spell='spell/shocking-grasp')
    [(turn, visibility)] = turns
    # The turn names the target and its distance: never a public `action.queued` (MD-12, nothing reaches the others).
    assert visibility == 'gm'
    assert turn.trigger == 'range_request' and turn.range_request_id == asked['id'] and turn.character_ref == owned(live)
    assert 'Gobelin' in turn.text and '12 m' in turn.text and '1,5 m' in turn.text and turn.lang == 'fr'
    decide(live, asked['id'], True, status=409)
    live.tokens['ai'] = gm_agents_token(live)
    listed = mcp(live, 'list_range_requests', {'session_id': live.session_id, 'status': 'pending'}, who='ai')
    assert [r['id'] for r in listed['structuredContent']['items']] == [asked['id']]
    decided = mcp(live, 'decide_range_request', {'session_id': live.session_id, 'range_request_id': asked['id'],
        'operation_id': str(uuid4()), 'accepted': False, 'reason': 'Aucune capacité n’allonge ce contact.'}, who='ai')
    assert not decided.get('isError'), decided
    assert decided['structuredContent']['status'] == 'refused' and decided['structuredContent']['decided_by'] == 'ai'


def updates(screen):
    screen.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
    seen = []
    while (event := screen.receive_json())['type'] != 'pong':
        seen.append(event)
    return [e for e in seen if e['type'] == 'range_request.updated']
