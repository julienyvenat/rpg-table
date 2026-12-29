"""Contenu préparé du scénario à la table (CDC « Préparation du scénario en amont » v1.0, lots 4 et 6).

- PS-9 : lancer une scène joue sa narration, son image et sa musique préparées dans le codex, sans aucun appel IA.
- PS-10 : pendant que le MJ IA réfléchit, la table enchaîne les textes d'attente (ceux de la scène, puis le stock de
  l'univers), jamais deux fois le même dans la session, sur la musique de la scène ; tout s'arrête à la réponse.
- PS-11, PS-12 : le MJ (humain ou IA) déclenche un élément préparé, ou ajoute en direct un texte ou une réplique.
- PS-13, PS-14 : ce que le MJ invente (PNJ, lieu, scène, texte) est réintégré dans le codex, marqué « improvisé ».
- PS-15, PS-18 : hors scénario, le MJ est prévenu et reçoit les éléments de l'univers inutilisés dans ce scénario.

MJ seul : la liste du contenu préparé ne sort que vers le MJ ; un fichier n'est servi aux joueurs et à la TV qu'une fois
diffusé. Un élément absent, en erreur ou un codex indisponible ne bloque jamais la scène : la table joue ce qui est prêt.
"""
import asyncio
import re
from collections import OrderedDict
from contextlib import suppress
from copy import deepcopy
from time import monotonic, time
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

import httpx
from fastapi import Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, JSON
from sqlmodel import Field as Column_, Session, SQLModel

from rpg_table.actions import AgentControl, Operation, activity_view
from rpg_table.action_store import digest
from rpg_table.auth import bounded_json, scope
from rpg_table.errors import TableError
from rpg_table.logging_utils import log_event

SLUG = r'[a-z0-9]+(?:[_-][a-z0-9]+)*'
LOCAL = rf'{SLUG}/{SLUG}'
MIMES = ('image/png', 'image/jpeg', 'audio/wav', 'audio/mpeg')
MAXIMUM = 8 * 1024 * 1024
# Musique d'une scène : une boucle générée (WAV 32 kHz, 160 s) fait 20,5 Mo ; relayée, mais pas gardée en mémoire.
AUDIO_MAXIMUM = 21 * 1024 * 1024
FIRST_TEXT = .8  # PS-10, §7 : moins d'une seconde de silence avant le premier texte d'attente
MAX_USED = 500
PLAYABLE = ('narration', 'npc_line', 'image', 'music')  # le reste (textes d'attente, butin) ne se « joue » pas
CACHE_SECONDS = 300


def leave(data, scene_id):
    from rpg_table.upcoming import leave as left
    return left(data, scene_id)


class SceneRecord(SQLModel, table=True):
    """Scène en cours, éléments diffusés, textes d'attente déjà lus et début du hors scénario, par session."""
    session_id: str = Column_(primary_key=True)
    data: dict = Column_(sa_column=Column(JSON, nullable=False))


def empty():
    return {'scene_id': None, 'title': '', 'played': [], 'voices': [], 'waiting_used': [], 'off_since': None,
            'stage': {'version': 0, 'scene': None, 'image': None, 'music': None}}


class Launch(Operation):
    lang: Literal['en', 'fr'] = 'fr'


class Play(Operation):
    element_id: str = Field(pattern=rf'^prepared/{SLUG}$', max_length=200)
    lang: Literal['en', 'fr'] = 'fr'


class Live(Operation):
    """PS-12 : texte du narrateur ou réplique d'un PNJ ajoutés en direct, diffusés puis réintégrés dans l'univers."""
    kind: Literal['narration', 'npc_line']
    text: str = Field(min_length=1, max_length=4000, strict=True)
    npc_id: str | None = Field(default=None, pattern=rf'^npc/{SLUG}$', max_length=200)
    lang: Literal['en', 'fr'] = 'fr'


class Improvise(Operation):
    """PS-13, PS-14 : PNJ, lieu ou scène inventé en partie, créé dans la version de la campagne et marqué « improvisé »."""
    type: Literal['npc', 'location', 'scene']
    name: str = Field(min_length=1, max_length=200, strict=True)
    description: str = Field(default='', max_length=4000, strict=True)
    lang: Literal['en', 'fr'] = 'fr'


class LootItem(BaseModel):
    """Objet d'un butin improvisé : nom montré aux joueurs (obligatoire pour un objet inconnu) ou référence du SRD.
    Le codex valide le reste (docs/preparation.md du codex, « Butin préparé et improvisé »)."""
    model_config = ConfigDict(extra='forbid')
    name: str | None = Field(default=None, min_length=1, max_length=200, strict=True)
    description: str = Field(default='', max_length=2000, strict=True)
    quantity: int = Field(default=1, ge=1, le=10_000, strict=True)
    weight_lb: float | None = Field(default=None, ge=0, le=100_000)
    price: dict[str, int] = Field(default_factory=dict, max_length=10)
    ref: str | None = Field(default=None, max_length=200)
    identified: bool = True
    properties: dict = Field(default_factory=dict, max_length=50)


class ImproviseLoot(Operation):
    """Butin, lot 2 (BU-9) : butin improvisé en partie, écrit dans la version de la campagne (MJ seul, jamais diffusé)."""
    title: str = Field(min_length=1, max_length=200, strict=True)
    discovery: str = Field(default='', max_length=2000, strict=True)
    items: list[LootItem] = Field(default_factory=list, max_length=100)
    coins: dict[str, int] = Field(default_factory=dict, max_length=10)
    lang: Literal['en', 'fr'] = 'fr'


class OffScript(Operation):
    off_script: bool


