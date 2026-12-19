"""Jets en un clic, lot 3 : demandes de jet du MJ, humain et IA (JU-2, JU-3, JU-7).

« Perception pour tout le monde » : la demande pointe vers le jet de la fiche (`check`), le bonus vient de la fiche de
chaque joueur ; chacun répond au dé de la table ou à son vrai dé. Jet secret : le joueur touche, seul le MJ voit le
résultat ; au vrai dé, c'est le MJ qui tape le sien. Vrai hub ; double de rpg-characters (`roll-options`).
"""
import json
from uuid import uuid4

import pytest
from sqlmodel import Session, select

from rpg_table.errors import TableError
from rpg_table.hidden_rolls import HiddenRollCreate, project_hidden_roll
from rpg_table.store import JournalDelivery
from tests.test_hidden_group_rolls import Sources, Rules, add_player, dice
from tests.test_hidden_rolls import drain, mcp, step
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)


class Sheets(Sources):
    """rpg-characters double: each character's roll options (Perception bonus of its own sheet)."""

    def __init__(self, rules, bonuses):
        super().__init__(rules)
        self.bonuses, self.reads, self.down = bonuses, [], False

    async def read(self, service, path, rid, *, params=None):
        self.reads.append((service, path, params))
        if self.down or service != 'characters' or not path.endswith('/roll-options'):
            raise TableError(503)
        ident = path.split('/')[-2]
        return {'character_id': 'character/' + ident, 'character_version': 1,
                'checks': [{'check': 'skill/perception', 'ability': 'wisdom', 'bonus': self.bonuses.get(ident)},
                           {'check': 'save/dexterity', 'ability': 'dexterity', 'bonus': 1}], 'attacks': []}


def ident_of(live, user):
    from rpg_hub.core.sessions import SessionParticipant
    with Session(live.accounts.engine) as db:
        row = db.get(SessionParticipant, ('session/' + live.session_id, user.id))
        return row.character_ref.removeprefix('characters:character/')


@pytest.fixture
def table(live):
    live.carol = add_player(live, 'carol')
    bonuses = {ident_of(live, live.alice): 5, ident_of(live, live.bob): 2}  # carol: bonus unknown on her sheet
    live.app.state.rooms.sources = Sheets(Rules(), bonuses)
    return live


def everyone(live, **extra):
    return {'operation_id': str(uuid4()), 'kind': 'group', 'check': 'skill/perception', 'label': 'Perception',
        'lang': 'fr', 'members': [{'target': live.alice.id}, {'target': live.bob.id}, {'target': live.carol.id}]} | extra


def create(live, body, who='gm', status=200):
    response = live.client.post(path(live, 'hidden-rolls'), headers=auth(live, who), json=body)
    assert response.status_code == status, response.text
    return response.json()


def test_command_shape_for_sheet_requests():
    base = {'operation_id': str(uuid4())}
    # A request without a hidden difficulty: the GM decides with the total (JU-2).
    asked = HiddenRollCreate.model_validate(base | {'kind': 'requested', 'target': 'user/x', 'check': 'skill/perception'})
    assert asked.difficulty is None and asked.expression == '1d20'
    for wrong in ({'kind': 'requested', 'target': 'user/x', 'check': 'perception'},
                  {'kind': 'secret', 'expression': '1d20', 'secret': True},
                  {'kind': 'requested', 'target': 'user/x', 'entered': [12]},
                  {'kind': 'secret', 'expression': '1d20', 'check': 'skill/perception'}):
        with pytest.raises(ValueError):
            HiddenRollCreate.model_validate(base | wrong)
    assert HiddenRollCreate.model_validate(base | {'kind': 'secret', 'expression': '1d20+3', 'entered': [17]}).entered == [17]


