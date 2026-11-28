"""Three actual browser contexts: two players and GM, real Hub PKCE/presence.

Only the pre-existing scripted LLM/image providers are synthetic. No JWT is
installed in a browser, no table/character association is seeded through SQL.
"""
import json
from urllib.parse import urlsplit
from uuid import uuid4
from time import monotonic, sleep

import httpx
from playwright.sync_api import expect, sync_playwright

from tests.support.human_stack import human_world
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
            contexts, pages, failures, requests = [], {}, [], []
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
                page.on('console', lambda message: failures.append(message.text+' ('+urlsplit(message.location.get('url','')).path+')') if message.type=='error' else None)
                page.on('request', lambda request: requests.append((request.url,request.headers)))
                page.goto(world.table_url+'/sessions/'+world.base.split('/')[-1])
                page.get_by_role('button',name='Rejoindre la session').click()
                expect(page.get_by_role('heading',name='Le décor attend votre groupe',exact=True)).to_be_visible()
                cookie = next(item for item in context.cookies() if item['name']=='rpg-table-dev-session')
                assert cookie['httpOnly'] and cookie['sameSite']=='Lax' and '.' not in cookie['value']
                assert page.evaluate('Object.keys(localStorage).length+Object.keys(sessionStorage).length') == 0
            gm, alice, bob = (pages[name] for name in ('admin','alice','bob'))
            # A player's GET has not implicitly initialized any table.
            assert world.client.get(world.base+'/state',headers=world.gm).status_code == 404
            gm.get_by_role('button',name='Préparer la table',exact=True).click()
            for page in pages.values():
                expect(page.get_by_text('En direct',exact=True)).to_be_visible(timeout=15000)
            gm.get_by_label('Personnage ou créature').select_option(world.ref)
            gm.get_by_label('Nom du pion',exact=True).fill('Elarion')
            with gm.expect_response(lambda response:response.url.endswith('/tokens') and response.request.method=='POST') as created:
                gm.get_by_role('button',name='Ajouter le pion').click()
            assert created.value.status==200,created.value.text()
            expect(alice.get_by_role('button',name='Elarion, 1, 1')).to_be_visible()
            gm.get_by_label('Personnage ou créature').select_option('characters:'+character['id'])
            gm.get_by_label('Nom du pion',exact=True).fill('Liora')
            gm.get_by_label('Colonne',exact=True).fill('3')
            with gm.expect_response(lambda response:response.url.endswith('/tokens') and response.request.method=='POST') as created:
                gm.get_by_role('button',name='Ajouter le pion').click()
            assert created.value.status==200,created.value.text()
            expect(bob.get_by_role('button',name='Liora, 3, 1')).to_be_visible()
            # Authority projection: each player can move only their own character.
            assert alice.get_by_role('button',name='Liora, 3, 1').is_disabled()
            assert bob.get_by_role('button',name='Elarion, 1, 1').is_disabled()
            own = alice.get_by_role('button',name='Elarion, 1, 1')
            own.focus(); own.press('ArrowRight')
            expect(bob.get_by_role('button',name='Elarion, 2, 1')).to_be_visible()
            alice.get_by_label('Votre message',exact=True).fill('Deux joueurs, une vraie table.')
            alice.get_by_role('button',name='Envoyer le message').click()
            expect(bob.get_by_text('Deux joueurs, une vraie table.',exact=True)).to_be_visible()
            bob.get_by_label('Expression',exact=True).fill('1d20+2')
            bob.get_by_label('Raison',exact=True).fill('Observer le chemin')
            bob.get_by_role('button',name='Lancer les dés',exact=True).click()
            expect(alice.get_by_text('Jet autoritaire',exact=True)).to_be_visible()
            # Live rolls are revealed in the dice tray after a short suspense; the total comes from the table.
            tray=alice.locator('.dice-tray')
            expect(tray).to_contain_text('1d20+2',timeout=5000)
            expect(alice.locator('.dice-tray.revealed')).to_contain_text('Observer le chemin',timeout=5000)
            gm.get_by_label('Récit officiel',exact=True).fill('La porte s’ouvre sur la vallée.')
            gm.get_by_role('button',name='Publier la narration').click()
            expect(alice.get_by_role('log',name='Fil de l’aventure').get_by_text('La porte s’ouvre sur la vallée.',exact=True)).to_be_visible()
            # The same narration is staged like a visual novel, written out then complete.
            stage=alice.get_by_role('region',name='Le récit')
            expect(stage.get_by_text('Le Maître de jeu',exact=True)).to_be_visible()
            expect(stage.locator('.dialogue .typed')).to_have_text('La porte s’ouvre sur la vallée.',timeout=10000)
            published=world.client.get(world.base+'/events',headers=world.gm).json()['items']
            assert next(event for event in published if event['type']=='narration.published')['payload']['lang']=='fr'
            gm.get_by_label('Narration réservée au MJ',exact=True).check()
            gm.get_by_label('Récit officiel',exact=True).fill('GM_SECRET_BROWSER')
            gm.get_by_role('button',name='Publier la narration').click()
            expect(gm.get_by_role('log',name='Fil de l’aventure').get_by_text('GM_SECRET_BROWSER',exact=True)).to_be_visible()
            for page in (alice,bob):
                assert 'GM_SECRET_BROWSER' not in page.content()
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            gm.get_by_role('button',name='Relier les agents pour les conseils').click()
            expect(gm.get_by_role('button',name='Demander un conseil privé')).to_be_enabled(timeout=15000)
            world.llm(op='consult_script',kind='narrator')
            gm.get_by_label('Votre question privée',exact=True).fill('Que se cache-t-il dans la cave ?')
            gm.get_by_role('button',name='Demander un conseil privé').click()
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
            expect(alice.get_by_role('img',name='Illustration de la scène')).to_be_visible(timeout=15000)
            assert alice.get_by_role('img',name='Illustration de la scène').evaluate('(image)=>image.complete&&image.naturalWidth>0')
            hub_auth={'Authorization':'Bearer '+stack.user_token('admin','hub')}
            hub_context=httpx.get(stack.urls['hub']+world.base+'/context',headers=hub_auth).json()
            enabled=httpx.patch(stack.urls['hub']+world.base,headers=hub_auth,json={'expected_version':hub_context['session']['version'],'voice_enabled':True})
            assert enabled.status_code==200,enabled.text
            voice_ref=asset('voice')
            alice.reload()
            expect(alice.get_by_label('Langue du récit')).to_have_value('fr')
            expect(alice.get_by_role('button',name='Charger l’audio')).to_be_disabled()
            voice_path='/media/'+voice_ref.split('/')[-1]+'/file'
            assert not any(voice_path in url for url,_ in requests)
            alice.get_by_label('J’autorise la lecture audio sur cet appareil').check()
            alice.get_by_role('button',name='Charger l’audio').click()
            expect(alice.locator('audio')).to_be_visible()
            assert alice.locator('audio').evaluate('(audio)=>audio.paused&&!audio.autoplay')
            assert any(voice_path in url and headers.get('x-voice-consent')=='true' for url,headers in requests)
            alice.get_by_label('J’autorise la lecture audio sur cet appareil').uncheck()
            expect(alice.locator('audio')).to_have_count(0)
            # Fresh connection replays once, preserving private/public projection.
            bob.bring_to_front()
            bob.reload()
            expect(bob.get_by_text('En direct',exact=True)).to_be_visible(timeout=15000)
            expect(bob.get_by_text('Deux joueurs, une vraie table.',exact=True)).to_have_count(1,timeout=15000)
            assert 'GM_SECRET_BROWSER' not in bob.content()
            for name,page in pages.items():
                page.screenshot(path=str(tmp_path/(name+'-390.png')), full_page=True)
            assert not failures, failures
            assert not any('access_token=' in url or 'token=' in url or 'authorization' in headers for url,headers in requests)
            bob.clock.fast_forward(900000)
            expect(bob.get_by_role('link',name='Se reconnecter avec RPG Hub')).to_be_visible()
            # Capture valid cookie/CSRF only in the test runner, never page storage.
            me = contexts[1].request.get(world.table_url+'/auth/me').json()
            assert 'token' not in me and 'access_token' not in me
            old_cookie = next(item['value'] for item in contexts[1].cookies() if item['name']=='rpg-table-dev-session')
            alice.get_by_role('button',name='Déconnexion',exact=True).click()
            expect(alice.get_by_role('heading',name='Rejoindre votre table')).to_be_visible()
            assert alice.url==world.table_url+'/auth/manual'
            stale = httpx.get(world.table_url+'/auth/me',cookies={'rpg-table-dev-session':old_cookie})
            assert stale.status_code==401
            browser.close()
