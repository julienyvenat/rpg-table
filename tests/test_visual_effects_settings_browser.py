"""Effets visuels de combat, lot 5, dans un vrai navigateur (CDC §13) : réglages du MJ et « réduire les animations ».

- Le moteur d'effets en animations réduites : anneaux fixes, ni clip JB2A, ni tremblement, ni ralenti, même sur une télé
  qui peut tout jouer ; il revient au rendu complet dès que l'option est levée.
- Les vrais écrans (bundle de production, table scriptée) : le MJ coupe les effets, réduit les animations de toute la
  table et rejoue le dernier effet ; la télé suit le réglage du MJ ; le joueur réduit les animations sur son écran.
"""
import json

from rpg_table.visual_effects import plan
from tests.test_modes_browser import back_to_table, open_tool, COMBAT, GM, SESSION, Table, browser, open_entry, server, state  # noqa: F401 (fixtures)
from tests.test_visual_effects import CODEX, arrow, fireball
from tests.test_visual_effects_browser import IDS, SETUP, cues, launch, serve

HARDWARE = "Object.defineProperty(Navigator.prototype, 'hardwareConcurrency', {get: () => 8})"


def test_reduced_animations_are_still_even_on_a_tv_that_plays_everything():
    server = serve()
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser, page, errors = launch(p, viewport={'width': 1280, 'height': 800})
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            info = page.evaluate(SETUP, [IDS, {'tier': 'full', 'target': 60, 'reduced': True}])
            assert info['tier'] == 'full'
            page.evaluate('cues => engine.play(cues)', cues()['zone'] + cues()['critical'])
            page.wait_for_timeout(400)
            assert page.evaluate('engine.app.ticker.speed') == 1  # no slow motion on the critical hit
            page.wait_for_timeout(2000)
            stats = page.evaluate('engine.stats')
            assert stats['played'] == len(cues()['zone']) + len(cues()['critical'])
            assert stats['videos'] == 0 and page.evaluate('marks') == [] and stats['errors'] == 0
            # The device keeps its tier: lifting the option brings the clips and the feel back.
            assert stats['tier'] == 'full'
            page.evaluate('cues => { engine.reduced = false; engine.play(cues); }', cues()['zone'])
            page.wait_for_timeout(2300)
            assert page.evaluate('engine.stats.videos') > 0 and 'quake' in page.evaluate('marks')
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()


def fight(effects=None):
    value = state('combat', gm=True, combat=COMBAT)
    return value | ({'effects': effects} if effects else {})


def test_the_gm_cuts_reduces_and_replays_the_effects_of_the_session(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, fight({'enabled': True, 'reduced': False}))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Tour suivant').wait_for()
    open_tool(page, 'Effets visuels')  # YVE-554 : ☰ Outils, réglages ouverts
    panel = page.locator('.session-effects')
    panel.get_by_role('button', name='Rejouer le dernier effet').click()
    assert table.command('effects.replay')['payload'] == {}
    # Server-authoritative boxes: a click sends the command, the box follows the state that comes back.
    panel.get_by_label('Effets visuels de combat').click()
    cut = table.command('effects.set')['payload']
    assert cut | {'operation_id': None} == {'operation_id': None, 'expected_version': 5, 'enabled': False}
    table.push('state.updated', {'state': fight({'enabled': False, 'reduced': False}), 'version': 6}, 4)
    page.wait_for_function("document.querySelector('.session-effects button').disabled")
    panel.get_by_label('Animations réduites pour tous, télé comprise').click()
    assert table.command('effects.set')['payload'] | {'operation_id': None} == {
        'operation_id': None, 'expected_version': 6, 'reduced': True}
    table.push('state.updated', {'state': fight({'enabled': False, 'reduced': True}), 'version': 7}, 5)
    page.locator('.screen.gm.reduced-motion').wait_for()
    back_to_table(page)
    # The map's own animations (token shake on a hit, moves) stop too.
    page.wait_for_function("!document.querySelector('rpg-battlemap').hasAttribute('effects')")
    assert not table.errors, table.errors
    page.close()


def tv_effects(browser, server, reduced):
    """Clips the TV asks for on a fireball and a critical arrow, with the GM's setting `reduced`."""
    context = browser.new_context(viewport={'width': 1920, 'height': 1080})
    context.add_init_script(HARDWARE)  # a TV box, not the 2-core CI runner (a slow device gets no clip)
    page = context.new_page()
    table = Table(page, 'gm', GM, fight({'enabled': True, 'reduced': reduced}))
    clips = []
    page.on('request', lambda request: clips.append(request.url) if '/static/fx/jb2a/' in request.url else None)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-map rpg-battlemap').wait_for()
    page.wait_for_timeout(1400)  # live events only: the history replayed on connection plays nothing
    hero, goblin = 'token/00000000-0000-4000-8000-000000000001', 'token/00000000-0000-4000-8000-000000000002'
    played = plan(fireball(hero, [goblin]), CODEX) + plan(arrow(hero, goblin, critical=True), CODEX)
    table.socket.send(json.dumps({'v': 1, 'type': 'fx.played', 'event_id': 'fx-1', 'payload': {
        'resolution_id': 'resolution/x', 'cues': played}}))
    page.locator('rpg-battlemap canvas.fx-layer').wait_for(state='attached')
    page.wait_for_timeout(2500)
    assert not table.errors, table.errors
    context.close()
    return clips


def test_the_tv_follows_the_gm_reduced_animations(server, browser):
    assert tv_effects(browser, server, reduced=False)  # the TV plays JB2A clips…
    assert tv_effects(browser, server, reduced=True) == []  # …but none once the GM reduces the animations


def test_a_player_reduces_the_animations_on_their_own_screen(server, browser):
    from tests.test_modes_browser import ALICE
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    open_entry(page, 'Réglages')  # YVE-552 : les effets visuels sont dans ☰ Réglages
    assert page.locator('.session-effects').count() == 0  # the session settings are the GM's
    page.get_by_label('Réduire les animations (flashs, tremblements)').check()
    page.locator('.screen.player.reduced-motion').wait_for()
    assert page.evaluate("localStorage.getItem('rpg-table.fx.reduced')") == '1'
    assert page.get_by_label("Tremblements et ralentis à l'impact").is_disabled()
    assert not table.errors, table.errors
    page.close()
