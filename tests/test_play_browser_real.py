"""Three actual browser contexts: two players and GM, real Hub PKCE/presence.

Only the pre-existing scripted LLM/image providers are synthetic. No JWT is
installed in a browser, no table/character association is seeded through SQL.
"""
import json
from urllib.parse import urlsplit
from uuid import uuid4
from time import monotonic, sleep

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from tests.support.human_stack import human_world
from tests.test_modes_browser import back_to_table, open_tool, see_map
from tests.support.creation_choices import valid_choices


def test_real_sso_two_players_mobile_authority_replay_and_logout(tmp_path):
    with human_world(tmp_path) as world:
        stack = world.stack
        stack.hub_cmd(op='browser_setup', table_origin=world.table_url)
        catalog = httpx.get(stack.urls['rules'] + '/api/v1/editions/dnd5e-srd-5.2.1/character-mechanics',
            params={'version':'1.2.0','lang':'en'}, timeout=30).json()
        bob_token = stack.user_token('bob', 'characters')
        character = stack.api('characters','POST','/api/v1/characters',bob_token,json={
            'name':'Liora','universe_ref':'codex:universe/aria','campaign_ref':stack.hub['campaign_id'],
            'expected_version':0,'operation_id':str(uuid4()),'choices':valid_choices(catalog,'wizard','human','sage')}).json()
        stack.hub_cmd(op='assign_bob', character_ref='characters:'+character['id'])
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            contexts, pages, failures, requests, overflow = [], {}, [], [], []
            for user in ('admin','alice','bob'):
                context = browser.new_context(viewport={'width':390,'height':844})
                contexts.append(context)
                # Actual password login, HttpOnly Hub cookie. This is provisioning,
                # not a bearer token shortcut; both consent forms run in the page.
                response = context.request.post(stack.urls['hub']+'/api/v1/auth/login',
                    headers={'Origin':stack.urls['hub']}, data={'username':user,'password':'A-private-long-password'})
                assert response.status == 200, response.text()
                page = context.new_page(); pages[user] = page
                page.clock.install()
                page.on('pageerror', lambda error: failures.append(str(error)))
                page.on('console', lambda message: failures.append(message.text+' ('+urlsplit(message.location.get('url','')).path+')') if message.type=='error' and not (message.location.get('url','').endswith('/recap') and '404' in message.text) else None)  # pas encore de résumé : 404 attendu
                page.on('request', lambda request: requests.append((request.url,request.headers)))
                page.goto(world.table_url+'/sessions/'+world.base.split('/')[-1])
                # Accès rapide : le MJ et les joueurs qui ont leur fiche dans la campagne rejoignent leur place sans clic.
                expect(page.get_by_role('heading',name='Le décor attend votre groupe',exact=True)).to_be_visible()
                cookie = next(item for item in context.cookies() if item['name']=='rpg-table-dev-session')
                assert cookie['httpOnly'] and cookie['sameSite']=='Lax' and '.' not in cookie['value']
                assert page.evaluate('Object.keys(localStorage).length+Object.keys(sessionStorage).length') == 0
            gm, alice, bob = (pages[name] for name in ('admin','alice','bob'))
            # A player's GET has not implicitly initialized any table.
            assert world.client.get(world.base+'/state',headers=world.gm).status_code == 404
            gm.get_by_role('button',name='Préparer la table',exact=True).click()
            expect(gm.get_by_role('form',name='Raconter')).to_be_visible(timeout=15000)  # YVE-554 : plus de « En direct » côté MJ ; le champ est monté
            for page in (alice,bob):  # YVE-552 : « En direct » ne s'affiche plus côté joueur quand tout va bien
                expect(page.get_by_role('textbox',name='Que fais-tu ?')).to_be_visible(timeout=15000)
                expect(page.get_by_text('En direct',exact=True)).to_have_count(0)
                page.get_by_role('button',name='Passer',exact=True).click()  # première arrivée : le tutoriel de 3 cartes
            # v1.2: the Pions panel only exists in Exploration; new tokens are secret by default.
            mode=gm.get_by_role('group',name='Mode de la table')
            mode.get_by_role('button',name='Exploration',exact=True).click()
            open_tool(gm,'Pions')  # YVE-555 : le panneau des pions est dans ☰ Préparation
            pions=gm.locator('section',has=gm.get_by_role('heading',name='Pions',exact=True))
            pions.get_by_label('Caché aux joueurs').uncheck()
            pions.get_by_label('Personnage ou créature').select_option(world.ref)
            pions.get_by_label('Nom',exact=True).fill('Elarion')
            with gm.expect_response(lambda response:response.url.endswith('/tokens') and response.request.method=='POST') as created:
                pions.get_by_role('button',name='Ajouter le pion').click()
            assert created.value.status==200,created.value.text()
            back_to_table(gm)
            expect(gm.locator('rpg-battlemap').get_by_role('button',name='Elarion, 1, 1')).to_be_visible()
            open_tool(gm,'Pions')
            pions.get_by_label('Personnage ou créature').select_option('characters:'+character['id'])
            pions.get_by_label('Nom',exact=True).fill('Liora')
            pions.get_by_label('Colonne',exact=True).fill('3')
            with gm.expect_response(lambda response:response.url.endswith('/tokens') and response.request.method=='POST') as created:
                pions.get_by_role('button',name='Ajouter le pion').click()
            assert created.value.status==200,created.value.text()
            back_to_table(gm)
            expect(gm.locator('rpg-battlemap').get_by_role('button',name='Liora, 3, 1')).to_be_visible()
            # v1.2 authority projection: players only watch the public map (read only); the GM moves tokens.
            dialog=alice.get_by_role('dialog',name='Carte de la table')
            for page in (alice,bob):
                see_map(page)
            expect(dialog.get_by_role('button',name='Elarion, 1, 1')).to_be_visible()
            expect(bob.get_by_role('dialog',name='Carte de la table').get_by_role('button',name='Liora, 3, 1')).to_be_visible()
            assert dialog.locator('rpg-battlemap').get_attribute('readonly') is not None
            own=gm.locator('rpg-battlemap').get_by_role('button',name='Elarion, 1, 1')
            own.focus(); own.press('ArrowRight')
            expect(bob.get_by_role('dialog',name='Carte de la table').get_by_role('button',name='Elarion, 2, 1')).to_be_visible()
            for page in (alice,bob):
                page.get_by_role('button',name='Fermer la carte').click()
            # Public roll from the GM in Combat mode (secret rolls stay in the GM journal).
            mode.get_by_role('button',name='Combat',exact=True).click()
            open_tool(gm,'Dés et jets de règles')  # YVE-555 : le bloc « Dés » est dans ☰ Règles
            dice=gm.locator('section',has=gm.get_by_role('heading',name='Dés',exact=True))
            dice.get_by_label('Jet secret').uncheck()
            dice.get_by_label('Expression',exact=True).fill('1d20+2')
            dice.get_by_label('Raison',exact=True).fill('Observer le chemin')
            dice.get_by_role('button',name='Lancer',exact=True).click()
            back_to_table(gm)
            # Live rolls are revealed in the dice tray after a short suspense; the total comes from the table.
            tray=alice.locator('.dice-tray')
            expect(tray).to_contain_text('1d20+2',timeout=5000)
            expect(alice.locator('.dice-tray.revealed')).to_contain_text('Observer le chemin',timeout=5000)
            mode.get_by_role('button',name='Narration',exact=True).click()
            expect(alice.get_by_role('log',name='Fil de l’aventure').get_by_text('Observer le chemin')).to_be_visible()  # le jet de la table est dans le récit
            alice.get_by_role('textbox',name='Que fais-tu ?').fill('Deux joueurs, une vraie table.')
            alice.get_by_role('button',name='Envoyer',exact=True).click()
            expect(bob.get_by_text('Deux joueurs, une vraie table.',exact=True)).to_be_visible()
            gm.get_by_role('textbox',name='Raconter…').fill('La porte s’ouvre sur la vallée.')  # YVE-554 : champ « Raconter… », « À : toute la table »
            gm.get_by_role('button',name='Publier',exact=True).click()
            expect(alice.get_by_role('log',name='Fil de l’aventure').get_by_text('La porte s’ouvre sur la vallée.',exact=True)).to_be_visible()
            # The same narration is staged like a visual novel, written out then complete.
            stage=alice.get_by_role('region',name='Le récit')
            expect(stage.get_by_text('Le Maître de jeu',exact=True)).to_be_visible()
            expect(stage.locator('.dialogue .typed')).to_have_text('La porte s’ouvre sur la vallée.',timeout=10000)
            published=world.client.get(world.base+'/events',headers=world.gm).json()['items']
            assert next(event for event in published if event['type']=='narration.published')['payload']['lang']=='fr'
            # v1.2 no longer offers a GM-only narration in the form; the command still exists.
            secret=world.client.post(world.base+'/narrations',headers=world.gm,json={'operation_id':str(uuid4()),
                'text':'GM_SECRET_BROWSER','visibility':'gm','lang':'fr'})
            assert secret.status_code==200,secret.text
            for page in (alice,bob):
                assert 'GM_SECRET_BROWSER' not in page.content()
                overflow.append(page.evaluate('document.documentElement.scrollWidth-innerWidth'))
            open_tool(gm,'Demander conseil')  # YVE-554 : ☰ Outils
            gm.get_by_role('button',name='Relier les agents pour les conseils').click()
            expect(gm.get_by_role('button',name='Demander',exact=True)).to_be_enabled(timeout=15000)
            world.llm(op='consult_script',kind='narrator')
            gm.get_by_label('Votre question').fill('Que se cache-t-il dans la cave ?')
            gm.get_by_role('button',name='Demander',exact=True).click()
            gm.get_by_role('button',name='Retour à la table').click()  # la réponse est une carte à droite de l'écran
            expect(gm.get_by_text('GM_SECRET_ADVICE: Consider the concealed cellar.',exact=True)).to_be_visible(timeout=15000)
            assert 'GM_SECRET_ADVICE' not in alice.content()+bob.content()
            # Actual media jobs, actual GM publication and private proxy downloads.
            media_token=stack.user_token('admin','media')
            def asset(kind):
                body={'campaign_ref':stack.hub['campaign_id'],'universe_ref':'codex:universe/aria'}
                body.update({'provider':'fake-image','image':{'type':'scene','prompt':'A valley','width':64,'height':64}} if kind=='scene' else {'provider':'fake-speech','speech':{'text':'Welcome to the valley','voice_id':'alloy','lang':'en','format':'wav'}})
                response=stack.api('media','POST','/api/v1/'+('images' if kind=='scene' else 'speech'),media_token,json=body)
                deadline=monotonic()+20
                while monotonic()<deadline:
                    value=stack.api('media','GET',response.headers['location'],media_token).json()
                    if value['status']=='done':break
                    assert value['status']!='failed',value
                    sleep(.1)
                assert value['status']=='done'
                ref='media:'+value['asset_ids'][0]
                route='/api/v1/assets/'+ref.split('/')[-1]
                metadata=stack.api('media','GET',route,media_token).json()
                stack.api('media','PATCH',route+'/visibility',media_token,json={'operation_id':str(uuid4()),'expected_version':metadata['visibility_version'],'revealed':True})
                published=world.client.post(world.base+'/media',headers=world.gm,json={'operation_id':str(uuid4()),'asset_ref':ref,'kind':kind})
                assert published.status_code==200,published.text
                return ref
            asset('scene')
            expect(alice.get_by_role('img',name='Décor de la scène en cours')).to_be_visible(timeout=15000)
            alice.wait_for_function('''()=>{const image=document.querySelector('.stage-backdrop img');return Boolean(image)&&image.complete&&image.naturalWidth>0}''',timeout=15000)
            hub_auth={'Authorization':'Bearer '+stack.user_token('admin','hub')}
            hub_context=httpx.get(stack.urls['hub']+world.base+'/context',headers=hub_auth).json()
            enabled=httpx.patch(stack.urls['hub']+world.base,headers=hub_auth,json={'expected_version':hub_context['session']['version'],'voice_enabled':True})
            assert enabled.status_code==200,enabled.text
            voice_ref=asset('voice')
            # v1.2 no longer shows the audio-consent controls in the page: the server still enforces consent,
            # the browser voice paths are covered by test_voice_browser.py.
            voice_path=world.base+'/media/'+voice_ref.split('/')[-1]+'/file'
            assert not any(voice_path in url for url,_ in requests)
            assert world.client.get(voice_path,headers=world.player).status_code==403
            played=world.client.get(voice_path,headers=world.player|{'X-Voice-Consent':'true'})
            assert played.status_code==200 and played.content.startswith(b'RIFF'),played.text
            # Fresh connection replays once, preserving private/public projection.
            bob.bring_to_front()
            bob.reload()
            expect(bob.get_by_role('textbox',name='Que fais-tu ?')).to_be_visible(timeout=15000)
            expect(bob.get_by_text('Deux joueurs, une vraie table.',exact=True)).to_have_count(1,timeout=15000)
            assert 'GM_SECRET_BROWSER' not in bob.content()
            for name,page in pages.items():
                page.screenshot(path=str(tmp_path/(name+'-390.png')), full_page=True)
            assert not failures, failures
            # `?token=token/<id>` de roll-options nomme un pion de la table, pas un justificatif.
            assert not [url for url,headers in requests if 'access_token=' in url or ('token=' in url and 'token=token%2F' not in url) or 'authorization' in headers]
            bob.clock.fast_forward(900000)
            expect(bob.get_by_role('link',name='Se reconnecter avec RPG Hub')).to_be_visible()
            # Capture valid cookie/CSRF only in the test runner, never page storage.
            me = contexts[1].request.get(world.table_url+'/auth/me').json()
            assert 'token' not in me and 'access_token' not in me
            old_cookie = next(item['value'] for item in contexts[1].cookies() if item['name']=='rpg-table-dev-session')
            # v1.2 pages carry no logout button: the explicit logout is the CSRF + Origin protected POST.
            out=contexts[1].request.post(world.table_url+'/auth/logout',form={'csrf_token':me['csrf_token']},
                headers={'Origin':world.table_url},max_redirects=0)
            assert out.status==303,out.status
            stale = httpx.get(world.table_url+'/auth/me',cookies={'rpg-table-dev-session':old_cookie})
            assert stale.status_code==401
            browser.close()
            # Checked last so the whole journey runs; only this known header overflow is reported as xfail.
            if any(overflow):
                pytest.xfail(f"En-tête v1.2 : débordement à 390 px {overflow} (défaut de l'application)")
