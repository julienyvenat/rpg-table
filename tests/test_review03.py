"""Independent persistence regression: rollback and legacy outbox adoption."""
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlmodel import Session, select

from rpg_table.errors import TableError
from rpg_table.state import Update
from rpg_table.store import Store, RoomRecord, ChatEvent, JournalDelivery, TokenIdentity
from tests.test_state import body


def test_partial_token_identity_write_rolls_back(tmp_path):
    store = Store('sqlite:///' + str(tmp_path / 'rollback.sqlite'))
    session = str(uuid4())
    campaign = 'campaign/' + str(uuid4())
    store.create(session, campaign)
    command = body()
    command['state']['tokens'][1]['source_ref'] = 'characters:character/unassigned'
    with pytest.raises(TableError) as error:
        store.update_state(session, campaign, 'user/gm', Update.model_validate(command), {})
    assert error.value.status == 422
    assert store.snapshot(session, campaign)['version'] == 1
    assert store.messages(session) == ([], 0)
    with Session(store.engine) as db:
        assert db.exec(select(TokenIdentity)).all() == []
    # A rollback did not reserve the first identity or operation id.
    command['state']['tokens'][0]['source_ref'] = 'codex:npc/changed-after-rollback'
    command['state']['tokens'].pop()
    result, created = store.update_state(session, campaign, 'user/gm', Update.model_validate(command), {})
    assert created and result['seq'] == 1
    store.engine.dispose()


def test_legacy_pending_outbox_and_mixed_events_survive_upgrade(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'legacy.sqlite')
    engine = create_engine(url)
    for table in (RoomRecord.__table__, ChatEvent.__table__, JournalDelivery.__table__):
        table.create(engine)
    session, event, operation = (str(uuid4()) for _ in range(3))
    campaign = 'campaign/' + str(uuid4())
    entry = {'event_id': event, 'type': 'message', 'text': 'pending-before-upgrade', 'visibility': 'public', 'data': {}}
    with Session(engine) as db:
        db.add(RoomRecord(id=session, campaign_ref=campaign, seq=1))
        db.add(ChatEvent(id=event, session_id=session, seq=1, actor_sub='user/gm', operation_id=operation,
                         text=entry['text'], created_at='2026-10-15T00:00:00Z'))
        db.add(JournalDelivery(event_id=event, session_id=session, entry=entry, attempts=2, next_attempt=100))
        db.commit()
    engine.dispose()
    store = Store(url)
    pending = store.pending(101)
    assert len(pending) == 1 and pending[0].entry == entry and pending[0].attempts == 2
    update = Update.model_validate(body())
    result, _ = store.update_state(session, campaign, 'user/gm', update, {})
    assert result['seq'] == 2 and result['payload']['version'] == 2
    store.engine.dispose()
    restarted = Store(url)
    events, total = restarted.messages(session, role='player')
    assert total == 2 and [e['seq'] for e in events] == [1, 2]
    assert events[0]['event_id'] == event and 'GM_SECRET' not in str(events)
    assert restarted.pending(101)[0].event_id == event
    restarted.engine.dispose()
