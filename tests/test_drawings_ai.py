"""Dessin et pointeur partagé, lot 3 : le MJ IA pointe sur la carte (DP-10) et lit les dessins épinglés des joueurs
(DP-11).

Vrai hub, identité de service de gm-agents (MJ de la campagne). Carte 20 x 12 de `test_door_roles` : un mur en x = 10
percé d'une porte (« gate », y 5 à 7) et d'une porte secrète pas encore trouvée.
"""
import json
from uuid import uuid4

from tests.test_door_roles import scene
from tests.test_drawings import ask, colour, command, draw, drain, socket
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_voice_private import gm_agents_token


def point(live, who='ai', **body):
    return live.client.post(path(live, 'pointer'), headers=auth(live, who), json=body)


def plan(live, who='ai'):
    response = live.client.get(path(live, 'drawings/plan'), headers=auth(live, who))
    assert response.status_code == 200, response.text
    return response.json()['items']


def test_the_ai_gm_points_at_a_door_and_every_screen_sees_the_signal(live):
    """DP-10 : le MJ IA pointe la porte qu'il raconte ; le même signal animé apparaît chez tous, télé comprise, dans sa
    couleur. Rien n'est gardé ni rejoué."""
    scene(live)
    live.tokens['ai'] = gm_agents_token(live)
    before = live.client.get(path(live, 'events'), headers=auth(live)).json()
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'alice') as alice:
        response = point(live, wall_id='gate')
        assert response.status_code == 200, response.text
        shown = response.json()
        assert (shown['x'], shown['y']) == (10, 6)  # the middle of the door, in cells
        for screen in (gm, tv, alice):
            assert [e['payload'] for e in drain(screen)] == [shown]
        assert shown['color'] == live.app.state.drawings.color(live.session_id, shown['author_sub'])
        assert shown['author_sub'] not in (live.gm.id, live.alice.id, live.bob.id)
        assert point(live, x=4.5, y=2).json() | {'author_sub': None, 'color': None} == {
            'author_sub': None, 'color': None, 'x': 4.5, 'y': 2}
        assert [e['payload']['x'] for e in drain(alice)] == [4.5]
    assert live.client.get(path(live, 'events'), headers=auth(live)).json() == before


def test_the_ai_gm_never_points_out_a_secret_door_nor_off_the_map(live):
    scene(live)
    live.tokens['ai'] = gm_agents_token(live)
    with socket(live, 'alice') as alice:
        assert point(live, wall_id='hidden-passage').status_code == 404  # not found yet: pointing at it would tell
        assert point(live, wall_id='nowhere').status_code == 404
        assert point(live, x=21, y=2).status_code == 422
        assert point(live, x=2, y=2, wall_id='gate').status_code == 422
        assert point(live).status_code == 422
        assert point(live, 'alice', x=2, y=2).status_code == 403  # players point from their screen (`pointer.show`)
        assert drain(alice) == []


def test_the_ai_gm_reads_the_players_pinned_plan_with_author_shape_and_cells(live):
    """DP-11 : une flèche épinglée par Alice est lue avec son auteur (joueuse, personnage, nom du pion), sa forme et ses
    cases ; un dessin éphémère, un privé du MJ humain ne sont jamais rendus."""
    scene(live)
    live.tokens['ai'] = gm_agents_token(live)
    with socket(live, 'gm') as gm, socket(live, 'alice') as alice, socket(live, 'bob') as bob:
        arrow = draw(alice, 'arrow', (8.5, 5.5), (12.2, 6.7), pinned=True)['payload']
        draw(bob, 'circle', (3, 3), (5, 3))  # ephemeral: gone from the screens in 8 s, not a plan
        secret = draw(gm, 'line', (1, 1), (4, 1), visibility='private', pinned=True)['payload']
        mark = draw(gm, 'circle', (15, 5), (16, 5), pinned=True)['payload']  # a shared drawing of the human GM
        loop = draw(bob, 'freehand', (1.2, 1.2), (1.8, 1.4), (2.5, 1.5), (2.6, 2.5))['payload']
        assert ask(alice, 'drawing.pin', drawing_id=loop['drawing_id'])['type'] == 'ack'
    items = plan(live)
    assert [item['drawing_id'] for item in items] == [arrow['drawing_id'], mark['drawing_id'], loop['drawing_id']]
    first, by_gm, second = items
    assert by_gm['author'] == {'sub': live.gm.id, 'role': 'gm', 'character_ref': None, 'name': None}
    assert first['shape'] == 'arrow' and first['points'] == arrow['points']
    assert first['cells'] == [[8, 5], [12, 6]]  # from, to
    assert first['author'] == {'sub': live.alice.id, 'role': 'player', 'character_ref': first['author']['character_ref'],
                               'name': {'en': 'ALICE_HERO', 'fr': None}}
    assert first['author']['character_ref'].startswith('characters:character/')
    assert first['color'] == colour(live, live.alice) and first['visibility'] == 'shared'
    assert second['author']['name']['en'] == 'BOB_HERO' and second['cells'] == [[1, 1], [2, 1], [2, 2]]
    assert secret['drawing_id'] not in json.dumps(items)
    assert plan(live, 'gm') == items  # the human GM may read it too: his private drawings are not in it either


