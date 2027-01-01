"""Browser proof of the zones of effect (CDC Zones d'effet, lots 0 à 3) on a 390 px phone, the TV and the GM tablet.

Same scripted harness as test_modes_browser.py (built bundle, scripted API and WebSocket). Tests du gabarit du §13 :
no rules call while the finger slides, one call when it stops, red and blocked out of range, green and enabled in range,
free placement on a map without grid, live drawing on « Voir la carte » and the TV in less than 150 ms.
The server side (relay, filtering, rules) is covered by test_zones.py and test_zones_real.py.
"""
import json
import math
import statistics

from tests.test_modes_browser import back_to_story, open_entry, see_map, ALICE, COMBAT, GM, PARTY, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

HERO_ID, GOBLIN_ID = 'token/00000000-0000-4000-8000-000000000001', 'token/00000000-0000-4000-8000-000000000002'
SHAPES = {'sphere': {'geometry': 'radius', 'width_ratio': 1, 'default_width_feet': None, 'label': 'Sphère'},
          'cone': {'geometry': 'cone', 'width_ratio': 1, 'default_width_feet': None, 'label': 'Cône'},
          'line': {'geometry': 'line', 'width_ratio': 1, 'default_width_feet': 5, 'label': 'Ligne'}}
WIZARD = PARTY | {'characters': [PARTY['characters'][0] | {'detail': PARTY['characters'][0]['detail'] | {'spells': ['rules:spell/fireball']}},
                                 PARTY['characters'][1]]}


def zones_api(page, *, snap=True, range_cells=3):
    """Scripted zone endpoints: the rules say in range within `range_cells` of Lyra, touched within the sphere."""
    calls = {'check': [], 'submit': [], 'template': [], 'apply': []}

    def json_route(route, body, status=200):
        route.fulfill(status=status, content_type='application/json', body=json.dumps(body))

    def catalog(route):
        json_route(route, {'available': True, 'shapes': SHAPES, 'coverage_threshold': 0.4,
                           'grid': {'snap': snap, 'distance_per_cell': 5, 'unit': 'ft'}})

    def template(route):
        calls['template'].append(route.request.post_data_json)
        json_route(route, {'spell': 'spell/fireball', 'available': True, 'area': {'shape': 'sphere', 'size_feet': 20},
                           'range': {'kind': 'feet', 'feet': range_cells * 5}, 'range_feet': range_cells * 5})

    def check(route):
        body = route.request.post_data_json
        calls['check'].append(body)
        origin = body['template']['origin']
        in_range = math.hypot(origin['x'] - 2.5, origin['y'] - 3.5) <= range_cells + .5
        touched = [t for t, (x, y) in ((HERO_ID, (2.5, 3.5)), (GOBLIN_ID, (6.5, 3.5))) if math.hypot(x - origin['x'], y - origin['y']) <= 4]
        json_route(route, {'status': 'checked', 'in_range': in_range, 'touched': touched, 'coverage': {}, 'fallback': None,
                           'cells': [[int(origin['x']), int(origin['y'])]], 'coverage_threshold': 0.4, 'range_feet': range_cells * 5,
                           'template': body['template'], 'notes': []})

    def submit(route):
        body = route.request.post_data_json
        calls['submit'].append(body)
        json_route(route, {'id': 'zone/00000000-0000-4000-8000-0000000000a1', 'placement_id': body['placement_id'],
                           'status': 'pending', 'check': {'touched': [GOBLIN_ID]}, 'template': body['template']}, 201)

    page.route('**/zones/catalog**', catalog)
    page.route('**/zones/template', template)
    page.route('**/zones/check', check)
    page.route('**/zones', lambda route: submit(route) if route.request.method == 'POST' else json_route(route, {'items': []}))
    page.route('**/party**', lambda route: json_route(route, WIZARD))
    return calls


