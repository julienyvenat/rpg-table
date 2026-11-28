"""Human GM authority: official narration and private, unapplied AI advice."""
from time import time
from typing import Literal
from uuid import uuid5, NAMESPACE_URL
import json
import asyncio

from pydantic import Field
from sqlmodel import Session, select

from rpg_table.actions import Operation, AgentControl, Activity, action_view, activity_view
from rpg_table.action_store import digest
from rpg_table.auth import scope
from rpg_table.errors import TableError, request_id


class Narration(Operation):
    text: str = Field(min_length=1, max_length=16000, strict=True)
    visibility: Literal['public', 'gm'] = 'public'
    lang: Literal['en', 'fr'] = 'en'


class Consultation(Operation):
    text: str = Field(min_length=1, max_length=2000, strict=True)
    lang: Literal['en', 'fr'] = 'en'
    character_ref: str | None = Field(default=None, pattern=r'^characters:character/[0-9a-f-]{36}$')
    scene_context: str = Field(default='', max_length=1500, strict=True)


def publish(store, session_id, campaign, actor_sub, command):
    from rpg_table.store import RoomRecord, JournalDelivery
    operation = str(command.operation_id)
    hashed = digest({'kind':'narration.publish','body':command.model_dump(mode='json')})
    with store.lock, Session(store.engine) as db:
        store.transaction(db)
        room = db.get(RoomRecord, session_id)
        if room is None or room.campaign_ref != campaign:
            raise TableError(404)
        old = db.get(AgentControl, (session_id, actor_sub, operation))
        if old:
            if old.command_hash != hashed or old.response is None:
                raise TableError(409)
            return old.response, None
        if store.any_operation_used(db, session_id, actor_sub, operation):
            raise TableError(409)
        event = store._activity(db, room, actor_sub, 'narration.published',
            {'actor_sub':actor_sub,'text':command.text,'lang':command.lang}, command.visibility)
        event.operation_id = operation
        receipt = {'operation_id':operation,'event_id':event.id,'seq':event.seq}
        db.add(AgentControl(session_id=session_id,actor_sub=actor_sub,operation_id=operation,
            command_hash=hashed,response=receipt))
        db.add(JournalDelivery(event_id=event.id,session_id=session_id,entry={
            'event_id':event.id,'type':'narration','visibility':command.visibility,'text':command.text,
            'data':{'actor_sub':actor_sub,'operation_id':operation,'lang':command.lang}}))
        db.commit()
        return receipt, activity_view(event)


def result(store, action_id):
    with store.lock, Session(store.engine) as db:
        row = db.exec(select(Activity).where(Activity.action_id == action_id, Activity.type == 'consult.result')).first()
        return row.payload['result'] if row else None


def save_result(store, action, proposal):
    from rpg_table.store import RoomRecord
    ident = str(uuid5(NAMESPACE_URL, 'rpg-table:consult-result:' + action.id))
    with store.lock, Session(store.engine) as db:
        store.transaction(db)
        if db.get(Activity, ident):
            return None
        event = store._activity(db, db.get(RoomRecord, action.session_id), action.actor_sub,
            'consult.result', {'action_id':'action/'+action.id,'kind':action.kind.removeprefix('consult.'),
                'applied':False,'result':proposal}, 'gm', ident=ident, action_id=action.id, upstream_seq=0)
        db.commit()
        return activity_view(event)


