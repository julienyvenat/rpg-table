"""Image de scène en attente (CDC « Messages d'erreur guidés », lot 2, ME-12 et ME-13).

Le MJ diffuse une image par son job rpg-media (`POST /media` avec `job_ref` sans `asset_ref`), même si le job n'est pas
fini ou a échoué. La partie continue tout de suite : l'événement `media.pending` fait afficher par chaque écran le visuel
de remplacement de la charte. En arrière-plan, la table suit le job chez rpg-media (attente bornée de `GET /jobs/{id}`,
la notification « image prête »), le fait regénérer s'il échoue (`POST /jobs/{id}/regenerate`, MAX_REGENERATIONS fois),
puis publie la vraie image (`media.published` avec `pending_id`), révélée au nom du MJ si la diffusion est publique.
L'hôte peut « Réessayer » (relance immédiate) ou « Continuer sans l'image » (`media.dropped`). Rien de technique ne sort
vers les écrans : les codes d'erreur des jobs restent dans les journaux de la table.
"""
import asyncio
from contextlib import suppress
from time import monotonic
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
from fastapi import Request
from sqlmodel import Field, Session, SQLModel, select

from rpg_table.actions import AgentControl, Operation, activity_view
from rpg_table.action_store import digest
from rpg_table.auth import bounded_json, scope
from rpg_table.errors import TableError, request_id
from rpg_table.logging_utils import log_event

MAX_REGENERATIONS = 2
LIFETIME = 15 * 60  # au-delà, l'image est abandonnée : le visuel de remplacement reste
WAIT = 25  # attente bornée côté rpg-media (30 s au plus)
BACKOFF = (2, 5, 10, 20, 30)


class PendingImage(SQLModel, table=True):
    """Diffusion demandée par le MJ d'une image dont le job n'a pas encore abouti."""
    id: str = Field(primary_key=True)  # pending/<uuid>
    session_id: str = Field(index=True)
    campaign_ref: str
    actor_sub: str
    job_ref: str
    kind: str
    visibility: str
    status: str = 'waiting'  # waiting | published | dropped
    regenerations: int = 0
    event_id: str | None = None


class PendingAction(Operation):
    pass


def pending_view(row):
    return {'pending_id': row.id, 'kind': row.kind, 'visibility': row.visibility, 'status': row.status}


