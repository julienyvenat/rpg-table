"""CDC « Direction artistique par univers », lot 6 (DAU-17, DAU-18) : l'écran de la partie prend l'accent et la police de
titres de l'univers reçus dans `session.theme` ; le reste de la charte ne change pas, contraste et zones de 44 px compris."""
import json
import re
from pathlib import Path

import pytest

from tests.test_modes_browser import ALICE, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

ROOT = Path(__file__).resolve().parents[1]
AUDIT = Path(__file__).with_name('audit_390.js').read_text(encoding='utf-8')
PHONE = {'viewport': {'width': 390, 'height': 844}, 'is_mobile': True, 'has_touch': True}
# Rendu du codex pour un accent cyan #22d3ee (trop proche du cyan « bonus », remplacé) et la police Tektur.
THEME = {'accent': '#5fedff', 'accent_strong': '#d1f9ff', 'accent_soft': '#5fedff26', 'on_accent': '#16161a',
         'title_font': 'Tektur'}
KEPT = ('--da-bg', '--da-surface', '--da-text', '--da-muted', '--da-danger', '--da-move', '--da-bonus', '--da-reaction',
        '--da-private', '--da-font-story', '--da-font-ui', '--da-touch', '--da-hexagon', '--da-diamond')
TITLE_FONTS = ('Cormorant SC', 'IM Fell English SC', 'Grenze Gotisch', 'Texturina', 'Sancreek', 'Tektur', 'Exo 2')

READ = """names => { const root = getComputedStyle(document.documentElement);
  return Object.fromEntries(names.map(name => [name, root.getPropertyValue(name).trim()])); }"""
PROBE = """() => { const h = document.createElement('h2'); h.className = 'da-title'; h.textContent = 'Éclat'; const b = document.createElement('button');
  b.className = 'da-button da-primary'; b.textContent = 'Agir'; document.body.append(h, b);
  const out = {title: getComputedStyle(h).fontFamily, fill: getComputedStyle(b).backgroundColor, ink: getComputedStyle(b).color,
               pill: getComputedStyle(document.querySelector('.mode-pill')).color}; h.remove(); b.remove(); return out; }"""


def rgb(hex_color):
    return 'rgb(' + ', '.join(str(int(hex_color[i:i + 2], 16)) for i in (1, 3, 5)) + ')'


@pytest.fixture
def player(server, browser):
    page = browser.new_page(**PHONE)
    table = Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    yield page, table
    assert table.errors == []
    page.close()


def send_theme(table, payload):
    table.socket.send(json.dumps({'v': 1, 'type': 'session.theme', 'payload': payload}))


def test_the_game_takes_the_universe_accent_and_title_font(player):
    page, table = player
    before = page.evaluate(READ, list(KEPT))
    send_theme(table, THEME)
    page.wait_for_function("getComputedStyle(document.documentElement).getPropertyValue('--da-gold').trim() === '#5fedff'")
    seen = page.evaluate(PROBE)
    assert seen['title'].startswith('Tektur') and seen['fill'] == rgb(THEME['accent']) and seen['ink'] == rgb('#16161a')
    assert seen['pill'] == rgb(THEME['accent'])  # la pastille du mode suit l'accent (DA-2b : l'or unique devient celui de l'univers)
    assert page.evaluate("document.fonts.load('600 20px Tektur').then(found => found.length)") >= 1  # servie par la table
    # DAU-18 : le reste de la charte est inchangé, contraste et zones tactiles compris.
    assert page.evaluate(READ, list(KEPT)) == before
    table.shot('theme-tektur-cyan')
    assert page.evaluate(AUDIT) == []


@pytest.mark.parametrize('payload', [
    {'accent': 'red', 'accent_strong': '#ffffff', 'accent_soft': '#ffffff26', 'on_accent': '#000000', 'title_font': "x';}"},
    {**THEME, 'accent_soft': None, 'title_font': 'Bad;Font'}, None])
def test_an_invalid_theme_keeps_the_charter(player, payload):
    page, table = player
    send_theme(table, THEME)
    page.wait_for_function("getComputedStyle(document.documentElement).getPropertyValue('--da-gold').trim() === '#5fedff'")
    send_theme(table, payload)
    page.wait_for_function("getComputedStyle(document.documentElement).getPropertyValue('--da-gold').trim() === '#d4af64'")
    assert page.evaluate(PROBE)['title'].startswith('Cinzel')


def test_title_fonts_are_self_hosted_with_their_ofl_licence():
    """DAU-20 : chaque police de la liste est servie par l'application (pas de CDN), sous OFL 1.1 sans nom réservé."""
    play = ROOT / 'rpg_table' / 'static' / 'play'
    css = (play / 'app.css').read_text()
    source = (ROOT / 'frontend' / 'src' / 'title-fonts.css').read_text()
    assert re.findall(r"font-family:'([^']+)'", source) == list(TITLE_FONTS)
    for family in TITLE_FONTS:
        file = re.search(rf"font-family:'{family}';[^}}]*url\(\./fonts/([\w-]+\.woff2)\)", source).group(1)
        assert (play / 'fonts' / file).stat().st_size > 5_000 and re.search(rf'url\("?\./fonts/{file}"?\)', css)
        licence = (play / 'fonts' / f"OFL-{family.replace(' ', '')}.txt").read_text()
        assert 'SIL OPEN FONT LICENSE Version 1.1' in licence and 'with Reserved Font Name' not in licence
