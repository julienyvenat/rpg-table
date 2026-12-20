"""Carte du monde, lot 1 (CDC « Carte du monde et voyages », MO-1 à MO-4, MO-12, MO-16) : la table lit les cartes du codex
avec la projection joueur de la campagne et ne laisse sortir ni terre inconnue, ni lieu secret vers un joueur ou la télé
(test par rôle) ; le MJ voit tout."""
import copy
import json

import httpx
import pytest

from tests.test_agents import bridge  # noqa: F401 - fixture partagée (file des tours)
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 - fixture partagée (vrai hub)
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


# ---- Lot 4 : découverte progressive (MO-9, MO-12, MO-13) ----

HEARD = {'location_id': 'location/ruines', 'x': 0.25, 'y': 0.25, 'name': 'Ruines de Karr', 'state': 'heard',
         'approximate': True}


@pytest.fixture
def knowledge(atlas, monkeypatch):
    """Le codex simulé note l'état d'un lieu pour la campagne ; la table demande pour cela un jeton `codex:reveal`."""
    codex, scopes = atlas.codex, []
    codex.knowledge, codex.refuse = {}, None
    sources = atlas.scenes.sources
    fake = sources._token

    async def token(service, rid, **kwargs):
        scopes.append(kwargs.get('scopes'))
        return await fake(service, rid, **kwargs)
    sources._token = token
    handle = FakeCodex.__call__

    def route(self, request):
        url = request.url.path.removeprefix(self.base)
        if request.method == 'PUT' and url.startswith('/place-knowledge/'):
            body = json.loads(request.content)
            self.calls.append(('PUT', url, dict(request.url.params), body))
            # Comme le vrai codex : set_place_knowledge exige codex:reveal ET codex:read (lecture du contexte).
            if not {'codex:read', 'codex:reveal'} <= set(scopes[-1] or ()):
                return httpx.Response(403, json={})
            if self.refuse:
                return httpx.Response(self.refuse, json={})
            self.knowledge[url.split('/')[-1]] = body['state']
            return httpx.Response(200, json={'location_id': 'location/' + url.split('/')[-1], 'state': body['state'],
                                             'campaign_ref': request.url.params['campaign_ref'], 'universe_id': 'universe/aria'})
        return handle(self, request)
    monkeypatch.setattr(FakeCodex, '__call__', route)
    atlas.scopes = scopes
    return atlas


def note(live, slug, state, who='gm', **params):
    return live.client.put(path(live, 'world-map/places/' + slug), headers=auth(live, who), json={'state': state},
                           params=params)


def test_the_gm_notes_a_heard_then_visited_place_through_the_codex_and_every_screen_refreshes(knowledge):
    """MO-12 : le MJ note un lieu entendu (un PNJ en parle) puis visité (traversé) ; la table le relaie au codex avec sa
    délégation `reveal` et prévient les écrans de relire la carte, sans rien dire du lieu dans le signal."""
    live, codex = knowledge.live, knowledge.codex
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as socket:
        resume(socket)
        response = note(live, 'ruines', 'heard')
        assert response.status_code == 200, response.text
        assert response.json() == {'location_id': 'location/ruines', 'state': 'heard'}
        event = until(socket, 'world_map.changed')
        assert event['payload'] == {}
    put = [c for c in codex.calls if c[0] == 'PUT'][-1]
    assert put[1] == '/place-knowledge/ruines' and put[2]['campaign_ref'] and put[3] == {'state': 'heard'}
    assert ['codex:read', 'codex:reveal'] in knowledge.scopes
    assert note(live, 'ruines', 'visited').json()['state'] == 'visited'
    assert note(live, 'ruines', 'none').json()['state'] == 'none'
    assert codex.knowledge == {'ruines': 'none'}


def test_a_visited_place_heard_of_again_by_the_ai_gm_stays_visited(knowledge, monkeypatch):
    """Un PNJ du MJ IA reparle d'un lieu déjà traversé : il ne redevient pas flou (le codex écraserait l'état). Le MJ
    humain, lui, note ce qu'il choisit ; « none » reste la remise à zéro."""
    import asyncio
    from rpg_table.world_map import WorldMap
    live, codex = knowledge.live, knowledge.codex
    visited = {'location_id': 'location/ruines', 'x': 0.2, 'y': 0.2, 'name': 'Ruines', 'state': 'visited', 'known': False}
    codex.maps['map/monde'] = WORLD | {'places': WORLD['places'] + [visited]}
    hub = live.app.state.hub
    original = hub.authorize

    async def authorize(*args, **kwargs):
        return {'campaign_ref': 'campaign/x', 'universe_ref': 'codex:universe/aria', 'role': 'gm', 'gm_type': 'ai'}
    monkeypatch.setattr(hub, 'authorize', authorize)
    service = {'sub': 'service/gm-agents', 'token_use': 'service'}
    puts = len([c for c in codex.calls if c[0] == 'PUT'])
    kept = asyncio.run(WorldMap(live.app.state.rooms).knowledge(service, live.session_id, 'ruines', 'heard', 'rid'))
    assert kept == {'location_id': 'location/ruines', 'state': 'visited'}
    assert len([c for c in codex.calls if c[0] == 'PUT']) == puts
    monkeypatch.setattr(hub, 'authorize', original)
    assert note(live, 'ruines', 'heard').json()['state'] == 'heard'  # le MJ humain : écrit tel quel
    assert codex.knowledge['ruines'] == 'heard'


