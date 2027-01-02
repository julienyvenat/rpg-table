"""Actual built Play UI with explicit HTTP/WS doubles; no model/provider calls."""
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from tests.test_modes_browser import HELP_SEEN_ANY
from tests.test_presence_transient_browser import Authority, playwright
from playwright.sync_api import expect


class ChatAuthority(Authority):
    def __init__(self):
        super().__init__()
        self.context['participants'] = [
            {'subject':'user/alice','role':'player','character_ref':self.context['character_ref']},
            {'subject':'user/bob','role':'gm','character_ref':None}]
        self.messages, self.chat_posts, self.chat_reads = [], [], []
        self.chat_failures = 0
        self.history_failures = 0
        self.restoring = False
        self.older = self.event('Ancien message', seq=1)
        self.messages.append(self.event('<img src=x onerror="window.chatXss=1">', seq=10))

    def event(self, text, channel='adventure', seq=None):
        return {'v':1,'type':'chat.message','event_id':str(uuid4()),
            'seq':seq or len(self.messages)+20,'created_at':'2026-11-08T12:30:00Z',
            'payload':{'actor_sub':'user/bob','author_role':'gm','channel':channel,'text':text}}

    def serve(self, route):
        req = route.request
        parsed = urlsplit(req.url)
        if parsed.path.endswith('/chat'):
            if req.method == 'POST':
                assert req.headers.get('x-csrf-token') == self.me['csrf_token']
                body = req.post_data_json
                self.chat_posts.append(body)
                if not any(e['payload'].get('operation_id') == body['operation_id'] for e in self.messages):
                    event = self.event(body['text'], body['channel'])
                    event['payload'].update(actor_sub='user/alice',author_role='player',operation_id=body['operation_id'])
                    self.messages.append(event)
                if self.chat_failures:
                    self.chat_failures -= 1
                    return route.fulfill(status=503,json={'error':{'code':'service_unavailable'}})
                return route.fulfill(status=201,json=self.messages[-1])
            query = parse_qs(parsed.query)
            self.chat_reads.append(query)
            if self.history_failures:
                self.history_failures -= 1
                return route.fulfill(status=503,json={'error':{'code':'service_unavailable'}})
            channel = query.get('channel',['adventure'])[0]
            older = 'before_seq' in query
            items = [self.older] if older else [e for e in self.messages if e['payload']['channel']==channel]
            return route.fulfill(json={'items':items,'next_before_seq':None if older or channel=='ooc' else 10})
        return super().serve(route)


SOCKET='''window.testSockets=[];window.WebSocket=class {
      static OPEN=1;readyState=1;
      constructor(){window.testSockets.push(this);setTimeout(()=>this.onopen?.(),0);}
      send(text){const frame=JSON.parse(text);if(frame.type==='resume'){
        this.onmessage?.({data:JSON.stringify({v:1,type:'state.snapshot',payload:{version:1,last_seq:0,phase:'narrative',map:{width:10,height:10,cell_size:5,asset_ref:null},tokens:[],combat:null}})});
        this.onmessage?.({data:JSON.stringify({v:1,type:'session.ready',payload:{}})});
      }else if(frame.type==='ping')this.onmessage?.({data:JSON.stringify({v:1,type:'pong',payload:{}})});}
      drop(code){this.readyState=3;this.onclose?.({code});}
      close(){this.drop(1000);}
    };'''


def prepare(page, authority):
    page.clock.install()
    page.add_init_script(HELP_SEEN_ANY)
    page.add_init_script(SOCKET)
    page.route('**/*', authority.serve)
    page.goto(authority.url)
    expect(page.get_by_role('heading',name='Transient adventure',exact=True)).to_be_visible()
    expect(page.locator('.composer')).to_be_visible()


def emit(page, event):
    page.evaluate('(event) => window.testSockets.at(-1).onmessage({data:JSON.stringify(event)})',event)


