"""Jets cachés (lots 1-3): secret GM roll, hidden difficulty, reveal, cancellation; no leak by role (SEC-2)."""
import json
from uuid import uuid4

import pytest
from sqlmodel import Session, select

from rpg_table.hidden_rolls import (HiddenRollCreate, PUBLIC_SECRET, journal_text, outcome_of, project_hidden_roll,
    HiddenRoll)
from rpg_table.store import JournalDelivery, RollRecord
from tests.test_rooms import live, auth, path, resume, until
from tests.test_skeleton import MCP_HEADERS

SECRET_WORDS = ('GM_SECRET', 'difficulty', 'outcome', 'success', 'failure', 'rule_ref')


def no_leak(value):
    """Nothing a player receives before a reveal may carry the difficulty, the outcome or the GM's reason."""
    text = json.dumps(value)
    for word in SECRET_WORDS:
        assert word not in text, (word, text)


def keys(value):
    found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            found |= {key} | keys(item)
    elif isinstance(value, list):
        for item in value:
            found |= keys(item)
    return found


def secret(**extra):
    return {'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20+3', 'difficulty': 14,
        'label': 'Discrétion du gobelin', 'reason': 'GM_SECRET_AMBUSH', 'lang': 'fr'} | extra


def requested(live, **extra):
    return {'operation_id': str(uuid4()), 'kind': 'requested', 'expression': '1d20+2', 'difficulty': 15,
        'label': 'Perception', 'reason': 'GM_SECRET_TRAP', 'target': live.alice.id, 'lang': 'fr'} | extra


def step(live, ident, name, who='gm', **body):
    return live.client.post(path(live, f'hidden-rolls/{ident.removeprefix("hidden-roll/")}/{name}'),
        headers=auth(live, who), json={'operation_id': str(uuid4())} | body)


