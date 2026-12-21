"""Carte du monde, lot 1 (MO-1 à MO-4, MO-16) : la mappemonde sur la télé, le téléphone du joueur (390 px) et la tablette du
MJ, en français et en anglais ; clic sur une région, fil d'Ariane, retour au monde ; passage en moins d'une seconde, sans écran
de chargement, la carte suivante préparée à l'avance ; univers sans carte : la liste des lieux connus.
Même table scriptée que test_modes_browser.py ; le filtrage serveur (rien d'inconnu relayé) est dans test_world_map.py."""
import json
import time

import pytest

from tests.test_modes_browser import GM, ALICE, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)
from tests.test_exploration_browser import painted_png

pytest.importorskip('playwright.sync_api')

MONDE = {'id': 'map/monde', 'name': 'Le monde', 'level': 'world', 'world': True, 'width': 1600, 'height': 1000, 'sha256': 'a' * 64,
         'revision': 1, 'parent': None, 'places': [{'x': 0.62, 'y': 0.3, 'name': 'Port-Brume', 'state': 'known'}],
         'areas': [{'id': 'area/val', 'c': [0.1, 0.2, 0.4, 0.2, 0.4, 0.6, 0.1, 0.6], 'name': 'Val de Brume', 'state': 'known',
                    'map_id': 'map/val'},
                   {'id': 'area/loin', 'x': 0.85, 'y': 0.75, 'name': 'Terres de l’est', 'state': 'heard', 'approximate': True,
                    'map_id': None}]}
VAL = {'id': 'map/val', 'name': 'Val de Brume', 'level': 'region', 'world': False, 'width': 1200, 'height': 800, 'sha256': 'b' * 64,
       'revision': 1, 'parent': {'map_id': 'map/monde', 'area_id': 'area/val'},
       'places': [{'x': 0.5, 'y': 0.5, 'name': 'Auberge du Gué', 'state': 'visited'}], 'areas': []}
EN_VAL = VAL | {'name': 'Mist Valley'}
EN_MONDE = MONDE | {'name': 'The world', 'places': [MONDE['places'][0] | {'name': 'Mistport'}],
                    'areas': [MONDE['areas'][0] | {'name': 'Mist Valley'}, MONDE['areas'][1] | {'name': 'Eastern lands'}]}


def world_state(mode='exploration', *, world_map='world', gm=False, **extra):
    value = state(mode, gm=gm, version=6)
    value['map'] |= {'world_map': world_map} if world_map else {}
    return value | extra


class Atlas:
    """Routes `world-map` scriptées : ce que le serveur renverrait à l'audience, et les adresses demandées dans l'ordre."""

    def __init__(self, page, items, world='map/monde', image_delay=0):
        self.requests, self.items, self.world, self.delay = [], items, world, image_delay
        self.image = painted_png()
        page.route('**/world-map?**', self.listing)
        page.route('**/world-map/*/image*', self.picture)

    def listing(self, route):
        self.requests.append(route.request.url)
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': self.items, 'world': self.world}))

    def picture(self, route):
        self.requests.append(route.request.url)
        if self.delay:
            time.sleep(self.delay)
        route.fulfill(status=200, content_type='image/png', body=self.image)


def shown(page):
    return page.locator('.world-map[data-map]').get_attribute('data-map')


