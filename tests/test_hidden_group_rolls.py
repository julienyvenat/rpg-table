"""Jets cachés, lot 4: group roll against a hidden difficulty (JC-10), group rule from rpg-rules, no leak by role."""
import json
from uuid import uuid4

import httpx
import pytest
from sqlmodel import Session, select

from rpg_table.hidden_rolls import PUBLIC_GROUP, HiddenRoll, HiddenRollCreate, group_outcome, group_rule, project_hidden_roll
from rpg_table.store import JournalDelivery
from tests.support.real_hub import StateReferences
from tests.test_hidden_rolls import drain, mcp, no_leak, step
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)

CATALOG = {'version': '1.3.0', 'group_check': {'rule': 'at_least_fraction', 'numerator': 1, 'denominator': 2,
    'test': 'ability_check'}, 'rules': {'group_check': {'ref': 'rule:group_check', 'title': 'Jet de groupe',
    'source': 'SRD 5.1 (CC-BY-4.0), Group Checks', 'attribution': 'SRD 5.1 CC-BY-4.0', 'text_md': 'Au moins la moitié…'}}}


class Rules:
    """rpg-rules double: the resolution catalog of the edition, or down."""

    def __init__(self):
        self.requests, self.down = [], False

    def __call__(self, request):
        # The catalog is served; the module and the resolution are asked for (a hidden roll is judged by the engine) and the
        # engine does not answer. Any other path is a bug of the table.
        if request.method != 'GET' or request.url.path != '/api/v1/editions/dnd5e-srd-5.2.1/resolution':
            assert request.url.path.startswith('/api/v1/editions/dnd5e-srd-5.2.1/module/') \
                or (request.method == 'POST' and request.url.path == '/api/v1/editions/dnd5e-srd-5.2.1/resolve'), request.url.path
            raise httpx.ConnectError('the engine does not answer')
        self.requests.append(str(request.url))
        if self.down:
            raise httpx.ConnectError('down')
        return httpx.Response(200, json={'data': CATALOG, 'lang': request.url.params['lang'], 'license': 'CC-BY-4.0'})


class Sources(StateReferences):
    def __init__(self, rules):
        self.origins = {'rules': 'https://rules.test'}
        self.transports, self.transport = {'rules': httpx.MockTransport(rules)}, None


def add_player(live, name):
    """A third player at the table (the shared world has two)."""
    from rpg_hub.core.accounts import User, now
    from rpg_hub.core.campaigns import Membership
    from rpg_hub.core.sessions import SessionParticipant
    with Session(live.accounts.engine, expire_on_commit=False) as db:
        user = User(username=name, password_hash=live.accounts.hash_password('Correct-Horse-Alice-29!'))
        db.add(user); db.commit(); db.refresh(user)
        character = 'characters:character/' + str(uuid4())
        db.add(Membership(campaign_id=live.campaign.id, user_id=user.id, role='player', character_ref=character))
        db.add(SessionParticipant(session_id='session/' + live.session_id, user_id=user.id, character_ref=character,
            last_seen=now()))
        db.commit()
    _, cookie = live.accounts.login(name, 'Correct-Horse-Alice-29!', '127.0.0.1')
    live.tokens[name] = live.issuer.user_token(cookie, 'rpg-table')['access_token']
    return user


@pytest.fixture
def group(live):
    rules = Rules()
    live.app.state.rooms.sources = Sources(rules)
    live.carol = add_player(live, 'carol')
    return live, rules


def group_body(live, **extra):
    return {'operation_id': str(uuid4()), 'kind': 'group', 'expression': '1d20+1', 'difficulty': 15,
        'label': 'Discrétion', 'reason': 'GM_SECRET_PATROL', 'lang': 'fr',
        'members': [{'target': live.alice.id, 'expression': '1d20+2'}, {'target': live.bob.id},
                    {'target': live.carol.id, 'expression': '1d20+4'}]} | extra


def members_of(live, group_id, who='gm'):
    items = live.client.get(path(live, 'hidden-rolls'), headers=auth(live, who)).json()['items']
    return [item for item in items if item.get('group_id') == group_id]


def dice(monkeypatch, *values):
    rolls = iter(value - 1 for value in values)
    monkeypatch.setattr('rpg_table.dice.secrets.randbelow', lambda sides: next(rolls))