def test_perception_for_everyone_lights_each_sheet_and_takes_virtual_and_real_dice(table, monkeypatch):
    live = table
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        group = create(live, everyone(live))
        members = {m['target_sub']: m for m in group['members']}
        # The bonus comes from each player's own sheet; a sheet without it keeps the plain d20, the GM decides.
        assert [members[u.id]['expression'] for u in (live.alice, live.bob, live.carol)] == ['1d20+5', '1d20+2', '1d20']
        assert group['difficulty'] is None and all(m['check'] == 'skill/perception' for m in members.values())
        found, _ = drain(alice, {'hidden_roll.updated'}, 4)
        mine = next(e['payload'] for e in found if e['payload'].get('target_sub') == live.alice.id)
        # The button lights up on the phone: the request names the sheet roll.
        assert mine['check'] == 'skill/perception' and mine['status'] == 'requested' and mine['secret'] is False
    dice(monkeypatch, 11)
    virtual = step(live, members[live.alice.id]['hidden_roll_id'], 'roll', 'alice')
    assert virtual.status_code == 200, virtual.text
    assert virtual.json()['result']['total'] == 16 and virtual.json()['result']['expression'] == '1d20+5'
    # Real die with advantage: two faces typed, the highest kept, the sheet's bonus added by the server.
    real = step(live, members[live.bob.id]['hidden_roll_id'], 'roll', 'bob', mode='advantage', entered=[7, 14])
    assert real.status_code == 200, real.text
    assert real.json()['result']['dice'] == [7, 14] and real.json()['result']['total'] == 16
    with Session(live.app.state.store.engine) as db:
        public = [r.entry for r in db.exec(select(JournalDelivery)).all() if r.entry['visibility'] == 'public']
    assert public[-1]['data']['source'] == 'manual' and public[-1]['data']['mode'] == 'adv'
    # Impossible value (JU-8), wrong count of faces, advantage on a non-d20 roll: refused, nothing drawn.
    carol = members[live.carol.id]['hidden_roll_id']
    for body in ({'entered': [23]}, {'entered': [5, 6]}, {'mode': 'advantage', 'entered': [5]}):
        assert step(live, carol, 'roll', 'carol', **body).status_code == 422
    assert step(live, carol, 'roll', 'carol', entered=[9]).json()['result']['total'] == 9
    # Every result reaches the GM; without a difficulty, no outcome: the GM decides.
    gm = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
    head = next(item for item in gm if item['kind'] == 'group')
    assert head['status'] == 'rolled' and head['outcome'] is None
    totals = {item['target_sub']: item['result']['total'] for item in gm if item.get('group_id')}
    assert totals == {live.alice.id: 16, live.bob.id: 16, live.carol.id: 9}
    with Session(live.app.state.store.engine) as db:
        texts = [r.entry['text'] for r in db.exec(select(JournalDelivery)).all()]
    assert not any('None' in text for text in texts), texts


def test_single_request_reads_the_sheet_and_sheet_down_keeps_the_expression(table):
    live = table
    asked = create(live, {'operation_id': str(uuid4()), 'kind': 'requested', 'target': live.alice.id,
        'check': 'save/dexterity', 'label': 'Sauvegarde de Dextérité', 'lang': 'fr'})
    assert asked['expression'] == '1d20+1' and asked['difficulty'] is None
    live.app.state.rooms.sources.down = True
    down = create(live, {'operation_id': str(uuid4()), 'kind': 'requested', 'target': live.alice.id,
        'check': 'skill/perception', 'expression': '1d20+4', 'difficulty': 12, 'lang': 'fr'})
    assert down['expression'] == '1d20+4' and down['status'] == 'requested'


def test_secret_request_player_taps_only_the_gm_sees_the_result(table, monkeypatch):
    live = table
    body = {'operation_id': str(uuid4()), 'kind': 'requested', 'target': live.alice.id, 'check': 'skill/perception',
        'label': 'Perception', 'secret': True, 'lang': 'fr'}
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(alice); until(alice, 'presence.updated')
        resume(bob); until(bob, 'presence.updated')
        asked = create(live, body)
        (request,), _ = drain(alice, {'hidden_roll.updated'}, 1)
        assert request['payload']['secret'] is True and request['payload']['check'] == 'skill/perception'
        # A player never types a secret die: the GM rolls their own real die for it (JU-7).
        assert step(live, asked['hidden_roll_id'], 'roll', 'alice', entered=[12]).status_code == 422
        dice(monkeypatch, 17)
        tapped = step(live, asked['hidden_roll_id'], 'roll', 'alice')
        assert tapped.status_code == 200, tapped.text
        assert tapped.json()['status'] == 'rolled' and 'result' not in tapped.json() and tapped.json()['roll_id'] is None
        _, seen = drain(bob, {'hidden_roll.updated'}, 2)
        _, mine = drain(alice, {'hidden_roll.updated'}, 1)
        for event in seen + mine:
            assert event['type'] != 'roll.result', event
            assert '22' not in json.dumps(event['payload'].get('result') or {}), event
    gm = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items'][0]
    assert gm['result']['total'] == 22 and gm['secret'] is True
    for who in ('alice', 'bob'):
        item = live.client.get(path(live, 'hidden-rolls'), headers=auth(live, who)).json()['items'][0]
        assert 'result' not in item and item['roll_id'] is None
        assert live.client.get(path(live, 'rolls'), headers=auth(live, who)).json()['total'] == 0
    tv = live.client.get(path(live, 'hidden-rolls'), headers=auth(live), params={'view': 'tv'}).json()['items'][0]
    assert 'result' not in tv
    with Session(live.app.state.store.engine) as db:
        assert all(r.entry['visibility'] == 'gm' for r in db.exec(select(JournalDelivery)).all())
    # Revealed: the whole table sees it, like any hidden roll.
    revealed = live.client.get(path(live, 'hidden-rolls'), headers=auth(live, 'bob')).json()['items'][0]
    assert revealed['status'] == 'rolled'
    assert step(live, asked['hidden_roll_id'], 'reveal').status_code == 200
    shown = live.client.get(path(live, 'hidden-rolls'), headers=auth(live, 'bob')).json()['items'][0]
    assert shown['result']['total'] == 22


