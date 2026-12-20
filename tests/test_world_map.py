"""Carte du monde, lot 1 (CDC « Carte du monde et voyages », MO-1 à MO-4, MO-12, MO-16) : la table lit les cartes du codex
avec la projection joueur de la campagne et ne laisse sortir ni terre inconnue, ni lieu secret vers un joueur ou la télé
(test par rôle) ; le MJ voit tout."""
import copy

import httpx
import pytest

from tests.test_agents import bridge  # noqa: F401 - fixture partagée (file des tours)
from tests.test_rooms import auth, live, path  # noqa: F401 - fixture partagée (vrai hub)
from tests.test_scenes import FakeCodex, table  # noqa: F401 - fixture partagée (codex simulé)

SECRETS = ('TERRE_INCONNUE', 'LIEU_SECRET', 'MUR_SECRET', 'PROMPT_SECRET')

WORLD = {'id': 'map/monde', 'name': 'Le monde', 'level': 'world', 'world': True, 'visibility': 'players', 'width': 2000,
         'height': 1000, 'sha256': 'a' * 64, 'revision': 3, 'parent': None, 'image_url': '/x',
         'places': [{'location_id': 'location/port', 'x': 0.5, 'y': 0.4, 'name': 'Port-Brume', 'state': 'known'}],
         'areas': [{'id': 'area/val', 'c': [0.1, 0.1, 0.4, 0.1, 0.4, 0.4], 'name': 'Val de Brume', 'state': 'known',
                    'map_id': 'map/val'}]}
VAL = {'id': 'map/val', 'name': 'Val de Brume', 'level': 'region', 'world': False, 'visibility': 'players', 'width': 1200,
       'height': 800, 'sha256': 'b' * 64, 'revision': 1, 'parent': {'map_id': 'map/monde', 'area_id': 'area/val'},
       'places': [], 'areas': []}
GM_ONLY = {'places': [{'location_id': 'location/ruines', 'x': 0.2, 'y': 0.2, 'name': 'LIEU_SECRET', 'state': 'secret',
                       'known': False}],
           'areas': [{'id': 'area/inconnue', 'c': [0.6, 0.6, 0.9, 0.6, 0.9, 0.9], 'name': {'fr': 'TERRE_INCONNUE'},
                      'state': 'secret', 'location_id': None, 'map_id': None, 'known': False}],
           'walls': ['MUR_SECRET'], 'origin': {'prompt': 'PROMPT_SECRET'}}


@pytest.fixture
def atlas(table, monkeypatch):
    """Le codex simulé + `/maps` : vue complète sans `projection`, vue des joueurs avec `projection=players`."""
    codex = table.codex
    codex.maps = {'map/monde': WORLD, 'map/val': VAL}
    codex.down = False
    handle = FakeCodex.__call__

    def route(self, request):
        url = request.url.path.removeprefix(self.base)
        if request.method == 'GET' and (url == '/maps' or url.startswith('/maps/')):
            self.calls.append(('GET', url, dict(request.url.params), None))
            if self.down:
                return httpx.Response(503, json={})
            full = 'projection' not in request.url.params
            if url == '/maps':
                items = []
                for card in self.maps.values():
                    if not full and card.get('visibility') == 'gm':
                        continue  # carte du MJ : absente de la projection des joueurs
                    item = copy.deepcopy(card)
                    if full and card['id'] == 'map/monde':
                        item['places'] += GM_ONLY['places']
                        item['areas'] += GM_ONLY['areas']
                        item |= {'walls': GM_ONLY['walls'], 'origin': GM_ONLY['origin']}
                    elif not full and card['id'] == 'map/monde':
                        item['origin'] = GM_ONLY['origin']  # un codex trop bavard : la table ne le relaie pas
                    items.append(item)
                return httpx.Response(200, json={'items': items, 'total': len(items)})
            slug = url.split('/')[2]
            if 'map/' + slug not in self.maps:
                return httpx.Response(404, json={})
            return httpx.Response(200, content=b'IMG:' + url.encode() + (b':full' if full else b':players'),
                                  headers={'content-type': 'image/png', 'etag': '"abc"'})
        return handle(self, request)
    monkeypatch.setattr(FakeCodex, '__call__', route)
    return table


def world(live, who='gm', **params):
    return live.client.get(path(live, 'world-map'), headers=auth(live, who), params=params)


