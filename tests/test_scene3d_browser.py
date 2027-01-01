"""Carte 3D à la table (CDC Décors et cartes de combat en 3D, lot 2), dans un vrai navigateur : le MJ sur son écran, la joueuse
sur son téléphone, la table lancée pour de vrai.

Vraie table (uvicorn, bundle construit, cookies de session navigateur, WebSocket) ; seuls le hub, la vérification des jetons et
le codex (la carte 3D et ses fichiers, tests/test_scene3d.py) sont remplacés. TABLE_SCREENSHOTS=<dossier> garde les captures.
"""
from io import BytesIO
from time import monotonic
from uuid import uuid4

from PIL import Image, ImageDraw

from tests.test_battlemap import operation
from tests.test_hidden_tab_browser import BRUNHILD, open_as, seat
from tests.test_scene3d import AMBIANCES, GATE, LAYERS, SECRET, Codex
from tests.test_tv_browser import browser, shot, table  # noqa: F401 (fixtures)

PHONE = '.map-screen rpg-battlemap'
GM_MAP = '.map-panel rpg-battlemap'
SKY = {'jour': (214, 205, 176), 'crepuscule': (196, 128, 92), 'nuit': (24, 32, 64)}
SCENE = '''host => { const root = document.querySelector(host).shadowRoot, board = root.querySelector('.board');
  return {background: board.style.backgroundImage, attribute: document.querySelector(host).hasAttribute('scene3d'),
          layers: [...root.querySelectorAll('.scene3d img')].map(i => ({element: i.dataset.element, src: i.dataset.src,
              shown: i.complete && i.naturalWidth > 0, box: [i.style.left, i.style.top, i.style.width, i.style.height]}))}; }'''