def mcp(live, name, arguments, who='gm'):
    response = live.client.post('/mcp', headers=MCP_HEADERS | auth(live, who) | {'Host': '127.0.0.1'},
        json={'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
    assert response.status_code == 200, response.text
    return response.json()['result']


def drain(socket, kinds, count):
    """Next `count` events of the given types (other types are skipped but kept for leak checks)."""
    found, seen = [], []
    for _ in range(40):
        event = socket.receive_json()
        seen.append(event)
        if event['type'] in kinds:
            found.append(event)
            if len(found) == count:
                return found, seen
    raise AssertionError(f'Expected {count} of {kinds}, saw {[e["type"] for e in seen]}')


# --- Unit: server draw, outcome and projection -------------------------------------------------------------

def test_outcome_meets_or_beats_the_difficulty():
    assert outcome_of({'total': 15}, 15) == 'success'
    assert outcome_of({'total': 14}, 15) == 'failure'
    assert outcome_of({'total': 14}, None) is None
    assert outcome_of(None, 15) is None


def test_create_command_shape():
    # Jets en un clic, lot 3: a request without a hidden difficulty is valid, the GM decides with the total.
    assert HiddenRollCreate.model_validate({'operation_id': str(uuid4()), 'kind': 'requested', 'expression': '1d20',
        'target': 'user/x'}).difficulty is None
    with pytest.raises(ValueError):
        HiddenRollCreate.model_validate({'operation_id': str(uuid4()), 'kind': 'requested', 'expression': '1d20'})
    with pytest.raises(ValueError):
        HiddenRollCreate.model_validate({'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20', 'target': 'user/x'})
    with pytest.raises(ValueError):
        HiddenRollCreate.model_validate({'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20', 'seed': 1})
    assert HiddenRollCreate.model_validate({'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20'}).difficulty is None


def view(kind, status, **extra):
    return {'hidden_roll_id': 'hidden-roll/x', 'kind': kind, 'status': status, 'expression': '1d20+2', 'difficulty': 15,
        'label': 'Perception', 'reason': 'GM_SECRET', 'rule_ref': 'rules:x', 'author_sub': 'user/gm', 'author_kind': 'human',
        'target_sub': 'user/a', 'character_ref': 'characters:character/a', 'roll_id': 'roll/r',
        'result': {'expression': '1d20+2', 'source': 'server', 'terms': [], 'dice': [12], 'kept': [12], 'modifier': 2,
            'total': 14, 'mode': 'normal', 'natural': 12, 'crit': None}, 'bonus': 2, 'outcome': 'failure',
        'replaces': None, 'replaced_by': None, 'cancel_reason': None, 'lang': 'fr', 'created_at': 't', 'updated_at': 't',
        'rolled_at': 't', 'resolved_at': None, 'revealed_at': None, 'cancelled_at': None} | extra


@pytest.mark.parametrize('status', ['requested', 'rolled', 'resolved', 'cancelled'])
def test_projection_hides_difficulty_and_outcome_until_reveal(status):
    assert project_hidden_roll(view('requested', status), 'gm')['difficulty'] == 15
    player = project_hidden_roll(view('requested', status), 'player')
    no_leak(player)
    assert player['result']['total'] == 14 and player['label'] == 'Perception'
    secret_view = project_hidden_roll(view('secret', status), 'player')
    if status == 'cancelled':
        assert secret_view is None
    else:
        assert set(secret_view) == set(PUBLIC_SECRET)


def test_projection_after_reveal_shows_result_difficulty_outcome_not_reason():
    for kind in ('secret', 'requested'):
        player = project_hidden_roll(view(kind, 'revealed'), 'player')
        assert player['difficulty'] == 15 and player['outcome'] == 'failure' and player['result']['total'] == 14
        assert 'GM_SECRET' not in json.dumps(player) and 'rule_ref' not in player and 'reason' not in player


def test_journal_text_carries_difficulty_only_for_gm_steps():
    row = HiddenRoll(id='x', session_id='s', kind='requested', status='requested', expression='1d20+2', difficulty=15,
        label='Perception', author_sub='g', author_kind='human', lang='fr', created_at='t', updated_at='t')
    assert journal_text(row, 'requested') == 'Jet demandé · Perception · 1d20+2 · DD 15'
    row.result, row.outcome = {'total': 17}, 'success'
    assert journal_text(row, 'revealed') == 'Jet révélé · Perception · 1d20+2 = 17 · DD 15 · réussite'


# --- Lot 1: secret GM roll (JC-1, JC-3, JC-4, JC-6, JC-7) --------------------------------------------------

def test_secret_roll_shows_players_only_the_indicator(live):
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(alice); until(alice, 'presence.updated')
        resume(gm); until(gm, 'presence.updated')
        response = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret())
        assert response.status_code == 200, response.text
        detail = response.json()
        # JC-4: die, bonus, total, difficulty, outcome, time and reason for the GM.
        assert detail['status'] == 'rolled' and detail['difficulty'] == 14 and detail['reason'] == 'GM_SECRET_AMBUSH'
        assert detail['bonus'] == 3 and detail['result']['total'] == detail['result']['kept'][0] + 3
        assert detail['outcome'] in ('success', 'failure') and detail['rolled_at'] and detail['author_kind'] == 'human'
        (indicator, update), seen = drain(alice, {'gm.rolling', 'hidden_roll.updated'}, 2)
        assert {indicator['type'], update['type']} == {'gm.rolling', 'hidden_roll.updated'}
        hidden = indicator if indicator['type'] == 'hidden_roll.updated' else update
        assert set(hidden['payload']) == set(PUBLIC_SECRET) and hidden['payload']['status'] == 'rolled'
        assert not any(event['type'] == 'roll.result' for event in seen)
        no_leak(seen)
        (roll, full), _ = drain(gm, {'roll.result', 'hidden_roll.updated'}, 2)
        assert roll['payload']['visibility'] == 'gm' and full['payload']['difficulty'] == 14
    # REST, replay and MCP: nothing beyond the indicator for a player; everything for the GM.
    listing = live.client.get(path(live, 'hidden-rolls'), headers=auth(live, 'alice')).json()
    assert listing['total'] == 1 and set(listing['items'][0]) == set(PUBLIC_SECRET)
    for suffix in ('hidden-rolls', 'rolls', 'events'):
        no_leak(live.client.get(path(live, suffix), headers=auth(live, 'bob')).json())
    assert live.client.get(path(live, 'rolls'), headers=auth(live, 'alice')).json()['total'] == 0
    result = mcp(live, 'list_hidden_rolls', {'session_id': live.session_id}, 'alice')
    assert not result.get('isError') and set(result['structuredContent']['items'][0]) == set(PUBLIC_SECRET)
    no_leak(result)
    gm_view = mcp(live, 'list_hidden_rolls', {'session_id': live.session_id})['structuredContent']['items'][0]
    assert gm_view['difficulty'] == 14 and gm_view['reason'] == 'GM_SECRET_AMBUSH'
    # JC-6: the session journal keeps it as « MJ seul ».
    with Session(live.app.state.store.engine) as db:
        entries = [row.entry for row in db.exec(select(JournalDelivery)).all()]
    assert [entry['visibility'] for entry in entries] == ['gm']
    assert entries[0]['text'].startswith('Jet secret du MJ · Discrétion du gobelin') and 'DD 14' in entries[0]['text']


def test_secret_roll_reconnect_replay_and_public_roll_still_available(live):
    assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret()).status_code == 200
    # JC-7: the classic public roll is unchanged.
    public = {'operation_id': str(uuid4()), 'expression': '1d20', 'reason': 'Attaque', 'visibility': 'public'}
    assert live.client.post(path(live, 'rolls'), headers=auth(live), json=public).status_code == 200
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        (snapshot,), seen = drain(alice, {'hidden_rolls.snapshot'}, 1)
        assert set(snapshot['payload']['items'][0]) == set(PUBLIC_SECRET)
        (roll,), more = drain(alice, {'roll.result'}, 1)
        assert roll['payload']['reason'] == 'Attaque'
        no_leak(seen + more)