def journal(live):
    with Session(live.app.state.store.engine) as db:
        return [row.entry for row in db.exec(select(JournalDelivery)).all()]


# --- Unit: group rule from rpg-rules, group outcome, projection ---------------------------------------------

def test_group_rule_is_read_from_the_catalog_with_its_citation():
    rule = group_rule(CATALOG)
    assert rule['numerator'] == 1 and rule['denominator'] == 2 and rule['ref'] == 'rule:group_check'
    assert rule['citation']['source'].startswith('SRD 5.1') and rule['catalog_version'] == '1.3.0'
    assert 'text_md' not in rule['citation']
    for broken in ({}, {'group_check': {'rule': 'majority'}}, {'group_check': {'rule': 'at_least_fraction',
            'numerator': 3, 'denominator': 2}}, {'group_check': {'rule': 'at_least_fraction', 'numerator': True,
            'denominator': 2}}, None):
        assert group_rule(broken) is None


def member(outcome):
    return HiddenRoll(id='m', session_id='s', kind='requested', status='rolled', expression='1d20', author_sub='g',
        author_kind='human', outcome=outcome, created_at='t', updated_at='t')


def test_group_outcome_counts_members_who_rolled():
    rule = group_rule(CATALOG)
    assert group_outcome(rule, [member('success'), member('failure'), member('failure')]) == (
        'failure', {'members': 3, 'successes': 1, 'required': 2})
    assert group_outcome(rule, [member('success'), member('success'), member('failure')])[0] == 'success'
    # At least half: 2 of 4 is enough.
    assert group_outcome(rule, [member('success')] * 2 + [member('failure')] * 2)[0] == 'success'
    # An absent player does not count; without any die or any rule the GM decides.
    assert group_outcome(rule, [member('success'), member(None)]) == ('success', {'members': 1, 'successes': 1, 'required': 1})
    assert group_outcome(rule, [member(None)])[0] is None
    assert group_outcome(None, [member('success')])[0] is None


def test_group_command_shape():
    base = {'operation_id': str(uuid4()), 'kind': 'group', 'expression': '1d20', 'difficulty': 12}
    assert len(HiddenRollCreate.model_validate(base | {'members': [{'target': 'a'}, {'target': 'b'}]}).members) == 2
    # Jets en un clic, lot 3 (« Perception pour tout le monde ») : sans difficulté, le MJ tranche avec les totaux.
    assert HiddenRollCreate.model_validate(base | {'difficulty': None, 'members': [{'target': 'a'}, {'target': 'b'}]}).difficulty is None
    for wrong in ({'members': [{'target': 'a'}]}, {'members': [{'target': 'a'}, {'target': 'a'}]},
                  {'members': [{'target': 'a'}, {'target': 'b'}], 'target': 'a'},
                  {'members': [{'target': str(n)} for n in range(13)]},
                  {'members': [{'target': 'a', 'bonus': 3}, {'target': 'b'}]}):
        with pytest.raises(ValueError):
            HiddenRollCreate.model_validate(base | wrong)
    with pytest.raises(ValueError):
        HiddenRollCreate.model_validate(base | {'kind': 'requested', 'target': 'a', 'members': [{'target': 'a'}, {'target': 'b'}]})


def test_group_projection_hides_difficulty_outcomes_and_counts_until_reveal():
    item = {'hidden_roll_id': 'hidden-roll/g', 'kind': 'group', 'status': 'rolled', 'expression': '1d20+1',
        'difficulty': 15, 'label': 'Discrétion', 'reason': 'GM_SECRET', 'rule_ref': None, 'author_kind': 'ai',
        'result': {'rule': group_rule(CATALOG), 'summary': {'members': 3, 'successes': 1, 'required': 2}},
        'outcome': 'failure', 'replaces': None, 'replaced_by': None, 'lang': 'fr', 'created_at': 't',
        'updated_at': 't', 'rolled_at': 't', 'revealed_at': None}
    player = project_hidden_roll(item, 'player')
    assert set(player) == set(PUBLIC_GROUP)
    no_leak(player)
    assert 'rule:group_check' not in json.dumps(player)
    revealed = project_hidden_roll(item | {'status': 'revealed'}, 'player')
    assert revealed['difficulty'] == 15 and revealed['outcome'] == 'failure'
    assert revealed['result'] == {'members': 3, 'successes': 1, 'required': 2}
    assert 'GM_SECRET' not in json.dumps(revealed) and 'rule' not in json.dumps(revealed['result'])
    assert project_hidden_roll(item, 'gm') is item