def test_gm_types_the_die_of_a_secret_request_and_of_a_secret_roll(table):
    live = table
    asked = create(live, {'operation_id': str(uuid4()), 'kind': 'requested', 'target': live.alice.id,
        'check': 'skill/perception', 'label': 'Perception', 'secret': True, 'difficulty': 15, 'lang': 'fr'})
    # The GM types only for a secret request, and only a real die.
    assert step(live, asked['hidden_roll_id'], 'roll', 'gm').status_code == 404
    assert step(live, asked['hidden_roll_id'], 'roll', 'gm', entered=[21]).status_code == 422
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as tv:
        resume(alice); until(alice, 'presence.updated')
        tv.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0, 'view': 'tv'}})
        assert until(tv, 'session.ready')['payload']['view'] == 'tv'
        until(tv, 'presence.updated')
        typed = step(live, asked['hidden_roll_id'], 'roll', 'gm', entered=[13])
        # Nothing of the GM's die reaches the player's phone nor the TV (test by role).
        for socket in (alice, tv):
            (update,), seen = drain(socket, {'hidden_roll.updated'}, 1)
            assert update['payload']['status'] == 'rolled' and 'result' not in update['payload']
            assert all(event['type'] != 'roll.result' for event in seen)
            dumped = json.dumps([event.get('payload') for event in seen])
            assert '"total": 18' not in dumped and '"entered": [13]' not in dumped
    tv_list = live.client.get(path(live, 'hidden-rolls') + '?view=tv', headers=auth(live)).json()['items']
    assert all('result' not in item for item in tv_list)
    assert typed.status_code == 200, typed.text
    assert typed.json()['result']['total'] == 18 and typed.json()['result']['source'] == 'manual'
    assert typed.json()['outcome'] == 'success'
    plain = create(live, {'operation_id': str(uuid4()), 'kind': 'requested', 'target': live.alice.id,
        'expression': '1d20', 'difficulty': 10, 'lang': 'fr'})
    assert step(live, plain['hidden_roll_id'], 'roll', 'gm', entered=[13]).status_code == 404
    # JU-7: the GM's own secret roll with a real die.
    rolled = create(live, {'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20+3', 'entered': [17],
        'label': 'Discrétion du gobelin', 'lang': 'fr'})
    assert rolled['result']['dice'] == [17] and rolled['result']['total'] == 20 and rolled['result']['source'] == 'manual'
    assert create(live, {'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20', 'entered': [23]},
        status=422)
    player = live.client.get(path(live, 'hidden-rolls'), headers=auth(live, 'alice')).json()['items']
    assert all('result' not in item for item in player)


def test_secret_projection_hides_the_result_until_revealed():
    item = {'hidden_roll_id': 'hidden-roll/x', 'kind': 'requested', 'status': 'rolled', 'secret': True,
        'check': 'skill/perception', 'roll_id': 'roll/r', 'result': {'total': 22}, 'label': 'Perception'}
    player = project_hidden_roll(item, 'player')
    assert 'result' not in player and player['roll_id'] is None and player['secret'] is True
    assert project_hidden_roll(item | {'status': 'revealed'}, 'player')['result']['total'] == 22


def test_mcp_tools_carry_the_sheet_roll_secret_and_real_dice(table):
    live = table
    created = mcp(live, 'hidden_roll', {'session_id': live.session_id, 'operation_id': str(uuid4()), 'kind': 'group',
        'check': 'skill/perception', 'label': 'Perception', 'lang': 'fr', 'secret': True,
        'members': [{'target': live.alice.id}, {'target': live.bob.id}]})
    assert not created.get('isError'), created
    members = created['structuredContent']['members']
    assert [m['expression'] for m in members] == ['1d20+5', '1d20+2'] and all(m['secret'] for m in members)
    plain = mcp(live, 'hidden_roll', {'session_id': live.session_id, 'operation_id': str(uuid4()), 'kind': 'requested',
        'target': live.alice.id, 'check': 'skill/perception', 'label': 'Perception'})
    answered = mcp(live, 'roll_hidden_request', {'session_id': live.session_id, 'operation_id': str(uuid4()),
        'hidden_roll_id': plain['structuredContent']['hidden_roll_id'], 'mode': 'disadvantage', 'entered': [3, 19]}, 'alice')
    assert not answered.get('isError'), answered
    assert answered['structuredContent']['result']['total'] == 8


def test_the_ai_gm_never_types_a_die_and_a_retry_survives_a_sheet_change(table):
    import asyncio
    live = table
    service = {'sub': 'service/gm-agents', 'token_use': 'service', 'scope': 'table:write', 'exp': 10 ** 12}
    command = HiddenRollCreate.model_validate({'operation_id': str(uuid4()), 'kind': 'secret', 'entered': [20]})
    with pytest.raises(TableError) as error:
        asyncio.run(live.app.state.rooms.hidden.create(service, live.session_id, command, 'rid'))
    assert error.value.status == 422
    # The retry of a sheet request replays even when the sheet's bonus has changed meanwhile.
    body = {'operation_id': str(uuid4()), 'kind': 'requested', 'target': live.alice.id, 'check': 'skill/perception',
        'label': 'Perception', 'lang': 'fr'}
    first = create(live, body)
    live.app.state.rooms.sources.bonuses[ident_of(live, live.alice)] = 7
    again = create(live, body)
    assert again['hidden_roll_id'] == first['hidden_roll_id'] and again['expression'] == '1d20+5'