def test_legacy_gm_visibility_roll_also_shows_the_indicator(live):
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(bob); until(bob, 'presence.updated')
        body = {'operation_id': str(uuid4()), 'expression': '1d20', 'reason': 'GM_SECRET_LEGACY', 'visibility': 'gm'}
        assert live.client.post(path(live, 'rolls'), headers=auth(live), json=body).status_code == 200
        event = bob.receive_json()
        assert event == {'v': 1, 'type': 'gm.rolling', 'payload': {}}


def test_only_the_current_gm_rolls_secretly_and_retries_are_idempotent(live, monkeypatch):
    draws = []
    monkeypatch.setattr('rpg_table.dice.secrets.randbelow', lambda sides: draws.append(sides) or 9)
    body = secret()
    for who, status in (('alice', 403), ('outsider', 404)):
        assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live, who), json=body).status_code == status
    first = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=body).json()
    retry = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=body).json()
    assert retry['hidden_roll_id'] == first['hidden_roll_id'] and draws == [20]
    assert first['result']['total'] == 13 and first['outcome'] == 'failure'
    assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=body | {'difficulty': 2}).status_code == 409
    chat = {'operation_id': body['operation_id'], 'text': 'collision'}
    assert live.client.post(path(live, 'chat'), headers=auth(live), json=chat).status_code == 409
    # The table draws the die; only the GM's own real die is typed (Jets en un clic, JU-7), never an impossible one.
    assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret(entered=[21])).status_code == 422
    mcp_player = mcp(live, 'hidden_roll', {'session_id': live.session_id} | secret(), 'alice')
    assert mcp_player['isError'] and mcp_player['structuredContent']['error']['code'] == 'forbidden'


# --- Lot 2: requested roll with a hidden difficulty (JC-2, JC-9) --------------------------------------------