def pick(value, lang):
    """Texte localisé du codex ({fr, en} ou {text}) dans la langue demandée, sinon l'autre."""
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return ''
    for key in (lang, 'text', 'en' if lang == 'fr' else 'fr'):
        if isinstance(value.get(key), str) and value[key].strip():
            return value[key]
    return ''


def reading_seconds(text):
    """Temps de lecture d'un texte d'attente à l'écran : 2,5 à 7 secondes."""
    return min(7.0, max(2.5, len(text) * .055))


def slugify(name):
    value = re.sub(r'[^a-z0-9]+', '-', name.lower().translate(str.maketrans('àâäéèêëîïôöùûüçœæ', 'aaaeeeeiioouuucoa')))
    return value.strip('-')[:60].strip('-') or 'improvise'


class Clock:
    """Attente interruptible ; les tests la remplacent par une horloge virtuelle."""

    @staticmethod
    async def wait(stop, seconds):
        """True si `stop` est posé avant la fin du délai."""
        try:
            await asyncio.wait_for(stop.wait(), seconds)
            return True
        except asyncio.TimeoutError:
            return stop.is_set()


class Waiting:
    """PS-10 : textes d'attente enchaînés pendant la réflexion du MJ IA, arrêtés dès que sa réponse arrive.

    `texts()` rend, dans l'ordre, les textes de la scène puis ceux du stock de l'univers ; `take(id)` note qu'un texte a été
    lu (persisté : jamais deux fois dans la session) et dit s'il ne l'était pas déjà. Quand il n'en reste plus, l'indicateur
    « Le MJ réfléchit… » reste affiché sur la musique de la scène jusqu'à la réponse."""

    def __init__(self, texts, take, emit, *, clock=Clock, first=FIRST_TEXT):
        self.texts, self.take, self.emit, self.clock, self.first = texts, take, emit, clock, first

    async def run(self, stop):
        await self.emit('waiting.started', {})
        pending = asyncio.ensure_future(self.texts())  # lus pendant la première attente : le premier texte reste sous 1 s
        try:
            if await self.clock.wait(stop, self.first):
                return
            while not stop.is_set():
                item = None
                candidates = await pending if pending is not None else await self.texts()
                pending = None
                for candidate in candidates:
                    if stop.is_set():
                        return  # réponse arrivée pendant la lecture : aucun texte n'est consommé pour rien
                    if self.take(candidate['id']):
                        item = candidate
                        break
                if item is None:
                    await self.emit('waiting.thinking', {})
                    while not await self.clock.wait(stop, 60):
                        pass
                    return
                seconds = reading_seconds(item['text'])
                await self.emit('waiting.text', {'element_id': item['id'], 'text': item['text'],
                                                 'duration_ms': int(seconds * 1000)})
                if await self.clock.wait(stop, seconds):
                    return
        finally:
            if pending is not None:
                pending.cancel()
            with suppress(Exception):
                await self.emit('waiting.stopped', {})


