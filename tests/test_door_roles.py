"""Doors by role (CDC Murs, portes, vision et éclairage, lot 5, MV-19 to MV-23, §13).

Map 20 x 12 cut by a wall at x = 10 with a door (y 5 to 7) and a secret door (y 9 to 10): Alice stands left of the
door, an orc waits on the right. Players learn only the doors their characters know of, never a secret door before
its discovery, never a difficulty; a locked door is picked or forced by the rules engine with a hidden difficulty."""
import json
from uuid import uuid4

import httpx
import pytest

from rpg_table.logging_utils import JOURNAL
from tests.test_battlemap import operation
from tests.test_rooms import auth, live, path, until  # noqa: F401
from tests.test_rules_engine import Sources
from tests.test_vision_roles import character, names, state, token

WALLS = [
    {'id': 'north', 'kind': 'wall', 'c': [.5, 0, .5, 5 / 12]},
    {'id': 'gate', 'kind': 'door', 'c': [.5, 5 / 12, .5, 7 / 12], 'door': 'closed', 'dc': 17},
    {'id': 'middle', 'kind': 'wall', 'c': [.5, 7 / 12, .5, 9 / 12]},
    {'id': 'hidden-passage', 'kind': 'door', 'c': [.5, 9 / 12, .5, 10 / 12], 'door': 'closed', 'secret': True, 'dc': 14},
    {'id': 'south', 'kind': 'wall', 'c': [.5, 10 / 12, .5, 1]},
]


def scene(live, x=8, y=5):
    tokens = {
        'alice': token(character(live, 'alice'), 'ALICE_HERO', x, y),
        'bob': token(character(live, 'bob'), 'BOB_HERO', 2, 1),
        'orc': token('codex:npc/orc', 'RIGHT_ORC', 15, 5, identified=True),
    }
    body = {'map': {'width': 20, 'height': 12}, 'tokens': list(tokens.values()), 'phase': 'narrative'}
    assert live.client.put(path(live, 'state'), headers=auth(live), json=operation(1) | {'state': body}).status_code == 200
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(2) | {'walls': WALLS})
    assert response.status_code == 200, response.text
    return {key: value['id'] for key, value in tokens.items()}


def version(live):
    return state(live, 'gm')['version']


def use(live, who, ident, wall='gate', **extra):
    return live.client.post(path(live, 'doors/use'), headers=auth(live, who),
                            json=operation(version(live)) | {'wall_id': wall, 'token_id': ident} | extra)


def update(live, who='gm', wall='gate', **changes):
    return live.client.post(path(live, 'doors'), headers=auth(live, who),
                            json=operation(version(live)) | {'wall_id': wall} | changes)


def move(live, ident, x, y):
    response = live.client.post(path(live, 'tokens/' + ident[6:] + '/move'), headers=auth(live),
                                json=operation(version(live)) | {'x': x, 'y': y})
    assert response.status_code == 200, response.text


def gm_door(live, wall):
    return next(w for w in live.client.get(path(live, 'walls'), headers=auth(live)).json()['walls'] if w['id'] == wall)


def test_a_player_opens_and_closes_a_door_next_to_their_character_in_one_click(live):
    ids = scene(live)
    alice = state(live, 'alice')
    assert alice['vision']['doors'] == [{'id': 'gate', 'c': WALLS[1]['c'], 'door': 'closed'}]
    assert 'RIGHT_ORC' not in str(alice) and 'dc' not in json.dumps(alice['vision'])
    opened = use(live, 'alice', ids['alice'])
    assert opened.status_code == 200, opened.text
    assert opened.json()['door'] == 'open' and gm_door(live, 'gate')['door'] == 'open'
    alice = state(live, 'alice')
    assert 'RIGHT_ORC' in names(alice) and alice['vision']['doors'][0]['door'] == 'open'  # MV-19: open, nothing blocks
    assert use(live, 'alice', ids['alice']).json()['door'] == 'closed'
    assert 'RIGHT_ORC' not in str(state(live, 'alice'))
    assert use(live, 'bob', ids['alice']).status_code == 403  # not Bob's character
    move(live, ids['alice'], 7, 5)
    far = use(live, 'alice', ids['alice'])
    assert far.status_code == 409 and far.json()['error']['code'] == 'door_not_adjacent'
    assert use(live, 'alice', ids['orc']).status_code in (403, 404)