def test_a_circle_gives_its_centre_cell_and_radius(live):
    scene(live)
    live.tokens['ai'] = gm_agents_token(live)
    with socket(live, 'alice') as alice:
        draw(alice, 'circle', (4.5, 4.5), (7.5, 4.5), pinned=True)
    [circle] = plan(live)
    assert circle['cells'] == [[4, 4], [7, 4]] and circle['radius'] == 3


def test_only_the_gm_reads_the_plan_and_points_by_rest(live):
    scene(live)
    assert live.client.get(path(live, 'drawings/plan'), headers=auth(live, 'alice')).status_code == 403
    tv = live.client.get(path(live, 'drawings/plan') + '?view=tv', headers=auth(live))
    assert tv.status_code == 422


def test_a_suspended_ai_gm_does_not_point(live):
    from tests.test_console import ai_campaign, call
    scene(live)
    ai_campaign(live)
    live.tokens['ai'] = gm_agents_token(live)
    call(live, 'POST', '/ai/suspend', reason='pause')
    response = point(live, x=2, y=2)
    assert response.status_code == 409 and response.json()['error']['code'] == 'ai_gm_suspended'
    assert plan(live) == []  # reading stays open


def test_mcp_tools_point_and_read_the_plan_with_the_ai_gm_token(live):
    from tests.test_vision_mcp import tool
    scene(live)
    live.tokens['ai'] = gm_agents_token(live)
    with socket(live, 'alice') as alice:
        draw(alice, 'arrow', (8.5, 5.5), (12.2, 6.7), pinned=True)
        drain(alice)
        shown = tool(live, 'point_on_map', {'session_id': live.session_id, 'wall_id': 'gate'}, who='ai')
        assert not shown['isError'], shown
        assert [e['payload'] for e in drain(alice)] == [shown['structuredContent']]
    read = tool(live, 'get_pinned_drawings', {'session_id': live.session_id}, who='ai')
    assert [i['cells'] for i in read['structuredContent']['items']] == [[[8, 5], [12, 6]]]
    assert tool(live, 'get_pinned_drawings', {'session_id': live.session_id}, who='alice')['isError'] is True
    assert tool(live, 'point_on_map', {'session_id': live.session_id, 'x': 2, 'y': 2}, who='alice')['isError'] is True


def test_an_author_away_from_the_table_keeps_their_name(live, monkeypatch):
    """The session context only keeps the presences of the last 90 s: an idle player is still the author of their plan,
    read in the campaign's members at the hub."""
    scene(live)
    live.tokens['ai'] = gm_agents_token(live)
    with socket(live, 'alice') as alice:
        draw(alice, 'arrow', (8.5, 5.5), (12.2, 6.7), pinned=True)
    hub = live.app.state.drawings.rooms.hub
    request = hub.request

    async def idle(method, url, rid, **kwargs):
        page = await request(method, url, rid, **kwargs)
        if url.endswith('/context'):
            page = page | {'participants': [p for p in page['participants'] if p.get('user_id') != live.alice.id]}
        return page
    monkeypatch.setattr(hub, 'request', idle)
    [arrow] = plan(live)
    assert arrow['author']['role'] == 'player' and arrow['author']['name']['en'] == 'ALICE_HERO'


def test_a_paired_tv_sees_the_ai_gm_pointer(live):
    """DP-10 with a real paired TV (`token_use: tv`), not only a GM screen in TV view."""
    from tests.test_rooms import until
    from tests.test_tv_pairing import Tv, attach
    scene(live)
    live.tokens['ai'] = gm_agents_token(live)
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    tv.open()
    with tv.ws() as screen:
        screen.send_json(command('resume', after_seq=0))
        until(screen, 'state.snapshot')
        shown = point(live, wall_id='gate').json()
        assert [e['payload'] for e in drain(screen)] == [shown]