# --- Lot 4: group roll at a table of three players (acceptance criterion 3) ---------------------------------

def test_three_player_group_roll_shows_every_die_never_difficulty_nor_outcomes(group, monkeypatch):
    live, rules = group
    dice(monkeypatch, 16, 3, 10)
    sockets = {}
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob, \
            live.client.websocket_connect(path(live), headers=auth(live, 'carol'), subprotocols=['rpg-table.v1']) as carol:
        sockets = {'alice': alice, 'bob': bob, 'carol': carol}
        for socket in sockets.values():
            resume(socket); until(socket, 'presence.updated')
        created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=group_body(live))
        assert created.status_code == 200, created.text
        created = created.json()
        # The GM sees the group, its hidden difficulty and the detail per player.
        assert created['kind'] == 'group' and created['status'] == 'requested' and created['difficulty'] == 15
        assert created['result']['rule']['ref'] == 'rule:group_check' and created['outcome'] is None
        assert [m['target_sub'] for m in created['members']] == [live.alice.id, live.bob.id, live.carol.id]
        assert [m['expression'] for m in created['members']] == ['1d20+2', '1d20+1', '1d20+4']
        assert all(m['difficulty'] == 15 and m['group_id'] == created['hidden_roll_id'] for m in created['members'])
        assert rules.requests and 'lang=fr' in rules.requests[-1]
        seen = {}
        for name, socket in sockets.items():
            found, seen[name] = drain(socket, {'hidden_roll.updated'}, 4)
            group_event = next(e for e in found if e['payload']['kind'] == 'group')
            assert set(group_event['payload']) == set(PUBLIC_GROUP)
            asked = [e['payload'] for e in found if e['payload'].get('group_id') == created['hidden_roll_id']]
            assert len(asked) == 3 and all(item['status'] == 'requested' for item in asked)
        ids = {m['target_sub']: m['hidden_roll_id'] for m in created['members']}
        # Each player rolls their own request only; the group row is not a die to roll.
        assert step(live, ids[live.alice.id], 'roll', 'bob').status_code == 404
        assert step(live, created['hidden_roll_id'], 'roll', 'alice').status_code == 404
        totals = {}
        for name, user in (('alice', live.alice), ('bob', live.bob), ('carol', live.carol)):
            rolled = step(live, ids[user.id], 'roll', name)
            assert rolled.status_code == 200, rolled.text
            no_leak(rolled.json())
            totals[name] = rolled.json()['result']['total']
        assert totals == {'alice': 18, 'bob': 4, 'carol': 14}
        # The whole table sees every die and every total, and the group's state, never its outcome.
        for name, socket in sockets.items():
            found, more = drain(socket, {'roll.result', 'hidden_roll.updated'}, 7)
            dice_events = [e for e in found if e['type'] == 'roll.result']
            assert sorted(e['payload']['total'] for e in dice_events) == [4, 14, 18]
            assert all(e['payload']['visibility'] == 'public' for e in dice_events)
            updates = [e for e in found if e['type'] == 'hidden_roll.updated']
            assert updates[-1]['payload']['kind'] == 'group' and updates[-1]['payload']['status'] == 'rolled'
            seen[name] += more
        for name in sockets:
            no_leak(seen[name])
    # Every channel a player may use, before the reveal: REST, MCP, WebSocket replay.
    for who in ('alice', 'bob', 'carol'):
        for suffix in ('hidden-rolls', 'hidden-rolls?recent=true', 'rolls', 'events'):
            no_leak(live.client.get(path(live, suffix), headers=auth(live, who)).json())
        no_leak(mcp(live, 'list_hidden_rolls', {'session_id': live.session_id}, who))
    no_leak(live.client.get(path(live, 'hidden-rolls') + '?view=tv', headers=auth(live)).json())
    # Host console / GM view: full detail per player and the group outcome with the cited rule.
    items = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
    head = next(item for item in items if item['kind'] == 'group')
    assert head['status'] == 'rolled' and head['outcome'] == 'failure'
    assert head['result']['summary'] == {'members': 3, 'successes': 1, 'required': 2}
    assert head['result']['rule']['citation']['title'] == 'Jet de groupe'
    detail = {m['target_sub']: (m['result']['total'], m['outcome']) for m in members_of(live, head['hidden_roll_id'])}
    assert detail == {live.alice.id: (18, 'success'), live.bob.id: (4, 'failure'), live.carol.id: (14, 'failure')}
    entries = journal(live)
    public = [entry for entry in entries if entry['visibility'] == 'public']
    assert sorted(entry['data']['total'] for entry in public) == [4, 14, 18]
    no_leak(public)
    texts = [entry['text'] for entry in entries if entry['visibility'] == 'gm']
    assert 'Jet de groupe · Discrétion · 3 joueurs · DD 15' in texts
    assert 'Jet de groupe lancé · Discrétion · 1/3 réussites (requis 2) · DD 15 · échec' in texts