def test_requested_roll_shows_die_and_total_never_difficulty_or_outcome(live, monkeypatch):
    monkeypatch.setattr('rpg_table.dice.secrets.randbelow', lambda sides: 15)
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(alice); until(alice, 'presence.updated')
        resume(bob); until(bob, 'presence.updated')
        created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live)).json()
        assert created['status'] == 'requested' and created['difficulty'] == 15 and created['target_sub'] == live.alice.id
        (request,), seen = drain(alice, {'hidden_roll.updated'}, 1)
        (other,), others = drain(bob, {'hidden_roll.updated'}, 1)
        seen += others
        assert other['payload']['status'] == 'requested'
        assert request['payload']['status'] == 'requested' and request['payload']['label'] == 'Perception'
        assert request['payload']['target_sub'] == live.alice.id and request['payload']['character_ref'].startswith('characters:')
        # Only the requested player rolls; nobody else even learns the id is valid.
        assert step(live, created['hidden_roll_id'], 'roll', 'bob').status_code == 404
        assert step(live, created['hidden_roll_id'], 'roll', 'gm').status_code == 404
        rolled = step(live, created['hidden_roll_id'], 'roll', 'alice')
        assert rolled.status_code == 200, rolled.text
        assert rolled.json()['status'] == 'rolled' and rolled.json()['result']['total'] == 18
        no_leak(rolled.json())
        found, more = drain(bob, {'roll.result', 'hidden_roll.updated'}, 2)
        roll, update = sorted(found, key=lambda event: event['type'] != 'roll.result')
        assert roll['payload']['total'] == 18 and roll['payload']['visibility'] == 'public'
        assert roll['payload']['reason'] == 'Perception' and update['payload']['status'] == 'rolled'
        _, mine = drain(alice, {'roll.result', 'hidden_roll.updated'}, 2)
        no_leak(seen + more + mine)
    gm_item = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items'][0]
    assert gm_item['outcome'] == 'success' and gm_item['result']['total'] == 18
    for who in ('alice', 'bob'):
        for suffix in ('hidden-rolls', 'rolls', 'events'):
            no_leak(live.client.get(path(live, suffix), headers=auth(live, who)).json())
    # Public journal: die and total only; the difficulty and the outcome stay in « MJ seul » entries.
    with Session(live.app.state.store.engine) as db:
        entries = [row.entry for row in db.exec(select(JournalDelivery)).all()]
    public = [entry for entry in entries if entry['visibility'] == 'public']
    assert len(public) == 1 and public[0]['data']['total'] == 18
    no_leak(public)
    assert any('DD 15' in entry['text'] and 'réussite' in entry['text'] for entry in entries if entry['visibility'] == 'gm')


def test_requested_roll_reminder_survives_reconnection_until_resolved(live):
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live)).json()
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        (snapshot,), seen = drain(alice, {'hidden_rolls.snapshot'}, 1)
        assert snapshot['payload']['items'][0]['status'] == 'requested'
        no_leak(seen)
    # WebSocket command path for the player's roll.
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        alice.send_json({'v': 1, 'type': 'hidden_roll.roll', 'request_id': str(uuid4()),
            'payload': {'hidden_roll_id': created['hidden_roll_id'], 'operation_id': str(uuid4())}})
        (ack,), seen = drain(alice, {'ack'}, 1)
        assert ack['payload']['status'] == 'rolled'
        no_leak(seen)
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        (snapshot,), _ = drain(alice, {'hidden_rolls.snapshot'}, 1)
        # « En attente de la décision du MJ » is still due after a reconnection.
        assert snapshot['payload']['items'][0]['status'] == 'rolled'
    assert step(live, created['hidden_roll_id'], 'resolve', 'alice').status_code == 403
    resolved = step(live, created['hidden_roll_id'], 'resolve')
    assert resolved.json()['status'] == 'resolved'
    assert step(live, created['hidden_roll_id'], 'resolve').status_code == 409
    item = live.client.get(path(live, 'hidden-rolls'), headers=auth(live, 'alice')).json()['items'][0]
    assert item['status'] == 'resolved'
    no_leak(item)


def test_request_by_character_reference_and_invalid_targets(live):
    first = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live)).json()
    character = first['character_ref']
    assert character.startswith('characters:character/')
    # The scenario knows characters, not accounts: the table resolves the current owner itself.
    second = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live, target=character)).json()
    assert second['target_sub'] == live.alice.id and second['character_ref'] == character
    # The GM, a stranger or an unknown character are refused.
    for target in (live.gm.id, 'user/' + str(uuid4()), 'characters:character/' + str(uuid4())):
        assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live, target=target)).status_code == 422


