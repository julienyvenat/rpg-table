"""Carte 3D à la table (CDC Décors et cartes de combat en 3D, lot 2, DC-4 à DC-6, DC-18 à DC-20, §13 tests par rôle).

Carte 20 x 12 coupée par un mur en x = 10 avec une porte (y 5 à 7) et une porte secrète (y 9 à 10) ; un coffre et un
piège du MJ. Alice est à gauche de la porte. L'image change avec l'horloge, la porte montre son calque « ouverte » ou
« fermée », la porte secrète n'est envoyée qu'après sa découverte, le piège et la scène ne quittent jamais le MJ."""
import hashlib
import json
from io import BytesIO
from uuid import uuid4

from PIL import Image

from tests.test_battlemap import operation
from tests.test_door_roles import WALLS, move, scene
from tests.test_rooms import auth, live, path, until  # noqa: F401
from tests.test_vision_roles import state

AMBIANCES = ('jour', 'crepuscule', 'nuit')
SECRET = 'door:hidden-passage'
GATE = 'door:gate'


def png(seed):
    output = BytesIO()
    Image.new('RGBA', (20, 12), (seed % 256, (seed * 7) % 256, (seed * 13) % 256, 255)).save(output, format='PNG')
    return output.getvalue()


def layer(element, state, box, *, visibility='all', secret=False, initial=False):
    kind, ident = element.split(':')
    files = {name: f'calques/{name}/{kind}.{ident}' + (f'.{state}' if state else '') + '.png' for name in AMBIANCES}
    return {'element': element, 'kind': kind, 'id': ident, 'state': state, 'initial': initial, 'bbox': box,
            'visibility': visibility, 'secret': secret, 'files': {name: {'url': '/x/files/' + file, 'sha256': ''} for name, file in files.items()}}


LAYERS = [
    layer(GATE, 'closed', [.49, .41, .51, .59], initial=True), layer(GATE, 'open', [.49, .41, .51, .59]),
    layer(SECRET, 'closed', [.49, .74, .51, .84], secret=True, initial=True), layer(SECRET, 'open', [.49, .74, .51, .84], secret=True),
    layer('prop:chest', 'closed', [.1, .1, .2, .2], initial=True), layer('prop:chest', 'open', [.1, .1, .2, .2]),
    layer('gm:trap', None, [.2, .4, .3, .5], visibility='gm', initial=True),
]


def files_of(layers=LAYERS):
    """Every file of the fake codex map: path -> bytes, each one with its own colour."""
    found = {f'ambiances/{name}.webp': png(10 + rank) for rank, name in enumerate(AMBIANCES)}
    for item in layers:
        for ref in item['files'].values():
            found[ref['url'].split('/files/')[1]] = png(len(found) * 5 + 40)
    return found


class Codex:
    """rpg-codex double: the walls and the 3D scene of the map, its files, and a count of the files asked for."""

    def __init__(self, layers=LAYERS, walls=None, way='3d'):
        self.files, self.asked, self.layers, self.way = files_of(layers), [], layers, way
        self.walls = walls or [dict(wall) for wall in WALLS]

    async def validate_state(self, *args, **kwargs):
        return {}

    async def map_layout(self, ref, context, rid):
        layout = {'walls': self.walls, 'lights': []}
        if self.way == '3d':
            layers = [dict(item, files={name: dict(ref, sha256=hashlib.sha256(self.files[ref['url'].split('/files/')[1]]).hexdigest())
                                        for name, ref in item['files'].items()}) for item in self.layers]
            ambiances = [{'name': name, 'url': f'/x/files/ambiances/{name}.webp',
                          'sha256': hashlib.sha256(self.files[f'ambiances/{name}.webp']).hexdigest(), 'width': 20, 'height': 12}
                         for name in AMBIANCES]
            layout['scene3d'] = {'grid': {'cells': [20, 12]}, 'image': {'width': 20, 'height': 12}, 'ambiances': ambiances,
                                 'layers': layers, 'scene': {'url': '/x/files/scene.blend', 'sha256': 'a' * 64}}
        return layout

    async def map_file(self, ref, file, context, rid):
        self.asked.append(file)
        if file not in self.files:
            from rpg_table.errors import TableError
            raise TableError(404)
        return self.files[file], 'image/png'


def load(live, codex=None):
    ids = scene(live)
    codex = codex or Codex()
    live.app.state.rooms.sources = codex
    version = state(live, 'gm')['version']
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version) | {'source': 'codex:map/crypte'})
    assert response.status_code == 200, response.text
    return ids, codex


def version(live):
    return state(live, 'gm')['version']


def post(live, suffix, who='gm', **body):
    return live.client.post(path(live, suffix), headers=auth(live, who), json=operation(version(live)) | body)