def test_group_reveal_resolve_and_the_host_of_an_ai_gm(group, monkeypatch):
    live, _ = group
    dice(monkeypatch, 16, 15, 1)
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=group_body(live)).json()
    for m, who in zip(created['members'], ('alice', 'bob', 'carol')):
        assert step(live, m['hidden_roll_id'], 'roll', who).status_code == 200
    assert step(live, created['hidden_roll_id'], 'resolve', 'alice').status_code == 403
    resolved = step(live, created['hidden_roll_id'], 'resolve').json()
    # The GM narrated the outcome to each player: every reminder goes away.
    assert resolved['status'] == 'resolved' and resolved['outcome'] == 'success'
    assert [m['status'] for m in resolved['members']] == ['resolved'] * 3
    assert all(m['status'] == 'resolved' for m in members_of(live, created['hidden_roll_id'], 'bob'))
    from tests.test_hidden_rolls import ai_gm
    ai_gm(live)
    # IA-5: the host of an AI GM sees the whole group in the console and may only reveal it.
    host = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
    assert next(i for i in host if i['kind'] == 'group')['result']['summary']['successes'] == 2
    assert step(live, created['hidden_roll_id'], 'cancel').status_code == 409
    refused = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=group_body(live))
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'human_gm_required'
    with live.client.websocket_connect(path(live), headers=auth(live, 'carol'), subprotocols=['rpg-table.v1']) as carol:
        resume(carol); until(carol, 'presence.updated')
        revealed = step(live, created['hidden_roll_id'], 'reveal')
        assert revealed.status_code == 200 and revealed.json()['status'] == 'revealed'
        found, _ = drain(carol, {'hidden_roll.updated'}, 4)
    shown = {e['payload']['hidden_roll_id']: e['payload'] for e in found}
    head = shown[created['hidden_roll_id']]
    assert head['difficulty'] == 15 and head['outcome'] == 'success'
    assert head['result'] == {'members': 3, 'successes': 2, 'required': 2}
    assert all(shown[m['hidden_roll_id']]['outcome'] in ('success', 'failure') for m in created['members'])
    assert 'GM_SECRET' not in json.dumps(found) and 'rule:group_check' not in json.dumps(found)
    public = [entry['text'] for entry in journal(live) if entry['visibility'] == 'public' and entry['text'].startswith('Jet révélé')]
    assert 'Jet révélé · Discrétion · 2/3 réussites (requis 2) · DD 15 · réussite' in public and len(public) == 4


def test_gm_may_go_on_without_an_absent_player(group, monkeypatch):
    """CDC §11: a disconnected player never blocks the group; the outcome counts those who rolled."""
    live, _ = group
    dice(monkeypatch, 20, 2)
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=group_body(live)).json()
    ids = [m['hidden_roll_id'] for m in created['members']]
    assert step(live, ids[0], 'roll', 'alice').status_code == 200
    assert step(live, ids[1], 'roll', 'bob').status_code == 200
    # Carol is away: her request survives a reconnection until the GM goes on.
    with live.client.websocket_connect(path(live), headers=auth(live, 'carol'), subprotocols=['rpg-table.v1']) as carol:
        resume(carol)
        (snapshot,), seen = drain(carol, {'hidden_rolls.snapshot'}, 1)
        mine = [i for i in snapshot['payload']['items'] if i.get('target_sub') == live.carol.id]
        assert [i['status'] for i in mine] == ['requested']
        no_leak(seen)
    assert step(live, created['hidden_roll_id'], 'reveal').status_code == 409
    resolved = step(live, created['hidden_roll_id'], 'resolve').json()
    assert resolved['status'] == 'resolved' and resolved['outcome'] == 'success'
    assert resolved['result']['summary'] == {'members': 2, 'successes': 1, 'required': 1}
    assert [m['status'] for m in resolved['members']] == ['resolved'] * 3
    assert step(live, ids[2], 'roll', 'carol').status_code == 409


