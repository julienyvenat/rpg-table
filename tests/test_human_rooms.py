"""Real issuer/roster and shared room: observing requires read, commands require write."""
from time import time
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives import serialization
from sqlmodel import Session

from tests.test_rooms import live, path, resume, until


def test_read_only_observer_and_write_only_gm_commands_share_ws_authority(live):
    from rpg_hub.core.campaigns import Campaign
    with Session(live.accounts.engine) as db:
        campaign=db.get(Campaign,live.campaign.id)
        campaign.gm_type='human';db.add(campaign);db.commit()
    claims=jwt.decode(live.tokens['gm'],options={'verify_signature':False})
    key=serialization.load_pem_private_key(next(live.issuer.key_dir.glob('*.pem')).read_bytes(),password=None)
    def headers(scopes):
        token=jwt.encode(claims|{'scope':scopes},key,algorithm='RS256',
            headers=jwt.get_unverified_header(live.tokens['gm']))
        return {'Authorization':'Bearer '+token}
    reader=headers(['table:read'])
    writer=headers(['table:read','table:write'])
    with live.client.websocket_connect(path(live),headers=reader,subprotocols=['rpg-table.v1']) as observer:
        resume(observer)
        observer.send_json({'v':1,'type':'narration.publish','request_id':str(uuid4()),
            'payload':{'operation_id':str(uuid4()),'text':'Unauthorized narration'}})
        error=until(observer,'error')
        assert error['payload']['error']['code']=='forbidden'
        with live.client.websocket_connect(path(live),headers=writer,subprotocols=['rpg-table.v1']) as gm:
            resume(gm)
            command={'operation_id':str(uuid4()),'text':'Official via WebSocket'}
            gm.send_json({'v':1,'type':'narration.publish','request_id':str(uuid4()),'payload':command})
            published=until(observer,'narration.published')
            receipt=until(gm,'ack')['payload']
            assert published['payload']['text']==command['text']
            assert published['event_id']==receipt['event_id']
    events=live.client.get(path(live,'events'),headers=reader).json()
    assert events['total']==1 and events['items'][0]['event_id']==receipt['event_id']
