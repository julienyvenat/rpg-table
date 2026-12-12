"""MCP tools of lots 4, 5 and 8 (CDC Murs, portes, vision et éclairage, MV-16, MV-17, MV-19 to MV-22, MV-29).

The AI GM sees everything (`get_map_walls`) but learns what each character perceives (`get_party_vision`) so that it
only narrates that; doors, lights and ambiance go through the same REST routes, with the same rights."""
from uuid import uuid4

from tests.test_dice import MCP_HEADERS
from tests.test_door_roles import WALLS, gm_door, scene
from tests.test_rooms import auth, live  # noqa: F401
from tests.test_vision_roles import state


def tool(live, name, arguments, who='gm'):
    response = live.client.post('/mcp', headers=MCP_HEADERS | auth(live, who) | {'Host': '127.0.0.1'},
        json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
    assert response.status_code == 200, response.text
    return response.json()['result']


def versioned(live, **arguments):
    return {'session_id': live.session_id, 'operation_id': str(uuid4()), 'expected_version': state(live, 'gm')['version']} | arguments


def test_the_ai_gm_gets_the_vision_of_each_character(live):
    ids = scene(live)
    vision = tool(live, 'get_party_vision', {'session_id': live.session_id})['structuredContent']
    assert vision['walls'] is True
    alice = next(c for c in vision['characters'] if c['token_id'] == ids['alice'])
    assert alice['light'] == 'bright' and [d['id'] for d in alice['doors']] == ['gate']
    assert ids['orc'] not in {c['token_id'] for c in alice['creatures']}  # behind the closed door
    bob = next(c for c in vision['characters'] if c['token_id'] == ids['bob'])
    assert bob['creatures'] == [] or all(c['perception'] in ('seen', 'spotted') for c in bob['creatures'])
    assert all('identified' in c for c in alice['creatures']) and all('identified' in c for c in vision['creatures'])
    perceived = {c['token_id']: c['perceived'] for c in vision['creatures']}
    assert perceived[ids['orc']] is None and next(c for c in vision['creatures'] if c['token_id'] == ids['orc'])['source_ref'] == 'codex:npc/orc'
    denied = tool(live, 'get_party_vision', {'session_id': live.session_id}, who='alice')
    assert denied['isError'] is True and 'gate' not in str(denied)
    walls = tool(live, 'get_map_walls', {'session_id': live.session_id})['structuredContent']
    assert [w['id'] for w in walls['walls']] == [w['id'] for w in WALLS]
    assert tool(live, 'get_map_walls', {'session_id': live.session_id}, who='alice')['isError'] is True


def test_door_light_and_ambiance_tools(live):
    ids = scene(live)
    assert not tool(live, 'update_door', versioned(live, wall_id='gate', door='open'))['isError']
    assert gm_door(live, 'gate')['door'] == 'open'
    used = tool(live, 'use_door', versioned(live, wall_id='gate', token_id=ids['alice'][6:]), who='alice')
    assert not used['isError'] and used['structuredContent']['door'] == 'closed'
    revealed = tool(live, 'update_door', versioned(live, wall_id='hidden-passage', discovered=True))
    assert not revealed['isError'] and gm_door(live, 'hidden-passage')['discovered'] is True
    assert tool(live, 'update_door', versioned(live, wall_id='gate', door='locked'), who='alice')['isError'] is True
    assert not tool(live, 'set_ambiance', versioned(live, ambiance='night'))['isError']
    vision = tool(live, 'get_party_vision', {'session_id': live.session_id})['structuredContent']
    assert vision['ambiance'] == 'night' and {c['light'] for c in vision['characters']} == {'darkness'}
    patched = live.client.patch(f'/api/v1/sessions/{live.session_id}/tokens/{ids["alice"][6:]}', headers=auth(live),
                                json={'operation_id': str(uuid4()), 'expected_version': state(live, 'gm')['version'],
                                      'light': {'bright': 20, 'dim': 40, 'on': False}})
    assert patched.status_code == 200, patched.text
    lit = tool(live, 'toggle_light', versioned(live, token_id=ids['alice'][6:], on=True), who='alice')
    assert not lit['isError'], lit
    vision = tool(live, 'get_party_vision', {'session_id': live.session_id})['structuredContent']
    assert next(c for c in vision['characters'] if c['token_id'] == ids['alice'])['light'] == 'bright'
    assert tool(live, 'set_ambiance', versioned(live, ambiance='day'), who='alice')['isError'] is True
