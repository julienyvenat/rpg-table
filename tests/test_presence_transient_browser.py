"""Built React regression checks; explicit HTTP/WS doubles, no AI provider calls."""
import json
from pathlib import Path
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

playwright = pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect

STATIC = Path(__file__).resolve().parents[1] / 'rpg_table/static'


class Authority:
    def __init__(self):
        self.session = str(uuid4())
        self.action_id = str(uuid4())
        self.context_failures = self.heartbeat_failures = self.action_failures = self.post_failures = 0
        self.foreign_action = False
        self.heartbeat_calls = self.context_calls = 0
        self.posts, self.reconciles = [], []
        self.action = None
        self.context = {'session_id':self.session, 'subject':'user/alice', 'role':'player',
            'gm_type':'ai', 'session_state':'running', 'voice_enabled':False, 'name':'Transient adventure',
            'presence_ready':True, 'table_ready':True, 'agents_ready':True, 'agents_pending':False,
            'character_ref':'characters:character/'+str(uuid4()), 'participants':[]}
        self.me = {'subject':'user/alice', 'expires_at':int(time())+900,
            'csrf_token':'csrf-local-review', 'hub_origin':'https://hub.test'}

    @property
    def url(self):
        return 'https://table.test/sessions/'+self.session

    def existing(self, status='running'):
        self.action = {'action_id':'action/'+self.action_id, 'operation_id':str(uuid4()),
            'actor_sub':'user/alice', 'character_ref':self.context['character_ref'],
            'text':'Une action déjà acceptée', 'status':status, 'kind':'action',
            'cancel_requested':False, 'error_code':None, 'gm_turn_id':str(uuid4()),
            'last_upstream_seq':0, 'created_at':'2026-10-24T10:00:00Z'}
        return self.action

    def serve(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if path.startswith('/static/'):
            file = STATIC/path.removeprefix('/static/')
            return route.fulfill(body=file.read_bytes(), content_type='text/javascript' if file.suffix=='.js' else 'text/css')
        if path == '/auth/me': return route.fulfill(json=self.me)
        if path.endswith('/browser-context'):
            self.context_calls += 1
            if self.context_failures:
                self.context_failures -= 1
                return route.fulfill(status=503,json={'error':{'code':'service_unavailable'}})
            return route.fulfill(json=self.context)
        if path.endswith('/heartbeat'):
            self.heartbeat_calls += 1
            if self.heartbeat_failures:
                self.heartbeat_failures -= 1
                return route.fulfill(status=503,json={'error':{'code':'service_unavailable'}})
            return route.fulfill(json={})
        if path.endswith('/form-choices'):
            return route.fulfill(json={'items':[], 'total':0, 'next_offset':None, 'limit':50, 'offset':0})
        if path.endswith('/chat') and request.method == 'GET':
            return route.fulfill(json={'items':[], 'next_before_seq':None})
        if path.endswith('/media'):
            return route.fulfill(json={'items':[]})
        if path.endswith('/presentation'):
            return route.fulfill(json={'version':0,'server_time':time(), 'voice_enabled':False,
                'image':None, 'music':None, 'voice':None, 'npc':None})
        if path.endswith('/actions'):
            if request.method == 'POST':
                assert request.headers.get('x-csrf-token') == self.me['csrf_token']
                self.posts.append(request.post_data_json)
                value = self.action or self.existing()
                value['operation_id'] = self.posts[-1]['operation_id']
                if self.post_failures:
                    self.post_failures -= 1
                    return route.fulfill(status=503,json={'error':{'code':'service_unavailable'}})
                return route.fulfill(status=202,json=value)
            items = [self.action] if self.action else []
            if self.foreign_action:
                items = [{'action_id':'action/'+str(uuid4()),'actor_sub':'user/bob',
                          'kind':'action','status':'running'}] + items
            return route.fulfill(json={'items':items,'total':len(items), 'limit':200, 'offset':0})
        if path.endswith('/actions/'+self.action_id+'/reconcile'):
            self.reconciles.append(request.post_data_json)
            self.action['status'] = 'completed'
            return route.fulfill(json=self.action)
        if path.endswith('/actions/'+self.action_id):
            if self.action_failures:
                self.action_failures -= 1
                return route.fulfill(status=503,json={'error':{'code':'service_unavailable'}})
            return route.fulfill(json=self.action)
        if path.startswith('/api/'):
            return route.fulfill(status=404,json={'error':{'code':'not_found'}})
        return route.fulfill(body='<div id="root"></div><script type="module" src="/static/play/app.js"></script>',content_type='text/html')


def prepare(page, authority):
    page.clock.install()
    page.add_init_script('''window.testSockets=[];window.WebSocket=class {
      static OPEN=1;readyState=1;
      constructor(){window.testSockets.push(this);setTimeout(()=>this.onopen?.(),0);}
      send(text){const frame=JSON.parse(text);if(frame.type==='resume'){
        this.onmessage?.({data:JSON.stringify({v:1,type:'state.snapshot',payload:{version:1,last_seq:0,phase:'narrative',map:{width:10,height:10,cell_size:5,asset_ref:null},tokens:[],combat:null}})});
        this.onmessage?.({data:JSON.stringify({v:1,type:'session.ready',payload:{}})});
      }else if(frame.type==='ping')this.onmessage?.({data:JSON.stringify({v:1,type:'pong',payload:{}})});}
      drop(code){this.readyState=3;this.onclose?.({code});}
      close(){this.drop(1000);}
    };''')
    page.route('**/*', authority.serve)
    page.goto(authority.url)
    expect(page.get_by_role('heading',name='Transient adventure',exact=True)).to_be_visible()
    expect(page.get_by_text('En direct',exact=True)).to_be_visible()


def assert_presence_kept(page):
    expect(page.get_by_role('button',name='Rejoindre la session',exact=True)).to_have_count(0)
    expect(page.get_by_role('link',name='Se reconnecter avec RPG Hub',exact=True)).to_have_count(0)
    expect(page.get_by_role('heading',name='Transient adventure',exact=True)).to_be_visible()


def test_heartbeat_503_keeps_presence_and_pending_action_without_reposting():
    authority = Authority()
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width':390,'height':844})
        try:
            prepare(page,authority)
            page.get_by_role('textbox',name='Votre message',exact=True).fill('Je cherche un passage.')
            page.get_by_role('button',name='Agir avec le MJ IA',exact=True).click()
            page.wait_for_function('() => document.querySelector("textarea").value === ""')
            assert len(authority.posts)==1
            authority.action_failures=1
            with page.expect_response(lambda r:r.url.endswith('/actions/'+authority.action_id) and r.status==503):
                page.clock.fast_forward(2100)
            authority.heartbeat_failures=1
            with page.expect_response(lambda r:r.url.endswith('/heartbeat') and r.status==503):
                page.clock.fast_forward(31000)
            expect(page.locator('.notice[data-case="link_flicker"]')).to_contain_text('ton action est gardée')  # registre dans l'univers (ME-1)
            expect(page.get_by_role('heading',name='Transient adventure',exact=True)).to_be_visible()
            assert authority.heartbeat_calls>=1
            assert_presence_kept(page)
            page.get_by_role('textbox',name='Votre message',exact=True).fill('Même intention, ne pas renvoyer.')
            expect(page.get_by_role('button',name='Agir avec le MJ IA',exact=True)).to_be_disabled()
            with page.expect_response(lambda r:r.url.endswith('/heartbeat') and r.status==200):
                page.clock.fast_forward(31000)
            assert authority.heartbeat_calls>=2
            assert_presence_kept(page)
            assert len(authority.posts)==1 and not authority.reconciles
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        finally:
            browser.close()


def test_socket_1008_context_503_recovers_without_a_new_presence_authorization():
    authority=Authority()
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            prepare(page,authority)
            authority.context_failures=1
            prior=authority.context_calls
            with page.expect_response(lambda r:r.url.endswith('/browser-context') and r.status==503):
                page.evaluate('window.testSockets.at(-1).drop(1008)')
            page.wait_for_function('() => window.testSockets.at(-1).readyState === 3')
            assert_presence_kept(page)
            with page.expect_response(lambda r:r.url.endswith('/browser-context') and r.status==200):
                page.clock.fast_forward(31000)
            assert authority.context_calls>prior+1
            assert_presence_kept(page)
            expect(page.get_by_text('En direct',exact=True)).to_be_visible()
            assert not authority.posts
        finally:
            browser.close()


@pytest.mark.parametrize('status',['running','uncertain'])
def test_reload_resumes_existing_action_and_never_submits_the_text_again(status):
    authority=Authority()
    authority.existing(status)
    authority.foreign_action=True
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            prepare(page,authority)
            page.get_by_role('textbox',name='Votre message',exact=True).fill('Ne pas dupliquer le tour déjà accepté.')
            expect(page.get_by_role('button',name='Agir avec le MJ IA',exact=True)).to_be_disabled()
            assert_presence_kept(page)
            page.reload()
            expect(page.get_by_role('heading',name='Transient adventure',exact=True)).to_be_visible()
            page.get_by_role('textbox',name='Votre message',exact=True).fill('Nouvelle saisie après rechargement.')
            expect(page.get_by_role('button',name='Agir avec le MJ IA',exact=True)).to_be_disabled()
            assert not authority.posts
            if status=='uncertain':
                page.get_by_role('button',name='Vérifier le tour en cours',exact=True).click()
                expect(page.get_by_role('button',name='Vérifier le tour en cours',exact=True)).to_have_count(0)
                expect(page.get_by_role('button',name='Agir avec le MJ IA',exact=True)).to_be_enabled()
                assert len(authority.reconciles)==1 and not authority.posts
        finally:
            browser.close()


def test_ambiguous_accepted_post_is_retried_with_the_original_operation_and_payload():
    authority=Authority()
    authority.post_failures=1
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            prepare(page,authority)
            page.get_by_role('textbox',name='Votre message',exact=True).fill('Je cherche un passage caché.')
            with page.expect_response(lambda r:r.url.endswith('/actions') and r.request.method=='POST' and r.status==503):
                page.get_by_role('button',name='Agir avec le MJ IA',exact=True).click()
            expect(page.get_by_role('button',name='Reprendre l’envoi de cette action',exact=True)).to_be_enabled()
            assert len(authority.posts)==1 and authority.action is not None
            assert_presence_kept(page)
            page.get_by_role('textbox',name='Votre message',exact=True).fill('Texte modifié qui ne doit pas remplacer le tour accepté.')
            with page.expect_response(lambda r:r.url.endswith('/actions') and r.request.method=='POST' and r.status==202):
                page.get_by_role('button',name='Reprendre l’envoi de cette action',exact=True).click()
            expect(page.get_by_role('button',name='Agir avec le MJ IA',exact=True)).to_be_disabled()
            assert len(authority.posts)==2 and authority.posts[0]==authority.posts[1]
            assert authority.posts[0]['text']=='Je cherche un passage caché.'
            assert authority.posts[0]['operation_id']==authority.action['operation_id']
            assert not authority.reconciles
        finally:
            browser.close()


def test_idle_1013_reconnects_the_socket_without_replaying_the_running_action():
    authority=Authority()
    authority.existing('running')
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            prepare(page,authority)
            page.get_by_role('textbox',name='Votre message',exact=True).fill('Attendre le tour en cours.')
            expect(page.get_by_role('button',name='Agir avec le MJ IA',exact=True)).to_be_disabled()
            page.evaluate('window.testSockets.at(-1).drop(1013)')
            page.clock.fast_forward(1100)
            page.wait_for_function('() => window.testSockets.length > 1')
            expect(page.get_by_text('En direct',exact=True)).to_be_visible()
            assert_presence_kept(page)
            expect(page.get_by_role('button',name='Agir avec le MJ IA',exact=True)).to_be_disabled()
            assert not authority.posts and not authority.reconciles
        finally:
            browser.close()
