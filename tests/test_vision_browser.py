"""Browser path of the vision (CDC Murs, portes, vision et éclairage, lot 3, §13): player, TV and GM screens.

The screens are scripted as in test_modes_browser, but every snapshot is the one the real store projects for that
screen on a map with walls: Lyra (Alice) stands left of a wall, Bram (Bob) right of it. The drawing of the clouds and
of the explored areas is lot 7 (with the DA lot 4); here each screen shows exactly the creatures its audience sees.
"""
from uuid import uuid4

import pytest

from tests.test_modes_browser import ALICE, GM, HERO, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

BOB, BRAM = 'user/bob', 'characters:character/bram'


def piece(ident, ref, name, x, y, **extra):
    return {'id': f'token/00000000-0000-4000-8000-00000000010{ident}', 'source_ref': ref, 'name': {'fr': name},
            'x': x, 'y': y, 'visibility': 'public'} | extra


@pytest.fixture(scope='module')
def views(tmp_path_factory):
    """Snapshots of the real store for Alice, the TV and the GM."""
    from rpg_table.battlemap import Versioned
    from rpg_table.state import State
    from rpg_table.store import Store
    store = Store('sqlite:///' + str(tmp_path_factory.mktemp('vision') / 'table.sqlite'))
    campaign = 'campaign/' + str(uuid4())
    store.create(SESSION, campaign)
    table = {k: v for k, v in state('exploration').items() if k in State.model_fields}
    table['tokens'] = [
        piece(1, HERO, 'Lyra', 2, 3), piece(2, BRAM, 'Bram', 10, 1),
        piece(3, 'codex:npc/goblin', 'Gobelin', 5, 3, identified=True),
        piece(4, 'codex:npc/orc', 'Orque', 10, 3, identified=True),
        piece(5, 'codex:npc/lurker', 'Rôdeur', 11, 7, identified=True, spotted_by=[HERO])]
    table['fog'] = {'enabled': False, 'revealed': [], 'hidden': []}
    walls = [{'id': 'east', 'kind': 'wall', 'c': [8 / 12, 0, 8 / 12, 5 / 8]},
             {'id': 'door', 'kind': 'door', 'c': [8 / 12, 5 / 8, 8 / 12, 1], 'secret': True}]
    owners = {HERO: ALICE, BRAM: BOB}
    for version, finish in ((1, None), (2, lambda db, room, row, current: store.write_walls(db, campaign, current, walls))):
        store.update_state(SESSION, campaign, 'gm', Versioned(operation_id=uuid4(), expected_version=version), owners,
                           transform=lambda _: State.model_validate(table), finish=finish, action='test')
    return {who: store.snapshot(SESSION, campaign, role=role, subject=subject, drawing=True)
            for who, role, subject in (('alice', 'player', ALICE), ('tv', 'player', None), ('gm', 'gm', GM))}


def pieces(page, scope):
    scope.locator('rpg-battlemap').wait_for()
    page.wait_for_function("document.querySelector('rpg-battlemap').shadowRoot.querySelectorAll('.token').length > 0")
    return page.evaluate("""() => [...document.querySelector('rpg-battlemap').shadowRoot.querySelectorAll('.token')]
        .map(t => t.getAttribute('aria-label') || t.textContent)""")


def test_player_sees_only_what_lyra_sees(server, browser, views):
    assert 'Orque' not in str(views['alice']) and 'Rôdeur' not in str(views['alice'])
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, views['alice'])
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Exploration').wait_for()
    page.get_by_role('button', name='Voir la carte').click()
    # On a map with walls the map is the player's own view, its image included (no shared TV image).
    page.get_by_text('Ce que voit votre personnage').wait_for()
    assert page.evaluate("document.querySelector('rpg-battlemap').view") == 'default'
    shown = ' | '.join(pieces(page, page))
    assert 'Lyra' in shown and 'Bram' in shown and 'Gobelin' in shown
    assert 'Orque' not in shown and 'Rôdeur' not in shown
    # The lurker Lyra heard is a silhouette: drawn, never named.
    assert 'Créature inconnue' in shown
    table.shot('vision-joueur-390')
    assert not table.errors, table.errors
    page.close()


def test_tv_shows_what_the_whole_party_sees(server, browser, views):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, views['tv'])
    page.goto(f'{server}/sessions/{SESSION}/tv')
    assert table.resume is None or table.resume['view'] == 'tv'
    shown = ' | '.join(pieces(page, page.locator('.tv-map')))
    assert 'Gobelin' in shown and 'Orque' in shown and 'Rôdeur' in shown  # Lyra sees the goblin, Bram the others
    table.shot('vision-tele')
    assert not table.errors, table.errors
    page.close()


def test_gm_sees_everything(server, browser, views):
    assert {key: views['gm']['vision'][key] for key in ('walls', 'status')} == {'walls': 2, 'status': 'ok'}
    assert views['gm']['vision']['cells'] == views['tv']['vision']['cells']  # lot 7: the party's clouds
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, views['gm'])
    page.goto(f'{server}/sessions/{SESSION}')
    shown = ' | '.join(pieces(page, page))
    assert all(name in shown for name in ('Lyra', 'Bram', 'Gobelin', 'Orque', 'Rôdeur'))
    table.shot('vision-mj')
    assert not table.errors, table.errors
    page.close()