def test_mcp_player_roll_and_gm_tools(live):
    created = mcp(live, 'hidden_roll', {'session_id': live.session_id} | requested(live))
    assert not created.get('isError'), created
    ident = created['structuredContent']['hidden_roll_id']
    other = mcp(live, 'roll_hidden_request', {'session_id': live.session_id, 'hidden_roll_id': ident,
        'operation_id': str(uuid4())}, 'bob')
    assert other['isError']
    operation = str(uuid4())
    rolled = mcp(live, 'roll_hidden_request', {'session_id': live.session_id, 'hidden_roll_id': ident, 'operation_id': operation}, 'alice')
    assert not rolled.get('isError') and rolled['structuredContent']['status'] == 'rolled'
    no_leak(rolled)
    again = mcp(live, 'roll_hidden_request', {'session_id': live.session_id, 'hidden_roll_id': ident, 'operation_id': operation}, 'alice')
    assert again['structuredContent']['roll_id'] == rolled['structuredContent']['roll_id']
    for action in ('reveal', 'cancel', 'resolve'):
        refused = mcp(live, 'manage_hidden_roll', {'session_id': live.session_id, 'hidden_roll_id': ident,
            'operation_id': str(uuid4()), 'action': action}, 'alice')
        assert refused['isError'] and refused['structuredContent']['error']['code'] == 'forbidden'
        no_leak(refused)
    revealed = mcp(live, 'manage_hidden_roll', {'session_id': live.session_id, 'hidden_roll_id': ident,
        'operation_id': str(uuid4()), 'action': 'reveal'})
    assert revealed['structuredContent']['status'] == 'revealed'
    player = mcp(live, 'list_hidden_rolls', {'session_id': live.session_id}, 'bob')['structuredContent']['items'][0]
    assert player['difficulty'] == 15 and player['outcome'] in ('success', 'failure')


# --- Lot 3: reveal and cancellation (JC-5, JC-8) -------------------------------------------------------------

def test_reveal_shows_result_difficulty_and_outcome_to_the_whole_table(live):
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret()).json()
    pending = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live)).json()
    assert step(live, pending['hidden_roll_id'], 'reveal').status_code == 409
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(bob); until(bob, 'presence.updated')
        assert step(live, created['hidden_roll_id'], 'reveal', 'alice').status_code == 403
        revealed = step(live, created['hidden_roll_id'], 'reveal')
        assert revealed.status_code == 200 and revealed.json()['status'] == 'revealed'
        (update,), _ = drain(bob, {'hidden_roll.updated'}, 1)
        payload = update['payload']
        assert payload['difficulty'] == 14 and payload['outcome'] == created['outcome']
        assert payload['result']['total'] == created['result']['total'] and payload['label'] == 'Discrétion du gobelin'
        assert 'GM_SECRET' not in json.dumps(update) and 'reason' not in payload
    assert step(live, created['hidden_roll_id'], 'reveal').status_code == 409
    assert step(live, created['hidden_roll_id'], 'cancel').status_code == 409
    item = next(i for i in live.client.get(path(live, 'hidden-rolls'), headers=auth(live, 'alice')).json()['items']
        if i['hidden_roll_id'] == created['hidden_roll_id'])
    assert item['difficulty'] == 14 and item['status'] == 'revealed'
    # The journal reflects the reveal with a public entry.
    with Session(live.app.state.store.engine) as db:
        entries = [row.entry for row in db.exec(select(JournalDelivery)).all()]
    reveal = [entry for entry in entries if entry['visibility'] == 'public']
    assert len(reveal) == 1 and reveal[0]['text'].startswith('Jet révélé · Discrétion du gobelin') and 'DD 14' in reveal[0]['text']
    assert 'GM_SECRET' not in json.dumps(reveal)


def test_cancelled_requested_roll_must_be_redone_and_stays_in_gm_journal(live):
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live)).json()
    assert step(live, created['hidden_roll_id'], 'roll', 'alice').status_code == 200
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        assert step(live, created['hidden_roll_id'], 'cancel', 'alice').status_code == 403
        operation = str(uuid4())
        body = {'operation_id': operation, 'reason': 'Mauvais DD', 'difficulty': 12}
        url = path(live, 'hidden-rolls/' + created['hidden_roll_id'].removeprefix('hidden-roll/') + '/cancel')
        cancelled = live.client.post(url, headers=auth(live), json=body).json()
        assert cancelled['status'] == 'cancelled' and cancelled['cancel_reason'] == 'Mauvais DD'
        redo = cancelled['redo']
        assert redo['status'] == 'requested' and redo['difficulty'] == 12 and redo['replaces'] == created['hidden_roll_id']
        assert live.client.post(url, headers=auth(live), json=body).json()['redo']['hidden_roll_id'] == redo['hidden_roll_id']
        (old, new), seen = drain(alice, {'hidden_roll.updated'}, 2)
        assert old['payload']['status'] == 'cancelled' and old['payload']['replaced_by'] == redo['hidden_roll_id']
        assert new['payload']['status'] == 'requested'
        no_leak(seen)
    # The cancelled roll cannot be rolled again; the redo is the one to roll.
    assert step(live, created['hidden_roll_id'], 'roll', 'alice').status_code == 409
    assert step(live, redo['hidden_roll_id'], 'roll', 'alice').json()['status'] == 'rolled'
    listing = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
    assert [item['status'] for item in listing] == ['cancelled', 'rolled']
    with Session(live.app.state.store.engine) as db:
        entries = [row.entry for row in db.exec(select(JournalDelivery)).all()]
    assert any(entry['visibility'] == 'gm' and entry['text'].startswith('Jet annulé, à refaire · Perception')
        and 'Mauvais DD' in entry['text'] for entry in entries)


