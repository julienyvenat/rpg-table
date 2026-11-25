"""Actual built React behavior; HTTP and WebSocket authorities are explicit doubles."""
import json
from pathlib import Path
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from playwright.sync_api import sync_playwright, expect

STATIC=Path(__file__).resolve().parents[1]/'rpg_table/static'

@pytest.mark.parametrize('trigger',['heartbeat_presence','socket_presence','heartbeat_session'])
def test_presence_loss_does_not_masquerade_as_a_lost_login(trigger):
    session=str(uuid4())
    context={'session_id':session,'subject':'user/alice','role':'player','gm_type':'ai',
             'session_state':'running','voice_enabled':False,'name':'Adventure','presence_ready':True,
             'table_ready':True,'agents_ready':False,'agents_pending':False,'character_ref':None,'participants':[]}
    expired={'value':False}
    me={'subject':'user/alice','expires_at':int(time())+900,'csrf_token':'csrf-test','hub_origin':'https://hub.test'}
    def serve(route):
        path=urlsplit(route.request.url).path
        if path.startswith('/static/'):
            file=STATIC/path.removeprefix('/static/')
            return route.fulfill(body=file.read_bytes(),content_type='text/javascript' if file.suffix=='.js' else 'text/css')
        if path=='/auth/me':return route.fulfill(json=me)
        if path.endswith('/browser-context'):return route.fulfill(json=context)
        if path.endswith('/media'):return route.fulfill(json={'items':[]})
        if path.endswith('/heartbeat'):
            expired['value']=True
            context['presence_ready']=False
            code='unauthorized' if trigger=='heartbeat_session' else 'presence_authorization_required'
            return route.fulfill(status=401,json={'error':{'code':code}})
        return route.fulfill(body='<div id="root"></div><script type="module" src="/static/play/app.js"></script>',content_type='text/html')
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page()
        page.clock.install()
        page.add_init_script('''window.WebSocket=class {
          static OPEN=1;readyState=1;
          constructor(){window.testSocket=this;setTimeout(()=>this.onopen?.(),0);}
          send(text){if(JSON.parse(text).type==='resume')this.onmessage?.({data:JSON.stringify({v:1,type:'state.snapshot',payload:{version:1,last_seq:0,phase:'narrative',map:{width:10,height:10,cell_size:5,asset_ref:null},tokens:[],combat:null}})});}
          close(){this.readyState=3;this.onclose?.({code:1000});}
        };''')
        page.route('**/*',serve)
        page.goto('https://table.test/sessions/'+session)
        expect(page.get_by_role('heading',name='Adventure',exact=True)).to_be_visible()
        if trigger=='socket_presence':
            context['presence_ready']=False
            page.evaluate('window.testSocket.onclose({code:1008})')
        else:
            page.clock.fast_forward(31000)
        if trigger=='heartbeat_session':
            expect(page.get_by_role('heading',name='Retrouver votre aventure')).to_be_visible()
            expect(page.get_by_role('link',name='Se reconnecter avec RPG Hub')).to_be_visible()
        else:
            expect(page.get_by_role('button',name='Rejoindre la session')).to_be_visible()
            expect(page.get_by_role('heading',name='Retrouver votre aventure')).to_have_count(0)
            expect(page.get_by_role('link',name='Se reconnecter avec RPG Hub')).to_have_count(0)
        browser.close()