def test_the_ai_gm_does_not_note_places_in_a_human_gm_game(knowledge, monkeypatch):
    """Comme pour l'ambiance : devant un MJ humain, le MJ IA (jeton de service) ne note rien (409 human_gm_present)."""
    import asyncio
    from rpg_table.errors import TableError
    from rpg_table.world_map import WorldMap
    live, codex = knowledge.live, knowledge.codex
    rooms, hub = live.app.state.rooms, live.app.state.hub

    def run(gm_type):
        async def authorize(*args, **kwargs):
            return {'campaign_ref': 'campaign/x', 'universe_ref': 'codex:universe/aria', 'role': 'gm', 'gm_type': gm_type}
        monkeypatch.setattr(hub, 'authorize', authorize)
        return asyncio.run(WorldMap(rooms).knowledge({'sub': 'service/gm-agents', 'token_use': 'service'}, live.session_id,
                                                    'ruines', 'visited', 'rid'))
    with pytest.raises(TableError) as refused:
        run('human')
    assert refused.value.status == 409 and refused.value.code == 'human_gm_present'
    assert not [c for c in codex.calls if c[0] == 'PUT']
    assert run('ai') == {'location_id': 'location/ruines', 'state': 'visited'}
    # L'hôte reprend la main sur une table à MJ IA : même refus.
    monkeypatch.setattr(rooms.store, 'ai_control', lambda session: {'controller': 'human', 'suspended': True})
    with pytest.raises(TableError) as taken:
        run('ai')
    assert taken.value.code == 'human_gm_present'


@pytest.mark.parametrize('who', ['alice', 'bob', 'outsider'])
def test_only_the_gm_reveals_a_place(knowledge, who):
    live = knowledge.live
    assert note(live, 'ruines', 'visited', who).status_code in (403, 404)
    assert not [c for c in knowledge.codex.calls if c[0] == 'PUT']


def test_the_paired_tv_cannot_reveal_a_place(knowledge):
    import asyncio
    from rpg_table.errors import TableError
    from rpg_table.world_map import WorldMap
    live = knowledge.live
    tv = {'sub': 'tv/x', 'token_use': 'tv', 'scope': ['table:read'], 'campaigns': {}, '_tv_session': live.session_id, 'exp': 9e9}
    with pytest.raises(TableError) as refused:
        asyncio.run(WorldMap(live.app.state.rooms).knowledge(tv, live.session_id, 'ruines', 'visited', 'rid'))
    assert refused.value.status in (401, 403)
    assert not [c for c in knowledge.codex.calls if c[0] == 'PUT']


def test_a_bad_place_or_state_is_refused_before_the_codex(knowledge):
    live = knowledge.live
    assert note(live, 'RUINES..', 'heard').status_code == 422
    assert note(live, 'ruines', 'secret').status_code == 422
    assert note(live, 'ruines', 'known').status_code == 422
    assert not [c for c in knowledge.codex.calls if c[0] == 'PUT']


@pytest.mark.parametrize('codex_status, status', [(404, 404), (422, 422), (403, 503), (500, 503)])
def test_codex_refusals_become_clear_table_errors(knowledge, codex_status, status):
    """Lieu absent (404), lieu réservé au MJ (422) ; une délégation sans `reveal` (campagne pas encore repréparée) ou un
    codex en panne : 503, jamais un 403 qui ferait croire au MJ qu'il n'a pas le droit."""
    knowledge.codex.refuse = codex_status
    assert note(knowledge.live, 'ruines', 'heard').status_code == status


def test_a_heard_place_reaches_players_named_and_approximate_never_with_gm_fields(atlas):
    """MO-13 : un lieu entendu arrive flou et nommé, à l'emplacement approximatif que donne le codex ; la table ne relaie
    jamais son identifiant ni l'état « connu au départ »."""
    atlas.codex.maps['map/monde'] = WORLD | {'places': WORLD['places'] + [HEARD]}
    for who, params in (('alice', {}), ('gm', {'view': 'tv'})):
        places = world(atlas.live, who, **params).json()['items'][0]['places']
        heard = next(p for p in places if p['state'] == 'heard')
        assert heard == {'x': 0.25, 'y': 0.25, 'name': 'Ruines de Karr', 'state': 'heard', 'approximate': True}


def test_the_ai_gm_reveals_a_place_with_the_same_mcp_tool_and_a_player_cannot(knowledge):
    from tests.test_api_mcp_contract import call, failed, ok
    live = knowledge.live
    receipt = ok(call(live, 'set_place_knowledge', {'session_id': live.session_id, 'location_id': 'location/ruines',
                                                    'state': 'heard'}))
    assert receipt == {'location_id': 'location/ruines', 'state': 'heard'}
    failed(call(live, 'set_place_knowledge', {'session_id': live.session_id, 'location_id': 'location/ruines',
                                               'state': 'visited'}, 'alice'), 'forbidden')
    assert knowledge.codex.knowledge == {'ruines': 'heard'}
