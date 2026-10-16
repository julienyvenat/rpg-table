"""Independent checks of durable roll visibility and retry authorization."""
from uuid import uuid4

import httpx
from sqlmodel import Session, select

from rpg_table.store import RollRecord
from tests.test_rooms import live, auth, path


def test_actual_hub_journal_preserves_secret_visibility_and_roll_identity(live):
    requests = []
    for visibility in ('gm', 'public'):
        response = live.client.post(path(live, 'rolls'), headers=auth(live), json={
            'operation_id': str(uuid4()), 'expression': '1d20+2 dis',
            'visibility': visibility, 'reason': 'PRIVATE_DICE_SENTINEL' if visibility == 'gm' else 'Visible roll'})
        assert response.status_code == 200
        requests.append(response.json())

    async def deliver_and_read():
        for roll in requests:
            from rpg_table.store import JournalDelivery
            with Session(live.app.state.store.engine) as db:
                row = db.get(JournalDelivery, roll['event_id'])
                entry = row.entry
            await live.app.state.hub.append(live.session_id, entry, str(uuid4()))
        result = {}
        async with httpx.AsyncClient(transport=live.transport, base_url=live.settings.hub_origin) as client:
            for who in ('gm', 'alice'):
                token = live.issuer.user_token(live.cookies[who], 'rpg-hub')['access_token']
                response = await client.get(f'/api/v1/sessions/{live.session_id}/journal',
                    headers={'Authorization': 'Bearer ' + token})
                assert response.status_code == 200
                result[who] = response.json()
        return result

    journal = live.client.portal.call(deliver_and_read)
    assert journal['gm']['total'] == 2
    assert journal['alice']['total'] == 1
    assert 'PRIVATE_DICE_SENTINEL' not in str(journal['alice'])
    assert journal['alice']['items'][0]['data']['roll_id'] == requests[1]['roll_id']
    assert {entry['event_id'] for entry in journal['gm']['items']} == {roll['event_id'] for roll in requests}


def test_idempotent_receipt_requires_current_membership(live):
    from rpg_hub.core.campaigns import Membership
    command = {'operation_id': str(uuid4()), 'expression': 'd6+2'}
    result = live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=command)
    assert result.status_code == 200
    with Session(live.accounts.engine) as db:
        member = db.get(Membership, (live.campaign.id, live.alice.id))
        member.active = False
        db.add(member)
        db.commit()
    retry = live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=command)
    assert retry.status_code == 404
    with Session(live.app.state.store.engine) as db:
        assert len(db.exec(select(RollRecord)).all()) == 1
