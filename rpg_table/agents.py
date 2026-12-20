"""Durable, single-session FIFO bridge. Network turns never hold the room lock."""
import asyncio
import re
from contextlib import suppress
from time import monotonic, time
from uuid import UUID, uuid5, NAMESPACE_URL

from rpg_table.agent_client import TurnRefused
from rpg_table.actions import action_view
from rpg_table.config import DEFAULT_AGENT_TURN_TIMEOUT_S
from rpg_table.auth import scope
from rpg_table.errors import TableError, request_id
from rpg_table.logging_utils import CONTEXT, begin, log_event
from rpg_table.realtime import Room


def handed_over_for_gm(frame):
    """Relève sans fournisseur suivant (lot 4, FIP-19) : la table a déjà donné la main ; aucune erreur technique n'est
    montrée aux joueurs, l'action se termine avec ce code (« l'hôte reprend la main »)."""
    error = frame['data'].get('error') if frame['event'] == 'error' else None
    handed = isinstance(error, dict) and error.get('code') == 'ai_gm_handed_over'
    return frame | {'visibility': 'gm'} if handed else frame


class Agents:
    queue_timeout = 60
    turn_timeout = DEFAULT_AGENT_TURN_TIMEOUT_S

    def __init__(self, rooms, client):
        self.rooms, self.client = rooms, client
        self.turn_timeout = getattr(client, 'turn_timeout', DEFAULT_AGENT_TURN_TIMEOUT_S)
        self.hub, self.store, self.sources = rooms.hub, rooms.store, rooms.sources
        self.workers = {}
        self.dispatcher = None
        # action id -> request id of the command that queued it, so the AI turn keeps that id (SA-7). In memory only:
        # after a restart a recovered action gets a fresh id.
        self.origins = {}

    def room(self, session):
        return self.rooms.rooms.setdefault(session, Room())

    @staticmethod
    def upstream_operation(action):
        # Local operations are actor-scoped; gm-agents operations are session-global.
        return str(uuid5(NAMESPACE_URL, 'rpg-table:action:' + action.session_id + ':' + action.id))

    @staticmethod
    def control_operation(kind, session, subject, operation):
        return str(uuid5(NAMESPACE_URL, f'rpg-table:{kind}:{session}:{subject}:{operation}'))

    async def human(self, actor, session, rid, *, gm=False, running=True):
        if self.rooms.browser is not None:
            await self.rooms.browser.validate_actor(actor)
        if actor['token_use'] != 'user':
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid,
            permission='write' if gm else 'state', gm=gm, running=running)
        if self.rooms.browser is not None:
            await self.rooms.browser.validate_actor(actor)
        return context

    @staticmethod
    def link_view(link):
        return {'table_session_id': link.session_id, 'gm_session_id': link.gm_session_id, 'status': link.status}

    async def setup(self, actor, session, command, rid):
        async with self.room(session).lock:
            context = await self.human(actor, session, rid, gm=True)
            self.store.snapshot(session, context['campaign_ref'])
            owners = await self.hub.owners(context, session, rid)
            if not 1 <= len(owners) <= 12:
                raise TableError(422)
            body = {'table_session_id': session,
                'operation_id': self.control_operation('setup', session, actor['sub'], command.operation_id),
                'subject_sub': actor['sub'], 'campaign_ref': context['campaign_ref'],
                'universe_ref': context['universe_ref'], 'edition_id': context['edition_id'],
                'character_refs': sorted(owners), 'lang': command.lang}
            scope(actor, 'write')
            link = self.store.reserve_link(session, actor['sub'], str(command.operation_id), body)
            if link.status != 'ready':
                # The create receipt is durable upstream. Recover a lost response without a new identity.
                value = await self.client.request('POST', '/sessions', rid, body=link.request)
                try:
                    ident = str(UUID(value['id']))
                    if (value['table_session_id'] != session or any(value[k] != body[k]
                            for k in ('campaign_ref', 'universe_ref', 'edition_id'))
                            or set(value['character_refs']) != set(owners)):
                        raise ValueError()
                except (KeyError, TypeError, ValueError):
                    raise TableError(503) from None
                await self.human(actor, session, rid, gm=True)
                self.store.complete_link(session, ident)
            return self.link_view(self.store.agent_link(session))

    async def reconcile_setup(self, actor, session, rid):
        """Recover the persisted creation identity after a lost response or reload."""
        async with self.room(session).lock:
            context = await self.human(actor, session, rid, gm=True)
            self.store.snapshot(session, context['campaign_ref'])
            link = self.store.agent_link(session)
            if not link:
                raise TableError(404)
            if link.status == 'ready':
                return self.link_view(link)
            if any(link.request[k] != context[k] for k in ('campaign_ref', 'universe_ref', 'edition_id')):
                raise TableError(409)
            try:
                value = await self.client.request('GET', '/table-sessions/' + session, rid, subject=actor['sub'])
            except TableError as error:
                if error.status != 404:
                    raise
                # Only the original, currently authorized creator can retry its exact POST.
                if link.actor_sub != actor['sub']:
                    raise TableError(409) from None
                current = await self.human(actor, session, rid, gm=True)
                if any(current[k] != context[k] for k in ('campaign_ref', 'universe_ref', 'edition_id')):
                    raise TableError(409)
                value = await self.client.request('POST', '/sessions', rid, body=link.request)
            try:
                ident = str(UUID(value['id']))
                if (value['table_session_id'] != session or any(value[k] != context[k]
                        for k in ('campaign_ref', 'universe_ref', 'edition_id'))):
                    raise ValueError()
            except (KeyError, TypeError, ValueError):
                raise TableError(503) from None
            current = await self.human(actor, session, rid, gm=True)
            if any(current[k] != context[k] for k in ('campaign_ref', 'universe_ref', 'edition_id')):
                raise TableError(409)
            self.store.complete_link(session, ident)
            return self.link_view(self.store.agent_link(session))

    async def binding(self, actor, session, rid):
        context = await self.hub.authorize(actor, session, rid, permission='read', running=False)
        self.store.snapshot(session, context['campaign_ref'])
        link = self.store.agent_link(session)
        if not link:
            raise TableError(404)
        return self.link_view(link)

    async def roster(self, actor, session, rid, command=None):
        async with self.room(session).lock:
            context = await self.human(actor, session, rid, gm=True)
            self.store.snapshot(session, context['campaign_ref'])
            link = self.store.agent_link(session)
            if not link or link.status != 'ready':
                raise TableError(409, code='agent_session_required')
            if command:
                old = self.store.reserve_control(session, actor['sub'], command)
                if old is not None:
                    return old
                value = await self.client.request('POST', f'/sessions/{link.gm_session_id}/roster/sync', rid,
                    body=command.model_dump(mode='json') | {'subject_sub': actor['sub'],
                        'operation_id': self.control_operation('roster', session, actor['sub'], command.operation_id)})
            else:
                value = await self.client.request('GET', f'/sessions/{link.gm_session_id}/roster', rid, subject=actor['sub'])
            try:
                if (value['session_id'] != link.gm_session_id or value['table_session_id'] != session
                        or type(value['roster_revision']) is not int or value['roster_revision'] < 1
                        or not isinstance(value['character_refs'], list) or not 1 <= len(value['character_refs']) <= 12):
                    raise ValueError()
                for ref in value['character_refs']:
                    if ref != 'characters:character/' + str(UUID(ref.removeprefix('characters:character/'))):
                        raise ValueError()
                if command and (value['operation_id'] != self.control_operation('roster', session, actor['sub'], command.operation_id)
                        or value['roster_revision'] != command.expected_roster_revision + 1):
                    raise ValueError()
            except (KeyError, TypeError, ValueError, AttributeError):
                raise TableError(503) from None
            await self.human(actor, session, rid, gm=True)
            if command:
                value = value | {'operation_id': str(command.operation_id)}
                self.store.complete_control(session, actor['sub'], str(command.operation_id), value)
            return value

    @staticmethod
    def acts_for(context, owners, actor, payload):
        """Le joueur de ce personnage ; pour une correction refusée appliquée quand même, l'hôte (garde-fous GF-13)."""
        owner = owners.get(payload['character_ref'])
        return owner == actor['sub'] or (owner is not None and payload.get('trigger') == 'correction_forced'
                                         and context.get('role') == 'gm')

    async def action_context(self, actor, session, payload, rid):
        context = await self.human(actor, session, rid)
        if context['gm_type'] != 'ai':
            raise TableError(409, code='human_gm_session')
        owners = await self.hub.owners(context, session, rid)
        ref = payload['character_ref']
        if not self.acts_for(context, owners, actor, payload):
            raise TableError(403)
        sheet = await self.sources.character(ref, context, rid, owners=owners)
        # Refresh after the character read: the original roster can already be stale.
        current = await self.human(actor, session, rid)
        fresh = await self.hub.owners(current, session, rid)
        scope(actor, 'state')
        if (not self.acts_for(current, fresh, actor, payload) or current['gm_type'] != 'ai'
                or any(context[k] != current[k] for k in ('campaign_ref', 'universe_ref', 'edition_id'))):
            raise TableError(403)
        name = sheet.get('name')
        if not isinstance(name, str) or not name.strip():
            raise TableError(422)
        return current, name[:60]

    async def enqueue(self, actor, session, command, rid, *, visibility='public'):
        """`visibility='gm'` : un tour que les autres joueurs et la télé ne voient pas passer (exception de portée, MD-12)."""
        if not command.text.strip():
            raise TableError(422)
        async with self.room(session).lock:
            context, _ = await self.action_context(actor, session, command.model_dump(mode='json'), rid)
            link = self.store.agent_link(session)
            control = self.store.ai_control(session)
            # Claude MJ (YVE-71) prend les actions par son outil d'attente : aucune session du MJ IA interne n'est requise.
            if control.get('driver') != 'claude' and (not link or link.status != 'ready'):
                raise TableError(409, code='agent_session_required')
            if control['controller'] == 'human':
                # L'hôte a repris la main en MJ humain (H-5) : les joueurs s'adressent à lui, plus au MJ IA.
                raise TableError(409, code='human_gm_control')
            action, event = self.store.enqueue_action(session, context['campaign_ref'], actor, command, visibility=visibility)
            self.origins[action.id] = rid
            while len(self.origins) > 1000:
                self.origins.pop(next(iter(self.origins)))
            if event:
                await self.rooms.broadcast(self.room(session), event)
        return action_view(action)

    async def read(self, actor, session, ident, rid):
        context = await self.hub.authorize(actor, session, rid, permission='read', running=False)
        self.store.snapshot(session, context['campaign_ref'])
        action = self.store.get_action(session, ident, context['role'])
        view = action_view(action)
        if action.kind.startswith('consult.'):
            from rpg_table.human import result
            view['result'] = result(self.store, action.id)
        return view

    async def authorized_action(self, actor, session, ident, rid):
        context = await self.human(actor, session, rid, gm='table:state' not in actor['scope'])
        if context['role'] == 'gm':
            scope(actor, 'write')
        action = self.store.get_action(session, ident, context['role'])
        if actor['sub'] != action.actor_sub:
            context = await self.human(actor, session, rid, gm=True)
        return action

    async def cancel(self, actor, session, ident, command, rid):
        async with self.room(session).lock:
            await self.authorized_action(actor, session, ident, rid)
            receipt, event = self.store.request_cancel(session, ident, actor['sub'], str(command.operation_id))
            if event:
                await self.rooms.broadcast(self.room(session), event)
        current = self.store.get_action(session, ident)
        claude = getattr(self.rooms, 'claude', None)
        if claude is not None and current.status == 'running' and claude.claimed(ident):
            await claude.cancelled(session, ident)  # Claude y réfléchissait : rien n'est parti, l'action est close
            return receipt
        if current.kind.startswith('consult.'):
            if current.status == 'uncertain':
                await self.emit(current, status='cancelled')
            return receipt
        if current.status == 'uncertain' and current.gm_turn_id:
            with suppress(TableError):
                await self.remote_cancel(current, rid)
                await self.reconcile(actor, session, ident, rid)
        return receipt

    async def emit(self, action, *, frame=None, status=None, error_code=None):
        async with self.room(action.session_id).lock:
            event = (self.store.append_agent_event(action.id, frame) if frame else
                self.store.update_action(action.id, status=status, error_code=error_code))
            if event:
                await self.rooms.broadcast(self.room(action.session_id), event)
        if status in ('failed', 'uncertain'):
            # Page santé : l'admin retrouve ce tour par l'identifiant de la commande qui l'a mis en file ; une erreur,
            # gardée 60 jours (les avertissements ne passent pas 14 jours).
            log_event('agent.action_failed', 'AI GM action did not complete', 'ERROR',
                      action_id='action/' + action.id, status=status, error_code=error_code)

    async def refresh_events(self, actor, session, ident, rid):
        # Late media events are private to the CURRENT human GM, regardless of the
        # initiating player's identity. Never reuse that player's delegated view.
        await self.human(actor, session, rid, gm=True, running=False)
        action = self.store.get_action(session, ident, 'gm')
        if action.kind != 'action' or not action.gm_turn_id:
            return {'refreshed': False}
        link = self.store.agent_link(session)
        _, turn, frames = await self.client.lookup_turn(link.gm_session_id,
            self.upstream_operation(action), actor['sub'], rid)
        await self.human(actor, session, rid, gm=True, running=False)
        if turn != action.gm_turn_id:
            raise TableError(503)
        for frame in frames:
            if frame['event'] in ('media.requested', 'media.failed'):
                # Force the private projection even if an upstream mistakenly marks it public.
                await self.emit(action, frame=frame | {'visibility':'gm'})
        return {'refreshed': True}

    async def reconcile(self, actor, session, ident, rid):
        action = await self.authorized_action(actor, session, ident, rid)
        if action.status == 'running':
            raise TableError(409)
        if action.status != 'uncertain':
            return action_view(action)
        if action.kind.startswith('consult.'):
            return await self.human_controller.reconcile(actor, session, action, rid)
        # The current caller must still be authorized after the remote lookup.
        link = self.store.agent_link(session)
        status, turn, frames = await self.client.lookup_turn(link.gm_session_id, self.upstream_operation(action), actor['sub'], rid)
        await self.authorized_action(actor, session, ident, rid)
        self.store.update_action(action.id, gm_turn_id=turn)
        for frame in frames:
            await self.emit(action, frame=frame)
        if status != 'running':
            await self.emit(action, status=status)
        return action_view(self.store.get_action(session, ident))

    async def remote_cancel(self, action, rid):
        current = self.store.get_action(action.session_id, action.id)
        if not current.gm_turn_id:
            return False
        link = self.store.agent_link(action.session_id)
        await self.client.request('POST', f'/sessions/{link.gm_session_id}/turns/{current.gm_turn_id}/cancel', rid,
            body={'subject_sub': current.cancel_actor_sub or action.actor_sub,
                'operation_id': str(uuid5(NAMESPACE_URL, 'table-cancel:' + action.id))})
        return True

    async def recover(self, action, rid):
        link = self.store.agent_link(action.session_id)
        status, turn, frames = await self.client.lookup_turn(link.gm_session_id, self.upstream_operation(action), action.actor_sub, rid)
        self.store.update_action(action.id, gm_turn_id=turn)
        for frame in frames:
            await self.emit(action, frame=handed_over_for_gm(frame))
        return status

    async def execute(self, action):
        if action.kind.startswith('consult.'):
            return await self.human_controller.execute(action)
        rid = request_id()
        # Every preflight failure occurs before a POST; the next queued action may safely proceed.
        try:
            # Waiting while the host suspended the AI GM does not count against the queue (H-5).
            if time() - max(action.created_at, self.store.ai_resumed_at(action.session_id)) > self.queue_timeout:
                raise TableError(409, code='queue_timeout')
            context, name = await self.action_context(action.actor, action.session_id, action.payload, rid)
            # Copie d'un tour relancé par l'hôte (ME-5) : l'original, terminé avant elle, a pu appliquer un effet
            # après le clic ; rejouée, la copie l'appliquerait une seconde fois.
            if action.payload.get('retry_of'):
                refusal = self.store.replay_refusal(self.store.get_action(action.session_id, action.payload['retry_of']))
                if refusal:
                    raise TableError(409, code=refusal)
        except TableError as error:
            await self.emit(action, status='failed', error_code=error.code)
            return
        current = self.store.get_action(action.session_id, action.id)
        if current.cancel_requested:
            await self.emit(action, status='cancelled')
            return
        async with self.room(action.session_id).lock:
            started, event = self.store.start_action(action.id)
            if event:
                await self.rooms.broadcast(self.room(action.session_id), event)
        if not started:
            return  # paused/ended between claim and start: back to queued, nothing sent upstream
        link = self.store.agent_link(action.session_id)
        body = {'subject_sub': action.actor_sub, 'operation_id': self.upstream_operation(action),
            'actor': {'character_ref': action.payload['character_ref'], 'name': name},
            'text': action.payload['text'], 'lang': action.payload['lang'], 'mode': 'ai_gm'}
        trigger = action.payload.get('trigger')
        if trigger in ('hidden_roll', 'correction', 'correction_forced'):
            body['trigger'] = trigger  # gm-agents narrates a hidden roll's outcome, or rewrites its last narration
        elif trigger == 'range_request':
            # « Demander au MJ » (MD-14) : gm-agents tranche la demande d'exception de portée selon les règles.
            body.update(trigger=trigger, range_request_id=action.payload['range_request_id'])
        elif trigger == 'travel_route':
            # Itinéraire proposé par un joueur (CDC Carte du monde, MO-7) : gm-agents le valide ou le refuse.
            body.update(trigger=trigger, route_id=action.payload['route_id'])
        guard = getattr(self.rooms, 'guard', None)
        if guard is not None and action.kind == 'action' and trigger not in ('correction', 'correction_forced'):
            # Garde-fous (GF-9, GF-14) : instantané d'avant le tour, et carte X jouée depuis le tour précédent.
            await guard.prepare(action, context, rid)
            if guard.x_card_take(action.session_id):
                body['x_card'] = True
        terminal, error_code = None, None
        # PS-10 : pendant la réflexion du MJ IA, musique et textes d'attente préparés ; arrêtés dès sa réponse.
        scenes = getattr(self.rooms, 'scenes', None)
        waiting, filler = scenes.thinking(action.session_id, context, rid) if scenes is not None else (asyncio.Event(), None)
        async def consume():
            nonlocal terminal, error_code
            try:
                async for frame in self.client.stream(link.gm_session_id, body, rid):
                    if frame['event'] in ('narration', 'error', 'turn.completed', 'turn.cancelled'):
                        waiting.set()
                    await self.emit(action, frame=handed_over_for_gm(frame))
                    if guard is not None:
                        await guard.on_frame(action, frame)
                    if frame['event'] in ('turn.completed', 'turn.cancelled'):
                        terminal = 'completed' if frame['event'] == 'turn.completed' else 'cancelled'
                    elif frame['event'] == 'error':
                        # gm-agents ends a failed turn with `error`, even when its guard refuses any later lookup (YVE-167).
                        error = frame['data'].get('error')
                        code = error.get('code') if isinstance(error, dict) else None
                        terminal = 'failed'
                        error_code = code if isinstance(code, str) and re.fullmatch(r'[a-z_]{1,64}', code) else 'service_unavailable'
            except TurnRefused as error:
                # Refusé avant d'être créé : rien en amont, la relecture répondrait 404 et bloquerait la séance (YVE-198).
                terminal, error_code = 'failed', error.code
        stream = asyncio.create_task(consume())
        deadline = monotonic() + min(self.turn_timeout, max(0, action.actor['exp'] - time()))
        cancel_sent = False
        try:
            while not stream.done() and monotonic() < deadline:
                await asyncio.wait({stream}, timeout=.1)
                current = self.store.get_action(action.session_id, action.id)
                if current.cancel_requested and not cancel_sent:
                    try:
                        cancel_sent = await self.remote_cancel(action, rid)
                    except TableError:
                        pass  # Intent persists; retry with the same upstream receipt identity.
            if stream.done():
                with suppress(TableError):
                    await stream
            else:
                # A deadline requests cancellation. It never claims to undo committed effects.
                with suppress(TableError):
                    await self.remote_cancel(action, rid)
                stream.cancel()
                with suppress(asyncio.CancelledError):
                    await stream
            if terminal:
                await self.emit(action, status=terminal, error_code=error_code)
                return
            # Broken SSE is reconciled through the durable upstream operation, never a second POST. A passing lookup
            # failure (timeout, 5xx, 429) is retried until the deadline: an uncertain action blocks the session (YVE-301).
            failure = None
            while monotonic() < deadline:
                try:
                    status = await self.recover(action, rid)
                    if status != 'running':
                        await self.emit(action, status=status)
                        return
                    current = self.store.get_action(action.session_id, action.id)
                    if current.cancel_requested:
                        with suppress(TableError):
                            await self.remote_cancel(action, rid)
                    failure = None
                except TableError as error:
                    failure = error.code
                    if error.status not in (429, 503):
                        break
                await asyncio.sleep(.2 if failure is None else 1)
            if monotonic() >= deadline:
                with suppress(TableError):
                    await self.remote_cancel(action, rid)
            # One final lookup after the timeout cancellation may already hold its terminal receipt.
            try:
                status = await self.recover(action, rid)
                if status != 'running':
                    await self.emit(action, status=status)
                    return
                current = self.store.get_action(action.session_id, action.id)
                if monotonic() >= deadline or current.cancel_requested:
                    await self.remote_cancel(action, rid)
                    status = await self.recover(action, rid)
                    if status != 'running':
                        await self.emit(action, status=status)
                        return
            except TableError as error:
                failure = error.code
            log_event('agent.action.uncertain', 'AI GM turn outcome unknown: reconciliation required', 'WARNING',
                      action_id='action/' + action.id, lookup_error=failure)
            await self.emit(action, status='uncertain', error_code='reconciliation_required')
        finally:
            waiting.set()
            if not stream.done():
                stream.cancel()
            with suppress(asyncio.CancelledError, TableError):
                await stream
            if filler is not None:
                with suppress(Exception):
                    await asyncio.wait_for(filler, 2)

    async def drain(self, session):
        while True:
            action = self.store.claim_action(session)
            if not action:
                return
            token = begin(self.origins.pop(action.id, None) or request_id(), session_id=session, user_id=action.actor_sub)
            try:
                await self.execute(action)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                # Unexpected failures after claim also forbid automatically replaying side effects.
                log_event('agent.action.uncertain', 'AI GM turn outcome unknown: reconciliation required', 'WARNING',
                          action_id='action/' + action.id, error_type=type(error).__name__)
                await self.emit(action, status='uncertain', error_code='reconciliation_required')
                return
            finally:
                CONTEXT.reset(token)

    async def dispatch(self):
        while True:
            for session in self.store.pending_action_sessions():
                if (len([t for t in self.workers.values() if not t.done()]) < 16
                        and (session not in self.workers or self.workers[session].done())):
                    self.workers[session] = asyncio.create_task(self.drain(session))
            self.workers = {k: v for k, v in self.workers.items() if not v.done()}
            await asyncio.sleep(.1)

    def start(self):
        self.store.recover_actions()
        self.dispatcher = asyncio.create_task(self.dispatch())

    async def close(self):
        tasks = [t for t in [self.dispatcher, *self.workers.values()] if t is not None]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
