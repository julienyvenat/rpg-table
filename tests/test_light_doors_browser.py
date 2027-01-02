"""Browser path of lights and doors (CDC Murs, portes, vision et éclairage, lots 4 and 5, §13): player, TV and GM.

Every snapshot is the one the real store projects for that screen: Lyra (Alice) carries a torch underground, next to a
door; a secret door further down is unknown to the players. The player opens the door in one click, picks it when it
is locked, switches her torch; the TV draws the doors it knows of; the GM sets the ambiance, the doors and the lights.
"""
import json
from uuid import uuid4

import pytest

from tests.test_modes_browser import open_tool, see_map, ALICE, GM, HERO, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)
from tests.test_vision_browser import BRAM, BOB, piece

WALLS = [{'id': 'east', 'kind': 'wall', 'c': [8 / 12, 0, 8 / 12, 3 / 8]},
         {'id': 'gate', 'kind': 'door', 'c': [8 / 12, 3 / 8, 8 / 12, 5 / 8], 'dc': 17},
         {'id': 'south', 'kind': 'wall', 'c': [8 / 12, 5 / 8, 8 / 12, 7 / 8]},
         {'id': 'cellar', 'kind': 'door', 'c': [8 / 12, 7 / 8, 8 / 12, 1], 'secret': True, 'dc': 15}]
LIGHTS = [{'id': 'brazier', 'x': .9, 'y': .1, 'bright': 5, 'dim': 10, 'color': None, 'on': True}]


@pytest.fixture(scope='module')
def views(tmp_path_factory):
    from rpg_table.battlemap import Versioned
    from rpg_table.state import State
    from rpg_table.store import Store
    store = Store('sqlite:///' + str(tmp_path_factory.mktemp('light') / 'table.sqlite'))
    campaign = 'campaign/' + str(uuid4())
    store.create(SESSION, campaign)
    table = {k: v for k, v in state('exploration').items() if k in State.model_fields}
    table['tokens'] = [
        piece(1, HERO, 'Lyra', 7, 3, light={'bright': 20, 'dim': 40, 'on': True}), piece(2, BRAM, 'Bram', 10, 0),
        piece(3, 'codex:npc/goblin', 'Gobelin', 5, 3, identified=True),
        piece(4, 'codex:npc/orc', 'Orque', 10, 4, identified=True)]
    table['fog'] = {'enabled': False, 'revealed': [], 'hidden': []}
    owners = {HERO: ALICE, BRAM: BOB}
    steps = (None, lambda db, room, row, current: store.write_walls(db, campaign, current, WALLS),
             lambda db, room, row, current: store.write_lights(db, campaign, current, lights=LIGHTS, ambiance='underground'))
    for version, finish in enumerate(steps, start=1):
        store.update_state(SESSION, campaign, 'gm', Versioned(operation_id=uuid4(), expected_version=version), owners,
                           transform=lambda _: State.model_validate(table), finish=finish, action='test')
    return {who: store.snapshot(SESSION, campaign, role=role, subject=subject, drawing=True)
            for who, role, subject in (('alice', 'player', ALICE), ('tv', 'player', None), ('gm', 'gm', GM))} | {
        'walls': store.walls_view(SESSION, campaign)}


def doors(page):
    page.wait_for_function("document.querySelector('rpg-battlemap')?.shadowRoot.querySelectorAll('.door-layer g').length > 0")
    return page.evaluate("""() => [...document.querySelector('rpg-battlemap').shadowRoot.querySelectorAll('.door-layer g')]
        .map(g => ({id: g.dataset.door, role: g.getAttribute('role'), label: g.getAttribute('aria-label')}))""")