def test_cancelled_secret_roll_is_redrawn_and_disappears_for_players(live, monkeypatch):
    values = iter([0, 19])
    monkeypatch.setattr('rpg_table.dice.secrets.randbelow', lambda sides: next(values))
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret()).json()
    assert created['result']['total'] == 4
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(bob); until(bob, 'presence.updated')
        cancelled = step(live, created['hidden_roll_id'], 'cancel', reason='Mauvais dé', expression='1d20+5').json()
        assert cancelled['redo']['status'] == 'rolled' and cancelled['redo']['result']['total'] == 25
        (indicator, update), seen = drain(bob, {'gm.rolling', 'hidden_roll.updated'}, 2)
        # Players never see the cancelled secret roll, only the indicator of its redo.
        updates = [event for event in seen if event['type'] == 'hidden_roll.updated']
        assert [event['payload']['hidden_roll_id'] for event in updates] == [cancelled['redo']['hidden_roll_id']]
        no_leak(seen)
    items = live.client.get(path(live, 'hidden-rolls'), headers=auth(live, 'alice')).json()['items']
    assert [item['hidden_roll_id'] for item in items] == [cancelled['redo']['hidden_roll_id']]
    with Session(live.app.state.store.engine) as db:
        assert [row.visibility for row in db.exec(select(RollRecord)).all()] == ['gm', 'gm']
    # Once revealed, the redo still does not point to the cancelled secret roll.
    assert step(live, cancelled['redo']['hidden_roll_id'], 'reveal').status_code == 200
    revealed = live.client.get(path(live, 'hidden-rolls'), headers=auth(live, 'alice')).json()['items']
    assert revealed[0]['status'] == 'revealed' and 'replaces' not in revealed[0] and 'replaced_by' not in revealed[0]


def test_unknown_or_foreign_hidden_roll_ids(live):
    assert step(live, 'hidden-roll/' + str(uuid4()), 'reveal').status_code == 404
    assert live.client.post(path(live, 'hidden-rolls/not-a-uuid/reveal'), headers=auth(live),
        json={'operation_id': str(uuid4())}).status_code == 422
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret()).json()
    other = live.client.post(path(live, 'table', live.other_id), headers=auth(live))
    assert other.status_code == 201
    url = path(live, 'hidden-rolls/' + created['hidden_roll_id'].removeprefix('hidden-roll/') + '/reveal', live.other_id)
    assert live.client.post(url, headers=auth(live), json={'operation_id': str(uuid4())}).status_code == 404
    assert live.client.get(path(live, 'hidden-rolls') + '?seed=1', headers=auth(live)).status_code == 422


def test_tv_listing_is_public_even_with_the_gm_account(live):
    """The shared TV is often opened with the GM's account: its REST list is the players' projection."""
    assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret()).status_code == 200
    assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live)).status_code == 200
    tv = live.client.get(path(live, 'hidden-rolls') + '?view=tv', headers=auth(live))
    assert tv.status_code == 200 and tv.json()['total'] == 2
    no_leak(tv.json())
    assert set(tv.json()['items'][0]) == set(PUBLIC_SECRET)
    gm = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()
    assert gm['items'][0]['difficulty'] == 14 and gm['items'][1]['reason'] == 'GM_SECRET_TRAP'
    assert live.client.get(path(live, 'hidden-rolls') + '?view=wall', headers=auth(live)).status_code == 422