def follow(live, socket):
    """Connect after what happened so far: the next events are the ones the test causes."""
    socket.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': state(live, 'gm')['last_seq']}})
    return until(socket, 'state.snapshot')


def shown(snapshot):
    return {item['element']: item['state'] for item in snapshot.get('scene3d', {}).get('layers', [])}


def test_a_2d_map_shows_as_before(live):
    ids = scene(live)
    live.app.state.rooms.sources = Codex(way='2d')
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version(live)) | {'source': 'codex:map/crypte'})
    assert response.status_code == 200, response.text
    for who in ('gm', 'alice'):
        assert 'scene3d' not in state(live, who)
    assert post(live, 'scene3d/props', element='prop:chest', state='open').status_code == 404
    assert live.client.get(path(live, 'scene3d/base?ambiance=jour'), headers=auth(live, 'alice')).status_code == 404
    assert ids


def test_the_image_follows_the_game_clock_and_the_lights_stay_on_top(live):
    load(live)
    assert state(live, 'alice')['scene3d']['ambiance'] == 'nuit'  # midnight on the clock
    assert state(live, 'gm')['scene3d']['ambiance'] == 'nuit'
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as socket:
        follow(live, socket)
        moved = post(live, 'clock', seconds=8 * 3600)
        assert moved.status_code == 200, moved.text
        event = until(socket, 'state.updated')
        assert event['payload']['state']['scene3d']['ambiance'] == 'jour'
        assert post(live, 'clock', seconds=10 * 3600).status_code == 200
        assert until(socket, 'state.updated')['payload']['state']['scene3d']['ambiance'] == 'crepuscule'  # 18 h
    # The light calculation stays the table's: the vision still carries its own ambiance and light levels.
    assert state(live, 'alice')['vision']['cells']
    forced = post(live, 'ambiance', ambiance='night')
    assert forced.status_code == 200, forced.text
    assert state(live, 'alice')['scene3d']['ambiance'] == 'nuit'
    assert state(live, 'alice')['vision']['ambiance'] == 'night'


def test_a_door_swaps_its_layer_without_a_new_full_image(live):
    ids, codex = load(live)
    first = state(live, 'alice')['scene3d']
    assert shown(state(live, 'alice'))[GATE] == 'closed'
    assert first['layers'][0]['bbox'] == [.49, .41, .51, .59]
    base = live.client.get(path(live, 'scene3d/base?ambiance=nuit'), headers=auth(live, 'alice'))
    assert base.status_code == 200 and base.headers['content-type'] == 'image/png'
    closed = live.client.get(path(live, f'scene3d/layer?ambiance=nuit&element={GATE}&state=closed'), headers=auth(live, 'alice'))
    assert closed.status_code == 200 and closed.content == codex.files['calques/nuit/door.gate.closed.png']
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as socket:
        follow(live, socket)
        assert post(live, 'doors', wall_id='gate', door='open').status_code == 200
        event = until(socket, 'state.updated')
        layers = {item['element']: item['state'] for item in event['payload']['state']['scene3d']['layers']}
        assert layers[GATE] == 'open'
        # Only the small layer changes: a message carries names and boxes, never an image.
        assert 'base64' not in json.dumps(event) and len(json.dumps(event['payload']['state']['scene3d'])) < 2000
    asked = len(codex.asked)
    opened = live.client.get(path(live, f'scene3d/layer?ambiance=nuit&element={GATE}&state=open'), headers=auth(live, 'alice'))
    assert opened.status_code == 200 and opened.content == codex.files['calques/nuit/door.gate.open.png']
    assert codex.asked[asked:] == ['calques/nuit/door.gate.open.png']  # no ambiance image asked again
    assert post(live, 'doors', wall_id='gate', door='locked').status_code == 200
    assert shown(state(live, 'alice'))[GATE] == 'closed' and shown(state(live, 'gm'))[GATE] == 'closed'
    assert ids


def test_another_element_swaps_its_layer_like_a_door(live):
    load(live)
    assert shown(state(live, 'alice'))['prop:chest'] == 'closed'
    assert post(live, 'scene3d/props', who='alice', element='prop:chest', state='open').status_code == 403
    assert post(live, 'scene3d/props', element='prop:chest', state='open').status_code == 200
    assert shown(state(live, 'alice'))['prop:chest'] == 'open' and shown(state(live, 'gm'))['prop:chest'] == 'open'
    assert post(live, 'scene3d/props', element='prop:chest', state='burning').status_code == 422
    assert post(live, 'scene3d/props', element=GATE, state='open').status_code == 422  # a door answers to its wall
    assert post(live, 'scene3d/props', element='prop:nothing', state='open').status_code == 422


