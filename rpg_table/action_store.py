"""Action/link receipts, FIFO claims and deduplicated upstream events."""
from datetime import datetime, timezone
import hashlib
import json
from time import time
from uuid import uuid4, uuid5, UUID, NAMESPACE_URL

from sqlmodel import Session, select
from sqlalchemy import func

from rpg_table.actions import AgentLink, AgentAction, Activity, AgentCancellation, AgentControl, action_view, activity_view
from rpg_table.errors import TableError


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


class ActionStore:
    def new_operation_used(self, db, session_id, actor_sub, operation):
        from rpg_table.console import ConsoleReceipt
        from rpg_table.hidden_rolls import HiddenRollOperation
        for model in (AgentLink, AgentAction, Activity, AgentCancellation, AgentControl, ConsoleReceipt, HiddenRollOperation):
            if db.exec(select(model).where(model.session_id == session_id,
                    model.actor_sub == actor_sub, model.operation_id == operation)).first():
                return True
        return False

    def any_operation_used(self, db, session_id, actor_sub, operation):
        from rpg_table.store import ChatEvent, StateEvent, RollRecord
        if self.new_operation_used(db, session_id, actor_sub, operation):
            return True
        return any(db.exec(select(model).where(model.session_id == session_id,
            model.actor_sub == actor_sub, model.operation_id == operation)).first()
            for model in (ChatEvent, StateEvent, RollRecord))

    def agent_link(self, session_id):
        with self.lock, Session(self.engine) as db:
            return db.get(AgentLink, session_id)

    def reserve_link(self, session_id, actor_sub, operation, request):
        hashed = digest(request)
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            old = db.get(AgentLink, session_id)
            if old:
                if old.actor_sub != actor_sub or old.operation_id != operation or old.command_hash != hashed:
                    raise TableError(409)
                return old
            if self.any_operation_used(db, session_id, actor_sub, operation):
                raise TableError(409)
            row = AgentLink(session_id=session_id, actor_sub=actor_sub, operation_id=operation,
                command_hash=hashed, request=request)
            db.add(row); db.commit(); db.refresh(row)
            return row

    def reserve_control(self, session_id, actor_sub, command):
        operation = str(command.operation_id)
        hashed = digest({'kind': 'roster.sync', 'body': command.model_dump(mode='json')})
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            old = db.get(AgentControl, (session_id, actor_sub, operation))
            if old:
                if old.command_hash != hashed:
                    raise TableError(409)
                return old.response
            if self.any_operation_used(db, session_id, actor_sub, operation):
                raise TableError(409)
            db.add(AgentControl(session_id=session_id, actor_sub=actor_sub, operation_id=operation, command_hash=hashed))
            db.commit()
            return None

    def complete_control(self, session_id, actor_sub, operation, response):
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            row = db.get(AgentControl, (session_id, actor_sub, operation))
            if row.response is not None and row.response != response:
                raise TableError(409)
            row.response = response
            db.add(row); db.commit()

    def complete_link(self, session_id, gm_session_id):
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            row = db.get(AgentLink, session_id)
            if row.gm_session_id and row.gm_session_id != gm_session_id:
                raise TableError(409)
            row.gm_session_id, row.status = gm_session_id, 'ready'
            db.add(row); db.commit()

    def _activity(self, db, room, actor_sub, kind, payload, visibility='public', *, ident=None, action_id=None, upstream_seq=None):
        ident = ident or str(uuid4())
        room.seq += 1
        row = Activity(id=ident, session_id=room.id, seq=room.seq, actor_sub=actor_sub,
            operation_id=ident, type=kind, payload=payload, visibility=visibility,
            action_id=action_id, upstream_seq=upstream_seq,
            created_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'))
        if len(json.dumps(activity_view(row), ensure_ascii=False).encode()) > 60000:
            raise TableError(503)
        db.add_all([row, room])
        return row

    def enqueue_action(self, session_id, campaign, actor, command, *, kind='action', visibility='public'):
        from rpg_table.store import RoomRecord
        body = command.model_dump(mode='json')
        hashed = digest({'kind': kind, 'body': body})
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            old = db.exec(select(AgentAction).where(AgentAction.session_id == session_id,
                AgentAction.actor_sub == actor['sub'], AgentAction.operation_id == str(command.operation_id))).first()
            if old:
                if old.command_hash != hashed:
                    raise TableError(409)
                return old, None
            if self.any_operation_used(db, session_id, actor['sub'], str(command.operation_id)):
                raise TableError(409)
            self.require_running(db, session_id)
            queued = db.exec(select(AgentAction).where(AgentAction.session_id == session_id,
                AgentAction.status == 'queued')).all()
            if len(queued) >= 20 or sum(a.actor_sub == actor['sub'] for a in queued) >= 2:
                raise TableError(429)
            if db.exec(select(AgentAction).where(AgentAction.session_id == session_id, AgentAction.status == 'uncertain')).first():
                raise TableError(409)
            row = AgentAction(id=str(uuid4()), session_id=session_id, actor_sub=actor['sub'],
                operation_id=str(command.operation_id), command_hash=hashed, actor=actor, payload=body,
                kind=kind, visibility=visibility, seq=room.seq + 1, created_at=time())
            event = self._activity(db, room, actor['sub'], 'action.queued', action_view(row), visibility)
            db.add(row); db.commit(); db.refresh(row)
            return row, activity_view(event)

    def retry_target(self, session_id):
        """« Réessayer » (Messages d'erreur guidés, ME-5) : le dernier tour de joueur parti au MJ IA (les actions encore
        en file attendent leur tour), s'il a échoué, s'il tourne encore (MJ IA muet) ou s'il a été coupé par le délai
        d'un tour (annulé sans demande) ; sinon None."""
        with self.lock, Session(self.engine) as db:
            row = db.exec(select(AgentAction).where(AgentAction.session_id == session_id, AgentAction.kind == 'action',
                AgentAction.status != 'queued').order_by(AgentAction.seq.desc(), AgentAction.created_at.desc()).limit(1)).first()
            stopped = row is not None and row.status == 'cancelled' and not row.cancel_requested
            return row if row is not None and (row.status in ('failed', 'running') or stopped) else None

    def replay_refusal(self, action):
        """Pourquoi le tour `action` ne peut pas être rejoué tel quel, ou None. Un tour qui a déjà appliqué un effet
        (dégâts, soins, états) le rejouerait une seconde fois : l'hôte le termine en MJ humain. Un tour dont le jeton du
        joueur expire bientôt serait refusé aussitôt : le joueur refait son action. Un tour que le fournisseur a fini par
        terminer après le clic a déjà sa narration et ses jets : la copie en donnerait d'autres."""
        if action.status == 'completed':
            return 'retry_already_answered'
        with self.lock, Session(self.engine) as db:
            # Une copie rejoue tout son tour d'origine : les effets de toute la chaîne des relances comptent.
            chain, row = [action.id], action
            while row is not None and row.payload.get('retry_of'):
                chain.append(row.payload['retry_of'])
                row = db.get(AgentAction, row.payload['retry_of'])
            applied = db.exec(select(Activity.id).where(Activity.session_id == action.session_id,
                Activity.action_id.in_(chain), Activity.type == 'agent.effect.applied').limit(1)).first()
        if applied is not None:
            return 'retry_after_effects'
        if float(action.actor.get('exp') or 0) - time() < 60:
            return 'retry_too_late'
        return None

    def requeue_action(self, session_id, ident):
        """Remet en file une copie du tour `ident` (même joueur, même personnage, même texte), sous une opération
        dérivée du tour : deux clics, ou deux MJ, rendent la même copie. Le tour d'origine garde son issue. La copie
        garde la place de l'original dans la file (`seq`) : elle passe avant les actions arrivées entre-temps. Elle ne
        part qu'une fois l'original terminé, et seulement s'il n'a rien appliqué entre-temps (`retry_of`)."""
        from rpg_table.store import RoomRecord
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            source = db.get(AgentAction, ident)
            if source is None or source.session_id != session_id:
                raise TableError(404)
            copy_op = str(uuid5(NAMESPACE_URL, f'rpg-table:console-retry:{session_id}:{source.id}'))
            old = db.exec(select(AgentAction).where(AgentAction.session_id == session_id,
                AgentAction.actor_sub == source.actor_sub, AgentAction.operation_id == copy_op)).first()
            if old:
                return old, None
            self.require_running(db, session_id)
            room = db.get(RoomRecord, session_id)
            body = dict(source.payload) | {'operation_id': copy_op, 'retry_of': source.id}
            row = AgentAction(id=str(uuid4()), session_id=session_id, actor_sub=source.actor_sub, operation_id=copy_op,
                command_hash=digest({'kind': source.kind, 'body': body}), actor=source.actor, payload=body,
                kind=source.kind, visibility=source.visibility, seq=source.seq, created_at=time())
            event = self._activity(db, room, source.actor_sub, 'action.queued', action_view(row), source.visibility)
            db.add(row); db.commit(); db.refresh(row)
            return row, activity_view(event)

    def get_action(self, session_id, ident, role='gm'):
        with self.lock, Session(self.engine) as db:
            row = db.get(AgentAction, ident)
            if row is None or row.session_id != session_id or role != 'gm' and row.visibility != 'public':
                raise TableError(404)
            return row

    def list_actions(self, session_id, role='gm', limit=50, offset=0):
        with self.lock, Session(self.engine) as db:
            query = select(AgentAction).where(AgentAction.session_id == session_id)
            if role != 'gm':
                query = query.where(AgentAction.visibility == 'public')
            total = db.exec(select(func.count()).select_from(query.subquery())).one()
            rows = db.exec(query.order_by(AgentAction.seq).offset(offset).limit(limit)).all()
            return [action_view(row) for row in rows], total

    def claim_action(self, session_id):
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            # Paused or ended tables claim nothing: queued actions stay queued until resume (never after end).
            if self.lifecycle_status(db, session_id) != 'running':
                return None
            # H-5 : MJ IA suspendu (ou hôte aux commandes) : les actions restent en file jusqu'à la reprise.
            if self.ai_suspended(db, session_id):
                return None
            # YVE-71 : Claude MJ prend lui-même les actions par son outil d'attente (claude_gm.py), jamais le MJ IA interne.
            if self.ai_driver(db, session_id) == 'claude':
                return None
            active = db.exec(select(AgentAction).where(AgentAction.session_id == session_id,
                AgentAction.status.in_(['running', 'uncertain']))).first()
            if active:
                return None
            row = db.exec(select(AgentAction).where(AgentAction.session_id == session_id,
                AgentAction.status == 'queued').order_by(AgentAction.seq).limit(1)).first()
            if row:
                row.status, row.started_at = 'running', time()
                db.add(row); db.commit(); db.refresh(row)
            return row

    def pending_action_sessions(self):
        with self.lock, Session(self.engine) as db:
            ids = db.exec(select(AgentAction.session_id).where(AgentAction.status == 'queued').distinct()).all()
            return [i for i in ids if self.lifecycle_status(db, i) == 'running' and not self.ai_suspended(db, i)
                    and self.ai_driver(db, i) == 'internal']

    def ai_suspended(self, db, session_id):
        from rpg_table.console import ConsoleState
        row = db.get(ConsoleState, session_id)
        return bool(row and row.data['ai']['suspended'])

    def ai_resumed_at(self, session_id):
        from rpg_table.console import ConsoleState
        with self.lock, Session(self.engine) as db:
            row = db.get(ConsoleState, session_id)
            return float(row.data['ai'].get('resumed_at') or 0) if row else 0.0

    def ai_control(self, session_id):
        """Contrôle public du MJ IA : en pause ou non, qui a la main et quel MJ IA mène (affiché aux joueurs)."""
        from rpg_table.console import ConsoleState, public_control
        with self.lock, Session(self.engine) as db:
            row = db.get(ConsoleState, session_id)
            control = public_control(row.data['ai'] if row else {'suspended': False, 'controller': 'ai'})
            pending = (row.data.get('relief') or {}).get('pending') if row else None
            if pending:
                control['handover'] = pending['to']['kind']  # « Changement de MJ » annoncé (CM-21), pour qui arrive
            if row and (row.data.get('provider') or {}).get('relieved'):
                control['provider'] = row.data['provider']['current']  # relève du fournisseur (lot 4) ; None : l'hôte mène
            if control.get('driver') == 'claude':
                from rpg_table.claude_gm import ClaudeLink
                link = db.get(ClaudeLink, session_id)
                control |= {'thinking': bool(link and link.thinking), 'unresponsive': bool(link and link.alert == 'unresponsive')}
            return control

    def ai_provider(self, session_id, context):
        """FIP-21 : qui fait tourner le MJ IA, pour tous les écrans : le fournisseur choisi au hub (contexte de séance),
        ou celui de la dernière relève (None si l'hôte a repris la main) ; jamais de montant."""
        control = self.ai_control(session_id)
        return control['provider'] if 'provider' in control else context.get('ai_provider')

    def ai_driver(self, db, session_id):
        """« internal » ou « claude » : avec Claude, la file attend Claude au lieu de partir vers le MJ IA interne."""
        from rpg_table.console import ConsoleState
        row = db.get(ConsoleState, session_id)
        return row.data['ai'].get('driver', 'internal') if row else 'internal'

    def recover_actions(self):
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            from rpg_table.claude_gm import ClaudeClaim
            rows = db.exec(select(AgentAction).where(AgentAction.status == 'running')).all()
            for row in rows:
                if db.get(ClaudeClaim, row.id) is not None:
                    continue  # remise à Claude : redonnée à son prochain appel d'attente, rien n'est parti ailleurs
                row.status, row.error_code = 'uncertain', 'reconciliation_required'
                db.add(row)
            db.commit()

    def start_action(self, ident):
        """Announce a claimed action as running, atomically with the lifecycle check.

        Returns (started, event). If the table was paused or ended between claim and start, the action goes back to
        'queued' (nothing was sent upstream) and (False, None) is returned.
        """
        from rpg_table.store import RoomRecord
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            row = db.get(AgentAction, ident)
            if self.lifecycle_status(db, row.session_id) != 'running':
                if row.status == 'running' and not row.gm_turn_id:
                    row.status, row.started_at = 'queued', None
                    db.add(row); db.commit()
                return False, None
            event = self._activity(db, db.get(RoomRecord, row.session_id), row.actor_sub,
                'action.running', action_view(row), row.visibility)
            db.add(row); db.commit()
            return True, activity_view(event)

    def update_action(self, ident, *, status=None, gm_turn_id=None, error_code=None, emit=True):
        from rpg_table.store import RoomRecord
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            row = db.get(AgentAction, ident)
            if gm_turn_id:
                if row.gm_turn_id and row.gm_turn_id != gm_turn_id:
                    raise TableError(503)
                row.gm_turn_id = gm_turn_id
            event = None
            if status and (row.status != status or status == 'running'):
                row.status, row.error_code = status, error_code
                if emit:
                    event = self._activity(db, db.get(RoomRecord, row.session_id), row.actor_sub,
                        'action.' + status, action_view(row), row.visibility)
            db.add(row); db.commit()
            return activity_view(event) if event else None

    def request_cancel(self, session_id, ident, actor_sub, operation):
        from rpg_table.store import RoomRecord
        hashed = digest({'action_id': ident})
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            old = db.exec(select(AgentCancellation).where(AgentCancellation.session_id == session_id,
                AgentCancellation.actor_sub == actor_sub, AgentCancellation.operation_id == operation)).first()
            if old:
                if old.command_hash != hashed:
                    raise TableError(409)
                return old.receipt, None
            if self.any_operation_used(db, session_id, actor_sub, operation):
                raise TableError(409)
            row = db.get(AgentAction, ident)
            if row is None or row.session_id != session_id:
                raise TableError(404)
            row.cancel_requested = True
            row.cancel_actor_sub = actor_sub
            event = None
            if row.status == 'queued':
                row.status = 'cancelled'
                event = self._activity(db, db.get(RoomRecord, session_id), actor_sub,
                    'action.cancelled', action_view(row), row.visibility)
            elif row.status in ('running', 'uncertain'):
                event = self._activity(db, db.get(RoomRecord, session_id), actor_sub,
                    'action.cancel_requested', action_view(row), row.visibility)
            receipt = {'action_id': 'action/' + ident, 'operation_id': operation,
                'status': row.status, 'cancel_requested': True, 'rollback': False}
            db.add_all([row, AgentCancellation(id=str(uuid4()), session_id=session_id, actor_sub=actor_sub,
                operation_id=operation, command_hash=hashed, receipt=receipt)])
            db.commit()
            return receipt, activity_view(event) if event else None

    def append_agent_event(self, ident, frame):
        from rpg_table.store import RoomRecord, JournalDelivery
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            action = db.get(AgentAction, ident)
            if frame['seq'] <= action.last_upstream_seq:
                return None
            if action.gm_turn_id and action.gm_turn_id != frame['turn_id']:
                raise TableError(503)
            action.gm_turn_id, action.last_upstream_seq = frame['turn_id'], frame['seq']
            room = db.get(RoomRecord, action.session_id)
            kind, payload, visibility = frame['event'], frame['data'], frame['visibility']
            # Authoritative dice already have their event and hub outbox in this service.
            event = None
            # x_card.applied ne s'inscrit pas sous l'action du joueur qui a parlé ensuite : il n'a pas joué la carte (GF-10).
            if kind not in ('roll', 'x_card.applied'):
                stable = str(uuid5(NAMESPACE_URL, 'gm-agents:' + frame['turn_id'] + ':' + str(frame['seq'])))
                event = self._activity(db, room, action.actor_sub, 'agent.' + kind,
                    {'action_id': 'action/' + ident, 'turn_id': frame['turn_id'], 'upstream_seq': frame['seq'], 'data': payload},
                    visibility, ident=stable, action_id=ident, upstream_seq=frame['seq'])
                if kind in ('narration', 'effect.applied'):
                    public = activity_view(event, 'player') if visibility == 'public' else activity_view(event)
                    data = public['payload']
                    text_value = payload.get('text', '') if kind == 'narration' else 'Effect applied'
                    if not isinstance(text_value, str) or len(text_value) > 16000:
                        raise TableError(503)
                    entry = {'event_id': stable, 'type': 'narration' if kind == 'narration' else 'effect',
                        'visibility': visibility, 'text': text_value, 'data': data}
                    if len(json.dumps(data, ensure_ascii=False).encode()) > 32768:
                        raise TableError(503)
                    db.add(JournalDelivery(event_id=stable, session_id=action.session_id, entry=entry))
            db.add(action); db.commit()
            return activity_view(event) if event else None