def ai_gm(live):
    """The campaign switches to an AI GM: the human GM account becomes the host."""
    from rpg_hub.core.campaigns import Campaign
    with Session(live.accounts.engine) as db:
        campaign = db.get(Campaign, live.campaign.id)
        campaign.gm_type = 'ai'
        db.add(campaign); db.commit()
    assert live.client.get(path(live, 'state'), headers=auth(live)).json()['gm_type'] == 'ai'


def test_host_of_an_ai_gm_may_only_reveal_on_every_channel(live):
    """IA-5 on the server: REST, WebSocket and MCP refuse create / resolve / cancel to the host, reveal is allowed."""
    rolled = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret()).json()
    asked = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live)).json()
    assert step(live, asked['hidden_roll_id'], 'roll', 'alice').status_code == 200
    ai_gm(live)
    for body in (secret(), requested(live)):
        refused = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=body)
        assert refused.status_code == 409 and refused.json()['error']['code'] == 'human_gm_required'
    for name in ('resolve', 'cancel'):
        assert step(live, asked['hidden_roll_id'], name).status_code == 409
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as host:
        resume(host)
        rid = str(uuid4())
        host.send_json({'v': 1, 'type': 'hidden_roll.create', 'request_id': rid, 'payload': secret()})
        error = until(host, 'error')
        assert error['request_id'] == rid and error['payload']['error']['code'] == 'human_gm_required'
    for action in ('resolve', 'cancel'):
        refused = mcp(live, 'manage_hidden_roll', {'session_id': live.session_id, 'hidden_roll_id': asked['hidden_roll_id'],
            'operation_id': str(uuid4()), 'action': action})
        assert refused['isError'] and refused['structuredContent']['error']['code'] == 'human_gm_required'
    assert mcp(live, 'hidden_roll', {'session_id': live.session_id} | secret())['isError']
    assert step(live, asked['hidden_roll_id'], 'reveal').json()['status'] == 'revealed'
    revealed = mcp(live, 'manage_hidden_roll', {'session_id': live.session_id, 'hidden_roll_id': rolled['hidden_roll_id'],
        'operation_id': str(uuid4()), 'action': 'reveal'})
    assert revealed['structuredContent']['status'] == 'revealed'
    assert live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['total'] == 2


def test_open_requests_survive_any_number_of_closed_rolls(live):
    """JC-9: the reconnection list keeps every open roll, then the newest closed ones."""
    asked = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live)).json()
    for _ in range(4):
        made = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret()).json()
        assert step(live, made['hidden_roll_id'], 'reveal').status_code == 200
    recent = live.client.get(path(live, 'hidden-rolls') + '?recent=true&limit=2', headers=auth(live, 'alice')).json()
    assert [item['hidden_roll_id'] for item in recent['items']][0] == asked['hidden_roll_id'] and recent['total'] == 3
    no_leak(recent['items'][0])
    gm = live.client.get(path(live, 'hidden-rolls') + '?recent=true&limit=2', headers=auth(live)).json()
    assert gm['total'] == 3 and gm['items'][0]['difficulty'] == 15
    assert live.app.state.store.hidden_recent(live.session_id, 1)[0]['hidden_roll_id'] == asked['hidden_roll_id']
    assert live.client.get(path(live, 'hidden-rolls') + '?recent=true&offset=1', headers=auth(live)).status_code == 422
    # The AI GM reads the same list over MCP (the default page is the 50 oldest rolls).
    listed = mcp(live, 'list_hidden_rolls', {'session_id': live.session_id, 'recent': True})['structuredContent']
    assert listed['limit'] == 200 and listed['total'] == 5 and listed['items'][0]['hidden_roll_id'] == asked['hidden_roll_id']
    assert mcp(live, 'list_hidden_rolls', {'session_id': live.session_id, 'recent': True, 'status': 'requested'})['isError']


def test_tv_socket_never_drives_a_hidden_roll(live):
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as tv:
        tv.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0, 'view': 'tv'}})
        assert until(tv, 'session.ready')['payload']['view'] == 'tv'
        rid = str(uuid4())
        tv.send_json({'v': 1, 'type': 'hidden_roll.create', 'request_id': rid, 'payload': secret()})
        error = until(tv, 'error')
        assert error['request_id'] == rid
        no_leak(error)
    assert live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['total'] == 0