@pytest.mark.parametrize('width',[390,1440])
def test_channels_drafts_pagination_presence_xss_and_explicit_ai(width):
    authority = ChatAuthority()
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width':width,'height':900})
        errors=[]
        page.on('pageerror', lambda error: errors.append(str(error)))
        try:
            prepare(page,authority)
            feed=page.get_by_role('log',name='Fil de l’aventure',exact=True)
            expect(feed.get_by_text('<img src=x onerror="window.chatXss=1">',exact=True)).to_be_visible()
            assert not page.evaluate('Boolean(window.chatXss)')
            assert feed.locator('img').count()==0
            expect(feed.locator('time')).to_have_attribute('datetime','2026-11-08T12:30:00Z')
            emit(page,{'v':1,'type':'presence.updated','payload':{'subjects':['user/alice','user/bob']}})
            expect(page.locator('.chat-members .online-dot')).to_have_count(2)
            emit(page,{'v':1,'type':'presence.updated','payload':{'subjects':['user/alice']}})
            expect(page.locator('.chat-members .offline-dot')).to_have_count(1)
            page.get_by_role('button',name='Messages précédents',exact=True).click()
            expect(feed.get_by_text('Ancien message',exact=True)).to_be_visible()
            assert any(q.get('before_seq')==['10'] for q in authority.chat_reads)
            textbox=page.get_by_role('textbox',name='Que fais-tu ?',exact=True)
            textbox.fill('Brouillon aventure')
            page.get_by_role('button',name='# Hors-jeu',exact=True).click()
            expect(textbox).to_have_value('')
            textbox.fill('Brouillon hors-jeu')
            expect(page.locator('.composer button.primary')).to_have_text('Envoyer')  # hors-jeu : le chat, jamais le MJ IA
            page.get_by_role('button',name='# Aventure',exact=True).click()
            expect(textbox).to_have_value('Brouillon aventure')
            page.get_by_role('button',name='# Hors-jeu',exact=True).click()
            expect(textbox).to_have_value('Brouillon hors-jeu')
            textbox.press('Enter')
            expect(textbox).to_have_value('')
            expect(page.get_by_role('log',name='Fil hors-jeu').get_by_text('Brouillon hors-jeu',exact=True)).to_be_visible()
            assert len(authority.chat_posts)==1 and authority.chat_posts[0]['channel']=='ooc'
            assert not authority.posts
            emit(page,authority.event('Une parole en aventure'))
            expect(page.get_by_role('button',name='# Aventure1',exact=True)).to_be_visible()
            page.get_by_role('button',name='# Aventure1',exact=True).click()
            expect(textbox).to_have_value('Brouillon aventure')
            page.locator('.composer button.primary').click()
            expect(textbox).to_have_value('')
            assert len(authority.posts)==1 and len(authority.chat_posts)==1
            queued=authority.event('Brouillon aventure',seq=100)
            queued['type']='action.queued'
            queued['payload']['actor_sub']='user/alice'
            emit(page,queued)
            expect(feed.get_by_text('Au MJ IA',exact=True)).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert not errors
        finally:
            browser.close()


def test_lost_chat_receipt_retries_same_operation_and_channel_without_ai():
    authority=ChatAuthority()
    authority.chat_failures=1
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            prepare(page,authority)
            textbox=page.get_by_role('textbox',name='Que fais-tu ?',exact=True)
            # YVE-552 : en aventure, le bouton agit par le MJ IA ; un message au MJ seul (privé) reste un chat ordinaire.
            page.get_by_role('button',name='Au MJ seulement').click()
            textbox.fill('Message accepté mais réponse perdue')
            page.locator('.composer button.primary').click()
            expect(page.get_by_role('button',name='Réessayer',exact=True)).to_be_enabled()
            expect(textbox).to_be_disabled()
            page.get_by_role('button',name='# Hors-jeu',exact=True).click()
            textbox.fill('Autre brouillon conservé')
            expect(page.locator('.composer button.primary')).to_be_disabled()
            page.get_by_role('button',name='# Aventure',exact=True).click()
            page.get_by_role('button',name='Réessayer',exact=True).click()
            expect(textbox).to_have_value('')
            assert len(authority.chat_posts)==2 and authority.chat_posts[0]==authority.chat_posts[1]
            assert len([m for m in authority.messages if m['payload']['text']=='Message accepté mais réponse perdue'])==1
            assert not authority.posts
            page.get_by_role('button',name='# Hors-jeu',exact=True).click()
            expect(textbox).to_have_value('Autre brouillon conservé')
        finally:
            browser.close()