def test_cancelled_group_must_be_redone_and_a_member_can_be_redone_alone(group, monkeypatch):
    live, _ = group
    dice(monkeypatch, 10, 15, 5, 2, 19)
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=group_body(live)).json()
    ids = [m['hidden_roll_id'] for m in created['members']]
    assert step(live, ids[0], 'roll', 'alice').status_code == 200
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(bob); until(bob, 'presence.updated')
        assert step(live, created['hidden_roll_id'], 'cancel', 'bob').status_code == 403
        cancelled = step(live, created['hidden_roll_id'], 'cancel', reason='Mauvais DD', difficulty=12).json()
        assert cancelled['status'] == 'cancelled' and all(m['status'] == 'cancelled' for m in cancelled['members'])
        redo = cancelled['redo']
        assert redo['kind'] == 'group' and redo['status'] == 'requested' and redo['difficulty'] == 12
        assert redo['replaces'] == created['hidden_roll_id'] and len(redo['members']) == 3
        assert all(m['status'] == 'requested' and m['difficulty'] == 12 for m in redo['members'])
        assert [m['expression'] for m in redo['members']] == ['1d20+2', '1d20+1', '1d20+4']
        _, seen = drain(bob, {'hidden_roll.updated'}, 8)
        no_leak(seen)
    # JC-8: the cancelled group stays in the GM journal, marked « annulé ».
    assert any(e['visibility'] == 'gm' and e['text'].startswith('Jet annulé, à refaire · Discrétion') and 'Mauvais DD' in e['text']
        for e in journal(live))
    assert step(live, ids[1], 'roll', 'bob').status_code == 409
    ids = [m['hidden_roll_id'] for m in redo['members']]
    for ident, who in zip(ids, ('alice', 'bob', 'carol')):
        assert step(live, ident, 'roll', who).status_code == 200
    head = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
    assert next(i for i in head if i['hidden_roll_id'] == redo['hidden_roll_id'])['outcome'] == 'failure'
    # A single member's roll was wrong: only that member rolls again, the group waits and is computed anew.
    single = step(live, ids[2], 'cancel', reason='Mauvais bonus', expression='1d20+9').json()
    assert single['redo']['group_id'] == redo['hidden_roll_id'] and single['redo']['expression'] == '1d20+9'
    reopened = [i for i in live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
        if i['hidden_roll_id'] == redo['hidden_roll_id']][0]
    assert reopened['status'] == 'requested' and reopened['outcome'] is None
    assert step(live, single['redo']['hidden_roll_id'], 'roll', 'carol').json()['result']['total'] == 28
    final = [i for i in live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
        if i['hidden_roll_id'] == redo['hidden_roll_id']][0]
    assert final['status'] == 'rolled' and final['outcome'] == 'success'
    assert final['result']['summary'] == {'members': 3, 'successes': 2, 'required': 2}


def test_group_without_a_rule_from_rpg_rules_is_decided_by_the_gm(group, monkeypatch):
    live, rules = group
    rules.down = True
    dice(monkeypatch, 20, 20)
    body = group_body(live, members=[{'target': live.alice.id}, {'target': live.bob.id}])
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=body).json()
    assert created['result']['rule'] is None
    for m, who in zip(created['members'], ('alice', 'bob')):
        assert step(live, m['hidden_roll_id'], 'roll', who).status_code == 200
    head = next(i for i in live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items'] if i['kind'] == 'group')
    assert head['status'] == 'rolled' and head['outcome'] is None
    assert any('règle de groupe indisponible, le MJ tranche' in e['text'] for e in journal(live) if e['visibility'] == 'gm')
    assert step(live, created['hidden_roll_id'], 'resolve').json()['status'] == 'resolved'
    # Once rpg-rules answers again, the next group gets its rule.
    rules.down = False
    again = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=group_body(live)).json()
    assert again['result']['rule']['ref'] == 'rule:group_check'


