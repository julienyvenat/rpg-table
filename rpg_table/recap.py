"""« Précédemment dans la campagne… » (CDC « Mémoire de campagne », lot 2 : MC-9 à MC-11).

rpg-gm-agents rédige en fin de séance un résumé joueurs court, à partir de la seule vue joueurs (aucun secret du MJ).
La table le publie une fois par séance comme événement public `recap.published` :
- d'office avec un MJ IA, dès qu'il est connecté en début de séance ;
- au choix du MJ humain (`POST /api/v1/sessions/{id}/recap/read`).
La télé le lit avec la voix Piper comme toute narration publique (voice.py) ; chaque membre peut le relire pendant la
séance (`GET /api/v1/sessions/{id}/recap`). Pas encore de résumé, ou rpg-gm-agents indisponible : rien n'est lu, la
séance continue. La table ne voit jamais la mémoire complète de la campagne.
"""
from uuid import UUID

from fastapi import Request
from sqlmodel import Session, select

from rpg_table.actions import Activity, activity_view
from rpg_table.errors import TableError

EVENT = 'recap.published'
MAX_TEXT = 1000


class Recaps:
    def __init__(self, rooms):
        self.rooms = rooms
        # Résumé déjà lu chez gm-agents, par séance : le même pour tous les membres (aucun contenu propre à un joueur),
        # il reste consultable si la présence d'un joueur expire ou si gm-agents tombe en cours de séance (MC-11).
        self.cache = {}

    @property
    def store(self):
        return self.rooms.store

    async def upstream(self, context, session, subject, rid):
        """Résumé de la séance close précédente, pour le membre `subject` ; None s'il n'y en a pas encore."""
        link = self.store.agent_link(session)
        if link is not None and link.status == 'ready' and link.gm_session_id:
            path = f'/sessions/{link.gm_session_id}/recap'
        else:  # MJ humain : pas de session de MJ IA liée, résumé de la campagne
            path = '/campaigns/' + context['campaign_ref'].removeprefix('campaign/') + '/recap'
        try:
            value = await self.rooms.agents.client.request('GET', path, rid, subject=subject)
        except TableError as error:
            if error.status == 404:
                return None
            raise TableError(503) from None
        text = value.get('text') if isinstance(value, dict) else None
        if not isinstance(text, str) or not text.strip():
            return None
        ref = value.get('session_ref')
        found = {'text': text.strip()[:MAX_TEXT], 'lang': value.get('lang') if value.get('lang') in ('fr', 'en') else 'en',
                 'session_ref': ref if isinstance(ref, str) and ref.startswith('session/') else None}
        self.cache[session] = found
        return found

    def published(self, session):
        with Session(self.store.engine) as db:
            return db.exec(select(Activity).where(Activity.session_id == session, Activity.type == EVENT)).first()

    @staticmethod
    def reply(row):
        payload = row.payload or {}
        return {'text': payload.get('text'), 'lang': payload.get('lang'), 'session_ref': payload.get('session_ref'),
                'event_id': row.id, 'seq': row.seq}

    async def view(self, actor, session, rid):
        """Tout membre, joueurs compris (MC-11) : le résumé de cette séance, lu ou pas encore."""
        context = await self.rooms.hub.authorize(actor, session, rid, permission='read', running=False)
        row = self.published(session)
        if row is not None:
            return self.reply(row)
        if actor.get('token_use') != 'user':
            raise TableError(404)  # la télé n'a que ce qui a été lu
        found = self.cache.get(session) or await self.upstream(context, session, actor['sub'], rid)
        if found is None:
            raise TableError(404)
        return found | {'event_id': None, 'seq': None}

    async def read(self, actor, session, rid):
        """MJ humain (MC-10) : lit le résumé aux joueurs. Une fois par séance ; une relance rend la même lecture."""
        if actor.get('token_use') != 'user':
            raise TableError(403)
        context = await self.rooms.hub.authorize(actor, session, rid, permission='write', gm=True)
        return await self.publish(context, session, actor['sub'], rid)

    async def auto(self, session, context, subject, rid):
        """MJ IA (MC-10) : lecture d'office en début de séance. Jamais bloquant ; jamais deux fois."""
        if context.get('gm_type') != 'ai' or self.published(session) is not None:
            return None
        try:
            return await self.publish(context, session, subject, rid)
        except Exception:  # noqa: BLE001 - la séance démarre même sans résumé ; retenté au prochain « prépare-toi »
            return None

    async def publish(self, context, session, subject, rid):
        from rpg_table.realtime import Room
        from rpg_table.store import RoomRecord
        row = self.published(session)
        if row is not None:
            return self.reply(row)
        found = self.cache.get(session) or await self.upstream(context, session, subject, rid)
        if found is None:
            raise TableError(404)
        event = None
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            room = db.get(RoomRecord, session)
            if room is None or room.campaign_ref != context['campaign_ref']:
                raise TableError(404)
            if db.exec(select(Activity).where(Activity.session_id == session, Activity.type == EVENT)).first() is None:
                event = activity_view(self.store._activity(db, room, subject, EVENT, found, 'public'))
                db.commit()
        if event is not None:
            await self.rooms.broadcast(self.rooms.rooms.setdefault(session, Room()), event)
        return self.reply(self.published(session))


def attach_recap(app, rooms, actor, query):
    from rpg_table.memory_notices import MemoryNotices
    recaps = rooms.recaps = Recaps(rooms)
    rooms.memory_notices = MemoryNotices(rooms)

    @app.get('/api/v1/sessions/{ident}/recap')
    async def recap_view(ident: UUID, request: Request):
        query(request, set())
        return await recaps.view(await actor(request), str(ident), request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/recap/read')
    async def recap_read(ident: UUID, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await recaps.read(principal, str(ident), request.state.request_id)
