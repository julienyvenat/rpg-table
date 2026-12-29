"""Battlemap identity (CDC Direction artistique, CB-DA-4) and action economy (CB-DA-5), per role.

An enemy the GM has not placed in view is never sent; a spotted but unidentified enemy reaches players and the TV
as a nameless silhouette: no name, no portrait, no codex reference, over REST, WebSocket, MCP and the asset route."""
import json
from uuid import uuid4

from tests.test_rooms import live, auth, path, resume, until
from tests.test_battlemap import operation, owned
from tests.test_combat import configured, snapshot, start, next_turn
from tests.test_gm_views_v12 import tool
from tests.test_table_modes import ws, tv_resume
from tests.support.rules_module import serving_module

PORTRAIT = '0b4c2f61-2d8a-4c55-9d0c-7d5e3c1f2a10'
SECRET = ('Chef gobelin', 'Goblin boss', 'goblin-boss', PORTRAIT)


def leaks(value):
    text = json.dumps(value)
    return [secret for secret in SECRET if secret in text]


def place(live, **extra):
    """A public goblin boss with a portrait, plus the unseen dragon of `body()`."""
    from tests.test_state import body
    command = body()
    command['state']['tokens'][0].update(source_ref='codex:npc/goblin-boss', name={'en': 'Goblin boss', 'fr': 'Chef gobelin'},
        asset_ref='media:asset/' + PORTRAIT, size=2, **extra)
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return command['state']['tokens'][0]['id'], command['state']['tokens'][1]['id']


def test_unidentified_enemy_reaches_players_as_a_silhouette_only(live):
    goblin, dragon = place(live, identified=False)
    gm = snapshot(live)
    assert {t['id'] for t in gm['tokens']} == {goblin, dragon}
    assert next(t for t in gm['tokens'] if t['id'] == goblin)['name']['fr'] == 'Chef gobelin'
    for who in ('alice', 'bob'):
        player = snapshot(live, who)
        assert [t['id'] for t in player['tokens']] == [goblin]  # the unseen dragon is not sent at all
        token = player['tokens'][0]
        assert token['identified'] is False and token['asset_ref'] is None and token['size'] == 2
        assert token['source_ref'].startswith('codex:') and 'GM_SECRET' not in json.dumps(player)
        assert leaks(player) == [], leaks(player)
    with ws(live) as socket:  # the shared TV, even under the GM's login
        tv = tv_resume(socket)['payload']
    assert leaks(tv) == [] and len(tv['tokens']) == 1
    events = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()
    assert leaks(events) == []


def test_portrait_of_an_unidentified_enemy_is_never_served_to_players(live, monkeypatch):
    place(live, identified=False)

    async def file(ref, context, rid, *, public=False, kind='token'):
        return b'\x89PNG portrait', 'image/png'

    monkeypatch.setattr(live.app.state.sources, 'file', file, raising=False)
    route = path(live, 'assets/' + PORTRAIT + '/file')
    assert live.client.get(route, headers=auth(live)).status_code == 200
    assert live.client.get(route, headers=auth(live, 'alice')).status_code == 404
    assert live.client.get(route + '?view=tv', headers=auth(live)).status_code == 404


def test_gm_identifies_over_websocket_and_players_then_see_name_and_portrait(live):
    goblin, _ = place(live, identified=False)
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        assert leaks(resume(alice)) == []
        until(alice, 'presence.updated')
        change = operation(snapshot(live)['version']) | {'identified': True}
        assert live.client.patch(path(live, 'tokens/' + goblin[6:]), headers=auth(live, 'alice'), json=change).status_code == 403
        assert live.client.patch(path(live, 'tokens/' + goblin[6:]), headers=auth(live), json=change).status_code == 200
        token = until(alice, 'state.updated')['payload']['state']['tokens'][0]
        assert token['name']['fr'] == 'Chef gobelin' and token['asset_ref'] == 'media:asset/' + PORTRAIT
        assert token['source_ref'] == 'codex:npc/goblin-boss' and token.get('identified', True) is True
    # Masking the identity again works the same way, from the GM's WebSocket.
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(gm); until(gm, 'presence.updated')
        gm.send_json({'v': 1, 'type': 'token.update', 'request_id': str(uuid4()),
                      'payload': operation(snapshot(live)['version']) | {'token_id': goblin[6:], 'identified': False}})
        until(gm, 'ack')
    assert leaks(snapshot(live, 'alice')) == []


def test_new_creature_token_is_unidentified_unless_the_gm_shows_it(live):
    place(live)
    create = operation(2) | {'source_ref': 'codex:npc/goblin-boss', 'name': {'fr': 'Chef gobelin', 'en': 'Goblin boss'},
                             'x': 6, 'y': 6, 'visibility': 'public'}
    assert live.client.post(path(live, 'tokens'), headers=auth(live), json=create).status_code == 200
    known = operation(3) | {'source_ref': 'codex:npc/tavern-keeper', 'name': {'fr': 'Aubergiste'}, 'x': 8, 'y': 8,
                            'visibility': 'public', 'identified': True}
    assert live.client.post(path(live, 'tokens'), headers=auth(live), json=known).status_code == 200
    player = snapshot(live, 'alice')
    names = sorted(t['name'].get('fr', '') for t in player['tokens'])
    # The token placed before this lot keeps its name (no field = identified); the new goblin is a silhouette.
    assert names == ['Aubergiste', 'Chef gobelin', 'Créature inconnue']
    assert sum(1 for t in player['tokens'] if t.get('identified') is False) == 1