def test_the_gm_sees_everything_with_the_full_codex_view(atlas):
    live, codex = atlas.live, atlas.codex
    body = world(live).json()
    assert body['world'] == 'map/monde' and [m['id'] for m in body['items']] == ['map/monde', 'map/val']
    monde = body['items'][0]
    assert {p['name'] for p in monde['places']} == {'Port-Brume', 'LIEU_SECRET'}
    assert {a['state'] for a in monde['areas']} == {'known', 'secret'}
    call = [c for c in codex.calls if c[1] == '/maps'][-1]
    assert 'projection' not in call[2] and call[2]['campaign_ref']
    # Le MJ ne reçoit pas pour autant les murs ni l'origine : ils servent la battlemap, pas la carte du monde.
    assert 'walls' not in monde and 'origin' not in monde


@pytest.mark.parametrize('who, params', [('alice', {}), ('bob', {}), ('gm', {'view': 'tv'})])
def test_players_and_the_tv_get_the_players_projection_and_no_secret(atlas, who, params):
    live, codex = atlas.live, atlas.codex
    response = world(live, who, **params)
    assert response.status_code == 200
    text = response.text
    assert not [s for s in SECRETS if s in text], text
    body = response.json()
    assert body['world'] == 'map/monde'
    assert [a['state'] for a in body['items'][0]['areas']] == ['known']
    assert body['items'][1]['parent'] == {'map_id': 'map/monde', 'area_id': 'area/val'}
    call = [c for c in codex.calls if c[1] == '/maps'][-1]
    assert call[2]['projection'] == 'players' and call[2]['campaign_ref']


def test_no_map_gives_an_empty_atlas_not_an_error(atlas):
    atlas.codex.maps = {}
    for who in ('gm', 'alice'):
        assert world(atlas.live, who).json() == {'items': [], 'world': None}


def test_the_image_is_the_players_veiled_one_for_players_and_the_tv_full_for_the_gm(atlas):
    live, codex = atlas.live, atlas.codex
    url = path(live, 'world-map/monde/image')
    player = live.client.get(url, headers=auth(live, 'alice'), params={'size': 1024})
    assert player.status_code == 200 and player.content.endswith(b':players') and player.headers['content-type'] == 'image/png'
    assert player.headers['cache-control'] == 'no-store'
    call = [c for c in codex.calls if c[1] == '/maps/monde/image'][-1]
    assert call[2]['projection'] == 'players' and call[2]['size'] == '1024' and call[2]['campaign_ref']
    tv = live.client.get(url, headers=auth(live, 'gm'), params={'view': 'tv'})
    assert tv.content.endswith(b':players')
    gm = live.client.get(url, headers=auth(live))
    assert gm.content.endswith(b':full')
    assert 'projection' not in [c for c in codex.calls if c[1] == '/maps/monde/image'][-1][2]


def test_the_image_route_refuses_what_is_not_a_map_or_a_size(atlas):
    live = atlas.live
    assert live.client.get(path(live, 'world-map/absente/image'), headers=auth(live, 'alice')).status_code == 404
    assert live.client.get(path(live, 'world-map/MAP..X/image'), headers=auth(live, 'alice')).status_code == 422
    assert live.client.get(path(live, 'world-map/monde/image'), headers=auth(live, 'alice'), params={'size': 300}).status_code == 422
    assert live.client.get(path(live, 'world-map/monde/image'), params={'size': 512}).status_code == 401


def test_a_codex_down_is_a_clean_503_and_never_blocks_the_table(atlas):
    atlas.codex.down = True
    assert world(atlas.live, 'alice').status_code == 503
    assert world(atlas.live, 'gm').status_code == 503


def test_the_map_state_carries_the_world_view_and_omits_it_by_default():
    from pydantic import ValidationError
    from rpg_table.state import Map
    assert 'world_map' not in Map().model_dump(mode='json')
    for ref in ('world', 'map/val-de-brume'):
        assert Map(world_map=ref).model_dump(mode='json')['world_map'] == ref
    for bad in ('map/../x', 'val', 'map/', 'world/x'):
        with pytest.raises(ValidationError):
            Map(world_map=bad)


def test_the_language_reaches_the_codex(atlas):
    world(atlas.live, 'alice', lang='en')
    assert [c for c in atlas.codex.calls if c[1] == '/maps'][-1][2]['lang'] == 'en'
    assert world(atlas.live, 'alice', lang='de').status_code == 422