def cell_point(page, host, x, y):
    """Client coordinates of the board point (x, y), in cells, of the map inside `host`."""
    return page.evaluate('''([host, x, y]) => {
        const map = document.querySelector(host), box = map.shadowRoot.querySelector('.board').getBoundingClientRect();
        const cell = map.snapshot.map.cell_size * map.zoom;
        return [box.left + x * cell, box.top + y * cell];
    }''', [host, x, y])


def drag(page, host, path, *, release=True):
    page.mouse.move(*cell_point(page, host, *path[0]))
    page.mouse.down()
    for point in path[1:]:
        page.mouse.move(*cell_point(page, host, *point), steps=3)
        page.wait_for_timeout(60)  # sliding: shorter than the 350 ms rest that counts as a stop
    if release:
        page.mouse.up()


def zone_tone(page, host):
    return page.evaluate('''host => [...document.querySelector(host).shadowRoot.querySelectorAll('.zone-layer .zone')]
        .map(z => z.getAttribute('class'))''', host)


def previews(table):
    return [c for c in table.sent if c['type'] == 'zone.preview']


def test_player_places_a_fireball_with_the_touch_pad(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state('combat', combat=COMBAT))
    calls = zones_api(page)
    page.goto(f'{server}/sessions/{SESSION}')
    open_entry(page, 'Sorts et zones')  # YVE-552 : la zone d'effet est dans ☰ Sorts et zones
    page.get_by_role('button', name='Placer une zone').click()
    pad = '.zone-pad rpg-battlemap'
    page.locator(pad).wait_for()
    page.get_by_text('Sphère de 20 pieds · portée 15 pieds').wait_for()
    assert calls['template'][-1] == {'user': HERO_ID, 'spell': 'spell/fireball', 'lang': 'fr'}
    validate = page.get_by_role('button', name='Valider')
    assert validate.is_disabled()

    # Out of range: frames while sliding, no rules call; one call at the stop; red, « Hors de portée », Valider blocked.
    drag(page, pad, [(8, 1), (9, 1.2), (10, 1.4), (11, 1)], release=False)
    sliding = len(previews(table))
    assert sliding >= 3 and calls['check'] == []
    assert previews(table)[-1]['payload']['template']['origin'] == {'x': 11, 'y': 1}  # snapped to a grid intersection
    page.mouse.up()
    page.locator('.zone-result .out-of-range', has_text='Hors de portée').wait_for()
    assert len(calls['check']) == 1 and calls['check'][0]['spell'] == 'spell/fireball'
    assert zone_tone(page, pad) == ['zone invalid'] and validate.is_disabled()
    page.wait_for_timeout(500)
    assert len(calls['check']) == 1  # the same template is never checked twice

    # Back in range, the finger rests then lifts: one check, one idle frame, so the TV keeps the verdict (ZE-8).
    idle = len([c for c in previews(table) if c['payload']['state'] == 'idle'])
    drag(page, pad, [(5, 3), (4.6, 3.2), (4, 3)], release=False)
    page.get_by_text('Créatures touchées : Lyra, Gobelin').wait_for()
    # Jitter inside the same snapped point, then lift: the verdict stays, no new frame, no new check.
    frames = len(previews(table))
    page.mouse.move(*cell_point(page, pad, 4.1, 3.1), steps=2)
    page.mouse.up()
    page.wait_for_timeout(500)
    assert len([c for c in previews(table) if c['payload']['state'] == 'idle']) == idle + 1
    assert len(previews(table)) == frames and len(calls['check']) == 2
    # A new tap on the same point: same template, the verdict stays green and Valider enabled.
    page.mouse.move(*cell_point(page, pad, 4, 3))
    page.mouse.down(); page.mouse.up()
    page.wait_for_timeout(500)
    assert len(previews(table)) == frames and len(calls['check']) == 2
    assert len(calls['check']) == 2 and zone_tone(page, pad) == ['zone valid'] and validate.is_enabled()
    assert page.evaluate(f'''document.querySelector('{pad}').shadowRoot.querySelector('.token[data-id="{GOBLIN_ID}"]').classList.contains('touched')''')
    # Away and back to the same point in one quick slide, then lift: checked again, green again, Valider enabled.
    drag(page, pad, [(4, 3), (6, 3), (4, 3)])
    page.get_by_text('Créatures touchées : Lyra, Gobelin').wait_for()
    page.wait_for_timeout(500)
    assert len(calls['check']) == 3 and zone_tone(page, pad) == ['zone valid'] and validate.is_enabled()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot('zone-pad-390-green')
    validate.click()
    page.get_by_text('Envoyé au MJ').wait_for()
    sent = calls['submit'][-1]
    assert sent['spell'] == 'spell/fireball' and sent['template']['origin'] == {'x': 4, 'y': 3} and sent['operation_id']
    assert not table.errors, table.errors
    page.close()


