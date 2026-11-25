import pytest
from sqlmodel import Session
from tests.test_rooms import live,auth,path
from tests.test_browser_revocation import signed_browser
from rpg_table.sources import Sources

@pytest.fixture
def catalog(live):
    from rpg_hub.core.campaigns import Membership
    calls=[]
    sources=Sources(live.settings,hub=live.app.state.hub)
    async def read(service,route,rid,*,params=None):
        calls.append((service,route,params))
        if service=='characters':
            ref='characters:character/'+route.rsplit('/',1)[-1]
            with Session(live.accounts.engine) as db:
                from sqlmodel import select
                owner=db.exec(select(Membership).where(Membership.character_ref==ref)).one().user_id
            return {'id':ref.removeprefix('characters:'),'owner_sub':owner,'campaign_ref':live.campaign.id,'universe_ref':live.campaign.universe_ref,'edition_id':live.campaign.edition_id,'name':'Visible Hero','private':'DO NOT EXPOSE'}
        assert service=='codex'
        assert route=='/api/v1/universes/aria/entities'
        assert params['campaign_ref']==live.campaign.id and params['types']==['npc']
        assert params['lang']=='fr'
        return {'items':[{'id':'npc/goblin','name':{'text':'Gobelin'},'private':'GM SECRET'}],'total':1}
    sources.read=read
    live.app.state.sources=sources
    return live,sources,calls


def test_gm_and_player_projections_no_secrets(catalog):
    live,_,calls=catalog
    gm=live.client.get(path(live,'form-choices'),headers=auth(live))
    assert gm.status_code==200
    assert len(gm.json()['items'])==3
    assert gm.json()['items'][-1]=={'ref':'codex:npc/goblin','label':'Gobelin','kind':'npc'}
    assert 'GM SECRET' not in gm.text and 'DO NOT EXPOSE' not in gm.text
    calls.clear()
    player=live.client.get(path(live,'form-choices'),headers=auth(live,'alice'))
    assert player.status_code==200 and len(player.json()['items'])==2
    assert not any(service=='codex' for service,*_ in calls)


def test_unauthorized_subject_denied_before_sources(catalog):
    live,_,calls=catalog
    assert live.client.get(path(live,'form-choices'),headers=auth(live,'outsider')).status_code==404
    assert calls==[]


def test_revoke_current_membership_during_final_source_await(catalog):
    from rpg_hub.core.campaigns import Membership
    live,sources,_=catalog
    previous=sources.read
    async def changed(*args,**kwargs):
        result=await previous(*args,**kwargs)
        if args[0]=='codex':
            with Session(live.accounts.engine) as db:
                row=db.get(Membership,(live.campaign.id,live.gm.id));row.active=False;db.add(row);db.commit()
        return result
    sources.read=changed
    result=live.client.get(path(live,'form-choices'),headers=auth(live))
    assert result.status_code==404 and 'Gobelin' not in result.text


def test_logout_during_final_source_await(catalog):
    live,sources,_=catalog
    browser,cookie=signed_browser(live)
    live.client.cookies.set(browser.cookie,cookie)
    previous=sources.read
    async def changed(*args,**kwargs):
        result=await previous(*args,**kwargs)
        if args[0]=='codex': browser.logout(cookie)
        return result
    sources.read=changed
    result=live.client.get(path(live,'form-choices'))
    assert result.status_code==401 and 'Gobelin' not in result.text


def test_source_wrong_owner_is_rejected(catalog):
    live,sources,_=catalog
    previous=sources.read
    async def changed(*args,**kwargs):
        result=await previous(*args,**kwargs)
        if args[0]=='characters':result['owner_sub']='user/foreign'
        return result
    sources.read=changed
    assert live.client.get(path(live,'form-choices'),headers=auth(live)).status_code==422


def test_pagination_carries_campaign_and_omits_repeat_characters(catalog):
    live,_,calls=catalog
    result=live.client.get(path(live,'form-choices')+'?limit=1&offset=1',headers=auth(live))
    assert result.status_code==200
    assert len(result.json()['items'])==1
    assert calls==[('codex','/api/v1/universes/aria/entities',{'campaign_ref':live.campaign.id,'types':['npc'],'lang':'fr','limit':1,'offset':1})]


@pytest.mark.parametrize('page',[{'items':[None],'total':1},{'items':[],'total':-1}])
def test_malformed_codex_page_is_controlled(catalog,page):
    live,sources,_=catalog
    previous=sources.read
    async def changed(*args,**kwargs):
        return page if args[0]=='codex' else await previous(*args,**kwargs)
    sources.read=changed
    assert live.client.get(path(live,'form-choices'),headers=auth(live)).status_code==503
