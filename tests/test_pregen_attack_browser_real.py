"""YVE-537 (test de Julien du 31/12) : Brunhild, personnage prêt de la démo, attaque Gwen jusqu'aux dégâts appliqués.

Pile réelle : la fiche vient du vrai `POST /api/v1/characters/pregen` (le même appel que la démo du hub), Gwen est le PNJ
du paquet de démo (`rules:monster/tough` dans le codex), le jet et les dégâts sont résolus par rpg-rules. Le navigateur
joue le parcours du joueur sur la carte « C'est ton tour » (YVE-553) : « Attaquer Gwen » aux dés de la table, ou « Taper mon
résultat » aux vrais dés, « Touché », les dégâts, puis les PV de Gwen baissés dans la table.
"""
import pytest
import os
import re
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from tests.support.battlemap_stack import EDITION, UNIVERSE
from tests.support.human_stack import human_world
from tests.test_modes_browser import HELP_SEEN_ANY

GWEN = {'id': 'npc/gwen-la-naufrageuse', 'type': 'npc', 'universe_id': UNIVERSE, 'visibility': 'players',
        'name': {'fr': 'Gwen la naufrageuse', 'en': 'Gwen the wrecker'}, 'body': {'fr': 'Cheffe des naufrageurs.', 'en': None},
        'data': {'stat_block': {'base': {'ref': 'rules:monster/tough', 'edition_id': EDITION}}}}


def brunhild(stack):
    """La fiche prête de la démo, créée par son joueur comme le fait le hub (`create_demo_pregen`)."""
    token = stack.user_token('bob', 'characters')
    created = stack.api('characters', 'POST', '/api/v1/characters/pregen', token, json={
        'name': 'Brunhild', 'universe_ref': 'codex:' + UNIVERSE, 'campaign_ref': stack.hub['campaign_id'],
        'edition_id': EDITION, 'expected_version': 0, 'operation_id': str(uuid4()),
        'build': {'class_ref': 'class/fighter', 'species_ref': 'species/dwarf', 'background_ref': 'background/soldier'}}).json()
    stack.api('characters', 'POST', '/api/v1/characters/' + created['id'].split('/')[-1] + '/state', token, json={
        'kind': 'initialize', 'expected_version': created['version'], 'wear_armor': True, 'operation_id': str(uuid4())})
    return 'characters:' + created['id']