def test_free_placement_on_a_map_without_grid(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    snapshot = state('combat', combat=COMBAT)
    snapshot['map'] = snapshot['map'] | {'grid': False}
    table = Table(page, 'player', ALICE, snapshot)
    calls = zones_api(page, snap=False)
    page.goto(f'{server}/sessions/{SESSION}')
    open_entry(page, 'Sorts et zones')  # YVE-552 : la zone d'effet est dans ☰ Sorts et zones
    page.get_by_role('button', name='Placer une zone').click()
    pad = '.zone-pad rpg-battlemap'
    page.get_by_text('Carte sans quadrillage : placement libre.').wait_for()
    page.get_by_text('Sphère de 20 pieds').wait_for()
    drag(page, pad, [(4.3, 3.3), (4.37, 3.41)])
    page.get_by_text('Créatures touchées').wait_for()
    origin = calls['check'][-1]['template']['origin']
    assert origin != {'x': round(origin['x']), 'y': round(origin['y'])} and abs(origin['x'] - 4.37) < .1
    assert page.evaluate(f"document.querySelector('{pad}').hasAttribute('gridless')")
    page.close()


def test_see_the_map_and_the_tv_draw_the_live_template_within_150_ms(server, browser):
    """ZE-1, ZE-4 : « Voir la carte » sur un téléphone et la télé dessinent l'image reçue en moins de 150 ms.

    Médiane de cinq images d'un gabarit qui glisse : une seule mesure échouait sur un pic de la machine partagée de GitHub.
    """
    frame = {'placement_id': '7a1d1c1e-0000-4000-8000-000000000001', 'actor_sub': 'user/bob', 'state': 'drag',
             'template': {'shape': 'cone', 'geometry': 'cone', 'width_ratio': 1, 'size_feet': 15, 'origin': {'x': 3, 'y': 3},
                          'direction': {'x': 1, 'y': 0}},
             'arrows': [{'start': {'x': 1.5, 'y': 1.5}, 'end': {'x': 5.5, 'y': 1.5}}]}

    def timed(page, table, host, payload, seq):
        page.evaluate('''host => { const map = document.querySelector(host);
            window.__drawn = null; window.__sent = performance.now();
            new MutationObserver((_, observer) => { window.__drawn = performance.now(); observer.disconnect(); })
              .observe(map.shadowRoot.querySelector('.zone-layer .zones'), {childList: true, subtree: true}); }''', host)
        table.push('zone.preview', payload, seq)
        page.wait_for_function('window.__drawn !== null')
        return page.evaluate('window.__drawn - window.__sent')

    def sliding(page, table, host):
        """Cinq images (4 à 8), le gabarit avance à chaque fois et finit sur `frame`."""
        delays = [timed(page, table, host, frame | {'template': frame['template'] | {'origin': {'x': 3 - (4 - i) * .25, 'y': 3}}}, 4 + i)
                  for i in range(5)]
        assert statistics.median(delays) < 150, delays

    phone = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(phone, 'player', ALICE, state('exploration'))
    zones_api(phone)
    phone.goto(f'{server}/sessions/{SESSION}')
    see_map(phone)
    host = '.map-screen rpg-battlemap'
    phone.locator(host).wait_for()
    assert phone.locator(host).get_attribute('readonly') is not None
    sliding(phone, table, host)
    shapes = phone.evaluate(f'''[...document.querySelector('{host}').shadowRoot.querySelectorAll('.zone-layer polygon.shape, .zone-layer line.arrow')].length''')
    assert shapes == 2
    # A checked frame turns the template green and highlights what players may see.
    table.push('zone.preview', frame | {'state': 'checked', 'in_range': True, 'touched': [GOBLIN_ID]}, 9)
    phone.wait_for_function(f'''document.querySelector('{host}').shadowRoot.querySelector('.token[data-id="{GOBLIN_ID}"]')?.classList.contains('touched')''')
    assert zone_tone(phone, host) == ['zone valid']
    table.shot('see-the-map-390')
    table.push('zone.preview', {'placement_id': frame['placement_id'], 'state': 'clear'}, 10)
    phone.wait_for_function(f"document.querySelector('{host}').shadowRoot.querySelectorAll('.zone-layer .zone').length === 0")
    phone.get_by_role('button', name='Fermer la carte').click()
    assert phone.locator(host).count() == 0
    assert not table.errors, table.errors
    phone.close()

    tv = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(tv, 'gm', GM, state('exploration'))
    tv.goto(f'{server}/sessions/{SESSION}/tv')
    host = '.tv-map rpg-battlemap'
    tv.locator(host).wait_for()
    sliding(tv, table, host)
    table.shot('tv-live-template')
    assert not table.errors, table.errors
    tv.close()


def test_gm_removes_a_creature_before_applying(server, browser):
    """ZE-10 : le MJ voit la liste, retire Lyra, ajoute personne d'autre ; seule la liste confirmée part à la table."""
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, state('combat', gm=True, combat=COMBAT))
    pending = {'id': 'zone/00000000-0000-4000-8000-0000000000a1', 'placement_id': 'p', 'status': 'pending', 'actor_sub': ALICE,
               'user': HERO_ID, 'spell': 'spell/fireball', 'label': 'fireball', 'template': {'shape': 'sphere'},
               'check': {'status': 'checked', 'touched': [HERO_ID, GOBLIN_ID], 'coverage_threshold': 0.4, 'in_range': True},
               'targets': None, 'outcome': None}
    applied = []

    def zones(route):
        if route.request.method == 'POST':
            applied.append((route.request.url, route.request.post_data_json))
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(pending | {'status': 'applied'}))
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': [] if applied else [pending]}))
    page.route('**/zones**', zones)
    page.goto(f'{server}/sessions/{SESSION}')
    panel = page.locator('.zones-panel')
    panel.get_by_text('fireball · Lyra').wait_for()
    assert panel.get_by_label('Lyra').is_checked() and panel.get_by_label('Gobelin').is_checked()
    assert not panel.get_by_label('Espion caché (ajout) · caché').is_checked()
    panel.get_by_label('Lyra').uncheck()
    table.shot('gm-zone-correction')
    panel.get_by_role('button', name='Appliquer l’effet').click()
    for _ in range(40):
        if applied:
            break
        page.wait_for_timeout(50)
    url, body = applied[0]
    assert url.endswith('/zones/00000000-0000-4000-8000-0000000000a1/apply')
    assert body['targets'] == [GOBLIN_ID] and body['expected_version'] == 5 and body['operation_id']
    assert not table.errors, table.errors
    page.close()