def test_player_opens_a_door_in_one_click_picks_a_lock_and_switches_her_torch(server, browser, views):
    snapshot = views['alice']
    assert [d['id'] for d in snapshot['vision']['doors']] == ['gate'] and 'cellar' not in json.dumps(snapshot)
    assert snapshot['vision']['ambiance'] == 'underground' and 'dc' not in json.dumps(snapshot['vision'])
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, snapshot)
    posted, answers = [], [(409, {'error': {'code': 'door_locked'}}),
                           (200, {'operation_id': 'x', 'door': 'locked', 'success': False, 'roll': {'dice': [4], 'total': 7}}),
                           (200, {'operation_id': 'x', 'door': 'open', 'success': True, 'roll': {'dice': [18], 'total': 21}})]

    def door_use(route):
        posted.append(route.request.post_data_json)
        status, body = answers.pop(0)
        route.fulfill(status=status, content_type='application/json', body=json.dumps(body))
    page.route('**/doors/use', door_use)
    lights = []
    page.route('**/lights/toggle', lambda route: (lights.append(route.request.post_data_json),
                                                   route.fulfill(status=200, content_type='application/json', body='{}')))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Exploration').wait_for()
    see_map(page)
    assert doors(page) == [{'id': 'gate', 'role': 'button', 'label': 'Porte fermée : ouvrir'}]
    page.locator('rpg-battlemap').locator('g[data-door="gate"] line.hit').dispatch_event('click')
    page.get_by_role('dialog', name='Porte verrouillée').wait_for()
    page.get_by_role('button', name='Crocheter').click()
    page.get_by_text('Échec (dé 4, total 7) : la porte reste verrouillée.').wait_for()
    page.get_by_role('button', name='Forcer').click()
    page.get_by_text('La serrure cède : la porte s’ouvre.').wait_for()
    token = snapshot['tokens'][0]['id']
    assert [(p['wall_id'], p['token_id'], p.get('method')) for p in posted] == [('gate', token, None), ('gate', token, 'pick'),
                                                                               ('gate', token, 'force')]
    page.get_by_role('button', name='Éteindre ma lumière').click()
    page.wait_for_function('true')
    for _ in range(40):
        if lights:
            break
        page.wait_for_timeout(50)
    assert lights and lights[0]['token_id'] == token and lights[0]['on'] is False
    table.shot('portes-joueur-390')
    assert not table.errors, table.errors
    page.close()


def test_tv_draws_the_doors_the_party_knows_without_letting_anyone_click(server, browser, views):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, views['tv'])
    page.goto(f'{server}/sessions/{SESSION}/tv')
    assert doors(page) == [{'id': 'gate', 'role': 'img', 'label': 'Porte fermée'}]
    assert 'cellar' not in json.dumps(views['tv'])
    table.shot('portes-tele')
    assert not table.errors, table.errors
    page.close()


def test_gm_sets_the_ambiance_the_doors_and_the_lights(server, browser, views):
    assert views['gm']['vision']['ambiance'] == 'underground'
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, views['gm'])
    page.route('**/walls', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(views['walls'])))
    posted = []

    def record(route):
        posted.append((route.request.url.split('/')[-1], route.request.post_data_json))
        route.fulfill(status=200, content_type='application/json', body='{}')
    for path in ('**/ambiance', '**/doors', '**/lights/toggle'):
        page.route(path, record)
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Carte : brouillard, niveau, vision et zones')  # YVE-555 : la lumière et les portes sont dans ☰ Règles
    panel = page.locator('.vision-controls')
    panel.wait_for()
    assert 'DD 17' in panel.inner_text() and 'secrète' in panel.inner_text()
    panel.get_by_label('Ambiance').select_option('night')
    panel.get_by_label('État de la porte gate').select_option('locked')
    panel.get_by_role('button', name='Révéler').click()
    panel.get_by_role('checkbox').click()  # the server decides: the box follows the next version
    for _ in range(40):
        if len(posted) == 4:
            break
        page.wait_for_timeout(50)
    assert [(name, {k: v for k, v in body.items() if k not in ('operation_id', 'expected_version')}) for name, body in posted] == [
        ('ambiance', {'ambiance': 'night'}), ('doors', {'wall_id': 'gate', 'door': 'locked'}),
        ('doors', {'wall_id': 'cellar', 'discovered': True}), ('toggle', {'light_id': 'brazier', 'on': False})]
    table.shot('eclairage-mj')
    assert not table.errors, table.errors
    page.close()


@pytest.mark.parametrize('query,label', [('', 'torch (6 m / 12 m)'), ('?lang=en', 'torch (20 / 40 ft)')])
def test_yve568_light_radii_are_metres_on_a_french_screen_and_feet_on_an_english_one(server, browser, views, query, label):
    """YVE-568, critère 2 : une lumière de 20 / 40 pieds s'affiche « 6 m / 12 m » sur un écran français."""
    walls = views['walls'] | {'lights': [{'id': 'torch', 'x': .5, 'y': .5, 'bright': 20, 'dim': 40, 'color': None, 'on': True}]}
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, views['gm'])
    page.route('**/walls', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(walls)))
    page.goto(f'{server}/sessions/{SESSION}{query}')
    open_tool(page, 'Carte : brouillard, niveau, vision et zones')
    text = page.locator('.vision-controls fieldset').first.inner_text()
    assert label in ' '.join(text.split())
    assert not table.errors, table.errors
    page.close()
