"""Accès rapide (ART-1, ART-2) : le MJ et le joueur déjà assis dans la partie rejoignent leur place sans clic.

Vrai bundle React ; le hub et la table sont des doubles explicites, comme dans test_presence_browser.py.
"""
from pathlib import Path
from time import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from playwright.sync_api import sync_playwright, expect

STATIC=Path(__file__).resolve().parents[1]/'rpg_table/static'


def open_table(role,seat,*,granted=True):
    session=str(uuid4())
    context={'session_id':session,'subject':'user/alice','role':role,'gm_type':'ai','session_state':'running',
             'voice_enabled':False,'name':'Le phare','presence_ready':False,'table_ready':False,'agents_ready':False,
             'agents_pending':False,'character_ref':None,
             'participants':[{'subject':'user/bob','role':'player','character_ref':'characters:character/other'}]
                            +([{'subject':'user/alice','role':role,'character_ref':seat}] if seat else [])}
    me={'subject':'user/alice','expires_at':int(time())+900,'csrf_token':'csrf-test','hub_origin':'https://hub.test'}
    posts=[]
    def serve(route):
        path=urlsplit(route.request.url).path
        if path.startswith('/static/'):
            file=STATIC/path.removeprefix('/static/')
            return route.fulfill(body=file.read_bytes(),content_type='text/javascript' if file.suffix=='.js' else 'text/css')
        if path=='/auth/me':return route.fulfill(json=me)
        if path.endswith('/browser-context'):return route.fulfill(json=context)
        if path=='/auth/presence/start':
            # Le vrai serveur passe par le hub (sans connexion ni clic quand sa session est ouverte) puis revient ici.
            posts.append({k:v[0] for k,v in parse_qs(route.request.post_data or '').items()})
            context['presence_ready']=granted
            # (Playwright ne suit pas un 303 simulé sur une navigation : le double renvoie à la partie par script.)
            return route.fulfill(body='<script>location.replace("/sessions/'+session+'")</script>',content_type='text/html')
        return route.fulfill(body='<div id="root"></div><script type="module" src="/static/play/app.js"></script>',content_type='text/html')
    return session,context,posts,serve


@pytest.mark.parametrize('role,seat',[('player','characters:character/hero'),('gm',None)])
def test_a_seated_reader_rejoins_the_table_without_a_click(role,seat):
    session,_,posts,serve=open_table(role,seat)
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page()
        page.route('**/*',serve)
        page.goto('https://table.test/sessions/'+session)
        expect(page.get_by_role('heading',name='Le décor attend votre groupe')).to_be_visible()
        assert posts==[{'csrf_token':'csrf-test','return_to':'/sessions/'+session}]
        # Rien ne reste dans le stockage du navigateur une fois la place rejointe.
        assert page.evaluate('Object.keys(localStorage).length+Object.keys(sessionStorage).length')==0
        browser.close()


def test_the_automatic_join_is_tried_once_then_the_button_remains():
    session,_,posts,serve=open_table('player','characters:character/hero',granted=False)
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page()
        page.route('**/*',serve)
        page.goto('https://table.test/sessions/'+session)
        page.wait_for_url('**/sessions/'+session)
        page.wait_for_timeout(1000)
        expect(page.get_by_role('button',name='Rejoindre la session')).to_be_visible()
        assert len(posts)==1
        browser.close()


def test_a_player_not_yet_seated_in_this_game_joins_with_the_button():
    """Pas encore assis dans cette partie (ou seule la fiche d'un autre joueur est connue) : rien ne part sans son clic."""
    session,_,posts,serve=open_table('player',None)
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page()
        page.route('**/*',serve)
        page.goto('https://table.test/sessions/'+session)
        expect(page.get_by_role('button',name='Rejoindre la session')).to_be_visible()
        page.wait_for_timeout(500)
        assert posts==[]
        page.get_by_role('button',name='Rejoindre la session').click()
        expect(page.get_by_role('heading',name='Le décor attend votre groupe')).to_be_visible()
        assert len(posts)==1
        browser.close()