CLOUD = {'id': 'zone/00000000-0000-4000-8000-0000000000c1', 'placement_id': 'c', 'status': 'active', 'actor_sub': ALICE,
         'user': HERO_ID, 'spell': 'spell/stinking-cloud', 'label': 'Nuage puant',
         'template': {'shape': 'sphere', 'geometry': 'radius', 'size_feet': 10, 'origin': {'x': 6, 'y': 4}},
         'check': {'status': 'checked', 'touched': [], 'cells': [[5, 3], [6, 3], [5, 4], [6, 4]]}, 'targets': [], 'outcome': 'effects',
         'durable': {'visibility': 'public', 'triggers': ['turn_start'], 'once_per_turn': False, 'concentration': True,
                     'expires_at': 60, 'armed': True}}
TRAP = {'id': 'zone/00000000-0000-4000-8000-0000000000c2', 'placement_id': 't', 'status': 'active', 'actor_sub': GM,
        'user': None, 'spell': None, 'label': 'Piège à gaz',
        'template': {'shape': 'sphere', 'geometry': 'radius', 'size_feet': 5, 'origin': {'x': 9, 'y': 2}},
        'check': {'status': 'checked', 'touched': [], 'cells': [[8, 1], [9, 1], [8, 2], [9, 2]]}, 'targets': None, 'outcome': 'manual',
        'durable': {'visibility': 'hidden', 'triggers': ['enter'], 'once_per_turn': True, 'concentration': False, 'expires_at': None,
                    'armed': True, 'effect': {'save': {'ability': 'con', 'dc': 13}, 'condition': 'condition/poisoned'}}}