def test_tv_shows_the_world_map_and_follows_the_gm(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    atlas = Atlas(page, [MONDE, VAL])
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    table.push('state.updated', {'state': world_state(), 'version': 6}, 4)
    page.locator('.tv-world .world-map[data-map="map/monde"] img').wait_for()
    # La télé demande la vue publique, et l'image réduite pour l'écran.
    assert all('view=tv' in url for url in atlas.requests), atlas.requests
    assert page.locator('.world-map .area-label', has_text='Val de Brume').is_visible()
    assert page.locator('.world-map .world-place b', has_text='Port-Brume').is_visible()
    assert page.locator('.world-map .area-label', has_text='Terres de l’est').is_visible()
    assert page.locator('rpg-battlemap').count() == 0
    crumbs = page.locator('nav.breadcrumb')
    assert [i.inner_text() for i in crumbs.locator('li').all()] == ['Le monde'] and crumbs.locator('button').count() == 0
    table.shot('tv-world-map')
    # Le MJ ouvre la région : la télé suit, fil d'Ariane à jour, sans clic ni écran de chargement.
    table.push('state.updated', {'state': world_state(world_map='map/val'), 'version': 7}, 5)
    page.locator('.world-map[data-map="map/val"] img').wait_for()
    assert [i.inner_text() for i in crumbs.locator('li').all()] == ['Le monde', 'Val de Brume']
    assert page.locator('.world-map[aria-busy]').count() == 0
    assert not table.errors, table.errors


def test_player_phone_opens_a_region_in_under_a_second_and_comes_back(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, world_state())
    atlas = Atlas(page, [MONDE, VAL])
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Voir la carte').first.click()
    page.locator('.world-map[data-map="map/monde"] img').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert all('size=1024' in url for url in atlas.requests if '/image' in url), atlas.requests
    # La région voisine est préparée à l'avance : son image est déjà demandée avant tout clic.
    page.wait_for_function('true')
    for _ in range(40):
        if any('/world-map/val/image' in url for url in atlas.requests):
            break
        page.wait_for_timeout(50)
    assert any('/world-map/val/image' in url for url in atlas.requests)
    area = page.get_by_role('button', name='Ouvrir la carte : Val de Brume')
    # Les terres seulement entendues ne s'ouvrent pas.
    assert page.get_by_role('button', name='Ouvrir la carte : Terres de l’est').count() == 0
    started = time.monotonic()
    area.click()
    page.locator('.world-map[data-map="map/val"]').wait_for()
    page.locator('.world-place b', has_text='Auberge du Gué').wait_for()
    assert time.monotonic() - started < 1
    assert page.locator('.world-map[aria-busy]').count() == 0
    assert [i.inner_text() for i in page.locator('nav.breadcrumb li').all()] == ['Le monde', 'Val de Brume']
    assert page.locator('nav.breadcrumb [aria-current="location"]').inner_text() == 'Val de Brume'
    table.shot('player-world-region-390')
    page.get_by_role('button', name='Retour au monde').click()
    page.locator('.world-map[data-map="map/monde"]').wait_for()
    assert shown(page) == 'map/monde'
    # Le MJ rend la main au plateau : la carte du monde disparaît de l'écran du joueur.
    table.push('state.updated', {'state': world_state(world_map=None), 'version': 7}, 5)
    page.locator('rpg-battlemap').wait_for()
    assert page.locator('.world-map').count() == 0
    assert not table.errors, table.errors


def test_the_gm_opens_a_region_for_the_whole_table(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, world_state(gm=True))
    Atlas(page, [MONDE | {'areas': MONDE['areas'] + [{'id': 'area/secret', 'c': [0.6, 0.6, 0.9, 0.6, 0.9, 0.9], 'name': 'Marais interdit',
                                                      'state': 'secret', 'map_id': None, 'location_id': 'location/marais', 'known': False}]}, VAL])
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.world-map[data-map="map/monde"] img').wait_for()
    # Le MJ voit tout, la terre secrète comprise (en violet, réservée au MJ).
    assert page.locator('.area-label', has_text='Marais interdit').is_visible()
    page.get_by_role('button', name='Ouvrir la carte : Val de Brume').click()
    sent = table.command('map.update')['payload']['map']
    assert sent['world_map'] == 'map/val' and sent['kind'] == 'region' and sent['path'] == ['Le monde', 'Val de Brume']
    # Même carte pour tous : le MJ suit l'état partagé, pas un choix local.
    table.push('state.updated', {'state': world_state(world_map='map/val', gm=True), 'version': 7}, 4)
    page.locator('.world-map[data-map="map/val"]').wait_for()
    page.get_by_role('button', name='Revenir au plateau').click()
    for _ in range(50):
        updates = [c for c in table.sent if c['type'] == 'map.update']
        if len(updates) == 2:
            break
        page.wait_for_timeout(50)
    assert len(updates) == 2 and 'world_map' not in updates[-1]['payload']['map']
    assert not table.errors, table.errors


def test_english_screens(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, world_state())
    Atlas(page, [EN_MONDE, EN_VAL])
    page.goto(f'{server}/sessions/{SESSION}?lang=en')
    page.get_by_role('button', name='Voir la carte').first.click()
    page.locator('.world-map[data-map="map/monde"] img').wait_for()
    assert page.locator('nav.breadcrumb').get_attribute('aria-label') == 'Breadcrumb'
    page.get_by_role('button', name='Open the map: Mist Valley').click()
    page.locator('.world-map[data-map="map/val"]').wait_for()
    page.get_by_role('button', name='Back to the world').click()
    page.locator('.world-map[data-map="map/monde"]').wait_for()
    assert page.locator('.world-place b', has_text='Mistport').is_visible()
    assert not table.errors, table.errors


def test_a_universe_without_map_lists_the_known_places(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    Atlas(page, [], world=None)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    value = world_state()
    value['elements'] = value['elements'] + [
        {'id': 'element/00000000-0000-4000-8000-0000000000e3', 'kind': 'place', 'label': {'fr': 'Le moulin'}, 'detail': '', 'x': 9,
         'y': 2, 'visibility': 'public'}]
    table.push('state.updated', {'state': value, 'version': 6}, 4)
    page.locator('.known-places li', has_text='Le moulin').wait_for()
    assert page.locator('.world-stage').count() == 0 and page.locator('.known-places li').count() == 1
    assert not table.errors, table.errors


# ---------------------------------------------------------------- voyages (lot 2, MO-6 à MO-8)

ROUTE = 'route/' + '0' * 8 + '-0000-4000-8000-' + '0' * 12


class Trip:
    """Route `travel` scriptée : la vue du voyage renvoyée à l'écran, et les commandes envoyées."""

    def __init__(self, page, view):
        self.view, self.sent = view, []
        page.route('**/travel', self.handle)

    def handle(self, route):
        if route.request.method == 'POST':
            self.sent.append(route.request.post_data_json)
        route.fulfill(status=200, content_type='application/json', body=json.dumps(self.view))


def travel_view(**extra):
    return {'map_id': 'map/monde', 'position': [0.2, 0.4], 'trail': [[0.1, 0.4], [0.2, 0.4]], 'scales': {}, 'route': None,
            'revision': 3} | extra


def test_player_sees_the_golden_pin_and_trail_and_proposes_a_route(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, world_state())
    Atlas(page, [MONDE, VAL])
    trip = Trip(page, travel_view())
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Voir la carte').first.click()
    page.locator('.world-map[data-map="map/monde"] img').wait_for()
    pin = page.locator('.world-party-pin')
    pin.wait_for()
    assert pin.get_attribute('style') == 'left: 20%; top: 40%;'
    assert page.locator('.travel-trail').get_attribute('points') == '0.1,0.4 0.2,0.4'
    # Le joueur trace : un clic près de Port-Brume vise le lieu ; la carte n'a pas d'échelle, il donne la distance.
    page.get_by_role('button', name='Tracer un itinéraire').click()
    stage = page.locator('.world-stage').bounding_box()
    page.mouse.click(stage['x'] + stage['width'] * 0.615, stage['y'] + stage['height'] * 0.305)
    assert page.locator('.travel-draft').get_attribute('points') == '0.2,0.4 0.62,0.3'
    page.get_by_label('Distance (miles)').fill('72')
    page.get_by_role('button', name='Proposer', exact=True).click()
    for _ in range(40):
        if trip.sent:
            break
        page.wait_for_timeout(50)
    [sent] = trip.sent
    assert {k: v for k, v in sent.items() if k != 'operation_id'} == {
        'action': 'propose', 'map_id': 'map/monde', 'waypoints': [{'x': 0.62, 'y': 0.3}], 'pace': 'normal', 'road': False,
        'mounted': False, 'lang': 'fr', 'distance_miles': 72}
    route = {'id': ROUTE, 'status': 'proposed', 'by': 'player', 'map_id': 'map/monde', 'points': [[0.2, 0.4], [0.62, 0.3]],
             'pace': 'normal', 'terrain': None, 'road': False, 'mounted': False, 'distance_miles': 72,
             'estimate': {'days': 3, 'seconds': 86400, 'elapsed_seconds': 201600}, 'referral': None, 'days': 3, 'day': 0}
    table.push('travel.updated', travel_view(route=route, revision=4), 5)
    page.get_by_role('status').filter(has_text='Itinéraire proposé par un joueur').wait_for()
    assert page.get_by_text('72 miles · 3 jours').is_visible()
    # Un joueur ne valide jamais : aucun bouton de décision chez lui.
    assert page.get_by_role('button', name='Valider').count() == 0
    table.shot('travel-player-proposed')
    # Refusé par le MJ : le tracé disparaît, la raison reste à l'écran.
    table.push('travel.updated', travel_view(decision={'route_id': ROUTE, 'status': 'refused', 'reason': 'Le pont est tombé.'},
                                             revision=5), 6)
    page.get_by_role('status').filter(has_text='Itinéraire refusé par le MJ. Le pont est tombé.').wait_for()
    assert page.locator('.travel-route').count() == 0
    assert not table.errors, table.errors


def test_gm_validates_then_moves_the_party_one_day(server, browser):
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    route = {'id': ROUTE, 'status': 'proposed', 'by': 'player', 'map_id': 'map/monde', 'points': [[0.2, 0.4], [0.62, 0.3]],
             'pace': 'normal', 'terrain': None, 'road': False, 'mounted': False, 'distance_miles': 72,
             'estimate': {'days': 3, 'seconds': 86400, 'elapsed_seconds': 201600}, 'referral': None, 'days': 3, 'day': 0}
    table = Table(page, 'gm', GM, world_state(gm=True))
    Atlas(page, [EN_MONDE, EN_VAL])
    trip = Trip(page, travel_view(route=route))
    page.goto(f'{server}/sessions/{SESSION}?lang=en')
    page.locator('.world-map[data-map="map/monde"]').wait_for()
    page.get_by_role('status').filter(has_text='Route proposed by a player').wait_for()
    page.get_by_role('button', name='Validate').click()
    for _ in range(40):
        if trip.sent:
            break
        page.wait_for_timeout(50)
    assert trip.sent[-1]['action'] == 'validate' and trip.sent[-1]['route_id'] == ROUTE
    table.push('travel.updated', travel_view(route=route | {'status': 'validated'}, revision=4), 5)
    page.get_by_role('button', name='Next day').click()
    for _ in range(40):
        if len(trip.sent) > 1:
            break
        page.wait_for_timeout(50)
    assert trip.sent[-1]['action'] == 'advance' and trip.sent[-1]['lang'] == 'en'
    moved = travel_view(position=[0.34, 0.37], trail=[[0.1, 0.4], [0.2, 0.4], [0.34, 0.37]],
                        route=route | {'status': 'validated', 'day': 1}, revision=5)
    table.push('travel.updated', moved, 6)
    page.get_by_text('On the road: day 1 of 3').wait_for()
    assert page.locator('.world-party-pin').get_attribute('style') == 'left: 34%; top: 37%;'
    assert page.locator('.travel-route').count() == 1
    table.shot('travel-gm-on-the-road')
    assert not table.errors, table.errors


def test_gm_stops_the_journey_for_an_encounter_then_resumes_and_the_player_sees_only_the_halt(server, browser):
    """Lot 3 (MO-10, MO-11) : le MJ arrête le voyage à midi du 2e jour pour la rencontre tirée, puis le reprend ; le
    téléphone du joueur montre l'arrêt et la phrase du MJ, jamais la rencontre."""
    route = {'id': ROUTE, 'status': 'validated', 'by': 'player', 'map_id': 'map/monde', 'points': [[0.2, 0.4], [0.62, 0.3]],
             'pace': 'normal', 'terrain': None, 'road': False, 'mounted': False, 'distance_miles': 72,
             'estimate': {'days': 3, 'seconds': 86400, 'elapsed_seconds': 201600}, 'referral': None, 'days': 3, 'day': 1}
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, world_state(gm=True))
    Atlas(page, [MONDE, VAL])
    trip = Trip(page, travel_view(route=route))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('En route : jour 1 sur 3').wait_for()
    page.get_by_label('Rencontre (MJ seul)').fill('Brigands au gué')
    page.get_by_label('Phrase aux joueurs (facultative)').fill('Des silhouettes au gué…')
    page.get_by_role('button', name='Rencontre en route', exact=True).click()
    for _ in range(40):
        if trip.sent:
            break
        page.wait_for_timeout(50)
    assert {k: v for k, v in trip.sent[-1].items() if k != 'operation_id'} == {
        'action': 'halt', 'route_id': ROUTE, 'at': 0.5, 'label': 'Brigands au gué', 'reason': 'Des silhouettes au gué…',
        'lang': 'fr'}
    halted = route | {'status': 'halted', 'halt_reason': 'Des silhouettes au gué…'}
    table.push('travel.updated', travel_view(route=halted | {'encounter': {'source': 'gm', 'label': 'Brigands au gué', 'day': 2,
                                                                           'at': 0.5}}, revision=4), 5)
    page.get_by_role('status').filter(has_text='Voyage arrêté : rencontre au jour 2 Des silhouettes au gué…').wait_for()
    assert page.get_by_text('MJ seul : Brigands au gué').is_visible()
    assert page.get_by_role('button', name='Jour suivant').count() == 0
    table.shot('travel-gm-encounter')
    page.get_by_role('button', name='Reprendre le voyage').click()
    for _ in range(40):
        if len(trip.sent) > 1:
            break
        page.wait_for_timeout(50)
    assert trip.sent[-1]['action'] == 'resume' and trip.sent[-1]['route_id'] == ROUTE
    assert not table.errors, table.errors

    phone = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    player = Table(phone, 'player', ALICE, world_state())
    Atlas(phone, [MONDE, VAL])
    Trip(phone, travel_view(route=halted))
    phone.goto(f'{server}/sessions/{SESSION}')
    phone.get_by_role('button', name='Voir la carte').first.click()
    phone.get_by_role('status').filter(has_text='Voyage arrêté : rencontre au jour 2').wait_for()
    assert phone.get_by_text('Des silhouettes au gué…').is_visible()
    assert phone.get_by_role('button', name='Reprendre le voyage').count() == 0 and 'Brigands' not in phone.content()
    player.shot('travel-player-encounter')
    assert not player.errors, player.errors


# ---- Lot 4 (MO-9, MO-12 à MO-15) : lieux entendus, gestes du MJ, épingles du joueur ----

RUINES = {'x': 0.3, 'y': 0.8, 'name': 'Ruines de Karr', 'state': 'heard', 'approximate': True}


class Notebook:
    """Carnet relayé par la table, scripté : épingles déjà posées et notes écrites depuis la carte."""

    def __init__(self, page, mine=(), group=()):
        self.posted, self.reads, self.mine, self.group = [], [], list(mine), list(group)
        page.route('**/notebook?**', self.listing)
        page.route('**/notebook', self.write)

    def listing(self, route):
        self.reads.append(route.request.url)
        items = self.group if 'scope=group' in route.request.url else self.mine
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': items, 'total': len(items)}))

    def write(self, route):
        body = route.request.post_data_json
        self.posted.append(body)
        entry = {'id': f'notebook-entry/00000000-0000-4000-8000-00000000000{len(self.posted)}', 'kind': 'place',
                 'title': body['title'], 'content': body['content'], 'visibility': body['visibility'], 'mine': True, 'pin': body['pin']}
        self.mine.append(entry)
        route.fulfill(status=201, content_type='application/json', body=json.dumps(entry))


def test_a_player_pins_a_rumour_private_by_default_then_shared(server, browser):
    """MO-13 : « Ruines de Karr », entendues, floues et nommées ; MO-14, MO-15 : « Rumeur de dragon » épinglée entre au
    carnet du joueur en privé ; la suivante, partagée, va au groupe. Les épingles du groupe sont aussi montrées."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, world_state())
    Atlas(page, [MONDE | {'places': MONDE['places'] + [RUINES]}, VAL])
    book = Notebook(page, group=[{'id': 'notebook-entry/00000000-0000-4000-8000-0000000000aa', 'kind': 'place', 'title': 'Camp de Bram',
                                  'content': '', 'visibility': 'group', 'mine': False, 'pin': {'map': 'codex:map/monde', 'x': 0.5, 'y': 0.5}}])
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Voir la carte').first.click()
    page.locator('.world-map[data-map="map/monde"] img').wait_for()
    heard = page.locator('.world-place.state-heard')
    assert heard.inner_text().strip().endswith('Ruines de Karr') and 'approximate' in heard.get_attribute('class')
    page.locator('.world-pin.pin-group', has_text='Camp de Bram').wait_for()
    assert all('map=codex%3Amap%2Fmonde' in url and 'kind=place' in url for url in book.reads), book.reads
    page.get_by_role('button', name='📍 Épingler').click()
    stage = page.locator('.world-stage').bounding_box()
    page.mouse.click(stage['x'] + stage['width'] * 0.75, stage['y'] + stage['height'] * 0.25)
    page.get_by_label('Titre de l’épingle').fill('Rumeur de dragon')
    page.get_by_label('Note').fill('Vers les pics')
    page.get_by_role('button', name='Poser l’épingle').click()
    page.locator('.world-pin.pin-private', has_text='Rumeur de dragon').wait_for()
    sent = book.posted[-1]
    assert sent['kind'] == 'place' and sent['visibility'] == 'private' and sent['pin']['map'] == 'codex:map/monde'
    assert abs(sent['pin']['x'] - 0.75) < 0.02 and abs(sent['pin']['y'] - 0.25) < 0.02
    table.shot('player-world-pin-390')
    page.get_by_role('button', name='📍 Épingler').click()
    page.mouse.click(stage['x'] + stage['width'] * 0.2, stage['y'] + stage['height'] * 0.3)
    page.get_by_label('Titre de l’épingle').fill('Gué sûr')
    page.get_by_label('Partager avec le groupe').check()
    page.get_by_role('button', name='Poser l’épingle').click()
    page.locator('.world-pin.pin-group', has_text='Gué sûr').wait_for()
    assert book.posted[-1]['visibility'] == 'group'
    assert len({p['operation_id'] for p in book.posted}) == 2
    # Une épingle partagée par un autre joueur apparaît au signal de la table, sans recharger.
    book.group.append({'id': 'notebook-entry/00000000-0000-4000-8000-0000000000bb', 'kind': 'place', 'title': 'Tour de guet',
                       'content': '', 'visibility': 'group', 'mine': False, 'pin': {'map': 'codex:map/monde', 'x': 0.1, 'y': 0.9}})
    table.push('world_map.changed', {}, 5)
    page.locator('.world-pin.pin-group', has_text='Tour de guet').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not table.errors, table.errors


def test_the_gm_notes_a_place_heard_then_visited_and_the_screens_reread(server, browser):
    """MO-12 : le MJ note un lieu entendu, puis visité ; le signal `world_map.changed` fait relire la carte."""
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, world_state(gm=True))
    secret = {'x': 0.3, 'y': 0.8, 'name': 'Ruines de Karr', 'state': 'secret', 'location_id': 'location/ruines', 'known': False}
    nord = {'id': 'area/nord', 'c': [0.6, 0.1, 0.9, 0.1, 0.9, 0.3], 'name': 'Le Nord', 'state': 'secret', 'map_id': None,
            'location_id': 'location/nord', 'known': False}
    atlas = Atlas(page, [MONDE | {'places': [MONDE['places'][0] | {'location_id': 'location/port', 'known': True}, secret],
                                  'areas': MONDE['areas'] + [nord]}, VAL])
    notes = []

    def knowledge(route):
        notes.append((route.request.method, route.request.url.split('/world-map/')[1], route.request.post_data_json))
        if 'places/nord' in route.request.url:  # lieu réservé au MJ dans le codex
            return route.fulfill(status=422, content_type='application/json', body=json.dumps({'error': {'code': 'validation_error'}}))
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'location_id': 'location/ruines', 'state': 'heard'}))
    page.route('**/world-map/places/*', knowledge)
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.world-map[data-map="map/monde"] img').wait_for()
    page.locator('.place-knowledge summary').click()
    row = page.locator('.place-knowledge li[data-place="location/ruines"]')
    assert 'Inconnu' in row.inner_text()
    # Un lieu connu de tous au départ ne se note pas.
    assert page.locator('.place-knowledge li[data-place="location/port"] button').count() == 0
    before = len([u for u in atlas.requests if '/image' not in u])
    row.get_by_role('button', name='Entendu').click()
    for _ in range(40):
        if notes and len([u for u in atlas.requests if '/image' not in u]) > before:
            break
        page.wait_for_timeout(50)
    assert notes[-1] == ('PUT', 'places/ruines', {'state': 'heard'})
    assert len([u for u in atlas.requests if '/image' not in u]) > before
    # Le signal de la table (MJ IA, autre écran) fait aussi relire la carte.
    before = len([u for u in atlas.requests if '/image' not in u])
    table.push('world_map.changed', {}, 5)
    for _ in range(40):
        if len([u for u in atlas.requests if '/image' not in u]) > before:
            break
        page.wait_for_timeout(50)
    assert len([u for u in atlas.requests if '/image' not in u]) > before
    row.get_by_role('button', name='Visité').click()
    for _ in range(40):
        if len(notes) == 2:
            break
        page.wait_for_timeout(50)
    assert notes[-1][2] == {'state': 'visited'}
    # Une région qui représente un lieu se note aussi ; un refus définitif est dit tel quel, sans « Réessayez ».
    page.locator('.place-knowledge li[data-place="location/nord"]').get_by_role('button', name='Visité').click()
    page.locator('.place-knowledge [role="alert"]', has_text='réservé au MJ').wait_for()
    assert page.locator('.pin-tools').count() == 0  # le MJ n'épingle pas : ses notes sont les lieux du codex
    assert not table.errors, table.errors


def test_the_tv_has_neither_pins_nor_gm_gestures(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    Atlas(page, [MONDE | {'places': MONDE['places'] + [RUINES]}, VAL])
    book = Notebook(page)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    table.push('state.updated', {'state': world_state(), 'version': 6}, 4)
    page.locator('.tv-world .world-map[data-map="map/monde"] img').wait_for()
    assert page.locator('.world-place.state-heard', has_text='Ruines de Karr').is_visible()
    assert page.locator('.pin-tools, .place-knowledge, .world-pin').count() == 0 and book.reads == []
    assert not table.errors, table.errors


def test_english_pin_and_gm_texts(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, world_state())
    Atlas(page, [EN_MONDE | {'places': EN_MONDE['places'] + [RUINES | {'name': 'Karr ruins'}]}, EN_VAL])
    Notebook(page)
    page.goto(f'{server}/sessions/{SESSION}?lang=en')
    page.get_by_role('button', name='Voir la carte').first.click()
    page.locator('.world-map[data-map="map/monde"] img').wait_for()
    page.get_by_role('button', name='📍 Pin').click()
    page.locator('.pin-tools', has_text='Tap the map to drop the pin').wait_for()
    assert page.locator('.world-place.state-heard').get_attribute('title') == 'Heard of'
    assert not table.errors, table.errors