def test_the_gm_opens_closes_locks_and_players_cannot(live):
    scene(live)
    assert update(live, 'alice', door='open').status_code == 403
    assert update(live, door='locked').status_code == 200
    assert gm_door(live, 'gate')['door'] == 'locked'
    assert state(live, 'alice')['vision']['doors'][0]['door'] == 'closed'  # a lock is learnt by trying
    assert update(live, wall='north', door='open').status_code == 404
    assert update(live, wall='nope', door='open').status_code == 404


class DoorRules:
    """rpg-rules double for the door check: the lock resists picking, yields to force; records each request."""

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        payload = json.loads(request.content)
        self.requests.append(payload)
        action, rolls = payload['action'], {r['id']: r for r in payload.get('rolls', [])}
        envelope = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': action.get('label')}}
        rid = 'ability_check:' + action['rollers'][0]
        if rid not in rolls:
            data = {'outcome': 'roll_required', 'rolls': [{'id': rid, 'creature': action['rollers'][0], 'test': 'ability_check',
                    'dice': {'count': 1, 'faces': 20, 'keep': 'single'}, 'target': {'kind': 'dc', 'value': action['dc']}}]}
        else:
            die = rolls[rid]['dice'][0]
            data = {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'creature': action['rollers'][0],
                    'dice': [die], 'total': die + 3, 'success': action['skill'] == 'athletics'}]}
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


@pytest.fixture
def locked(live):
    rules = DoorRules()
    live.app.state.rooms.sources = Sources(rules)
    ids = scene(live)
    assert update(live, door='locked').status_code == 200
    return live, rules, ids


def test_a_locked_door_is_picked_or_forced_by_the_rules_engine_with_a_hidden_difficulty(locked):
    live, rules, ids = locked
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as socket:
        socket.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
        until(socket, 'state.snapshot')
        tried = use(live, 'alice', ids['alice'])
        assert tried.status_code == 409 and tried.json()['error']['code'] == 'door_locked'
        command = operation(version(live)) | {'wall_id': 'gate', 'token_id': ids['alice'], 'method': 'pick'}
        picked = live.client.post(path(live, 'doors/use'), headers=auth(live, 'alice'), json=command)
        assert picked.status_code == 200, picked.text
        result = picked.json()
        assert result['door'] == 'locked' and result['success'] is False and len(result['roll']['dice']) == 1
        sent = rules.requests[-1]['action']
        assert sent['dc'] == 17 and sent['ability'] == 'dex' and sent['skill'] == 'sleight_of_hand'
        # A retry never rolls again; the difficulty never reaches the player, neither in the answer nor in an event.
        again = live.client.post(path(live, 'doors/use'), headers=auth(live, 'alice'), json=command).json()
        assert again['roll'] == result['roll']
        assert live.client.get(path(live, 'rolls'), headers=auth(live)).json()['total'] == 1
        event = until(socket, 'roll.result')
        for message in (result, again, event):
            assert '"dc"' not in json.dumps(message) and '"target"' not in json.dumps(message)
        assert set(result) == {'operation_id', 'door', 'success', 'roll'} and set(result['roll']) == {'dice', 'total'}
        forced = use(live, 'alice', ids['alice'], method='force')
        assert forced.status_code == 200, forced.text
        assert forced.json()['door'] == 'open' and forced.json()['success'] is True
        assert rules.requests[-1]['action']['skill'] == 'athletics'
        assert gm_door(live, 'gate')['door'] == 'open' and 'RIGHT_ORC' in names(state(live, 'alice'))