class Posted(list):
    """POST bodies sent to the zone routes, and every zone URL the page asked for."""
    def __init__(self):
        super().__init__()
        self.urls = []


def active_zones(page, items):
    """Scripted zone list: `items` is mutable, so a test can end or reveal a zone and push the matching event."""
    posted = Posted()

    def route(request_route):
        posted.urls.append(request_route.request.url)
        if request_route.request.method == 'POST':
            posted.append((request_route.request.url, request_route.request.post_data_json))
            return request_route.fulfill(status=200, content_type='application/json', body=json.dumps(items[0] if items else {}))
        from urllib.parse import parse_qs, urlparse
        status = (parse_qs(urlparse(request_route.request.url).query).get('status') or [None])[0]
        listed = [z for z in items if status is None or z['status'] == status]
        request_route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': listed}))
    page.route('**/zones**', route)
    page.route('**/party**', lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(WIZARD)))
    return posted


def test_lingering_zone_stays_on_the_tv_and_the_phone_and_disappears_when_it_ends(server, browser):
    """ZE-12, ZE-14 : le Nuage puant reste dessiné (couleur propre) sur la télé et « Voir la carte », puis disparaît."""
    tv = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(tv, 'gm', GM, state('exploration'))
    items = [CLOUD]
    calls = active_zones(tv, items)
    tv.goto(f'{server}/sessions/{SESSION}/tv')
    host = '.tv-map rpg-battlemap'
    tv.locator(host).wait_for()
    tv.wait_for_function(f"document.querySelector('{host}').shadowRoot.querySelectorAll('.zone-layer .zone.lingering').length === 1")
    assert zone_tone(tv, host) == ['zone lingering']
    assert all('view=tv' in url for url in calls.urls)  # the TV asks the public view, even under the GM's login
    cells = tv.evaluate(f"document.querySelector('{host}').shadowRoot.querySelectorAll('.zone-layer .lingering .cell').length")
    assert cells == 4
    table.shot('tv-lingering-zone')
    items.clear()
    table.push('zone.ended', CLOUD | {'status': 'ended', 'durable': CLOUD['durable'] | {'end_reason': 'concentration'}}, 4)
    tv.wait_for_function(f"document.querySelector('{host}').shadowRoot.querySelectorAll('.zone-layer .zone').length === 0")
    assert not table.errors, table.errors
    tv.close()

    phone = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(phone, 'player', ALICE, state('combat', combat=COMBAT))
    items = [CLOUD]
    posted = active_zones(phone, items)
    phone.goto(f'{server}/sessions/{SESSION}')
    open_entry(phone, 'Sorts et zones')  # YVE-552 : les zones actives sont dans ☰ Sorts et zones
    panel = phone.locator('.zones-panel', has_text='Zones sur la carte')
    panel.get_by_text('Nuage puant · Lyra').wait_for()
    assert 'Finit si la concentration est rompue' in panel.inner_text()
    assert panel.get_by_role('button', name='Déplacer').count() == 0  # the rules do not let this cloud move
    back_to_story(phone)
    see_map(phone)
    host = '.map-screen rpg-battlemap'
    phone.wait_for_function(f"document.querySelector('{host}').shadowRoot.querySelectorAll('.zone-layer .zone.lingering').length === 1")
    table.shot('see-the-map-390-lingering')
    phone.get_by_role('button', name='Fermer la carte').click()
    open_entry(phone, 'Sorts et zones')
    panel.get_by_role('button', name='Mettre fin').click()
    for _ in range(40):
        if posted:
            break
        phone.wait_for_timeout(50)
    assert posted[0][0].endswith('/zones/00000000-0000-4000-8000-0000000000c1/end') and posted[0][1]['operation_id']
    assert phone.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not table.errors, table.errors
    phone.close()


