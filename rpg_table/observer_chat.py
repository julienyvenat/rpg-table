"""Rôle observateur, lot 2 (CDC « Rôle observateur », OB-8, OB-9, §9) : le chat des observateurs.

Un canal à part, jamais un message de la table : ses lignes vivent dans leur propre table (`ObserverMessage`), hors de
`ChatEvent`, donc hors de tout ce qui lit le chat (historiques, événements, messages privés, journal du hub, résumé de fin de
séance, MJ IA, console de l'hôte). Seul un chemin le lit, ici, et il le fait avec un acteur qui est un observateur admis.

- Pendant la séance : écrit et lu par les seuls observateurs admis ; ni le MJ (pas de souffleur), ni un joueur, ni la télé.
- Séance terminée (`ended`) : un membre de la campagne (joueur ou MJ) peut le lire, en lecture seule ; plus personne n'y écrit.
- Rien d'antérieur à l'admission d'un observateur (OB-11), comme pour le reste de ce qu'il reçoit.
"""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import UniqueConstraint
from sqlmodel import SQLModel, Field, Session, select

from rpg_table.errors import TableError

EVENT = 'observer_chat.message'


class ObserverMessage(SQLModel, table=True):  # type: ignore[call-arg]  # le plugin SQLModel manque à mypy, comme pour les autres tables
    """§9 : auteur, séance, texte ; « lisible après la séance » est vrai de toute ligne dès que la séance est terminée."""
    __table_args__ = (UniqueConstraint('session_id', 'seq'), UniqueConstraint('session_id', 'actor_sub', 'operation_id'))
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    seq: int
    actor_sub: str
    operation_id: str
    text: str
    created_at: str


def observer_view(row):
    return {'v': 1, 'type': EVENT, 'event_id': row.id, 'seq': row.seq, 'created_at': row.created_at,
        'payload': {'session_id': row.session_id, 'actor_sub': row.actor_sub, 'operation_id': row.operation_id,
            'text': row.text, 'author_role': 'observer'}}


def observer_item(row):
    """Ligne de l'historique REST."""
    return {'event_id': row.id, 'seq': row.seq, 'created_at': row.created_at, 'actor_sub': row.actor_sub, 'text': row.text,
        'author_role': 'observer'}


class ObserverChatStore:
    """Greffon de `Store` : il n'y accède qu'à `lock`, `engine`, `transaction` et `require_running`."""

    def observer_say(self, session_id, campaign, actor_sub, operation_id, text):
        from rpg_table.store import RoomRecord
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            old = db.exec(select(ObserverMessage).where(ObserverMessage.session_id == session_id,
                ObserverMessage.actor_sub == actor_sub, ObserverMessage.operation_id == operation_id)).first()
            if old:
                if old.text != text:
                    raise TableError(409)
                return observer_view(old), False
            self.require_running(db, session_id)
            room.seq += 1
            row = ObserverMessage(id=str(uuid4()), session_id=session_id, seq=room.seq, actor_sub=actor_sub,
                operation_id=operation_id, text=text,
                created_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'))
            db.add(room)
            db.add(row)
            db.commit()
            return observer_view(row), True

    def observer_history(self, session_id, *, before_seq=None, limit=50, keep=None):
        """Les `limit` dernières lignes avant `before_seq`, de la plus ancienne à la plus récente. `keep` : filtre de
        l'audience (un observateur ne reçoit rien d'antérieur à son admission)."""
        with self.lock, Session(self.engine) as db:
            query = select(ObserverMessage).where(ObserverMessage.session_id == session_id)
            if before_seq is not None:
                query = query.where(ObserverMessage.seq < before_seq)
            rows = [row for row in db.exec(query.order_by(ObserverMessage.seq.desc())).all()
                    if keep is None or keep(row.created_at)]
            items = [observer_item(row) for row in reversed(rows[:limit])]
            return {'items': items, 'next_before_seq': rows[limit - 1].seq if len(rows) > limit else None}

    def observer_after(self, session_id, after, keep):
        """Reprise d'un observateur : ses lignes après `after`, dans l'ordre."""
        with self.lock, Session(self.engine) as db:
            rows = db.exec(select(ObserverMessage).where(ObserverMessage.session_id == session_id, ObserverMessage.seq > after)
                .order_by(ObserverMessage.seq)).all()
            return [observer_view(row) for row in rows if keep(row.created_at)]

    def session_ended(self, session_id):
        with self.lock, Session(self.engine) as db:
            return self.lifecycle_status(db, session_id) == 'ended'

    def observer_chat_readable(self, session_id):
        """OB-9 : la séance est terminée et des observateurs y ont écrit (rien à lire sinon, donc pas de bouton)."""
        with self.lock, Session(self.engine) as db:
            return (self.lifecycle_status(db, session_id) == 'ended'
                and db.exec(select(ObserverMessage.id).where(ObserverMessage.session_id == session_id)).first() is not None)
