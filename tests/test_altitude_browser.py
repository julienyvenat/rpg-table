"""Browser proof of the altitude of tokens (CDC Hauteur et altitude, lot 1 : HA-1, HA-2, HA-3) on a 390 px phone and the TV.

Same scripted harness as test_modes_browser.py. The winged goblin flies at 9 m: a « 9 m » badge and a shadow on the
ground, readable on the phone and the TV. Lyra's player climbs with the arrows next to her token: the move goes to the
table with the altitude, the table asks the rules (test_altitude.py). The TV never shows the arrows.
"""
from tests.test_modes_browser import ALICE, COMBAT, GM, GOBLIN, SESSION, Table, browser, server, state  # noqa: F401

MAP = '.map-screen rpg-battlemap'


def flying(snapshot):
    snapshot['tokens'] = [dict(t, altitude_m=9) if t['id'] == GOBLIN['id'] else t for t in snapshot['tokens']]
    return snapshot


def shadow(page, host, script):
    return page.evaluate(f'host => {{ const root = document.querySelector(host).shadowRoot; {script} }}', host)


def test_player_sees_the_flyer_and_climbs_with_the_arrows(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, flying(state('combat', combat=COMBAT)))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('C’est votre tour').wait_for()
    page.get_by_role('button', name='🗺 Voir la carte').click()
    page.locator(MAP).wait_for()
    # HA-1, HA-2: badge and shadow on the flyer only; the badge stays readable at 390 px (12 px, light on dark).
    badge = shadow(page, MAP, f'''const node = root.querySelector('.token[data-id="{GOBLIN['id']}"] .alt');
        const style = getComputedStyle(node), box = node.getBoundingClientRect();
        return {{text: node.textContent, hidden: node.hidden, size: parseFloat(style.fontSize), color: style.color,
                 background: style.backgroundColor, height: box.height, label: node.parentNode.getAttribute('aria-label')}};''')
    assert badge['text'] == '9 m' and not badge['hidden'] and badge['size'] >= 12 and badge['height'] >= 16
    assert badge['color'] == 'rgb(255, 255, 255)' and badge['background'] == 'rgb(11, 35, 64)'
    assert "à 9 m (6 cases) d'altitude" in badge['label']
    assert shadow(page, MAP, 'return root.querySelectorAll(".ground").length') == 1
    assert shadow(page, MAP, f'return root.querySelector(\'.token[data-id="{GOBLIN["id"]}"]\').style.translate') != ''
    hero = shadow(page, MAP, 'return [...root.querySelectorAll(".token .alt")].filter(n => !n.hidden).length')
    assert hero == 1
    table.shot('altitude-player-390')
    # HA-3: the arrows sit next to the player's own token; going down from the ground is not offered.
    lift = page.locator(MAP).locator('.lift')
    assert lift.is_visible()
    assert lift.get_by_role('button', name='Descendre de 1,5 m').is_disabled()
    lift.get_by_role('button', name='Monter de 1,5 m').click()
    sent = table.command('token.move')['payload']
    assert (sent['token_id'], sent['x'], sent['y'], sent['altitude_m']) == ('00000000-0000-4000-8000-000000000001', 2, 3, 1.5)
    assert 'override_speed' not in sent
    box = lift.bounding_box()
    assert box['width'] >= 44 and box['height'] >= 92
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not table.errors, table.errors
    page.close()


def test_tv_shows_badge_and_shadow_without_arrows(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    table.push('state.updated', {'state': flying(state('exploration')), 'version': 6}, 5)
    host = '.tv-map rpg-battlemap'
    page.locator(host).wait_for()
    page.wait_for_function(f'() => document.querySelector("{host}").shadowRoot.querySelector(".ground")')
    assert shadow(page, host, f'return root.querySelector(\'.token[data-id="{GOBLIN["id"]}"] .alt\').textContent') == '9 m'
    assert shadow(page, host, 'return root.querySelector(".lift").hidden') is True
    table.shot('altitude-tv')
    assert not table.errors, table.errors
    page.close()
