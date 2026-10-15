"""Durable chat and journal outbox; independent of in-memory connections."""
from datetime import datetime, timezone
from threading import RLock
from uuid import uuid4

from sqlalchemy import Column, JSON, UniqueConstraint
from sqlmodel import SQLModel, Field, Session, create_engine, select
from sqlalchemy.pool import StaticPool

from rpg_table.errors import TableError


class RoomRecord(SQLModel, table=True):
    id: str = Field(primary_key=True)
    campaign_ref: str
    version: int = 1
    seq: int = 0


class ChatEvent(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'seq'), UniqueConstraint('session_id', 'actor_sub', 'operation_id'))
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    seq: int
    actor_sub: str
    operation_id: str
    text: str
    created_at: str


class JournalDelivery(SQLModel, table=True):
    event_id: str = Field(primary_key=True)
    session_id: str
    entry: dict = Field(sa_column=Column(JSON, nullable=False))
    status: str = 'pending'
    attempts: int = 0
    next_attempt: float = 0


def chat_view(row):
    return {'v': 1, 'type': 'chat.message', 'event_id': row.id, 'seq': row.seq,
        'created_at': row.created_at, 'payload': {'actor_sub': row.actor_sub, 'text': row.text, 'operation_id': row.operation_id}}


class Store:
    def __init__(self, database_url):
        options = {}
        if database_url.startswith('sqlite:'):
            options['connect_args'] = {'check_same_thread': False, 'timeout': 5}
            if database_url in ('sqlite://', 'sqlite:///:memory:'):
                options['poolclass'] = StaticPool
        self.engine = create_engine(database_url, **options)
        self.lock = RLock()
        SQLModel.metadata.create_all(self.engine, tables=[RoomRecord.__table__, ChatEvent.__table__, JournalDelivery.__table__])

    def transaction(self, db):
        if self.engine.dialect.name == 'sqlite':
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')

    def create(self, session_id, campaign):
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = db.get(RoomRecord, session_id)
            if room:
                if room.campaign_ref != campaign:
                    raise TableError(409)
                return {'id': 'table/' + room.id, 'version': room.version}
            room = RoomRecord(id=session_id, campaign_ref=campaign)
            db.add(room)
            db.commit()
            return {'id': 'table/' + room.id, 'version': room.version}

    def snapshot(self, session_id, campaign):
        with self.lock, Session(self.engine) as db:
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            return {'version': room.version, 'last_seq': room.seq, 'phase': 'narrative'}

    def messages(self, session_id, after=0, limit=50, offset=0):
        with self.lock, Session(self.engine) as db:
            rows = db.exec(select(ChatEvent).where(ChatEvent.session_id == session_id, ChatEvent.seq > after)
                .order_by(ChatEvent.seq, ChatEvent.id)).all()
            return [chat_view(row) for row in rows[offset:offset + limit]], len(rows)

    def chat(self, session_id, campaign, actor_sub, operation_id, message):
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            old = db.exec(select(ChatEvent).where(ChatEvent.session_id == session_id,
                ChatEvent.actor_sub == actor_sub, ChatEvent.operation_id == operation_id)).first()
            if old:
                if old.text != message:
                    raise TableError(409)
                return chat_view(old), False
            room.seq += 1
            row = ChatEvent(id=str(uuid4()), session_id=session_id, seq=room.seq, actor_sub=actor_sub,
                operation_id=operation_id, text=message, created_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'))
            entry = {'event_id': row.id, 'type': 'message', 'text': message, 'visibility': 'public',
                'data': {'source_ref': 'table:table/' + session_id, 'actor_sub': actor_sub, 'operation_id': operation_id}}
            db.add(room)
            db.add(row)
            db.add(JournalDelivery(event_id=row.id, session_id=session_id, entry=entry))
            db.commit()
            return chat_view(row), True

    def pending(self, now):
        with self.lock, Session(self.engine) as db:
            return db.exec(select(JournalDelivery).where(JournalDelivery.status == 'pending', JournalDelivery.next_attempt <= now)
                .order_by(JournalDelivery.next_attempt, JournalDelivery.event_id).limit(20)).all()

    def delivery(self, event_id, *, sent=False, failed=False, now=0):
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            row = db.get(JournalDelivery, event_id)
            if row:
                row.attempts += 1
                row.status = 'sent' if sent else 'failed' if failed else 'pending'
                row.next_attempt = now + min(300, 2 ** min(row.attempts, 9))
                db.add(row)
                db.commit()

    def delivery_status(self, event_id):
        with self.lock, Session(self.engine) as db:
            return db.get(JournalDelivery, event_id).status