def test_mcp_identify_token_and_filtered_table_state(live):
    goblin, _ = place(live, identified=False)
    player = tool(live, 'alice', 'get_table_state', {'session_id': live.session_id})
    assert not player.get('isError') and leaks(player) == []
    denied = tool(live, 'alice', 'identify_token', {'session_id': live.session_id, 'token_id': goblin[6:],
        'operation_id': str(uuid4()), 'expected_version': snapshot(live)['version'], 'identified': True})
    assert denied.get('isError')
    result = tool(live, 'gm', 'identify_token', {'session_id': live.session_id, 'token_id': goblin[6:],
        'operation_id': str(uuid4()), 'expected_version': snapshot(live)['version'], 'identified': True})
    assert not result.get('isError'), result
    strict = tool(live, 'gm', 'identify_token', {'session_id': live.session_id, 'token_id': goblin[6:], 'operation_id': str(uuid4()),
        'expected_version': snapshot(live)['version'], 'name': 'Chef'})
    assert strict.get('isError')  # unexpected arguments are refused, like the other table tools
    assert 'Chef gobelin' in json.dumps(tool(live, 'alice', 'get_table_state', {'session_id': live.session_id}))


def test_unidentified_combatant_stays_anonymous_in_the_initiative_order(live, monkeypatch):
    ids, _ = configured(live, monkeypatch)
    wolf = ids[1]
    change = operation(snapshot(live)['version']) | {'visibility': 'public', 'identified': False}
    assert live.client.patch(path(live, 'tokens/' + wolf[6:]), headers=auth(live), json=change).status_code == 200
    start(live, ids)
    player = snapshot(live, 'alice')
    assert len(player['combat']['order']) == 2 and wolf in {e['token_id'] for e in player['combat']['order']}
    assert 'secret-wolf' not in json.dumps(player) and 'GM_SECRET' not in json.dumps(player)


def with_module(metrics, facets=None):
    """The pips come from the campaign's rules module (SR-3): a rpg-rules double that serves only the module."""
    import httpx
    metrics.origins = {'rules': 'https://rules.test'}
    metrics.transports, metrics.transport = {'rules': httpx.MockTransport(serving_module(facets))}, None
    return metrics


def spend(live, token, resource, who='gm', used=True):
    command = operation(snapshot(live)['version']) | {'token_id': token[6:], 'resource': resource, 'used': used}
    return live.client.post(path(live, 'combat/spend'), headers=auth(live, who), json=command)


def test_action_economy_three_resources_per_turn(live, monkeypatch):
    ids, metrics = configured(live, monkeypatch)
    with_module(metrics)
    hero, wolf = ids
    assert spend(live, hero, 'action').status_code == 409  # no combat yet
    start(live, ids)  # the wolf acts first
    assert spend(live, hero, 'action', 'alice').status_code == 409  # not her turn
    assert spend(live, hero, 'reaction', 'alice').status_code == 200  # a reaction is taken on someone else's turn
    assert spend(live, hero, 'reaction', 'bob').status_code == 403
    assert spend(live, wolf, 'bonus', 'alice').status_code == 404  # hidden from her: as absent as any GM-only token
    assert spend(live, wolf, 'action').status_code == 200
    assert spend(live, wolf, 'unknown').status_code == 422
    gm = snapshot(live)['combat']['spent']
    assert gm == {hero: ['reaction'], wolf: ['action']}
    assert snapshot(live, 'alice')['combat']['spent'] == {hero: ['reaction']}  # the hidden wolf is not mentioned
    next_turn(live)  # hero's turn: her reaction comes back, the wolf keeps its spent action until its own turn
    assert snapshot(live)['combat']['spent'] == {wolf: ['action']}
    assert spend(live, hero, 'action', 'alice').status_code == 200
    assert spend(live, hero, 'bonus', 'alice').status_code == 200
    assert spend(live, hero, 'bonus', 'alice', used=False).status_code == 200  # tapped by mistake
    assert snapshot(live, 'alice')['combat']['spent'] == {hero: ['action']}
    next_turn(live)
    assert snapshot(live)['combat']['spent'] == {hero: ['action']}


def test_action_economy_over_websocket_and_mcp(live, monkeypatch):
    ids, metrics = configured(live, monkeypatch)
    with_module(metrics)
    hero, wolf = ids
    start(live, ids)
    next_turn(live)
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        alice.send_json({'v': 1, 'type': 'combat.spend', 'request_id': str(uuid4()),
                         'payload': operation(snapshot(live)['version']) | {'token_id': hero[6:], 'resource': 'action'}})
        assert until(alice, 'state.updated')['payload']['state']['combat']['spent'] == {hero: ['action']}
        until(alice, 'ack')
    result = tool(live, 'gm', 'spend_action', {'session_id': live.session_id, 'token_id': wolf[6:], 'resource': 'reaction',
        'operation_id': str(uuid4()), 'expected_version': snapshot(live)['version']})
    assert not result.get('isError'), result
    assert snapshot(live)['combat']['spent'] == {hero: ['action'], wolf: ['reaction']}