class Human:
    timeout = 90

    def __init__(self, agents):
        self.agents, self.store, self.rooms = agents, agents.store, agents.rooms

    async def context(self, actor, session, rid, *, take_over=False):
        context = await self.agents.human(actor, session, rid, gm=True)
        # H-5 : l'hôte qui a repris la main en MJ humain narre lui-même (le MJ IA reste suspendu).
        taken = take_over and context['gm_type'] == 'ai' and self.store.ai_control(session)['controller'] == 'human'
        if context['gm_type'] != 'human' and not taken:
            raise TableError(409, code='human_gm_required')
        self.store.snapshot(session, context['campaign_ref'])
        return context

    async def narrate(self, actor, session, command, rid):
        if not command.text.strip() or len(json.dumps(command.model_dump(mode='json'), ensure_ascii=False).encode()) > 57000:
            raise TableError(422)
        async with self.agents.room(session).lock:
            context = await self.context(actor, session, rid, take_over=True)
            receipt, event = publish(self.store, session, context['campaign_ref'], actor['sub'], command)
            if event:
                await self.rooms.broadcast(self.agents.room(session), event)
            return receipt

    async def validate_consult(self, actor, session, kind, payload, rid):
        context = await self.context(actor, session, rid)
        if kind not in ('arbiter','narrator','scene') or not payload['text'].strip():
            raise TableError(422)
        ref = payload.get('character_ref')
        if (kind == 'arbiter') != bool(ref) or kind != 'narrator' and payload.get('scene_context'):
            raise TableError(422)
        if ref:
            owners = await self.agents.hub.owners(context, session, rid)
            if ref not in owners:
                raise TableError(404)
            await self.agents.sources.character(ref, context, rid, owners=owners)
            current = await self.context(actor, session, rid)
            fresh = await self.agents.hub.owners(current, session, rid)
            scope(actor, 'write')
            if fresh.get(ref) != owners[ref] or any(current[k] != context[k]
                    for k in ('campaign_ref','universe_ref','edition_id')):
                raise TableError(409)
            context = current
        return context

    async def consult(self, actor, session, kind, command, rid):
        async with self.agents.room(session).lock:
            context = await self.validate_consult(actor, session, kind, command.model_dump(mode='json'), rid)
            link = self.store.agent_link(session)
            if not link or link.status != 'ready':
                raise TableError(409, code='agent_session_required')
            action, event = self.store.enqueue_action(session, context['campaign_ref'], actor, command,
                kind='consult.'+kind, visibility='gm')
            if event:
                await self.rooms.broadcast(self.agents.room(session), event)
            return action_view(action)

    async def proposal(self, action, actor, rid):
        kind = action.kind.removeprefix('consult.')
        await self.validate_consult(actor, action.session_id, kind, action.payload, rid)
        if self.store.get_action(action.session_id, action.id).cancel_requested:
            raise TableError(409, code='action_cancelled')
        link = self.store.agent_link(action.session_id)
        body = {'session_id':link.gm_session_id,'operation_id':self.agents.upstream_operation(action),
            'subject_sub':action.actor_sub,'text':action.payload['text'],'lang':action.payload['lang']}
        if kind == 'arbiter':
            body['actor_ref'] = action.payload['character_ref']
        if kind == 'narrator':
            body['scene_context'] = action.payload['scene_context']
        ttl = min(self.timeout, max(0, actor['exp']-time()))
        if ttl <= 0:
            raise TableError(401)
        try:
            value = await asyncio.wait_for(self.agents.client.request(
                'POST', '/consult/'+kind, rid, body=body, timeout=ttl), timeout=ttl)
        except asyncio.TimeoutError:
            raise TableError(503) from None
        await self.validate_consult(actor, action.session_id, kind, action.payload, rid)
        if (value.get('kind') != kind or value.get('applied') is not False or value.get('visibility') != 'gm'
                or len(json.dumps(value,ensure_ascii=False).encode()) > 48000):
            raise TableError(503)
        return value

    async def complete(self, action, proposal, actor=None, rid=None):
        current = self.store.get_action(action.session_id, action.id)
        if current.cancel_requested:
            await self.agents.emit(action, status='cancelled')
            return
        cancelled = False
        async with self.agents.room(action.session_id).lock:
            await self.validate_consult(actor or action.actor, action.session_id,
                action.kind.removeprefix('consult.'), action.payload, rid or request_id())
            if self.store.get_action(action.session_id, action.id).cancel_requested:
                cancelled = True
            else:
                event = save_result(self.store, action, proposal)
                if event:
                    await self.rooms.broadcast(self.agents.room(action.session_id), event)
        await self.agents.emit(action, status='cancelled' if cancelled else 'completed')

    async def execute(self, action):
        rid = request_id()
        try:
            if time()-action.created_at > self.agents.queue_timeout:
                raise TableError(409, code='queue_timeout')
            await self.validate_consult(action.actor, action.session_id, action.kind.removeprefix('consult.'), action.payload, rid)
        except TableError as error:
            await self.agents.emit(action,status='failed',error_code=error.code)
            return
        if self.store.get_action(action.session_id,action.id).cancel_requested:
            await self.agents.emit(action,status='cancelled')
            return
        await self.agents.emit(action,status='running')
        try:
            proposal = await self.proposal(action, action.actor, rid)
        except TableError as error:
            if error.code == 'action_cancelled':
                await self.agents.emit(action,status='cancelled')
                return
            uncertain = error.status in (409,503)
            await self.agents.emit(action,status='uncertain' if uncertain else 'failed',
                error_code='reconciliation_required' if uncertain else error.code)
            return
        await self.complete(action,proposal)

    async def reconcile(self, actor, session, action, rid):
        # A different GM cannot impersonate the original author to retrieve a private receipt.
        if actor['sub'] != action.actor_sub:
            raise TableError(403)
        proposal = await self.proposal(action,actor,rid)
        await self.complete(action,proposal,actor,rid)
        return action_view(self.store.get_action(session,action.id))