def test_a_secret_door_is_never_sent_to_players_until_discovered(live):
    ids = scene(live, 8, 9)  # next to the secret door, without passive Perception
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as socket:
        socket.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
        seen = [until(socket, 'state.snapshot')]
        move(live, ids['alice'], 9, 9)
        seen.append(until(socket, 'state.updated'))
        assert use(live, 'alice', ids['alice'], wall='hidden-passage').status_code == 404
        seen.append(state(live, 'alice'))
        seen.append(live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json())
        for message in seen:
            assert 'hidden-passage' not in json.dumps(message) and '"secret"' not in json.dumps(message)
        assert update(live, wall='hidden-passage', discovered=True).status_code == 200  # the GM reveals it
        doors = {d['id']: d for d in state(live, 'alice')['vision']['doors']}
        assert doors['hidden-passage'] == {'id': 'hidden-passage', 'c': WALLS[3]['c'], 'door': 'closed'}
        assert use(live, 'alice', ids['alice'], wall='hidden-passage').json()['door'] == 'open'  # then a normal door


def senses(live, ident, passive):
    response = live.client.patch(path(live, 'tokens/' + ident[6:]), headers=auth(live),
                                 json=operation(version(live)) | {'senses': {'passive_perception': passive}})
    assert response.status_code == 200, response.text


def test_passive_perception_finds_a_secret_door_nearby_like_a_hidden_roll(live):
    ids = scene(live, 2, 9)  # far from the secret door (DC 14)
    senses(live, ids['alice'], 15)
    assert not gm_door(live, 'hidden-passage').get('discovered')
    after = JOURNAL.seq
    move(live, ids['alice'], 8, 9)  # 10 ft away, in sight: 15 >= 14
    assert gm_door(live, 'hidden-passage')['discovered'] is True
    assert 'hidden-passage' in str(state(live, 'alice')['vision']['doors'])
    # Nothing is announced to the table; the service journal tells the GM (recette of lot 9: it was not written).
    noticed = [json.loads(text) for seq, text in JOURNAL.lines if seq > after and '"secret_door_noticed"' in text]
    assert noticed and noticed[0]['count'] == 1 and noticed[0]['campaign_ref'], noticed


def test_passive_perception_below_the_difficulty_or_in_the_dark_finds_nothing(live):
    ids = scene(live, 2, 9)
    senses(live, ids['alice'], 13)
    move(live, ids['alice'], 9, 9)
    assert not gm_door(live, 'hidden-passage').get('discovered')
    dusk = live.client.post(path(live, 'ambiance'), headers=auth(live), json=operation(version(live)) | {'ambiance': 'dusk'})
    assert dusk.status_code == 200
    senses(live, ids['alice'], 18)  # dim light: 18 - 5 = 13 < 14
    move(live, ids['alice'], 8, 9)
    assert not gm_door(live, 'hidden-passage').get('discovered')
    assert 'hidden-passage' not in str(state(live, 'alice'))


def test_a_door_out_of_sight_is_not_sent_with_its_live_state(live):
    """Review of YVE-195: an unseen creature opening a remembered door must not show to the players."""
    ids = scene(live)
    assert [d['id'] for d in state(live, 'alice')['vision']['doors']] == ['gate']
    dark = live.client.post(path(live, 'ambiance'), headers=auth(live), json=operation(version(live)) | {'ambiance': 'underground'})
    assert dark.status_code == 200  # no light: the door is now out of sight (only remembered)
    assert 'doors' not in state(live, 'alice')['vision']
    assert update(live, door='open').status_code == 200
    assert 'gate' not in json.dumps(state(live, 'alice'))


class UndecidedRules(DoorRules):
    def __call__(self, request):
        payload = json.loads(request.content)
        self.requests.append(payload)
        envelope = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': 'ability_check', 'label': None}}
        data = {'outcome': 'gm_referral', 'referral': {'reason': 'insufficient_context', 'missing': ['abilities']}}
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


def test_when_the_engine_cannot_decide_a_lock_only_the_gm_is_told(live):
    live.app.state.rooms.sources = Sources(UndecidedRules())
    ids = scene(live)
    assert update(live, door='locked').status_code == 200
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm, \
            live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        for socket in (gm, alice):
            socket.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
            until(socket, 'state.snapshot')
        result = use(live, 'alice', ids['alice'], method='force').json()
        assert result['door'] == 'locked' and result['success'] is None
        told = until(gm, 'door.referral')['payload']
        assert told['wall_id'] == 'gate' and told['method'] == 'force'
        alice.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        seen = [alice.receive_json() for _ in range(3)]
        assert not [e for e in seen if e['type'] == 'door.referral']
