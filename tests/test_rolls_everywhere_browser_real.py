"""YVE-542 (test de Julien du 31/12) : la sauvegarde de Force de Brunhild, lancée du téléphone en exploration, donne le
même total au téléphone, chez le MJ (aussitôt, sans chercher), sur la télé et au journal du hub, sous un nom lisible.
Le jet d'une créature cachée reste au MJ : ni le téléphone ni la télé ne le voient.

Pile réelle : fiche prête de rpg-characters, résolution par rpg-rules, journal du vrai hub ; trois écrans dans un navigateur.
"""
import re
from time import monotonic, sleep
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

from tests.support.human_stack import human_world
from tests.test_modes_browser import HELP_SEEN_ANY
from tests.test_pregen_attack_browser_real import GWEN, brunhild


def login(context, stack, user):
    response = context.request.post(stack.urls['hub'] + '/api/v1/auth/login', headers={'Origin': stack.urls['hub']},
                                    data={'username': user, 'password': 'A-private-long-password'})
    assert response.status == 200, response.text()


def test_a_save_from_the_phone_shows_the_same_total_everywhere(tmp_path):
    with human_world(tmp_path) as world:
        stack, client, gm = world.stack, world.client, world.gm
        stack.hub_cmd(op='browser_setup', table_origin=world.table_url)
        ref = brunhild(stack)
        assert stack.hub_cmd(op='assign_bob', character_ref=ref) == {'ok': True}
        session = stack.seed['session_id']
        lookout = GWEN | {'id': 'npc/guetteur', 'visibility': 'gm', 'name': {'fr': 'GM_HIDDEN_LOOKOUT', 'en': 'GM_HIDDEN_LOOKOUT'}}
        stack.api('codex', 'POST', '/api/v1/universes/aria/entities', stack.user_token('admin', 'codex'), json=lookout)

        def state():
            response = client.get(world.base + '/state', headers=gm)
            assert response.status_code == 200, response.text
            return response.json()

        def post(suffix, **values):
            response = client.post(world.base + suffix, headers=gm,
                                   json={'operation_id': str(uuid4()), 'expected_version': state()['version'], **values})
            assert response.status_code in (200, 201), response.text
            return response.json()

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            phone_context = browser.new_context(viewport={'width': 390, 'height': 844})
            phone_context.add_init_script(HELP_SEEN_ANY)
            gm_context = browser.new_context(viewport={'width': 1440, 'height': 900})
            login(phone_context, stack, 'bob')
            login(gm_context, stack, 'admin')
            failures = []
            phone = phone_context.new_page()
            phone.on('pageerror', lambda error: failures.append(str(error)))
            phone.goto(world.table_url + '/sessions/' + session)
            expect(phone.get_by_role('heading', name='Le décor attend votre groupe', exact=True)).to_be_visible(timeout=20000)
            assert client.post(world.base + '/table', headers=gm).status_code == 201
            response = client.patch(world.base + '/map', headers=gm, json={'operation_id': str(uuid4()), 'expected_version': state()['version'],
                                     'map': {'width': 20, 'height': 20, 'cell_size': 32, 'distance_per_cell': 1.5, 'unit': 'm'}})
            assert response.status_code == 200, response.text
            post('/tokens', source_ref=ref, name={'en': 'Brunhild'}, x=1, y=1, visibility='public')
            post('/tokens', source_ref='codex:npc/guetteur', name={'en': 'GM_HIDDEN_LOOKOUT'}, x=9, y=9, visibility='gm')
            post('/mode', mode='exploration')
            gm_page, tv = gm_context.new_page(), gm_context.new_page()
            for page in (gm_page, tv):
                page.on('pageerror', lambda error: failures.append(str(error)))
            gm_page.goto(world.table_url + '/sessions/' + session)
            expect(gm_page.locator('.gm-bar .mode-pill')).to_contain_text('Exploration', timeout=20000)
            tv.goto(world.table_url + '/sessions/' + session + '/tv')
            expect(tv.locator('.tv-bar .mode-pill')).to_contain_text('Exploration', timeout=20000)

            # Le téléphone : ☰ Ma fiche et mes jets (YVE-553) ; la sauvegarde se distingue du test de Force.
            phone.get_by_role('button', name='Menu', exact=True).click()
            phone.get_by_role('dialog', name='Menu').get_by_role('button', name='Ma fiche et mes jets').click()
            sheet = phone.get_by_role('region', name='Lancer un jet')
            sheet.get_by_role('button', name='Dés de la table').click()
            sheet.get_by_text('Sauvegardes', exact=True).click()
            save = sheet.get_by_role('button', name=re.compile(r'^Sauvegarde de Force \+\d+$'))
            bonus = int(re.search(r'\+(\d+)', save.text_content()).group(1))
            save.click()
            result = sheet.locator('.roll-result')
            expect(result.locator('[data-field="total"]')).to_be_visible(timeout=20000)
            expect(result.locator('.eyebrow')).to_have_text('Sauvegarde de Force')
            total = int(result.locator('[data-field="total"]').inner_text())
            die = total - bonus
            detail = f'{die} + {bonus} = {total}'

            # Le MJ, aussitôt et en haut de son écran ; la télé ; le même total, le même nom, aucun identifiant.
            latest = gm_page.get_by_role('region', name='Derniers jets')
            expect(latest.locator('li').first).to_contain_text('Sauvegarde de Force · Brunhild', timeout=10000)
            expect(latest.locator('[data-field="detail"]').first).to_have_text(detail)
            expect(gm_page.locator('.gm-roll-toast')).to_contain_text(detail)
            roll = tv.locator('.tv-roll')
            expect(roll).to_contain_text('Sauvegarde de Force', timeout=10000)
            expect(roll.locator('[data-field="total"]')).to_have_text(f'= {total}')
            assert f'+ {bonus}' in roll.inner_text()
            for page in (gm_page, tv, phone):  # à l'écran, jamais l'identifiant du jet ni d'un pion
                shown = page.inner_text('body')
                assert 'saving_throw' not in shown and 'token/' not in shown, shown
            shots = __import__('os').environ.get('TABLE_SCREENSHOTS')
            if shots:
                phone.screenshot(path=shots + '/reel-telephone.png')
                gm_page.screenshot(path=shots + '/reel-mj.png')
                tv.screenshot(path=shots + '/reel-tele.png')

            # Le jet d'une créature cachée : au MJ seul, nom compris.
            hidden = next(t for t in state()['tokens'] if t['visibility'] == 'gm')
            secret = client.post(world.base + '/resolve', headers=gm, json={
                'operation_id': str(uuid4()), 'expected_version': state()['version'], 'lang': 'fr',
                'action': {'kind': 'saving_throw', 'ability': 'dex', 'dc': 12, 'rollers': [hidden['id']]}})
            assert secret.status_code == 200, secret.text
            # Lancé par le MJ lui-même : dans son fil, pas dans « Derniers jets » (les jets des autres).
            expect(gm_page.locator('.roll-line', has_text='Sauvegarde de Dextérité · GM_HIDDEN_LOOKOUT')).to_have_count(1, timeout=10000)
            phone.get_by_role('button', name='Retour au récit').click()
            sleep(1.5)
            for page in (phone, tv):
                assert 'GM_HIDDEN_LOOKOUT' not in page.content() and 'Sauvegarde de Dextérité' not in page.content()
            browser.close()

        # Le journal du hub : le même total, le même nom ; le jet secret reste au MJ.
        hub = {'Authorization': 'Bearer ' + stack.user_token('admin', 'hub')}
        player = {'Authorization': 'Bearer ' + stack.user_token('bob', 'hub')}
        deadline, texts = monotonic() + 30, []
        while monotonic() < deadline:
            items = httpx.get(stack.urls['hub'] + world.base + '/journal', headers=hub).json()['items']
            texts = [item['text'] for item in items if item['type'] == 'roll']
            if len(texts) >= 2:
                break
            sleep(.5)
        assert f'Sauvegarde de Force · Brunhild : {detail}' in texts, texts
        assert any(text.startswith('Sauvegarde de Dextérité · GM_HIDDEN_LOOKOUT : ') for text in texts), texts
        seen = [item['text'] for item in httpx.get(stack.urls['hub'] + world.base + '/journal', headers=player).json()['items']]
        assert f'Sauvegarde de Force · Brunhild : {detail}' in seen and not any('GM_HIDDEN_LOOKOUT' in text for text in seen), seen
        assert not failures, failures
