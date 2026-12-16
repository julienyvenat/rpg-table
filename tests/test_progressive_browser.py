"""ART-4 à ART-6 (CDC Accès rapide aux tables, lot 2) : affichage progressif et table utilisable en moins de 3 s.

Même banc que test_views_browser.py : bundle servi comme en production, API et WebSocket scriptés. Les images sont
retenues par le test : la scène et la fiche doivent être à l'écran avant qu'une seule image lourde soit arrivée.
"""
import json
import re

import pytest

from tests.test_modes_browser import ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

SCENE = '7d7d7d7d-7d7d-47d7-87d7-7d7d7d7d7d7d'
PNG = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c63f8cfc0f01f0005000201a7f2d4b50000000049454e44ae426082')


def hold_images(page):
    """Retient chaque image demandée jusqu'à `release()`, et note ce qui a été demandé."""
    held, asked = [], []

    def image(route):
        asked.append(route.request.url)
        held.append(route)
    page.route('**/media/*/file', image)
    page.route('**/assets/*/file*', image)

    def release():
        while held:
            held.pop().fulfill(status=200, content_type='image/png', body=PNG)
    return held, asked, release


def with_scene_image(page):
    item = {'event_id': 'e-scene', 'seq': 3, 'visibility': 'public', 'media': {'asset_ref': f'media:asset/{SCENE}', 'kind': 'scene', 'mime': 'image/png', 'sources': {}}}
    page.route(re.compile(r'/api/v1/sessions/[^/]+/media(\?.*)?$'), lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(
        {'items': [item], 'pending': [], 'total': 1, 'limit': 50, 'offset': 0, 'voice_enabled': False})))


WATCH = """() => { window.__at = {}; window.__frames = 0;
  const tick = () => { window.__frames++; requestAnimationFrame(tick); }; requestAnimationFrame(tick);
  const seen = (name, selector) => { if (!window.__at[name] && document.querySelector(selector)) window.__at[name] = [performance.now(), window.__frames]; };
  new MutationObserver(() => { seen('scene', '.mode-pill'); seen('sheet', '.tabs button'); seen('image', '.stage-backdrop img'); })
    .observe(document, {childList: true, subtree: true}); }"""


def test_player_sees_scene_and_sheet_before_the_heavy_images(server, browser):
    """ART-5, ART-6 : récit et fiche d'abord (moins de 3 s), l'image de la scène ensuite, sans bloquer."""
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    held, asked, release = hold_images(page)
    with_scene_image(page)
    page.add_init_script('(' + WATCH + ')()')
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    for _ in range(40):  # l'image est demandée juste après le premier affichage, et retenue ici
        if asked:
            break
        page.wait_for_timeout(50)
    assert asked, 'l\'image de la scène n\'a jamais été demandée'
    at = page.evaluate('window.__at')
    assert at['scene'][0] < 3000, 'table pas utilisable en moins de 3 s'
    assert at['image'][1] - at['scene'][1] >= 2, at  # l'image lourde n'est demandée qu'après le premier affichage de la scène
    page.locator('.tabs button', has_text='Fiche').click()  # la fiche se lit pendant que les images sont encore retenues
    page.get_by_text('Lyra').first.wait_for()
    assert at['sheet'][1] <= at['image'][1], at
    page.locator('.tabs button', has_text='Récit').click()
    release()
    page.locator('.stage-backdrop img').wait_for()
    assert not table.errors, table.errors
    page.close()