def test_group_targets_and_idempotency(group):
    live, _ = group
    character = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=group_body(live)).json()['members'][0]['character_ref']
    # The same player twice (account and character), the GM, a stranger: refused.
    for members in ([{'target': live.alice.id}, {'target': character}], [{'target': live.alice.id}, {'target': live.gm.id}],
                    [{'target': live.alice.id}, {'target': 'user/' + str(uuid4())}]):
        assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live),
            json=group_body(live, members=members)).status_code == 422
    body = group_body(live, members=[{'target': character}, {'target': live.bob.id}])
    first = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=body).json()
    assert first['members'][0]['target_sub'] == live.alice.id
    again = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=body).json()
    assert again['hidden_roll_id'] == first['hidden_roll_id'] and len(again['members']) == 2
    assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=body | {'difficulty': 3}).status_code == 409
    assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live, 'alice'), json=group_body(live)).status_code == 403


def test_group_roll_over_mcp_and_websocket(group, monkeypatch):
    live, _ = group
    dice(monkeypatch, 12, 12, 12)
    arguments = {'session_id': live.session_id} | group_body(live)
    created = mcp(live, 'hidden_roll', arguments)
    assert not created.get('isError'), created
    head = created['structuredContent']
    assert head['kind'] == 'group' and len(head['members']) == 3
    refused = mcp(live, 'hidden_roll', {'session_id': live.session_id} | group_body(live), 'alice')
    assert refused['isError'] and refused['structuredContent']['error']['code'] == 'forbidden'
    mine = next(m for m in head['members'] if m['target_sub'] == live.carol.id)
    rolled = mcp(live, 'roll_hidden_request', {'session_id': live.session_id, 'hidden_roll_id': mine['hidden_roll_id'],
        'operation_id': str(uuid4())}, 'carol')
    assert rolled['structuredContent']['status'] == 'rolled'
    no_leak(rolled)
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        rid = str(uuid4())
        alice.send_json({'v': 1, 'type': 'hidden_roll.create', 'request_id': rid, 'payload': group_body(live)})
        assert until(alice, 'error')['request_id'] == rid
        alice_member = next(m for m in head['members'] if m['target_sub'] == live.alice.id)
        alice.send_json({'v': 1, 'type': 'hidden_roll.roll', 'request_id': str(uuid4()),
            'payload': {'hidden_roll_id': alice_member['hidden_roll_id'], 'operation_id': str(uuid4())}})
        (ack,), seen = drain(alice, {'ack'}, 1)
        assert ack['payload']['status'] == 'rolled'
        no_leak(seen)
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(gm)
        gm.send_json({'v': 1, 'type': 'hidden_roll.resolve', 'request_id': str(uuid4()),
            'payload': {'hidden_roll_id': head['hidden_roll_id'], 'operation_id': str(uuid4())}})
        (ack,), _ = drain(gm, {'ack'}, 1)
        assert ack['payload']['status'] == 'resolved' and ack['payload']['result']['summary']['members'] == 2
    listing = mcp(live, 'list_hidden_rolls', {'session_id': live.session_id}, 'bob')['structuredContent']['items']
    no_leak(listing)
    assert {item['status'] for item in listing} == {'resolved'}