class Scenes:
    def __init__(self, rooms, *, clock=Clock):
        self.rooms, self.store, self.hub, self.sources = rooms, rooms.store, rooms.hub, rooms.sources
        self.clock = clock
        self.decks = {}  # (universe, campaign, owner) -> (expires, ready elements) : lecture sans attente du codex
        self.files = OrderedDict()  # (universe, element, n) -> (bytes, mime), 32 fichiers au plus
        self.stops = {}  # session -> arrêt des textes d'attente du tour du MJ IA en cours
        self.background = set()  # préchargements et suivi d'usage lancés après la réponse au MJ
        self.lock = asyncio.Lock()
        from rpg_table.upcoming import Upcoming
        self.upcoming = Upcoming(self)  # panneau « À venir » du MJ (accès rapide aux tables, lot 6)

    # ---- état persistant ----
    def read(self, session):
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(SceneRecord, session)
            return deepcopy(row.data) if row else empty()

    def write(self, session, change):
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = db.get(SceneRecord, session) or SceneRecord(session_id=session, data=empty())
            data = change(deepcopy(row.data))
            row.data = data
            db.add(row)
            db.commit()
            return deepcopy(data)

    # ---- autorité ----
    async def gm(self, actor, session, rid, *, write=False):
        """MJ courant de la campagne : humain (vue MJ) ou MJ IA (identité de service de gm-agents)."""
        if actor.get('token_use') not in ('user', 'service'):
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='write' if write else 'read', gm=True,
                                           running=write)
        self.store.snapshot(session, context['campaign_ref'], role='gm')
        return context

    async def member(self, actor, session, rid):
        context = await self.hub.authorize(actor, session, rid, permission='read', running=False)
        self.store.snapshot(session, context['campaign_ref'], role=context['role'])
        return context

    @staticmethod
    def universe(context):
        ref = context.get('universe_ref') or ''
        if not re.fullmatch('codex:universe/' + SLUG, ref):
            raise TableError(503)
        return ref.split('/')[-1]

    @staticmethod
    def scenario(context):
        ref = context.get('scenario_ref') or ''
        return ref.removeprefix('codex:') if re.fullmatch('codex:scenario/' + SLUG, ref) else None

    # ---- codex ----
    async def codex(self, path, context, rid, **params):
        return await self.sources.read('codex', '/api/v1/universes/' + self.universe(context) + path, rid,
                                       params={'campaign_ref': context['campaign_ref'], **params})

    async def codex_write(self, method, path, context, rid, body, *, scopes=('codex:write',)):
        slug = self.universe(context)
        token = await self.sources._token('codex', rid, scopes=list(scopes))
        async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                                     transport=self.sources.transports.get('codex', self.sources.transport)) as client:
            return await bounded_json(client, method, self.sources.origins['codex'] + '/api/v1/universes/' + slug + path,
                                      headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid},
                                      params={'campaign_ref': context['campaign_ref']}, json=body)

    async def elements(self, context, owner, rid, *, kind=None, fresh=False):
        """Éléments prêts d'une scène ou du stock de l'univers, gardés 5 minutes : le jeu n'attend pas le codex."""
        key = (context['universe_ref'], context['campaign_ref'], owner, kind)
        cached = self.decks.get(key)
        if cached and cached[0] > monotonic() and not fresh:
            return cached[1]
        params = {'owner_id': owner, 'status': 'ready', 'limit': 200} | ({'kind': kind} if kind else {})
        page = await self.codex('/prepared', context, rid, **params)
        items = page.get('items')
        if not isinstance(items, list):
            raise TableError(503)
        values = [item for item in items if isinstance(item, dict) and item.get('owner_id') == owner
                  and isinstance(item.get('id'), str) and item.get('status') == 'ready']
        self.decks[key] = (monotonic() + CACHE_SECONDS, values)
        if kind is None:  # la lecture complète d'une scène réchauffe aussi ses textes d'attente
            self.decks[key[:3] + ('waiting_text',)] = (monotonic() + CACHE_SECONDS,
                                                       [item for item in values if item.get('kind') == 'waiting_text'])
        while len(self.decks) > 256:
            self.decks.pop(next(iter(self.decks)))
        return values

    async def entities(self, context, rid, types, lang):
        page = await self.codex('/entities', context, rid, types=types, lang=lang, limit=200)
        return {item['id']: item for item in page.get('items') or [] if isinstance(item, dict) and isinstance(item.get('id'), str)}

    async def file(self, context, element_id, index, rid):
        key = (context['universe_ref'], element_id, index)
        if key in self.files:
            self.files.move_to_end(key)
            return self.files[key]
        token = await self.sources._token('codex', rid)
        url = (self.sources.origins['codex'] + '/api/v1/universes/' + self.universe(context) + '/prepared/'
               + element_id.removeprefix('prepared/') + '/media/' + str(index))
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False,
                                         transport=self.sources.transports.get('codex', self.sources.transport)) as client:
                async with client.stream('GET', url, params={'campaign_ref': context['campaign_ref']},
                                         headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}) as response:
                    if response.status_code != 200:
                        raise TableError(404 if response.status_code in (403, 404, 422) else 503)
                    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    if mime not in MIMES:
                        raise TableError(503)
                    raw = bytearray()
                    limit = AUDIO_MAXIMUM if mime.startswith('audio/') else MAXIMUM
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > limit:
                            raise TableError(503)
        except httpx.HTTPError:
            raise TableError(503) from None
        if not raw:
            raise TableError(503)
        if len(raw) > MAXIMUM:
            return bytes(raw), mime
        self.files[key] = bytes(raw), mime
        while len(self.files) > 32:
            self.files.popitem(last=False)
        return self.files[key]

    async def prefetch(self, context, items, rid):
        """Le fichier d'une scène lancée est relu avant que les écrans le demandent (§7 : jouer sans attente)."""
        for element_id, index in items:
            with suppress(TableError):
                await self.file(context, element_id, index, rid)

    def later(self, work, *args):
        """Après la réponse au MJ (YVE-512) : un échec ne touche ni la scène ni la partie ; arrêté par ``close``."""
        async def run():
            try:
                await work(*args)
            except Exception as error:  # noqa: BLE001 - la scène est déjà diffusée
                log_event('scene.background_failed', 'Scene follow-up work failed', 'WARNING',
                          work=work.__name__, error=type(error).__name__)
        task = asyncio.create_task(run())
        self.background.add(task)
        task.add_done_callback(self.background.discard)

    async def close(self):
        tasks = tuple(self.background)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def usage(self, context, resource_ids, rid):
        """Suivi d'usage du scénario (PS-15), au mieux : un codex indisponible ne bloque jamais la partie."""
        scenario = self.scenario(context)
        if scenario is None or not resource_ids:
            return
        with suppress(TableError):
            await self.codex_write('POST', '/scenario-usage', context, rid,
                                   {'scenario_id': scenario, 'resource_ids': list(dict.fromkeys(resource_ids))[:50]})

    # ---- lecture MJ ----
    async def catalog(self, actor, session, rid, lang='fr'):
        """Scènes du scénario de la partie avec leur état de préparation, scène en cours et hors scénario."""
        context = await self.gm(actor, session, rid)
        scenario = self.scenario(context)
        scenes = []
        key = ('catalog', context['universe_ref'], context['campaign_ref'], scenario, lang)
        cached = self.decks.get(key)
        if scenario is not None and cached and cached[0] > monotonic():
            scenes = cached[1]  # chaque tour du MJ IA relit le catalogue : le codex n'est interrogé qu'une fois par minute
        elif scenario is not None:
            try:
                progress = await self.codex('/preparation/progress', context, rid, scenario_id=scenario)
                names = await self.entities(context, rid, 'scene', lang)
                scenes = [{'id': item['owner_id'], 'title': pick((names.get(item['owner_id']) or {}).get('name'), lang)
                           or item['owner_id'], 'state': item.get('state')}
                          for item in progress.get('scenes') or [] if isinstance(item, dict) and isinstance(item.get('owner_id'), str)]
                self.decks[key] = (monotonic() + 60, scenes)
            except TableError:
                # Codex injoignable : le hors scénario (local) reste lisible ; on ne le réinterroge pas avant 15 s.
                self.decks[key] = (monotonic() + 15, [])
        data = self.read(session)
        return {'scenario_id': scenario, 'current': {'scene_id': data['scene_id'], 'title': data['title']} if data['scene_id'] else None,
                'scenes': scenes, 'off_script': self.off_script(session, data)}

    def off_script(self, session, data=None):
        """PS-16, PS-17 : depuis quand la partie est hors scénario et si le délai réglé par l'hôte est atteint."""
        data = data or self.read(session)
        delay = self.rooms.console.data(session)['settings']['return_delay_minutes']
        since = data.get('off_since')
        minutes = round((time() - since) / 60, 1) if since else 0
        return {'active': since is not None, 'since': since, 'minutes': minutes, 'return_delay_minutes': delay,
                'due': since is not None and minutes >= delay}

    async def scene(self, actor, session, scene_id, rid, lang='fr'):
        """Contenu préparé d'une scène, MJ seul (PS-11) : le MJ IA reçoit cette liste et la déclenche par outil."""
        context = await self.gm(actor, session, rid)
        if not re.fullmatch('scene/' + SLUG, scene_id):
            raise TableError(422)
        items = await self.elements(context, scene_id, rid, fresh=True)
        played = set(self.read(session)['played'])
        result = []
        for item in items:
            if item.get('kind') not in PLAYABLE:
                continue  # textes d'attente comptés à part ; le butin passe par l'inventaire du groupe
            result.append({'id': item['id'], 'kind': item['kind'], 'key': item.get('key'), 'npc_id': item.get('npc_id'),
                           'text': pick(item.get('text'), lang)[:600], 'media': len(assets(item)),
                           'improvised': bool(item.get('improvised')), 'played': item['id'] in played})
        names = {}
        with suppress(TableError):
            names = await self.entities(context, rid, 'scene', lang)
        return {'scene_id': scene_id, 'title': pick((names.get(scene_id) or {}).get('name'), lang) or scene_id,
                'elements': result, 'waiting_texts': sum(item.get('kind') == 'waiting_text' for item in items)}

    async def suggestions(self, actor, session, rid, lang='fr'):
        """PS-15 : éléments de l'univers inutilisés dans ce scénario (PNJ, lieux, scènes), ceux du scénario d'abord."""
        context = await self.gm(actor, session, rid)
        scenario = self.scenario(context)
        if scenario is None:
            return {'scenario_id': None, 'npc': [], 'location': [], 'scene': []}
        usage = await self.codex('/scenario-usage', context, rid, scenario_id=scenario, lang=lang)
        unused = usage.get('unused') if isinstance(usage.get('unused'), dict) else {}
        values = {kind: [{'id': item['id'], 'name': item.get('name') or item['id'], 'in_scenario': bool(item.get('in_scenario')),
                          'improvised': bool(item.get('improvised'))}
                         for item in (unused.get(kind) or [])[:20] if isinstance(item, dict) and isinstance(item.get('id'), str)]
                  for kind in ('npc', 'location', 'scene')}
        return {'scenario_id': scenario} | values

    # ---- diffusion ----
    def receipt(self, db, session, actor, operation, hashed):
        old = db.get(AgentControl, (session, actor['sub'], operation))
        if old:
            if old.command_hash != hashed or old.response is None:
                raise TableError(409)
            return old.response
        if self.store.any_operation_used(db, session, actor['sub'], operation):
            raise TableError(409)
        return None

    def replay(self, session, actor, kind, command):
        hashed = digest({'kind': kind, 'body': command.model_dump(mode='json')})
        with self.store.lock, Session(self.store.engine) as db:
            return self.receipt(db, session, actor, str(command.operation_id), hashed)

    async def publish(self, session, context, actor, kind, command, events, change):
        """Écrit les activités publiques et l'état de la scène dans une transaction, une fois par opération."""
        from rpg_table.store import JournalDelivery, RoomRecord
        operation, hashed = str(command.operation_id), digest({'kind': kind, 'body': command.model_dump(mode='json')})
        from rpg_table.realtime import Room
        room = self.rooms.rooms.setdefault(session, Room())
        async with room.lock:
            views = []
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                record = db.get(RoomRecord, session)
                if record is None or record.campaign_ref != context['campaign_ref']:
                    raise TableError(404)
                old = self.receipt(db, session, actor, operation, hashed)
                if old is not None:
                    return old
                scope(actor, 'write')
                row = db.get(SceneRecord, session) or SceneRecord(session_id=session, data=empty())
                data = change(deepcopy(row.data))
                ids = []
                for type_, payload in events(data):
                    event = self.store._activity(db, record, actor['sub'], type_, payload, 'public')
                    if not ids:
                        event.operation_id = operation  # l'opération est consommée (any_operation_used)
                    ids.append(event.id)
                    if type_ == 'narration.published':
                        db.add(JournalDelivery(event_id=event.id, session_id=session, entry={
                            'event_id': event.id, 'type': 'narration', 'visibility': 'public', 'text': payload['text'],
                            'data': {'actor_sub': actor['sub'], 'operation_id': operation, 'lang': payload['lang'],
                                     'prepared': payload.get('prepared')}}))
                    views.append(event)
                row.data = data
                response = {'operation_id': operation, 'event_ids': ids, 'scene_id': data['scene_id'],
                            'stage_version': data['stage']['version']}
                db.add_all([row, AgentControl(session_id=session, actor_sub=actor['sub'], operation_id=operation,
                                              command_hash=hashed, response=response)])
                db.commit()
                views = [activity_view(event) for event in views]
            for view in views:
                await self.rooms.broadcast(room, view)
            if any(view['type'] in ('narration.published', 'scene.stage') for view in views if view) and session in self.stops:
                self.stops[session].set()  # le MJ IA a répondu par du contenu préparé ou en direct : fin de l'attente
        return response

    @staticmethod
    def line(item, lang, *, speaker=None, scene_id=None, npc=None):
        """Narration ou réplique préparée, comme une narration publiée (fil, sous-titre, voix de la TV)."""
        voice = {'element_id': item['id'], 'index': 0} if assets(item) else None
        return ('narration.published', {'actor_sub': None, 'text': pick(item.get('text'), lang)[:16000], 'lang': lang,
                                        'speaker': speaker, 'prepared': {'element_id': item['id'], 'scene_id': scene_id,
                                                                         'kind': item['kind'], 'voice': voice}}
                | ({'npc': npc} if npc else {}))

    async def launch(self, actor, session, scene_id, command, rid):
        """PS-9 : la scène joue sa narration, son image et sa musique préparées. Aucun appel IA."""
        if not re.fullmatch('scene/' + SLUG, scene_id):
            raise TableError(422)
        started = monotonic()
        context = await self.gm(actor, session, rid, write=True)
        old = self.replay(session, actor, 'scene.launch:' + scene_id, command)
        if old is not None:
            return old
        lang = command.lang
        authorized = monotonic()

        async def scene_items():
            try:
                return await self.elements(context, scene_id, rid, fresh=True)
            except TableError:
                # Un codex injoignable ne bloque jamais la scène : ce qui est encore en mémoire, sinon la scène nue.
                return (self.decks.get((context['universe_ref'], context['campaign_ref'], scene_id, None)) or (0, []))[1]

        async def scene_names():
            with suppress(TableError):
                return await self.entities(context, rid, 'scene', lang)
            return {}
        # Affichage en moins d'une seconde (démo de recette, arrivee-scene-preparee) : les deux lectures dont l'écran a
        # besoin partent ensemble ; les textes d'attente de l'univers attendent la diffusion.
        items, names = await asyncio.gather(scene_items(), scene_names())
        read = monotonic()
        title = pick((names.get(scene_id) or {}).get('name'), lang) or ''
        first = lambda kind: next((item for item in items if item.get('kind') == kind and (kind == 'narration' and
                                   pick(item.get('text'), lang) or kind != 'narration' and assets(item))), None)
        narration, image, music = first('narration'), first('image'), first('music')
        diffused = [item['id'] for item in (narration, image, music) if item]

        def change(data):
            data = leave(data, scene_id)  # ce qui était « à venir » ailleurs et n'a pas servi devient « non utilisé »
            data['scene_id'], data['title'] = scene_id, title
            data['played'] = list(dict.fromkeys([*data['played'], *diffused]))[-MAX_USED:]
            if narration and assets(narration):
                data['voices'] = list(dict.fromkeys([*data.get('voices', []), narration['id']]))[-MAX_USED:]
            stage = data['stage']
            stage.update(version=stage['version'] + 1, scene={'id': scene_id, 'title': title},
                         image={'element_id': image['id'], 'index': 0} if image else None,
                         music={'element_id': music['id'], 'index': 0, 'license': license(music)} if music else None)
            return data

        def events(data):
            values = [('scene.stage', public_stage(data['stage']))]
            if narration:
                values.append(self.line(narration, lang, scene_id=scene_id))
            return values
        response = await self.publish(session, context, actor, 'scene.launch:' + scene_id, command, events, change)
        if monotonic() - started > 1:
            # Au-delà du délai du CDC : quelle étape a pesé (hub, codex, écriture), relevable par `journaux`.
            log_event('scene.launch_slow', 'Prepared scene shown after more than one second', 'WARNING',
                      authorize_ms=round((authorized - started) * 1000), codex_ms=round((read - authorized) * 1000),
                      publish_ms=round((monotonic() - read) * 1000))
        # Le ton vient de la musique que jouent les écrans ; sans fichier, de la musique préparée de la scène.
        await self.follow_ambiance(actor, session, context, scene_id,
                                   music or next((i for i in items if i.get('kind') == 'music'), None), command, rid)
        with suppress(TableError):
            await self.elements(context, 'universe/' + self.universe(context), rid, kind='waiting_text')
        # Fichiers et suivi d'usage ne retardent pas la réponse : les écrans ont déjà la scène (YVE-512).
        self.later(self.prefetch, context, [(item['id'], 0) for item in (image, music, narration) if item and assets(item)], rid)
        self.later(self.usage, context, [scene_id, *diffused], rid)
        return response

    async def play(self, actor, session, command, rid):
        """PS-11 : le MJ déclenche un élément préparé (réplique, narration, image ou musique) ; il n'est jamais regénéré."""
        context = await self.gm(actor, session, rid, write=True)
        old = self.replay(session, actor, 'scene.play', command)
        if old is not None:
            return old
        data = self.read(session)
        owners = [owner for owner in (data['scene_id'], 'universe/' + self.universe(context)) if owner]
        item = None
        for owner in owners:
            item = next((value for value in await self.elements(context, owner, rid) if value['id'] == command.element_id), None)
            if item:
                break
        if item is None or item.get('kind') not in PLAYABLE:
            raise TableError(404)  # texte d'attente ou butin (BU-8) : jamais diffusé par « jouer »
        speaker = npc = None
        if item['kind'] == 'npc_line' and item.get('npc_id'):
            with suppress(TableError):
                speaker = pick((await self.entities(context, rid, 'npc', command.lang)).get(item['npc_id'], {}).get('name'),
                               command.lang) or None
            voices = getattr(self.rooms, 'npc_voices', None)
            if voices is not None and re.fullmatch('npc/' + SLUG, item['npc_id']):
                npc = await voices.card(context, item['npc_id'], rid)  # portrait du PNJ (identité des PNJ, lot 5)
        if item['kind'] in ('image', 'music') and not assets(item) or item['kind'] in ('narration', 'npc_line') and not pick(item.get('text'), command.lang):
            raise TableError(422)

        def change(data):
            data['played'] = list(dict.fromkeys([*data['played'], item['id']]))[-MAX_USED:]
            if item['kind'] in ('narration', 'npc_line') and assets(item):
                data['voices'] = list(dict.fromkeys([*data.get('voices', []), item['id']]))[-MAX_USED:]
            if item['kind'] in ('image', 'music'):
                stage = data['stage']
                stage['version'] += 1
                stage[item['kind']] = {'element_id': item['id'], 'index': 0} | (
                    {'license': license(item)} if item['kind'] == 'music' else {})
            return data

        def events(data):
            if item['kind'] in ('image', 'music'):
                return [('scene.stage', public_stage(data['stage']))]
            return [self.line(item, command.lang, speaker=speaker, scene_id=data['scene_id'], npc=npc)]
        response = await self.publish(session, context, actor, 'scene.play', command, events, change)
        if item['kind'] == 'music' and data['scene_id']:
            await self.follow_ambiance(actor, session, context, data['scene_id'], item, command, rid)
        if npc is not None and response.get('event_ids'):
            self.rooms.npc_voices.record(session, response['event_ids'][0], npc['id'], 'scenario', npc['portrait'])
        if assets(item):
            await self.prefetch(context, [(item['id'], 0)], rid)
        await self.usage(context, [item['id'], *([item['npc_id']] if item.get('npc_id') else [])], rid)
        return response

    async def follow_ambiance(self, actor, session, context, scene_id, music, command, rid):
        """Pupitre d'ambiance, lot 2 (PA-2) : l'ambiance préparée suit la scène ; un échec ne bloque jamais la scène, déjà
        diffusée (son en panne : la partie continue sans son)."""
        ambiance = getattr(self.rooms, 'ambiance', None)
        if ambiance is None:
            return
        try:
            await ambiance.follow_scene(actor, session, context, scene_id, music, command.operation_id, rid)
        except TableError:
            pass  # conflit de version, codex ou hub indisponible : l'ambiance reste celle d'avant
        except Exception as error:  # noqa: BLE001 - le son ne fait jamais échouer une scène diffusée
            log_event('ambiance.scene_failed', 'Prepared ambiance not applied', 'WARNING', scene_id=scene_id,
                      error=type(error).__name__)

    def author(self, actor):
        return 'ai_gm' if actor.get('token_use') == 'service' else 'human_gm'

    async def live(self, actor, session, command, rid):
        """PS-12, PS-13 : un texte ou une réplique ajouté en direct est diffusé, puis réintégré dans l'univers."""
        context = await self.gm(actor, session, rid, write=True)
        old = self.replay(session, actor, 'scene.live', command)
        if old is not None:
            return old
        data = self.read(session)
        speaker = npc = None
        if command.kind == 'npc_line':
            if command.npc_id is None:
                raise TableError(422)
            speaker = pick((await self.entities(context, rid, 'npc', command.lang)).get(command.npc_id, {}).get('name'),
                           command.lang)
            if not speaker:
                raise TableError(422)
            voices = getattr(self.rooms, 'npc_voices', None)
            npc = await voices.card(context, command.npc_id, rid, 'narrator') if voices is not None else None
        owner = data['scene_id'] or 'universe/' + self.universe(context)
        if command.kind == 'npc_line' and owner.startswith('universe/'):
            raise TableError(409)  # une réplique appartient à une scène : lancer la scène d'abord
        item = {'id': None, 'kind': command.kind, 'text': {command.lang: command.text}}

        def events(data):
            kind, payload = self.line(item, command.lang, speaker=speaker, scene_id=data['scene_id'])
            payload['prepared'] = None
            payload['live'] = {'kind': command.kind, 'npc_id': command.npc_id}
            if command.kind == 'npc_line' and npc:
                payload['npc'] = npc
            return [(kind, payload)]
        response = await self.publish(session, context, actor, 'scene.live', command, events, lambda data: data)
        if command.kind == 'npc_line' and npc and response.get('event_ids'):
            self.rooms.npc_voices.record(session, response['event_ids'][0], npc['id'], 'narrator', npc['portrait'])
        element = None
        with suppress(TableError):
            element = await self.codex_write('POST', '/prepared', context, rid, {
                'owner_id': owner, 'kind': command.kind, 'npc_id': command.npc_id, 'text': {command.lang: command.text},
                'session_ref': context['session']['id'], 'author_kind': self.author(actor)})
        return response | {'reintegrated': (element or {}).get('id')}

    async def improvise(self, actor, session, command, rid):
        """PS-13, PS-14 : création dans la version de la campagne, marque « improvisé » avec la session et l'auteur."""
        context = await self.gm(actor, session, rid, write=True)
        old = self.replay(session, actor, 'scene.improvise', command)
        if old is not None:
            return old
        universe = 'universe/' + self.universe(context)
        data = {}
        if command.type == 'scene':
            current = self.read(session)['scene_id']
            scene = (await self.entities(context, rid, 'scene', command.lang)).get(current) if current else None
            act = (scene or {}).get('data', {}).get('act_id') if isinstance((scene or {}).get('data'), dict) else None
            if not act:
                raise TableError(409)  # une scène improvisée prend place dans l'acte de la scène en cours
            data = {'act_id': act, 'position': int(scene['data'].get('position') or 0) + 1}
        ident = command.type + '/' + slugify(command.name) + '-' + uuid5(NAMESPACE_URL, 'rpg-table:improvise:' + session + ':'
                                                                          + str(command.operation_id)).hex[:6]
        entity = {'id': ident, 'universe_id': universe, 'type': command.type, 'name': {command.lang: command.name},
                  'visibility': 'gm', 'data': data, 'tags': ['improvisé']}
        if command.description.strip():
            entity['body'] = {command.lang: command.description}
        try:
            await self.codex_write('POST', '/entities', context, rid, entity)
        except TableError as error:
            if error.status != 409:  # même opération relancée après un échec : l'entité existe déjà
                raise
        await self.codex_write('POST', '/improvisations', context, rid,
                               {'resource_id': ident, 'session_ref': context['session']['id'], 'author_kind': self.author(actor)})
        await self.usage(context, [ident], rid)
        receipt = {'operation_id': str(command.operation_id), 'resource_id': ident, 'type': command.type,
                   'name': command.name, 'author_kind': self.author(actor)}
        hashed = digest({'kind': 'scene.improvise', 'body': command.model_dump(mode='json')})
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            if self.receipt(db, session, actor, receipt['operation_id'], hashed) is None:
                db.add(AgentControl(session_id=session, actor_sub=actor['sub'], operation_id=receipt['operation_id'],
                                    command_hash=hashed, response=receipt))
                db.commit()
        return receipt

    async def improvise_loot(self, actor, session, command, rid):
        """Butin, lot 2 (BU-9) : butin improvisé par le MJ ou le MJ IA, écrit dans la version de la campagne avec la
        session et l'auteur. Rien n'est diffusé : il parvient aux joueurs par l'inventaire du groupe (rpg-characters).
        La clé du codex dérive de l'opération : un renvoi après une coupure n'écrit jamais deux butins."""
        context = await self.gm(actor, session, rid, write=True)
        old = self.replay(session, actor, 'scene.improvise_loot', command)
        if old is not None:
            return old
        scene = self.read(session)['scene_id']
        if not scene:
            raise TableError(409)  # un butin appartient à une scène : lancer la scène d'abord
        text = lambda value: {command.lang: value}
        data = {'title': text(command.title),
                'items': [{key: value for key, value in item.model_dump(exclude_none=True).items() if key != 'description'}
                          | ({'name': text(item.name)} if item.name else {})
                          | ({'description': text(item.description)} if item.description.strip() else {})
                          for item in command.items],
                'coins': command.coins}
        if command.discovery.strip():
            data['discovery'] = text(command.discovery)
        key = 'live-' + uuid5(NAMESPACE_URL, f'rpg-table:loot:{session}:{command.operation_id}').hex[:12]
        element = await self.codex_write('POST', '/prepared', context, rid, {
            'owner_id': scene, 'kind': 'loot', 'data': data, 'session_ref': context['session']['id'],
            'author_kind': self.author(actor), 'key': key})
        receipt = {'operation_id': str(command.operation_id), 'element_id': element.get('id'), 'scene_id': scene,
                   'author_kind': self.author(actor)}
        hashed = digest({'kind': 'scene.improvise_loot', 'body': command.model_dump(mode='json')})
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            if self.receipt(db, session, actor, receipt['operation_id'], hashed) is None:
                db.add(AgentControl(session_id=session, actor_sub=actor['sub'], operation_id=receipt['operation_id'],
                                    command_hash=hashed, response=receipt))
                db.commit()
        return receipt

    # ---- hors scénario (PS-15 à PS-18) ----
    async def set_off_script(self, actor, session, command, rid):
        """Le MJ IA signale le hors scénario par outil (PS-18) ; même effet que le bouton du MJ humain."""
        from rpg_table.table_modes import NotesUpdate
        context = await self.gm(actor, session, rid, write=True)
        for attempt in range(2):
            version = self.store.snapshot(session, context['campaign_ref'], role='gm')['version']
            update = NotesUpdate.model_validate({'operation_id': str(uuid5(NAMESPACE_URL, f'rpg-table:off-script:{command.operation_id}:{version}')),
                                                 'expected_version': version, 'notes': {'off_script': command.off_script}})
            try:
                result = await self.rooms.display(actor, session, update, rid, action='notes.update')
                return {'operation_id': str(command.operation_id), 'off_script': self.off_script(session),
                        'version': result['version']}
            except TableError as error:
                if error.status != 409 or attempt:
                    raise
        raise TableError(409)

    async def notes_changed(self, session, before, after):
        """Appelé par la table après chaque `notes.update` : début ou fin du hors scénario, alerte du MJ (PS-15)."""
        if bool(before) == bool(after):
            return
        data = self.write(session, lambda data: data | {'off_since': time() if after else None})
        from rpg_table.realtime import Room
        await self.rooms.broadcast(self.rooms.rooms.setdefault(session, Room()),
                                   {'v': 1, 'type': 'scenario.off' if after else 'scenario.back', 'visibility': 'gm',
                                    'payload': {'off_script': self.off_script(session, data)}})

    # ---- réflexion du MJ IA (PS-10) ----
    def take(self, session, element_id):
        taken = []

        def change(data):
            if element_id in data['waiting_used']:
                return data
            taken.append(element_id)
            data['waiting_used'] = [*data['waiting_used'], element_id][-MAX_USED:]
            return data
        self.write(session, change)
        return bool(taken)

    def thinking(self, session, context, rid):
        """Démarre les textes d'attente d'un tour du MJ IA ; rend l'événement qui les arrête (réponse arrivée)."""
        stop = asyncio.Event()
        from rpg_table.realtime import Room
        room = self.rooms.rooms.setdefault(session, Room())
        lang = 'fr'

        async def texts():
            data = self.read(session)
            try:
                universe = 'universe/' + self.universe(context)
            except TableError:
                universe = None
            owners = [owner for owner in (data['scene_id'], universe) if owner]

            async def read(owner):
                with suppress(TableError, asyncio.TimeoutError):
                    return await asyncio.wait_for(self.elements(context, owner, rid, kind='waiting_text'), .7)
                return []
            values = []
            for items in await asyncio.gather(*(read(owner) for owner in owners)):  # scène d'abord, puis le stock
                values += [{'id': item['id'], 'text': pick(item.get('text'), lang)} for item in items
                           if item.get('kind') == 'waiting_text' and pick(item.get('text'), lang)]
            return values

        async def emit(type_, payload):
            await self.rooms.broadcast(room, {'v': 1, 'type': type_, 'payload': payload | {'at': time()}})

        waiting = Waiting(texts, lambda ident: self.take(session, ident), emit, clock=self.clock)
        self.stops[session] = stop
        task = asyncio.create_task(waiting.run(stop))
        task.add_done_callback(lambda _: self.stops.pop(session, None) if self.stops.get(session) is stop else None)
        return stop, task

    # ---- lecture publique ----
    async def stage(self, actor, session, rid):
        await self.member(actor, session, rid)
        return public_stage(self.read(session)['stage'])

    async def media(self, actor, session, element_id, index, rid, *, consent=False):
        """Fichier d'un élément : le MJ le prévisualise ; joueurs et TV ne l'obtiennent qu'une fois diffusé. Une voix
        enregistrée suit les consentements de la voix du MJ (voix activée pour la session, consentement de l'appareil)."""
        from rpg_table.media_events import MediaEvents
        ident = 'prepared/' + element_id

        async def check():
            context = await self.member(actor, session, rid)
            data = self.read(session)
            if (context['role'] != 'gm' or actor.get('token_use') == 'tv') and ident not in data['played']:
                raise TableError(404)
            if ident in data.get('voices', []):
                MediaEvents.voice(context, consent)
            return context
        context = await check()
        raw, mime = await self.file(context, ident, index, rid)
        await check()  # droits relus après le téléchargement
        scope(actor, 'read')
        return raw, mime