def test_a_secret_door_layer_reaches_a_player_only_after_its_discovery(live):
    ids, _ = load(live)
    move(live, ids['alice'], 9, 9)  # next to the secret door, in plain sight of it
    alice = state(live, 'alice')
    assert SECRET not in shown(alice) and 'hidden-passage' not in json.dumps(alice['scene3d'])
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as socket:
        snapshot = follow(live, socket)
        assert 'hidden-passage' not in json.dumps(snapshot['payload'].get('scene3d'))
        for door in ('open', 'closed'):
            assert post(live, 'doors', wall_id='gate', door=door).status_code == 200
            assert 'hidden-passage' not in json.dumps(until(socket, 'state.updated')['payload'])
        # Asking for the file by hand is refused too, and so is the history.
        for name in ('closed', 'open'):
            url = f'scene3d/layer?ambiance=nuit&element={SECRET}&state={name}'
            assert live.client.get(path(live, url), headers=auth(live, 'alice')).status_code == 404
        assert 'hidden-passage' not in json.dumps(live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json())
        assert shown(state(live, 'gm'))[SECRET] == 'closed'  # the GM always sees it
        assert post(live, 'doors', wall_id='hidden-passage', discovered=True).status_code == 200
        event = until(socket, 'state.updated')['payload']['state']
        assert {item['element']: item['state'] for item in event['scene3d']['layers']}[SECRET] == 'closed'
        assert 'sha256' not in json.dumps(event['scene3d']) and 'secret' not in json.dumps(event['scene3d'])
        assert post(live, 'doors', wall_id='hidden-passage', door='open').status_code == 200
        assert shown(until(socket, 'state.updated')['payload']['state'])[SECRET] == 'open'
    found = live.client.get(path(live, f'scene3d/layer?ambiance=nuit&element={SECRET}&state=open'), headers=auth(live, 'alice'))
    assert found.status_code == 200


def test_gm_layers_and_the_scene_never_reach_a_player(live):
    ids, codex = load(live)
    gm = state(live, 'gm')
    assert shown(gm)['gm:trap'] is None and gm['scene3d']['layers'][-1]['visibility'] == 'gm'
    rendered = json.dumps(state(live, 'alice'))
    assert 'trap' not in rendered and 'scene.blend' not in rendered and 'gm:' not in rendered and 'sha256' not in rendered
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as socket:
        snapshot = follow(live, socket)
        assert 'trap' not in json.dumps(snapshot) and 'scene.blend' not in json.dumps(snapshot)
        assert post(live, 'scene3d/props', element='prop:chest', state='open').status_code == 200
        assert 'trap' not in json.dumps(until(socket, 'state.updated'))
    history = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()
    assert 'trap' not in json.dumps(history) and 'scene.blend' not in json.dumps(history)
    for query in ('layer?ambiance=nuit&element=gm:trap&state=', 'layer?ambiance=nuit&element=gm:trap', 'scene',
                  'layer?ambiance=nuit&element=../scene.blend&state=closed', 'base?ambiance=../scene.blend', 'base?ambiance=inconnue'):
        assert live.client.get(path(live, 'scene3d/' + query), headers=auth(live, 'alice')).status_code in (404, 422), query
    assert not [name for name in codex.asked if 'trap' in name or name.endswith('.blend')]
    # The GM sees the trap, and can read its file.
    seen = live.client.get(path(live, 'scene3d/layer?ambiance=nuit&element=gm:trap'), headers=auth(live))
    assert seen.status_code == 200 and seen.content == codex.files['calques/nuit/gm.trap.png']
    # The shared TV is a player screen, even when the GM opened it.
    tv = live.client.get(path(live, 'state?view=tv'), headers=auth(live))
    assert tv.status_code in (200, 422)
    if tv.status_code == 200:
        assert 'trap' not in json.dumps(tv.json())


def test_a_map_without_scene_never_gets_layers_from_a_stale_scene(live):
    ids, _ = load(live)
    assert 'scene3d' in state(live, 'alice')
    live.app.state.rooms.sources = Codex(way='2d')
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version(live)) | {'source': 'codex:map/autre'})
    assert response.status_code == 200, response.text
    assert 'scene3d' not in state(live, 'alice') and 'scene3d' not in state(live, 'gm')
    assert ids


def test_a_layer_in_an_area_the_gm_keeps_hidden_is_not_sent(live):
    load(live)
    assert 'prop:chest' in shown(state(live, 'alice'))
    hidden = live.client.put(path(live, 'fog'), headers=auth(live), json=operation(version(live)) | {'fog': [{'x': 0, 'y': 0, 'w': 5, 'h': 4}]})
    assert hidden.status_code == 200, hidden.text
    assert 'prop:chest' not in shown(state(live, 'alice')) and GATE in shown(state(live, 'alice'))
    assert 'prop:chest' in shown(state(live, 'gm'))
    assert live.client.get(path(live, 'scene3d/layer?ambiance=nuit&element=prop:chest&state=closed'),
                           headers=auth(live, 'alice')).status_code == 404