def test_history_failure_and_action_restore_loading_do_not_start_ai():
    authority=ChatAuthority()
    authority.history_failures=1
    held=[]
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            # Keep the real built UI's action recovery unresolved while chat loads.
            page.clock.install()
            page.route('**/*',authority.serve)
            page.route('**/actions?*',lambda route:held.append(route))
            # Lots 1-5: game screens mount once the table snapshot is synchronised.
            page.add_init_script(HELP_SEEN_ANY)
            page.add_init_script(SOCKET)
            page.goto(authority.url)
            expect(page.get_by_role('heading',name='Transient adventure',exact=True)).to_be_visible()
            expect(page.get_by_text('L’historique est indisponible. Changez de salon pour réessayer.',exact=True)).to_be_visible()
            textbox=page.get_by_role('textbox',name='Que fais-tu ?',exact=True)
            textbox.fill('Bonjour sans solliciter le MJ')
            expect(page.locator('.composer button.primary')).to_be_disabled()  # l'action attend la reprise de la file (YVE-552 : un seul bouton)
            # Hors-jeu : un message ordinaire part tout de suite, sans solliciter le MJ IA.
            page.get_by_role('button',name='# Hors-jeu',exact=True).click()
            textbox.fill('Bonjour sans solliciter le MJ')
            page.locator('.composer button.primary').click()
            expect(textbox).to_have_value('')
            assert len(authority.chat_posts)==1 and authority.chat_posts[0]['channel']=='ooc' and not authority.posts
            page.get_by_role('button',name='# Aventure',exact=True).click()
            assert len(held)==1
            held.pop().fulfill(json={'items':[],'total':0,'limit':200,'offset':0})
            textbox.fill('Une intention possible')
            expect(page.locator('.composer button.primary')).to_be_enabled()
            page.get_by_role('button',name='# Hors-jeu',exact=True).click()
            expect(page.get_by_text('L’historique est indisponible. Changez de salon pour réessayer.',exact=True)).to_have_count(0)
            assert not authority.posts
        finally:
            for route in held:
                route.fulfill(json={'items':[],'total':0})
            browser.close()


@pytest.mark.parametrize('status',[403,422])
def test_definitive_chat_rejection_keeps_editable_draft(status):
    authority=ChatAuthority()
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            prepare(page,authority)
            def reject(route):
                if route.request.method=='POST':
                    return route.fulfill(status=status,json={'error':{'code':'forbidden' if status==403 else 'invalid_message'}})
                return authority.serve(route)
            page.route('**/chat',reject)
            textbox=page.get_by_role('textbox',name='Que fais-tu ?',exact=True)
            page.get_by_role('button',name='Au MJ seulement').click()  # un chat ordinaire : en aventure, le bouton agit par le MJ IA
            textbox.fill('Texte rejeté à corriger')
            page.locator('.composer button.primary').click()
            expect(textbox).to_be_enabled()
            expect(textbox).to_have_value('Texte rejeté à corriger')
            expect(page.get_by_role('button',name='Réessayer',exact=True)).to_have_count(0)
            textbox.fill('Texte corrigé')
            page.unroute('**/chat',reject)
            page.locator('.composer button.primary').click()
            expect(textbox).to_have_value('')
            assert len(authority.chat_posts)==1 and authority.chat_posts[0]['text']=='Texte corrigé'
            assert not authority.posts
        finally:
            browser.close()