def test_gm_sees_the_hidden_trap_and_marks_it_discovered(server, browser):
    """ZE-16, ZE-17 : le MJ voit le piège caché (pointillés), le déclare découvert ; il pose un piège depuis le pavé."""
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, state('combat', gm=True, combat=COMBAT))
    posted = active_zones(page, [CLOUD, TRAP])
    page.goto(f'{server}/sessions/{SESSION}')
    panel = page.locator('.zones-panel', has_text='Zones sur la carte')
    panel.get_by_text('Piège à gaz · cachée').wait_for()
    host = '.map-panel rpg-battlemap'
    page.wait_for_function(f"document.querySelector('{host}').shadowRoot.querySelectorAll('.zone-layer .zone.lingering').length === 2")
    assert sorted(zone_tone(page, host)) == ['zone lingering', 'zone lingering secret']
    page.locator(host).scroll_into_view_if_needed()
    table.shot('gm-hidden-trap')
    panel.locator('article', has_text='Piège à gaz').get_by_role('button', name='Découverte').click()
    for _ in range(40):
        if posted:
            break
        page.wait_for_timeout(50)
    url, body = posted[0]
    assert url.endswith('/zones/00000000-0000-4000-8000-0000000000c2/reveal') and body['reason'] == 'discovered'

    # The pad: a hidden lingering zone with its own effect; its frames are marked hidden (GM screens only).
    calls = zones_api(page)
    page.get_by_role('button', name='Placer une zone').click()
    page.get_by_role('combobox', name='Zone').select_option('free')
    page.get_by_label('Zone cachée : vous seul la voyez jusqu’à sa découverte').check()
    page.get_by_label('Zone qui reste sur la carte (piège, zone durable)').check()
    effect = page.locator('.zone-pad .zone-effect')
    effect.get_by_label('Nom').fill('Piège à gaz')
    effect.get_by_label('Sauvegarde').select_option('con')
    pad = '.zone-pad rpg-battlemap'
    page.locator(pad).scroll_into_view_if_needed()
    drag(page, pad, [(4, 3), (4.2, 3.1), (4, 3)])
    page.locator('.zone-result').get_by_text('Créatures touchées').wait_for()
    # Ticking « Zone cachée » first clears the template already shown; every frame after it is hidden.
    assert all(c['payload'].get('hidden') is True for c in previews(table) if c['payload']['state'] != 'clear')
    check = calls['check'][-1]
    assert check['hidden'] is True and check['effect'] == {'triggers': ['enter'], 'single_use': True,
        'save': {'ability': 'con', 'dc': 13, 'on_success': 'none'}, 'condition': 'condition/poisoned'}
    assert check['label'] == 'Piège à gaz'
    page.get_by_role('button', name='Valider').click()
    assert calls['submit'][-1]['hidden'] is True
    assert not table.errors, table.errors
    page.close()