def test_a_players_roll_for_the_ai_gm_queues_its_narration_turn(group, monkeypatch):
    """Lot 5 glue: once the player rolled what the AI GM asked (the last member, for a group), the AI GM gets a turn."""
    from rpg_table.hidden_rolls import HiddenRollCreate
    from tests.test_hidden_rolls import ai_gm
    live, _ = group
    dice(monkeypatch, 15, 9, 9)
    ai_gm(live)
    queued = []

    async def enqueue(actor, session, command, rid):
        queued.append((actor['sub'], command))
        return {}
    monkeypatch.setattr(live.app.state.rooms.agents, 'enqueue', enqueue)
    store, campaign = live.app.state.store, live.campaign.id
    request = HiddenRollCreate.model_validate({'operation_id': str(uuid4()), 'kind': 'requested', 'expression': '1d20+2',
        'difficulty': 15, 'label': 'Perception', 'target': live.alice.id, 'lang': 'fr'})
    asked, _, _ = store.hidden_create(live.session_id, campaign, 'service/gm-agents', request, author_kind='ai',
        target_sub=live.alice.id, character_ref='characters:character/' + str(uuid4()))
    assert step(live, asked[0]['hidden_roll_id'], 'roll', 'alice').status_code == 200
    (sub, turn), = queued
    assert sub == live.alice.id and turn.trigger == 'hidden_roll' and turn.text == 'Jet lancé · Perception : 17'
    assert turn.character_ref == asked[0]['character_ref']
    body = HiddenRollCreate.model_validate(group_body(live, operation_id=str(uuid4()), members=[{'target': live.bob.id},
        {'target': live.carol.id}]))
    members = [{'target_sub': live.bob.id, 'character_ref': 'characters:character/' + str(uuid4()), 'expression': None},
               {'target_sub': live.carol.id, 'character_ref': 'characters:character/' + str(uuid4()), 'expression': None}]
    rows, _, _ = store.hidden_create(live.session_id, campaign, 'service/gm-agents', body, author_kind='ai', members=members, rule=None)
    assert step(live, rows[1]['hidden_roll_id'], 'roll', 'bob').status_code == 200
    assert len(queued) == 1  # Carol has not rolled yet
    assert step(live, rows[2]['hidden_roll_id'], 'roll', 'carol').status_code == 200
    assert queued[-1][0] == live.carol.id and queued[-1][1].text == 'Le groupe a lancé les dés · Discrétion'
    # Jets en un clic, lot 3: a secret request (the player taps, only the GM sees) never puts its total in the turn text.
    hidden = HiddenRollCreate.model_validate({'operation_id': str(uuid4()), 'kind': 'requested', 'label': 'Intuition',
        'secret': True, 'target': live.alice.id, 'lang': 'fr'})
    asked, _, _ = store.hidden_create(live.session_id, campaign, 'service/gm-agents', hidden, author_kind='ai',
        target_sub=live.alice.id, character_ref='characters:character/' + str(uuid4()))
    dice(monkeypatch, 13)
    assert step(live, asked[0]['hidden_roll_id'], 'roll', 'alice').status_code == 200
    assert queued[-1][1].text == 'Jet secret lancé · Intuition'
    queued.pop()
    # A human GM's request never queues an AI GM turn.
    human = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json={'operation_id': str(uuid4()), 'kind': 'secret',
        'expression': '1d20', 'label': 'x'})
    assert human.status_code == 409 and len(queued) == 2


def test_a_starfinder_group_is_judged_by_the_engine_and_counts_every_degree_of_success(group, monkeypatch):
    from tests.test_hidden_rolls_systems import Engine
    live, rules = group
    engine = Engine()

    class Starfinder(Rules):
        """The catalog from `Rules`; the module and the resolution from the Starfinder engine double."""

        def __call__(self, request):
            if request.url.path == '/api/v1/editions/dnd5e-srd-5.2.1/resolution':
                return rules(request)
            return engine(request)

    live.app.state.rooms.sources = Sources(Starfinder())
    dice(monkeypatch, 20, 14, 1)
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live),
                               json=group_body(live, expression='1d20+10', members=[
                                   {'target': live.alice.id, 'expression': '1d20+10'}, {'target': live.bob.id},
                                   {'target': live.carol.id, 'expression': '1d20+10'}])).json()
    for member, who in zip(created['members'], ('alice', 'bob', 'carol')):
        assert step(live, member['hidden_roll_id'], 'roll', who).status_code == 200
    assert len(engine.requests) == 3  # un jugement par jet, jamais par la table
    detail = {m['target_sub']: m['outcome'] for m in members_of(live, created['hidden_roll_id'])}
    # DD 15 : 30 (un 20) est critique, 15 (bob, +1) réussit, 11 avec un 1 naturel est un échec critique.
    assert detail == {live.alice.id: 'critical_success', live.bob.id: 'success', live.carol.id: 'critical_failure'}
    head = next(i for i in live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
                if i['kind'] == 'group')
    # Deux membres sur trois réussissent (le critique compte) : le groupe, qui en demande la moitié, réussit.
    assert head['result']['summary'] == {'members': 3, 'successes': 2, 'required': 2} and head['outcome'] == 'success'