@pytest.mark.parametrize('dice', ['manual', 'server'])
def test_brunhild_attacks_gwen_until_the_damage_is_applied(tmp_path, dice):
    with human_world(tmp_path) as world:
        stack, client, gm = world.stack, world.client, world.gm
        stack.hub_cmd(op='browser_setup', table_origin=world.table_url)
        ref = brunhild(stack)
        assert stack.hub_cmd(op='assign_bob', character_ref=ref) == {'ok': True}  # la joueuse d'Elarion garde la sienne
        stack.api('codex', 'POST', '/api/v1/universes/aria/entities', stack.user_token('admin', 'codex'), json=GWEN)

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
            context = browser.new_context(viewport={'width': 390, 'height': 844})
            context.add_init_script(HELP_SEEN_ANY)
            response = context.request.post(stack.urls['hub'] + '/api/v1/auth/login', headers={'Origin': stack.urls['hub']},
                                            data={'username': 'bob', 'password': 'A-private-long-password'})
            assert response.status == 200, response.text()
            page, failures = context.new_page(), []
            page.on('pageerror', lambda error: failures.append(str(error)))
            page.on('console', lambda message: failures.append(message.text + ' (' + urlsplit(message.location.get('url', '')).path + ')')
                    if message.type == 'error' and not (message.location.get('url', '').endswith('/recap') and '404' in message.text) else None)  # pas encore de résumé : 404 attendu
            page.goto(world.table_url + '/sessions/' + stack.seed['session_id'])
            # Bob est à la table (présence) : sa fiche devient un pion qu'il possède.
            expect(page.get_by_role('heading', name='Le décor attend votre groupe', exact=True)).to_be_visible(timeout=20000)
            assert client.post(world.base + '/table', headers=gm).status_code == 201
            response = client.patch(world.base + '/map', headers=gm, json={'operation_id': str(uuid4()), 'expected_version': state()['version'],
                                     'map': {'width': 20, 'height': 20, 'cell_size': 32, 'distance_per_cell': 1.5, 'unit': 'm'}})
            assert response.status_code == 200, response.text
            post('/tokens', source_ref=ref, name={'en': 'Brunhild'}, x=1, y=1, visibility='public')
            post('/tokens', source_ref='codex:' + GWEN['id'], name={'en': 'Gwen'}, x=2, y=1, visibility='public', identified=True)
            tokens = {token['source_ref']: token for token in state()['tokens']}
            gwen = tokens['codex:' + GWEN['id']]
            post('/combat/start', token_ids=[token['id'] for token in tokens.values()])
            post('/mode', mode='combat')

            mine = page.get_by_role('region', name='C’est ton tour')
            expect(mine).to_be_visible(timeout=20000)
            # La fiche prête a une armure portée et une CA (cotte de mailles : 16).
            expect(mine.get_by_text('CA 16')).to_be_visible()
            expect(mine.get_by_role('radio', name='Gwen')).to_have_attribute('aria-checked', 'true')  # le seul ennemi visible est déjà visé
            if dice == 'manual':  # le mode de dés se choisit dans ☰ Ma fiche
                page.get_by_role('button', name='Menu', exact=True).click()
                page.get_by_role('dialog', name='Menu').get_by_role('button', name='Ma fiche et mes jets').click()
                page.get_by_role('region', name='Lancer un jet').get_by_role('button', name='Vrai dé').click()
                expect(page.get_by_role('button', name='Vrai dé', pressed=True)).to_be_visible()
                page.get_by_role('button', name='Retour au récit').click()
            greatsword = mine.get_by_role('radio', name=re.compile(r'^(Épée à deux mains|Greatsword) \+5$'))
            expect(greatsword).to_be_enabled()
            greatsword.click()  # choisir l'arme : l'attaque part avec elle
            result = page.get_by_role('region', name='Résultat de l’attaque')
            if dice == 'manual':
                mine.get_by_role('button', name='Taper mon résultat').click()
                result.get_by_label('Votre d20').fill('20')  # 20 naturel : touché quelle que soit la CA de Gwen
                result.get_by_role('button', name='Valider').click()
                expect(result.get_by_text('Touché')).to_be_visible()
                result.get_by_role('button', name='Dégâts 2d6').click()
                result.get_by_text('Critique : lance 4d6.').wait_for()
                result.get_by_label('Total de vos dés').fill('10')
                result.get_by_role('button', name='Valider').click()
            else:  # un seul toucher : le jet part, les dégâts partent seuls dès que l'attaque touche
                for _ in range(25):  # le dé de la table est tiré au hasard : on attaque jusqu'à toucher
                    mine.get_by_role('button', name='Attaquer Gwen').click()
                    page.wait_for_timeout(1500)  # le jet part, le résultat remplace le précédent
                    if result.get_by_text('Touché').count():
                        break
                expect(result.get_by_text('Touché')).to_be_visible()
            dealt = result.locator('[data-field="damage"]')
            expect(dealt).to_be_visible(timeout=20000)
            damage = int(dealt.inner_text())
            if dice == 'manual':
                assert damage == 13  # 10 aux dés, +3 de Force
            if os.environ.get('TABLE_SCREENSHOTS'):
                page.screenshot(path=os.path.join(os.environ['TABLE_SCREENSHOTS'], f'brunhild-attaque-gwen-{dice}.png'), full_page=True)
            context.close()
            browser.close()
        # Gwen (monster/tough) commence à 32 PV, moyenne de son bloc ; la table tient ses PV depuis la première blessure.
        after = next(token for token in state()['tokens'] if token['id'] == gwen['id'])['rules']['hit_points']['current']
        assert after == 32 - damage, (after, damage)
        assert not failures, failures
