"""Lot 1: GM-driven display modes, realtime broadcast and server-side visibility filtering."""
from io import BytesIO
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlmodel import Session, select
from starlette.websockets import WebSocketDisconnect

from rpg_table.errors import TableError
from rpg_table.store import ChatEvent, JournalDelivery, RoomRecord, Store
from tests.test_battlemap import operation, owned
from tests.test_combat import configured, snapshot, start
from tests.test_rooms import auth, live, path, resume, until
from tests.test_skeleton import MCP_HEADERS
from tests.test_state import body

SECRET = 'GM_ONLY_PLOT_TWIST'


def ws(live, who='gm'):
    return live.client.websocket_connect(path(live), headers=auth(live, who), subprotocols=['rpg-table.v1'])


def tv_resume(socket):
    socket.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0, 'view': 'tv'}})
    ready = until(socket, 'session.ready')
    assert ready['payload']['view'] == 'tv'
    return until(socket, 'state.snapshot')


def command(kind, payload):
    return {'v': 1, 'type': kind, 'request_id': str(uuid4()), 'payload': payload}


def prepared(live):
    """Map with the player's own token, a public NPC far away and a GM-only token."""
    state = body()
    state['state']['tokens'][0].update(source_ref=owned(live), x=1, y=1)
    state['state']['tokens'][1]['source_ref'] = 'codex:npc/hidden-dragon'
    state['state']['tokens'].append({'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/far-bandit',
        'name': {'en': 'FAR_BANDIT'}, 'x': 15, 'y': 9, 'visibility': 'public'})
    assert live.client.put(path(live, 'state'), headers=auth(live), json=state).status_code == 200
    return state['state']['tokens']


def set_mode(live, mode, who='gm'):
    return live.client.post(path(live, 'mode'), headers=auth(live, who),
        json=operation(snapshot(live)['version']) | {'mode': mode})


def test_mode_is_server_state_broadcast_to_players_and_tv(live):
    assert snapshot(live, 'alice')['mode'] == 'narration'
    with ws(live, 'alice') as alice, ws(live, 'bob') as tv:
        resume(alice); tv_resume(tv)
        cmd = operation(snapshot(live)['version']) | {'mode': 'exploration'}
        response = live.client.post(path(live, 'mode'), headers=auth(live), json=cmd)
        assert response.status_code == 200, response.text
        assert response.json()['mode'] == 'exploration'
        for socket in (alice, tv):
            event = until(socket, 'state.updated')
            assert event['payload']['state']['mode'] == 'exploration'
            assert event['payload']['change'] == {'type': 'mode.set', 'mode': 'exploration', 'previous': 'narration'}
        # Same operation: same receipt, no second broadcast or version.
        assert live.client.post(path(live, 'mode'), headers=auth(live), json=cmd).json() == response.json()
        assert live.client.post(path(live, 'mode'), headers=auth(live), json=cmd | {'mode': 'combat'}).status_code == 409
    assert snapshot(live)['version'] == 2
    # Stale version and invalid modes are refused before any effect.
    assert live.client.post(path(live, 'mode'), headers=auth(live), json=operation(1) | {'mode': 'combat'}).status_code == 409
    assert live.client.post(path(live, 'mode'), headers=auth(live), json=operation(2) | {'mode': 'shopping'}).status_code == 422
    # A fresh connection resumes directly in the current mode.
    with ws(live, 'alice') as alice:
        assert resume(alice)['payload']['mode'] == 'exploration'


def test_only_the_gm_changes_mode(live):
    assert set_mode(live, 'combat', 'alice').status_code == 403
    with ws(live, 'alice') as alice:
        resume(alice); until(alice, 'presence.updated')
        alice.send_json(command('mode.set', operation(1) | {'mode': 'combat'}))
        assert until(alice, 'error')['payload']['error']['code'] == 'forbidden'
    with ws(live) as gm:
        resume(gm); until(gm, 'presence.updated')
        gm.send_json(command('mode.set', operation(1) | {'mode': 'combat'}))
        assert until(gm, 'state.updated')['payload']['state']['mode'] == 'combat'
        assert until(gm, 'ack')['payload']['mode'] == 'combat'
    assert snapshot(live, 'alice')['mode'] == 'combat'