def test_changed_identity_purges_live_feed_and_ignores_late_old_socket():
    authority=ChatAuthority()
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            prepare(page,authority)
            emit(page,authority.event('Message live du contexte précédent',seq=80))
            expect(page.get_by_text('Message live du contexte précédent',exact=True)).to_be_visible()
            emit(page,{'v':1,'type':'presence.updated','payload':{'subjects':['user/alice','user/bob']}})
            expect(page.locator('.chat-members .online-dot')).to_have_count(2)
            textbox=page.get_by_role('textbox',name='Que fais-tu ?',exact=True)
            textbox.fill('Brouillon privé Alice à purger')
            # A real subject change returned by browser-context recovery remounts
            # PartyChat and resets the hook's replay cursor, seen IDs and roster.
            authority.me['subject']='user/bob'
            authority.context['subject']='user/bob'
            page.evaluate('window.retiredSocket=window.testSockets.at(-1);window.retiredSocket.drop(1008)')
            page.wait_for_function('() => window.testSockets.length >= 2 && window.testSockets.at(-1).readyState === 1')
            expect(page.get_by_text('Message live du contexte précédent',exact=True)).to_have_count(0)
            expect(textbox).to_have_value('')
            expect(page.locator('.composer button.primary')).to_be_disabled()
            expect(page.locator('.chat-members .online-dot')).to_have_count(0)
            late=authority.event('Réponse périmée à ignorer',seq=999)
            page.evaluate('(event) => window.retiredSocket.onmessage({data:JSON.stringify(event)})',late)
            page.evaluate('window.retiredSocket.onmessage({data:JSON.stringify({v:1,type:"presence.updated",payload:{subjects:["user/alice","user/bob"]}})})')
            # A current-socket event provides the render barrier; the old event
            # and old presence must remain absent after it is processed.
            emit(page,authority.event('Message du contexte actuel',seq=81))
            expect(page.get_by_text('Message du contexte actuel',exact=True)).to_be_visible()
            expect(page.get_by_text('Réponse périmée à ignorer',exact=True)).to_have_count(0)
            expect(page.locator('.chat-members .online-dot')).to_have_count(0)
            assert not authority.posts and not authority.chat_posts
        finally:
            browser.close()


def test_action_restore_waits_until_table_is_ready():
    authority=ChatAuthority()
    authority.context['table_ready']=False
    reads=[]
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            page.clock.install()
            page.route('**/*',authority.serve)
            def actions(route):
                if route.request.method=='GET':
                    reads.append(route.request.url)
                return authority.serve(route)
            page.route('**/actions?*',actions)
            page.add_init_script(HELP_SEEN_ANY)
            page.add_init_script(SOCKET)
            page.goto(authority.url)
            expect(page.get_by_role('heading',name='Le décor attend votre groupe',exact=True)).to_be_visible()
            # Execute the readiness poll with the table still absent: recovery
            # must not issue an actions request against an uncreated table.
            with page.expect_response(lambda r:r.url.split('?')[0].endswith('/browser-context')):
                page.clock.fast_forward(5100)
            assert not reads and not authority.posts
            authority.context['table_ready']=True
            with page.expect_response(lambda r:'/actions?limit=200&offset=0' in r.url):
                page.clock.fast_forward(5100)
            textbox=page.get_by_role('textbox',name='Que fais-tu ?',exact=True)
            textbox.fill('La table est maintenant prête')
            expect(page.locator('.composer button.primary')).to_be_enabled()
            assert len(reads)==1 and not authority.posts
            page.get_by_role('button',name='# Hors-jeu',exact=True).click()
            textbox.fill('La table est maintenant prête')
            page.locator('.composer button.primary').click()
            expect(textbox).to_have_value('')
            assert len(authority.chat_posts)==1 and not authority.posts
        finally:
            browser.close()


def test_failed_ai_events_never_claim_success_or_expose_provider_details():
    authority=ChatAuthority()
    with playwright.sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':390,'height':844})
        try:
            prepare(page,authority)
            for index,kind in enumerate(['agent.error','action.failed']):
                event=authority.event('',seq=100+index)
                event['type']=kind
                event['payload']={'error':'provider-auth-secret-details','data':{'error':'provider-auth-secret-details'}}
                emit(page,event)
            feed=page.get_by_role('log',name='Fil de l’aventure',exact=True)
            expect(feed.get_by_text('Action terminée.',exact=True)).to_have_count(0)
            expect(feed.get_by_text('provider-auth-secret-details',exact=False)).to_have_count(0)
            expect(feed.get_by_text('Le tour a été interrompu. Regarde où en est la partie avant de refaire ton action.',exact=True)).to_be_visible()
            expect(feed.get_by_text('Le MJ IA ne répond plus. L’hôte s’en occupe : ton message et la table sont gardés.',exact=True)).to_be_visible()
            assert not authority.posts and not authority.chat_posts
        finally:
            browser.close()