class MediaRecovery:
    def __init__(self, rooms, media):
        self.rooms, self.media = rooms, media
        self.store, self.hub = rooms.store, rooms.hub
        self.tasks, self.wake = {}, {}

    @property
    def sources(self):
        return self.media.sources

    # ---- lecture ----
    def waiting(self, session, role):
        with self.store.lock, Session(self.store.engine) as db:
            query = select(PendingImage).where(PendingImage.session_id == session, PendingImage.status == 'waiting')
            if role != 'gm':
                query = query.where(PendingImage.visibility == 'public')
            rows = db.exec(query).all()
            seqs = {}
            for row in rows:
                from rpg_table.actions import Activity
                event = db.get(Activity, row.event_id) if row.event_id else None
                seqs[row.id] = event.seq if event else 0
        return [pending_view(row) | {'event_id': row.event_id, 'seq': seqs[row.id]} for row in rows]

    def row(self, ident):
        with self.store.lock, Session(self.store.engine) as db:
            return db.get(PendingImage, ident)

    def bump(self, ident, job_ref):
        """Nouvelle regénération, comptée sur la ligne relue : un « Réessayer » arrivé entre-temps n'est pas perdu."""
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(PendingImage, ident)
            row.job_ref, row.regenerations = job_ref, row.regenerations + 1
            db.add(row)
            db.commit()

    def update(self, ident, **values):
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(PendingImage, ident)
            for key, value in values.items():
                setattr(row, key, value)
            db.add(row)
            db.commit()
            db.refresh(row)
            return row

    # ---- commandes du MJ ----
    async def request(self, actor, session, command, rid):
        """`POST /media` avec un job seul : la diffusion est enregistrée tout de suite, l'image suivra."""
        if command.kind != 'scene':
            raise TableError(422)
        media = self.media
        async with media.room(session).lock:
            context = await media.context(actor, session, rid, gm=True)
            job = await self.job(command.job_ref, rid)  # inconnu : 422 ; d'une autre campagne : jamais relancé ni publié
            if job is None:
                raise TableError(422)
            final = await media.context(actor, session, rid, gm=True)
            media.same_context(context, final)
            receipt, event, row = self.persist(session, final['campaign_ref'], actor, command)
            if event:
                await self.rooms.broadcast(media.room(session), event)
        if row is not None:
            self.watch(row.id)
        return receipt

    def persist(self, session, campaign, actor, command):
        from rpg_table.store import RoomRecord
        operation = str(command.operation_id)
        hashed = digest({'kind': 'media.publish', 'body': command.model_dump(mode='json')})
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            room = db.get(RoomRecord, session)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            old = db.get(AgentControl, (session, actor['sub'], operation))
            if old:
                if old.command_hash != hashed or old.response is None:
                    raise TableError(409)
                return old.response, None, None
            if self.store.any_operation_used(db, session, actor['sub'], operation):
                raise TableError(409)
            scope(actor, 'write')
            ident = 'pending/' + str(uuid4())
            event = self.store._activity(db, room, actor['sub'], 'media.pending',
                                         {'pending_id': ident, 'kind': command.kind}, command.visibility)
            event.operation_id = operation
            row = PendingImage(id=ident, session_id=session, campaign_ref=campaign, actor_sub=actor['sub'],
                               job_ref=command.job_ref, kind=command.kind, visibility=command.visibility, event_id=event.id)
            receipt = {'operation_id': operation, 'event_id': event.id, 'seq': event.seq, 'pending_id': ident}
            db.add(AgentControl(session_id=session, actor_sub=actor['sub'], operation_id=operation,
                                command_hash=hashed, response=receipt))
            db.add(row)
            db.commit()
            db.refresh(row)
            return receipt, activity_view(event), row

    async def host(self, actor, session, ident, rid):
        if actor.get('token_use') != 'user':
            raise TableError(403)
        context = await self.media.context(actor, session, rid, gm=True)
        row = self.row(ident)
        if row is None or row.session_id != session or row.campaign_ref != context['campaign_ref']:
            raise TableError(404)
        return row

    async def retry(self, actor, session, ident, rid):
        """« Réessayer » : la table relit le job tout de suite (et le fait regénérer s'il a échoué)."""
        row = await self.host(actor, session, ident, rid)
        if row.status == 'waiting':
            row = self.update(ident, regenerations=0)
            self.watch(ident)
        return pending_view(row)

    async def drop(self, actor, session, ident, rid):
        """« Continuer sans l'image » : plus d'attente ; l'image n'arrivera pas pendant cette scène."""
        row = await self.host(actor, session, ident, rid)
        if row.status == 'waiting':
            row = await self.finish(row, 'dropped', reason='host')
        return pending_view(row)

    # ---- suivi en arrière-plan ----
    def watch(self, ident):
        event = self.wake.get(ident)
        if event is not None:
            event.set()  # « Réessayer » : le suivi en cours repart sans attendre
        task = self.tasks.get(ident)
        if task is None or task.done():
            self.wake[ident] = asyncio.Event()
            self.tasks[ident] = asyncio.get_running_loop().create_task(self.follow(ident))

    def start(self):
        """Au démarrage : les images encore attendues reprennent leur suivi."""
        with self.store.lock, Session(self.store.engine) as db:
            idents = [row.id for row in db.exec(select(PendingImage).where(PendingImage.status == 'waiting')).all()]
        for ident in idents:
            self.watch(ident)

    async def pause(self, ident, seconds):
        event = self.wake.get(ident)
        if event is None:
            await asyncio.sleep(seconds)
            return
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(event.wait(), seconds)
        event.clear()

    async def follow(self, ident):
        started, failures = monotonic(), 0
        try:
            while True:
                row = self.row(ident)
                if row is None or row.status != 'waiting':
                    return
                if monotonic() - started > LIFETIME:
                    await self.finish(row, 'dropped', reason='failed')
                    return
                rid = request_id()
                try:
                    job = await self.job(row.job_ref, rid, wait=WAIT)
                    if job is None:
                        raise TableError(422)
                    if job['status'] == 'done':
                        await self.publish(row, job, rid)
                        return
                    if job['status'] == 'failed':
                        if row.regenerations >= MAX_REGENERATIONS:
                            log_event('media.pending_failed', 'Pending image abandoned', 'WARNING',
                                      session_id=row.session_id, error_code=str(job.get('error_code'))[:80])
                            await self.finish(row, 'dropped', reason='failed')
                            return
                        again = await self.regenerate(row.job_ref, row.campaign_ref, rid)
                        self.bump(ident, again)
                    else:
                        await self.pause(ident, 1)  # l'attente bornée de rpg-media a expiré : on relit le job
                    failures = 0
                except TableError as error:
                    # Membre retiré, campagne changée, job introuvable : l'image est abandonnée, sans détail à l'écran.
                    if error.status in (403, 404, 409, 422):
                        await self.finish(row, 'dropped', reason='failed')
                        return
                    await self.pause(ident, BACKOFF[min(failures, len(BACKOFF) - 1)])
                    failures += 1
                except Exception as error:
                    # Jamais d'image attendue pour toujours : l'imprévu est journalisé, l'image abandonnée.
                    log_event('media.pending_failed', 'Pending image follow-up failed', 'ERROR',
                              session_id=row.session_id, error_type=type(error).__name__)
                    with suppress(Exception):
                        await self.finish(row, 'dropped', reason='failed')
                    return
        finally:
            self.tasks.pop(ident, None)
            self.wake.pop(ident, None)

    async def call(self, method, path, rid, *, scopes, params=None, body=None, timeout=5):
        try:
            token = await self.sources._token('media', rid, scopes=scopes)
            async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False,
                    transport=self.sources.transports.get('media', self.sources.transport)) as client:
                return await bounded_json(client, method, self.sources.origins['media'] + path,
                    headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}, params=params, json=body)
        except TableError as error:
            raise TableError(422 if error.status in (404, 422) else error.status if error.status in (403, 409) else 503) from None
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
            raise TableError(503) from None

    async def job(self, ref, rid, *, wait=0):
        ident = self.sources._uuid(ref, 'media:job/')
        value = await self.call('GET', '/api/v1/jobs/' + ident, rid, scopes=['media:read'],
                                params={'wait_seconds': wait}, timeout=wait + 5)
        assets = value.get('asset_ids')
        if (value.get('id') != 'job/' + ident or value.get('status') not in ('queued', 'running', 'done', 'failed')
                or not isinstance(assets, list) or not all(isinstance(item, str) for item in assets)
                or value['status'] == 'done' and not assets):
            raise TableError(503)
        return value

    async def regenerate(self, ref, campaign, rid):
        ident = self.sources._uuid(ref, 'media:job/')
        # rpg-media refuse (404) un job d'une autre campagne que celle de la partie : rien n'est relancé ailleurs.
        value = await self.call('POST', f'/api/v1/jobs/{ident}/regenerate', rid, scopes=['media:generate'],
                                body={'campaign_ref': campaign})
        new = value.get('id')
        if not isinstance(new, str) or not new.startswith('job/'):
            raise TableError(503)
        UUID(new.removeprefix('job/'))
        return 'media:' + new

    async def publish(self, row, job, rid):
        """Image prête : révélée si la diffusion est publique, puis publiée à la place du visuel de remplacement."""
        from rpg_table.store import JournalDelivery, RoomRecord
        media = self.media
        ref = 'media:' + job['asset_ids'][0]
        async with media.room(row.session_id).lock:
            context = await self.context(row, rid)
            if row.visibility == 'public':
                asset = await self.sources.read('media', '/api/v1/assets/' + ref.split('/')[-1], rid)
                if asset.get('revealed') is not True and self.row(row.id).status == 'waiting':
                    await media.metadata(ref, row.kind, context, rid, public=False)
                    await self.call('PATCH', '/api/v1/assets/' + ref.split('/')[-1] + '/visibility', rid,
                        scopes=['media:generate'], body={'revealed': True, 'expected_version': asset.get('visibility_version'),
                            'operation_id': str(uuid5(NAMESPACE_URL, row.id + ':reveal'))})
            metadata = await media.metadata(ref, row.kind, context, rid, public=row.visibility == 'public')
            current = await self.context(row, rid)
            media.same_context(context, current)
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                fresh, room = db.get(PendingImage, row.id), db.get(RoomRecord, row.session_id)
                if fresh.status != 'waiting' or room is None or room.campaign_ref != row.campaign_ref:
                    return
                event = self.store._activity(db, room, row.actor_sub, 'media.published',
                                             metadata | {'pending_id': row.id}, row.visibility)
                db.add(JournalDelivery(event_id=event.id, session_id=row.session_id, entry={'event_id': event.id,
                    'type': 'message', 'visibility': row.visibility, 'text': 'Media published', 'data': metadata}))
                fresh.status = 'published'
                db.add(fresh)
                db.commit()
                view = activity_view(event)
            await self.rooms.broadcast(media.room(row.session_id), view)

    async def context(self, row, rid):
        """Le MJ qui a demandé la diffusion doit l'être encore : sinon rien n'est publié en son nom."""
        context = await self.hub.request('GET', f'/api/v1/sessions/{row.session_id}/context', rid,
                                         params={'limit': 1, 'offset': 0})
        if context.get('campaign_ref') != row.campaign_ref:
            raise TableError(409)
        membership = await self.hub.membership(row.actor_sub, row.campaign_ref, rid)
        if not membership.active or membership.role != 'gm':
            raise TableError(403)
        return context

    async def finish(self, row, status, *, reason):
        from rpg_table.store import RoomRecord
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            fresh, room = db.get(PendingImage, row.id), db.get(RoomRecord, row.session_id)
            if fresh.status != 'waiting':
                return fresh
            fresh.status = status
            if room is None:  # partie disparue : plus rien à annoncer, mais plus rien à suivre non plus
                db.add(fresh)
                db.commit()
                db.refresh(fresh)
                return fresh
            event = self.store._activity(db, room, row.actor_sub, 'media.dropped',
                                         {'pending_id': row.id, 'reason': reason}, row.visibility)
            db.add_all([fresh, room])
            db.commit()
            db.refresh(fresh)
            view = activity_view(event)
        await self.rooms.broadcast(self.media.room(row.session_id), view)
        return fresh

    async def close(self):
        for task in tuple(self.tasks.values()):
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task


def attach_pending(app, rooms, actor, query, media):
    recovery = MediaRecovery(rooms, media)
    media.recovery = recovery
    rooms.media_recovery = recovery

    def path(suffix):
        return '/api/v1/sessions/{ident}/media/pending/{pending}' + suffix

    def canonical(value):
        ident = str(value)
        if str(UUID(ident)) != ident:
            raise TableError(422)
        return 'pending/' + ident

    @app.post(path('/retry'))
    async def pending_retry(ident: UUID, pending: UUID, body: PendingAction, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await recovery.retry(principal, str(ident), canonical(pending), request.state.request_id)

    @app.post(path('/drop'))
    async def pending_drop(ident: UUID, pending: UUID, body: PendingAction, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await recovery.drop(principal, str(ident), canonical(pending), request.state.request_id)

    return recovery