def picture(size, color, *, door=None):
    image = Image.new('RGBA', size, color + (255,))
    if door is None:  # the map: a grid, and the wall of the two doors
        draw = ImageDraw.Draw(image)
        for x in range(0, size[0], 48):
            draw.line([(x, 0), (x, size[1])], fill=tuple(int(c * .85) for c in color) + (255,))
        for y in range(0, size[1], 48):
            draw.line([(0, y), (size[0], y)], fill=tuple(int(c * .85) for c in color) + (255,))
        draw.rectangle([size[0] // 2 - 5, 0, size[0] // 2 + 5, size[1]], fill=(70, 60, 55, 255))
    else:
        image = Image.new('RGBA', size, door + (255,))
    output = BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def play(table):
    """The codex map on the table: the 3D map with its walls, a door, a secret door, a chest and a trap of the GM."""
    codex = Codex()
    for name in AMBIANCES:
        codex.files[f'ambiances/{name}.webp'] = picture((960, 576), SKY[name])
    looks = {'closed': (120, 80, 40), 'open': (60, 160, 90), None: (200, 40, 40)}
    for layer in LAYERS:
        for name, ref in layer['files'].items():
            size = (max(8, round((layer['bbox'][2] - layer['bbox'][0]) * 960)), max(8, round((layer['bbox'][3] - layer['bbox'][1]) * 576)))
            codex.files[ref['url'].split('/files/')[1]] = picture(size, (0, 0, 0), door=looks[layer['state']])
    sources = table.app.state.sources
    sources.map_layout, sources.map_file = codex.map_layout, codex.map_file

    async def no_module(edition, lang, rid):
        return None  # no rules engine here: the clock answers at once instead of waiting for a network timeout
    table.app.state.resolver.gateway.module = no_module
    version = table.host.get('/state').json()['version']
    token = {'id': 'token/' + str(uuid4()), 'source_ref': BRUNHILD, 'name': {'fr': 'Brunhild'}, 'x': 8, 'y': 5, 'visibility': 'public'}
    state = {'map': {'width': 20, 'height': 12, 'cell_size': 48, 'distance_per_cell': 5, 'unit': 'ft'}, 'tokens': [token], 'phase': 'narrative'}
    assert table.host.put('/state', json=operation(version) | {'state': state}).status_code == 200
    version = table.host.get('/state').json()['version']
    assert table.host.post('/mode', json=operation(version) | {'mode': 'exploration'}).status_code == 200
    version = table.host.get('/state').json()['version']
    assert table.host.put('/walls', json=operation(version) | {'source': 'codex:map/crypte'}).status_code == 200
    return codex, token['id']


def version(table):
    return table.host.get('/state').json()['version']


def until(page, check, seconds=10):
    """Pas de wait_for_function : la CSP de la table refuse l'évaluation d'une chaîne."""
    deadline = monotonic() + seconds
    while not (found := check()) and monotonic() < deadline:
        page.wait_for_timeout(25)
    return found


def elements(page, host):
    return {item['element']: item for item in page.evaluate(SCENE, host)['layers']}


def test_the_table_shows_the_3d_map_by_role_and_follows_the_clock_and_the_doors(table, browser):
    cookies, _ = seat(table)
    codex, token = play(table)
    requests = []
    gm_context, gm = open_as(table, browser, cookies['gm'])
    gm.locator(GM_MAP).wait_for(timeout=15000)
    phone_context = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    phone_context.add_cookies([cookies['player']])
    phone = phone_context.new_page()
    phone.errors = []
    phone.on('pageerror', lambda error: phone.errors.append(str(error)))
    phone.on('request', lambda request: requests.append(request.url) if '/scene3d/' in request.url else None)
    phone.goto(f'{table.origin}/sessions/{table.session}')
    phone.get_by_role('button', name='🗺 Voir la carte').click()
    phone.locator(PHONE).wait_for(timeout=15000)
    # Midnight on the game clock: the night picture; the door and the chest as they start; never the trap.
    assert until(phone, lambda: 'ambiance=nuit' in phone.evaluate(SCENE, PHONE)['background'])
    found = elements(phone, PHONE)
    assert {key: item['src'].split('state=')[1].split('&')[0] for key, item in found.items()} == {GATE: 'closed', 'prop:chest': 'closed'}
    assert until(phone, lambda: all(item['shown'] for item in elements(phone, PHONE).values()))
    assert phone.evaluate(SCENE, PHONE)['attribute'] is True
    assert SECRET not in found and 'gm:trap' not in found
    phone.locator(PHONE).scroll_into_view_if_needed()
    shot(phone, 'scene3d-player-nuit')
    # The GM sees the same picture with what only the GM sees: the trap and the secret door.
    assert until(gm, lambda: 'gm:trap' in elements(gm, GM_MAP))
    assert {GATE, SECRET, 'prop:chest', 'gm:trap'} == set(elements(gm, GM_MAP))
    gm.locator(GM_MAP).scroll_into_view_if_needed()
    shot(gm, 'scene3d-gm-nuit')
    bases = [url for url in requests if '/scene3d/base' in url]
    assert bases and all('ambiance=nuit' in url for url in bases)
    # Criterion 1: the clock reaches day, the table shows the day picture in less than a second.
    assert table.host.post('/clock', json=operation(version(table)) | {'seconds': 8 * 3600}).status_code == 200
    answered = monotonic()
    assert until(phone, lambda: 'ambiance=jour' in phone.evaluate(SCENE, PHONE)['background'], 5)
    assert monotonic() - answered < 1.0, monotonic() - answered
    assert until(phone, lambda: phone.evaluate(f'''() => getComputedStyle(document.querySelector('{PHONE}').shadowRoot.querySelector('.board')).backgroundImage''').count('jour'))
    shot(phone, 'scene3d-player-jour')
    assert until(gm, lambda: 'ambiance=jour' in gm.evaluate(SCENE, GM_MAP)['background'])
    # Criterion 2: the door opens, only its layer is fetched again, the picture of the map stays.
    before = list(requests)
    started = monotonic()
    assert table.host.post('/doors', json=operation(version(table)) | {'wall_id': 'gate', 'door': 'open'}).status_code == 200
    assert until(phone, lambda: 'state=open' in (elements(phone, PHONE).get(GATE) or {}).get('src', ''), 5)
    assert until(phone, lambda: elements(phone, PHONE)[GATE]['shown'])
    assert monotonic() - started < 2.0
    new = [url for url in requests[len(before):]]
    assert len(new) == 1 and '/scene3d/layer' in new[0] and 'element=door%3Agate' in new[0] and 'state=open' in new[0], new
    shot(phone, 'scene3d-player-porte-ouverte')
    gm.locator(GM_MAP).scroll_into_view_if_needed()
    assert until(gm, lambda: 'state=open' in (elements(gm, GM_MAP).get(GATE) or {}).get('src', ''))
    shot(gm, 'scene3d-gm-porte-ouverte')
    assert table.host.post('/doors', json=operation(version(table)) | {'wall_id': 'gate', 'door': 'closed'}).status_code == 200
    assert until(phone, lambda: 'state=closed' in (elements(phone, PHONE).get(GATE) or {}).get('src', ''), 5)
    # The chest, another mobile element.
    assert table.host.post('/scene3d/props', json=operation(version(table)) | {'element': 'prop:chest', 'state': 'open'}).status_code == 200
    assert until(phone, lambda: 'state=open' in (elements(phone, PHONE).get('prop:chest') or {}).get('src', ''), 5)
    # Criterion 3: the secret door reaches the player's screen only once discovered; her character stands next to it.
    assert table.host.post(f'/tokens/{token[6:]}/move', json=operation(version(table)) | {'x': 9, 'y': 9}).status_code == 200
    phone.wait_for_timeout(500)
    assert SECRET not in elements(phone, PHONE) and 'hidden-passage' not in ''.join(requests)
    assert table.host.post('/doors', json=operation(version(table)) | {'wall_id': 'hidden-passage', 'discovered': True}).status_code == 200
    assert until(phone, lambda: SECRET in elements(phone, PHONE), 5)
    assert until(phone, lambda: elements(phone, PHONE)[SECRET]['shown'])
    shot(phone, 'scene3d-player-porte-secrete')
    # Criterion 4: the trap never reached the phone, whatever happened.
    assert 'gm:trap' not in ''.join(requests) and 'trap' not in ''.join(requests) and 'scene.blend' not in ''.join(requests)
    # Reloading the page: the snapshot brings the same picture and layers back, still without anything of the GM.
    phone.reload()
    phone.locator(PHONE).or_(phone.get_by_role('button', name='🗺 Voir la carte')).first.wait_for(timeout=15000)
    if not phone.locator(PHONE).count():
        phone.get_by_role('button', name='🗺 Voir la carte').click()
    assert until(phone, lambda: SECRET in elements(phone, PHONE) and 'ambiance=jour' in phone.evaluate(SCENE, PHONE)['background'], 15)
    assert set(elements(phone, PHONE)) == {GATE, SECRET, 'prop:chest'} and 'trap' not in ''.join(requests)
    assert not phone.errors and not gm.errors, (phone.errors, gm.errors)
    phone_context.close()
    gm_context.close()
    assert codex.asked