def test_ai_gm_changes_mode_and_sees_everything_through_mcp(live):
    prepared(live)
    patch = live.client.patch(path(live, 'notes'), headers=auth(live),
        json=operation(2) | {'notes': {'scenario': SECRET, 'next_step': 'Crypt', 'goal': 'Relic'}})
    assert patch.status_code == 200, patch.text

    def tool(name, arguments):
        response = live.client.post('/mcp', headers=MCP_HEADERS | auth(live) | {'Host': '127.0.0.1'},
            json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
        assert response.status_code == 200, response.text
        return response.json()['result']

    state = tool('get_table_state', {'session_id': live.session_id})['structuredContent']
    assert state['notes']['scenario'] == SECRET and any(t['visibility'] == 'gm' for t in state['tokens'])
    arguments = {'session_id': live.session_id, 'operation_id': str(uuid4()), 'expected_version': state['version'], 'mode': 'combat'}
    result = tool('set_mode', arguments)
    assert not result.get('isError'), result
    assert tool('set_mode', arguments)['structuredContent'] == result['structuredContent']
    assert tool('set_mode', arguments | {'extra': 1})['isError']
    assert snapshot(live, 'alice')['mode'] == 'combat'


def test_fog_hides_unrevealed_tokens_from_players_and_tv_but_not_gm(live):
    tokens = prepared(live)
    fog = live.client.patch(path(live, 'fog'), headers=auth(live),
        json=operation(2) | {'enabled': True, 'revealed': [{'x': 0, 'y': 0, 'w': 4, 'h': 4}]})
    assert fog.status_code == 200, fog.text
    player = snapshot(live, 'alice')
    names = {t['name'].get('en') for t in player['tokens']}
    # Own character stays visible, the far public NPC is in the fog, the GM token never leaks.
    assert any(t['source_ref'] == owned(live) for t in player['tokens'])
    assert 'FAR_BANDIT' not in names and 'GM_SECRET' not in str(player)
    assert player['fog'] == {'enabled': True, 'revealed': [{'x': 0, 'y': 0, 'w': 4, 'h': 4}], 'hidden': []}
    gm = snapshot(live)
    assert len(gm['tokens']) == 3
    with ws(live) as tv:
        state = tv_resume(tv)['payload']
        assert 'FAR_BANDIT' not in str(state) and 'GM_SECRET' not in str(state)
        reveal = live.client.patch(path(live, 'fog'), headers=auth(live),
            json=operation(3) | {'revealed': [{'x': 0, 'y': 0, 'w': 4, 'h': 4}, {'x': 14, 'y': 8, 'w': 4, 'h': 4}]})
        assert reveal.status_code == 200
        event = until(tv, 'state.updated')
        assert 'FAR_BANDIT' in str(event) and 'GM_SECRET' not in str(event)
    # Rectangles outside the map, or empty updates, are refused.
    assert live.client.patch(path(live, 'fog'), headers=auth(live),
        json=operation(4) | {'revealed': [{'x': 19, 'y': 0, 'w': 3, 'h': 1}]}).status_code == 422
    assert live.client.patch(path(live, 'fog'), headers=auth(live), json=operation(4)).status_code == 422
    assert live.client.patch(path(live, 'fog'), headers=auth(live, 'alice'),
        json=operation(4) | {'enabled': False}).status_code == 403
    assert len(snapshot(live, 'alice')['tokens']) == 2 and tokens


def test_hidden_elements_and_gm_notes_never_reach_players(live):
    with ws(live, 'alice') as alice:
        resume(alice); until(alice, 'presence.updated')
        notes = live.client.patch(path(live, 'notes'), headers=auth(live),
            json=operation(1) | {'notes': {'scenario': SECRET, 'next_step': 'NEXT_SECRET', 'goal': 'GOAL_SECRET'},
                'scene': {'title': 'La crypte'}})
        assert notes.status_code == 200, notes.text
        event = until(alice, 'state.updated')
        assert event['payload']['state']['scene'] == {'title': 'La crypte'}
        assert 'notes' not in event['payload']['state'] and SECRET not in str(event)
        create = live.client.post(path(live, 'elements'), headers=auth(live),
            json=operation(2) | {'kind': 'trap', 'label': {'fr': 'HIDDEN_TRAP'}, 'detail': 'Dalle piégée', 'x': 3, 'y': 3})
        assert create.status_code == 200, create.text
        assert 'HIDDEN_TRAP' not in str(until(alice, 'state.updated'))
        element = snapshot(live)['elements'][0]
        assert element['visibility'] == 'gm'
        reveal = live.client.patch(path(live, 'elements/' + element['id'][8:]), headers=auth(live),
            json=operation(3) | {'visibility': 'public'})
        assert reveal.status_code == 200, reveal.text
        shown = until(alice, 'state.updated')['payload']['state']['elements']
        assert [e['label']['fr'] for e in shown] == ['HIDDEN_TRAP']
    for who in ('alice', 'bob'):
        assert SECRET not in str(snapshot(live, who))
        assert SECRET not in live.client.get(path(live, 'events'), headers=auth(live, who)).text
    with ws(live, 'alice') as alice:
        resume(alice)
        for _ in range(3):
            assert SECRET not in str(until(alice, 'state.updated'))
    with ws(live) as tv:
        assert SECRET not in str(tv_resume(tv))
    unknown = live.client.patch(path(live, 'elements/' + str(uuid4())), headers=auth(live),
        json=operation(4) | {'visibility': 'public'})
    assert unknown.status_code == 404
    removed = live.client.request('DELETE', path(live, 'elements/' + element['id'][8:]), headers=auth(live), json=operation(4))
    assert removed.status_code == 200 and snapshot(live)['elements'] == []


def test_tv_view_downgrades_gm_and_hides_secret_rolls(live):
    prepared(live)
    with ws(live) as tv:
        state = tv_resume(tv)['payload']
        assert 'GM_SECRET' not in str(state) and 'notes' not in state
        until(tv, 'state.updated')
        secret = live.client.post(path(live, 'rolls'), headers=auth(live),
            json={'operation_id': str(uuid4()), 'expression': '1d20', 'visibility': 'gm', 'reason': 'SECRET_ROLL'})
        assert secret.status_code == 200
        public = live.client.post(path(live, 'rolls'), headers=auth(live),
            json={'operation_id': str(uuid4()), 'expression': '1d20', 'visibility': 'public', 'reason': 'Public'})
        assert public.status_code == 200
        roll = until(tv, 'roll.result')
        assert roll['payload']['reason'] == 'Public'


def test_private_messages_reach_only_author_recipient_and_gm(live):
    with ws(live, 'alice') as alice, ws(live, 'bob') as bob, ws(live) as gm:
        for socket in (alice, bob, gm):
            resume(socket)
        alice.send_json(command('chat.send', {'operation_id': str(uuid4()), 'text': 'PRIVATE_TO_GM', 'to': 'gm'}))
        assert until_text(gm, 'PRIVATE_TO_GM')['to'] == 'gm'
        assert until_text(alice, 'PRIVATE_TO_GM')['actor_sub'] == live.alice.id
        gm.send_json(command('chat.send', {'operation_id': str(uuid4()), 'text': 'WHISPER_ALICE', 'to': live.alice.id}))
        whisper = until_text(alice, 'WHISPER_ALICE')
        assert whisper['to'] == live.alice.id
        alice.send_json(command('chat.send', {'operation_id': str(uuid4()), 'text': 'PUBLIC_HELLO'}))
        # Bob receives the public message but none of the private ones before it.
        message = until(bob, 'chat.message')
        assert message['payload']['text'] == 'PUBLIC_HELLO'
        # A player cannot whisper to another player.
        alice.send_json(command('chat.send', {'operation_id': str(uuid4()), 'text': 'NOPE', 'to': live.bob.id}))
        assert until(alice, 'error')['payload']['error']['code'] == 'forbidden'
    texts = lambda who: [e['payload']['text'] for e in live.client.get(path(live, 'events'), headers=auth(live, who)).json()['items']
        if e['type'] == 'chat.message']
    assert texts('gm') == ['PRIVATE_TO_GM', 'WHISPER_ALICE', 'PUBLIC_HELLO']
    assert texts('alice') == ['PRIVATE_TO_GM', 'WHISPER_ALICE', 'PUBLIC_HELLO']
    assert texts('bob') == ['PUBLIC_HELLO']
    with ws(live, 'bob') as bob:
        resume(bob)
        assert until(bob, 'chat.message')['payload']['text'] == 'PUBLIC_HELLO'
    with ws(live, 'alice') as tv:
        tv_resume(tv)
        assert until(tv, 'chat.message')['payload']['text'] == 'PUBLIC_HELLO'
    # The hub journal has no per-player audience: private lines are journaled as GM-only.
    with Session(live.app.state.store.engine) as db:
        rows = {row.entry['text']: row.entry['visibility'] for row in db.exec(select(JournalDelivery)).all()}
    assert rows == {'PRIVATE_TO_GM': 'gm', 'WHISPER_ALICE': 'gm', 'PUBLIC_HELLO': 'public'}


def until_text(socket, value):
    for _ in range(20):
        event = socket.receive_json()
        if event['type'] == 'chat.message' and event['payload']['text'] == value:
            return event['payload']
    raise AssertionError('Expected ' + value)


def test_player_ends_only_their_own_turn(live, monkeypatch):
    ids, _ = configured(live, monkeypatch)
    start(live, ids)
    # The GM-only wolf acts first: Alice cannot end it.
    state = snapshot(live)
    assert state['combat']['active_token_id'] == ids[1]
    assert live.client.post(path(live, 'combat/end-turn'), headers=auth(live, 'alice'),
        json=operation(state['version'])).status_code == 403
    assert live.client.post(path(live, 'combat/end-turn'), headers=auth(live),
        json=operation(state['version'])).status_code == 200
    state = snapshot(live)
    assert state['combat']['active_token_id'] == ids[0]
    assert live.client.post(path(live, 'combat/end-turn'), headers=auth(live, 'bob'),
        json=operation(state['version'])).status_code == 403
    with ws(live, 'alice') as alice:
        resume(alice); until(alice, 'presence.updated')
        alice.send_json(command('combat.end_turn', operation(state['version'])))
        assert until(alice, 'ack')['payload']['version'] == state['version'] + 1
    after = snapshot(live)
    assert after['combat']['active_token_id'] == ids[1] and after['combat']['round'] == 2


def test_display_fields_survive_full_state_replacement(live):
    prepared(live)
    assert set_mode(live, 'exploration').status_code == 200
    replacement = body(snapshot(live)['version'])
    replacement['state']['tokens'][0]['source_ref'] = owned(live)
    assert live.client.put(path(live, 'state'), headers=auth(live), json=replacement).status_code == 200
    assert snapshot(live)['mode'] == 'exploration'


def test_party_summary_projects_hit_points_and_details_per_audience(live, monkeypatch):
    prepared(live)
    sources = live.app.state.sources

    async def character(ref, context, rid, *, owners=None):
        return {'id': ref.removeprefix('characters:'), 'name': 'Hero ' + ref[-4:],
            'state': {'hp_current': 17, 'hp_temporary': 2, 'conditions': ['poisoned'], 'spell_slots': [2, 0],
                'inventory': [{'ref': 'rules:item/rope', 'quantity': 1, 'equipped': False}]},
            'derived': {'hit_points': 24, 'armor_class': 15, 'spell_slots': [3, 1], 'total_level': 3},
            'combat': {'walk_speed_ft': 30, 'initiative_bonus': 2}}

    async def npc(ref, context, rid, *, resolve_rules=False):
        return {'resolved_rules': {'data': {'hp': {'average': 11, 'formula': '2d6 + 4'}, 'ac': 12, 'speed': {'walk': 30}, 'lore': 'ignored'}}}

    monkeypatch.setattr(sources, 'character', character, raising=False)
    monkeypatch.setattr(sources, 'npc', npc, raising=False)
    gm = live.client.get(path(live, 'party'), headers=auth(live)).json()
    assert len(gm['characters']) == 2 and all('detail' in c for c in gm['characters'])
    assert {n['visibility'] for n in gm['npcs']} == {'public', 'gm'}
    assert gm['npcs'][0]['stats'] == {'hp': {'average': 11, 'formula': '2d6 + 4'}, 'ac': 12, 'speed': {'walk': 30}}
    alice = live.client.get(path(live, 'party'), headers=auth(live, 'alice')).json()
    assert alice['npcs'] == []
    mine = [c for c in alice['characters'] if c['owner_sub'] == live.alice.id]
    others = [c for c in alice['characters'] if c['owner_sub'] != live.alice.id]
    assert mine[0]['hp'] == {'current': 17, 'max': 24, 'temp': 2}
    assert mine[0]['detail']['spell_slots'] == [{'level': 1, 'remaining': 2, 'max': 3}, {'level': 2, 'remaining': 0, 'max': 1}]
    assert others[0]['hp']['max'] == 24 and 'detail' not in others[0]
    tv = live.client.get(path(live, 'party') + '?view=tv', headers=auth(live)).json()
    assert tv['npcs'] == [] and not any('detail' in c for c in tv['characters'])


def test_fog_mask_blacks_out_unrevealed_cells():
    from PIL import Image
    from rpg_table.fog import mask
    source = BytesIO()
    Image.new('RGB', (40, 20), (200, 100, 50)).save(source, format='PNG')
    raw, mime = mask(source.getvalue(), {'width': 4, 'height': 2}, {'enabled': True, 'revealed': [{'x': 1, 'y': 0, 'w': 2, 'h': 1}]})
    assert mime == 'image/png'
    image = Image.open(BytesIO(raw)).convert('RGB')
    assert image.getpixel((15, 5)) == (200, 100, 50) and image.getpixel((29, 9)) == (200, 100, 50)
    assert image.getpixel((5, 5)) == (0, 0, 0) and image.getpixel((15, 15)) == (0, 0, 0) and image.getpixel((35, 5)) == (0, 0, 0)
    with pytest.raises(TableError):
        mask(b'not an image', {'width': 1, 'height': 1}, {'revealed': []})


def test_migration_adds_private_recipient_to_legacy_chat(tmp_path):
    location = 'sqlite:///' + str(tmp_path / 'legacy.sqlite')
    engine = create_engine(location)
    RoomRecord.__table__.create(engine)
    JournalDelivery.__table__.create(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE chatevent (id VARCHAR NOT NULL PRIMARY KEY, session_id VARCHAR NOT NULL, '
            'seq INTEGER NOT NULL, actor_sub VARCHAR NOT NULL, operation_id VARCHAR NOT NULL, text VARCHAR NOT NULL, '
            'created_at VARCHAR NOT NULL, UNIQUE (session_id, seq), UNIQUE (session_id, actor_sub, operation_id))')
        connection.execute(text("INSERT INTO roomrecord (id, campaign_ref, version, seq) VALUES ('s', 'campaign/old', 1, 1)"))
        connection.execute(text("INSERT INTO chatevent VALUES ('c', 's', 1, 'user/old', 'op', 'legacy', '2026-11-01T00:00:00Z')"))
    engine.dispose()
    store = Store(location)
    assert 'recipient' in {c['name'] for c in inspect(store.engine).get_columns('chatevent')}
    assert store.messages('s', subject='user/other')[0][0]['payload'] == {'actor_sub': 'user/old', 'text': 'legacy', 'operation_id': 'op',
        'channel': 'adventure', 'author_role': None, 'character_ref': None}  # legacy rows default to the story channel
    event, created = store.chat('s', 'campaign/old', 'user/old', str(uuid4()), 'secret', to='gm')
    assert created and event['payload']['to'] == 'gm'
    assert [e['payload']['text'] for e in store.messages('s', subject='user/other')[0]] == ['legacy']
    assert [e['payload']['text'] for e in store.messages('s', role='gm')[0]] == ['legacy', 'secret']


def test_map_file_is_masked_for_players_and_tv_not_for_gm(live, monkeypatch):
    from PIL import Image
    tokens = prepared(live)
    asset = str(uuid4())
    patch = live.client.patch(path(live, 'map'), headers=auth(live),
        json=operation(2) | {'map': {'asset_ref': 'media:asset/' + asset, 'width': 20, 'height': 12}})
    assert patch.status_code == 200, patch.text
    assert live.client.patch(path(live, 'fog'), headers=auth(live),
        json=operation(3) | {'enabled': True, 'revealed': [{'x': 0, 'y': 0, 'w': 10, 'h': 12}]}).status_code == 200
    source = BytesIO()
    Image.new('RGB', (200, 120), (10, 200, 10)).save(source, format='PNG')

    async def file(ref, context, rid, *, public=False, kind='token'):
        assert ref == 'media:asset/' + asset and kind == 'battlemap'
        return source.getvalue(), 'image/png'

    monkeypatch.setattr(live.app.state.sources, 'file', file, raising=False)
    route = path(live, 'assets/' + asset + '/file')

    def pixel(who, suffix=''):
        response = live.client.get(route + suffix, headers=auth(live, who))
        assert response.status_code == 200, response.text
        return Image.open(BytesIO(response.content)).convert('RGB').getpixel((150, 60))

    assert pixel('gm') == (10, 200, 10)
    assert pixel('alice') == (0, 0, 0)
    assert pixel('gm', '?view=tv') == (0, 0, 0)
    assert live.client.get(route + '?view=gm', headers=auth(live)).status_code == 422
    assert tokens


def test_real_gm_agents_client_switches_mode_through_table_mcp(live):
    """The AI GM side (rpg-gm-agents' TableDice + set_table_mode tool) drives this table's MCP."""
    import asyncio
    table_dice = pytest.importorskip('rpg_gm_agents.table_dice')
    if not hasattr(table_dice, 'register_mode_tool'):
        pytest.skip('rpg-gm-agents without set_table_mode')
    from rpg_gm_agents.config import Settings as GmSettings
    from rpg_gm_agents.db import GameSession, make_engine
    from rpg_gm_agents.mcp_clients.backend import CallableBackend, ToolResult
    from rpg_gm_agents.mcp_clients.registry import CallContext, ToolRegistry

    def mcp(tool, arguments, token):
        response = live.client.post('/mcp', headers=MCP_HEADERS | auth(live) | {'Host': '127.0.0.1'},
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': arguments}})
        result = response.json()['result']
        data = result.get('structuredContent') or {}
        return ToolResult(not result.get('isError'), data, (data.get('error') or {}).get('code'))

    class Tokens:
        async def token(self, audience, scopes, *, view='gm'):
            return 'unused'  # the MCP double above presents the GM's real hub token

    engine = make_engine('sqlite://')
    dice = table_dice.TableDice(engine, GmSettings(env='dev'), Tokens(), backend=CallableBackend(mcp))
    from sqlmodel import Session as GmSession
    with GmSession(engine) as db:
        db.add(GameSession(id='gm-session', campaign_ref='campaign/x', universe_ref='codex:universe/aria', edition_id='e', owner_sub='service/gm'))
        db.flush()
        db.add(table_dice.TableLink(session_id='gm-session', table_session_id=live.session_id, campaign_ref='campaign/x'))
        db.commit()
    registry = ToolRegistry({}, Tokens())
    table_dice.register_mode_tool(registry, dice)
    with ws(live, 'alice') as alice:
        resume(alice); until(alice, 'presence.updated')
        context = CallContext(view='player', session_id='gm-session', turn_id='turn-1')
        result = asyncio.run(registry.call('narrator', 'set_table_mode', {'mode': 'combat'}, context))
        assert result.ok and result.data['applied'] and result.data['mode'] == 'combat', result
        event = until(alice, 'state.updated')
        assert event['payload']['state']['mode'] == 'combat' and event['payload']['change']['type'] == 'mode.set'
    # Replaying the same turn neither writes again nor bumps the version.
    version = snapshot(live)['version']
    assert asyncio.run(registry.call('narrator', 'set_table_mode', {'mode': 'combat'}, context)).data['applied'] is False
    assert snapshot(live)['version'] == version
    engine.dispose()