def assets(item):
    media = item.get('media') if isinstance(item.get('media'), dict) else {}
    values = media.get('assets')
    return values if isinstance(values, list) else []


def license(item):
    """Source, licence et attribution d'un son de banque (PS-4), affichées avec la musique."""
    value = item.get('license') if isinstance(item.get('license'), dict) else None
    return {key: value.get(key) for key in ('source', 'license', 'attribution', 'url') if isinstance(value.get(key), str)} if value else None


def public_stage(stage):
    """Ce que voient joueurs et TV : la scène lancée, son image et sa musique, par la route de fichiers de la table."""
    def media(item):
        if not item:
            return None
        return {'element_id': item['element_id'], 'url': 'scenes/files/' + item['element_id'].removeprefix('prepared/') + '/'
                + str(item['index'])} | ({'license': item.get('license')} if 'license' in item else {})
    return {'version': stage['version'], 'scene': stage['scene'], 'image': media(stage['image']), 'music': media(stage['music'])}


def attach_scenes(app, rooms, actor, query, scenes):
    from uuid import UUID

    def path(suffix):
        return '/api/v1/sessions/{ident}/scenes' + suffix

    async def write(request, method, *args):
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await method(principal, *args, request.state.request_id)

    @app.get(path(''))
    async def scene_catalog(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'fr'):
        query(request, {'lang'})
        return await scenes.catalog(await actor(request), str(ident), request.state.request_id, lang)

    @app.get(path('/suggestions'))
    async def scene_suggestions(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'fr'):
        query(request, {'lang'})
        return await scenes.suggestions(await actor(request), str(ident), request.state.request_id, lang)

    @app.get(path('/stage'))
    async def scene_stage(ident: UUID, request: Request):
        query(request, {'view'} if request.query_params.get('view') == 'tv' else set())
        return await scenes.stage(await actor(request), str(ident), request.state.request_id)

    @app.get(path('/files/{element}/{index}'))
    async def scene_file(ident: UUID, element: str, index: int, request: Request):
        query(request, {'view'} if request.query_params.get('view') == 'tv' else set())
        if not re.fullmatch(SLUG, element) or not 0 <= index <= 63:
            raise TableError(422)
        raw, mime = await scenes.media(await actor(request), str(ident), element, index, request.state.request_id,
                                       consent=request.headers.get('X-Voice-Consent') == 'true')
        return Response(raw, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.post(path('/play'))
    async def scene_play(ident: UUID, body: Play, request: Request):
        query(request, set())
        return await write(request, scenes.play, str(ident), body)

    @app.post(path('/live'))
    async def scene_live(ident: UUID, body: Live, request: Request):
        query(request, set())
        return await write(request, scenes.live, str(ident), body)

    @app.post(path('/improvise'))
    async def scene_improvise(ident: UUID, body: Improvise, request: Request):
        query(request, set())
        return await write(request, scenes.improvise, str(ident), body)

    @app.post(path('/improvise-loot'))
    async def scene_improvise_loot(ident: UUID, body: ImproviseLoot, request: Request):
        query(request, set())
        return await write(request, scenes.improvise_loot, str(ident), body)

    @app.post(path('/off-script'))
    async def scene_off_script(ident: UUID, body: OffScript, request: Request):
        query(request, set())
        return await write(request, scenes.set_off_script, str(ident), body)

    from rpg_table.upcoming import attach_upcoming
    attach_upcoming(app, rooms, actor, query, scenes.upcoming)  # avant `/{scene}` : « upcoming » n'est pas une scène

    @app.get(path('/{scene}'))
    async def scene_content(ident: UUID, scene: str, request: Request, lang: Literal['en', 'fr'] = 'fr'):
        query(request, {'lang'})
        return await scenes.scene(await actor(request), str(ident), 'scene/' + scene, request.state.request_id, lang)

    @app.post(path('/{scene}/launch'))
    async def scene_launch(ident: UUID, scene: str, body: Launch, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await scenes.launch(principal, str(ident), 'scene/' + scene, body, request.state.request_id)
