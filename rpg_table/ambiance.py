"""Pupitre d'ambiance, lots 1 à 3 (CDC « Pupitre d'ambiance » v1.0, PA-1 à PA-3, PA-5 à PA-9, PA-13).

L'ambiance vit dans l'état versionné de la table (`state.ambiance`) : chaque écran la reçoit par `state.updated`, et une
reconnexion la retrouve dans son snapshot. Le serveur décide de l'ambiance ; les écrans font les fondus, les curseurs et
le ducking (`frontend/src/audio/mixer.ts`).

- Automatique par défaut (PA-1) : un changement de mode ou de phase de combat change l'ambiance (la fin d'un combat
  ramène l'exploration), et une scène lancée met son ambiance préparée (PA-2, lot 2) ; jamais une ambiance verrouillée
  par le MJ (PA-9).
- `ambiance.audio` : le MJ IA ne choisit que l'ambiance ou la piste, et jamais une ambiance verrouillée (409
  `ambiance_locked`) ; dans une campagne à MJ humain, il ne fait que suggérer (409 `human_gm_present`) ; l'hôte qui
  reprend la main suspend le MJ IA (409 `ai_gm_suspended`). Le pupitre (PA-8) est réservé au MJ humain : choix manuel, musique coupée ou relancée, verrou,
  curseurs de la TV. Un joueur et la TV n'y ont pas accès.
- `ambiance.sfx` : un bruitage joué une fois, événement éphémère sans `seq` (jamais rejoué à la reconnexion).
- La bibliothèque libre de rpg-media (lot 0) est relayée par la table ; si rpg-media manque, la partie continue sans son.
- Lot 4 : la musique suit le style de l'univers (PA-4, `style`) ; l'hôte choisit la source musicale (PA-11 à PA-13) : la
  bibliothèque, ou Music Assistant si le déploiement l'a configuré. Music Assistant injoignable : la TV rejoue la
  bibliothèque (`ambiance.source`, statut `unavailable`), la partie continue.
- Musique générée (CDC « Musique générée en local », lot 2) : le pupitre propose aussi les morceaux de la bibliothèque
  musicale de l'univers (rpg-codex), gardés ou « à écouter », jamais les rejetés. Le MJ les liste ; un joueur, la TV ou un
  observateur n'entend que le morceau en cours (`track: music/…`), sans titre ni description.
- Chansons du monde du jeu (même CDC, lot 5, MG-14) : une chanson dont un thème est sur la ligne d'un joueur de la
  campagne, ou retiré du scénario, n'est ni proposée ni jouable, même posée après coup (la chanson en cours n'est plus
  relayée au plus 30 s plus tard) ; limites illisibles, aucune chanson. Les morceaux instrumentaux ne changent pas.
"""
import asyncio
from collections import OrderedDict
import logging
import re
import time
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4, uuid5

import httpx
from fastapi import Request
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask
from pydantic import Field, StrictBool, model_validator

from rpg_table.battlemap import Versioned
from rpg_table.errors import TableError, request_id
from rpg_table.realtime import Room
from rpg_table.schemas import Strict
from rpg_table.state import AMBIANCES, PLAYER, TRACK, Ambiance, Volumes

SLUG = r'^[a-z0-9]+(?:-[a-z0-9]+)*$'
LIBRARY_TTL = 300
AUDIO_MAXIMUM = 16 * 1024 * 1024
RANGE = re.compile(r'^bytes=\d{0,12}-\d{0,12}$')
UNIVERSE_TRACK = re.compile(r'music/[0-9a-f]{12}')
UNIVERSE_AUDIO_MAXIMUM = 21 * 1024 * 1024  # boucle WAV de 160 s en 32 kHz stéréo : 20,5 Mo
UNIVERSE_MIMES = ('audio/wav', 'audio/mpeg')
UNIVERSE_TTL = 60
OFFERED_TTL = 30  # morceaux proposés relus au plus 30 s plus tard : une ligne posée arrête la chanson en cours
log = logging.getLogger('rpg_table.ambiance')


class AmbianceSet(Versioned):
    ambiance: Literal[AMBIANCES] | None = None
    track: str | None = Field(default=None, pattern=TRACK, max_length=120)
    music: Literal['playing', 'stopped'] | None = None
    locked: StrictBool | None = None
    tv: Volumes | None = None
    # Lot 4 : réservés à l'hôte (MJ humain). Deezer n'est pas une source (vérification défavorable, rpg-media lot 0).
    source: Literal['library', 'music_assistant'] | None = None
    player: str | None = Field(default=None, pattern=PLAYER, max_length=200)

    @model_validator(mode='after')
    def not_empty(self):
        fields = self.model_fields_set - {'operation_id', 'expected_version'}
        if not fields:
            raise ValueError('Empty ambiance change')
        # Seule `track: null` a un sens (retour au choix selon l'ambiance) ; un autre champ nul ne change rien.
        if any(getattr(self, name) is None for name in fields - {'track'}):
            raise ValueError('Null ambiance field')
        return self


class Sfx(Strict):
    # Une commande renvoyée après une reconnexion garde son operation_id : le bruitage n'est joué qu'une fois.
    operation_id: UUID
    track: str = Field(pattern=TRACK, max_length=120)


def human(actor) -> bool:
    return actor.get('token_use') == 'user'


def follow_mode(previous, state: dict) -> dict:
    """PA-1 : nouveau mode, nouvelle ambiance (en fondu côté écrans) ; un combat qui commence joue l'ambiance de combat,
    sa fin ramène l'exploration (lot 2). Une ambiance verrouillée ne bouge pas (PA-9)."""
    before = previous or {}
    ambiance = state.get('ambiance')
    if ambiance is None or ambiance.get('locked'):
        return state
    fighting, fought = state.get('phase') == 'combat', before.get('phase') == 'combat'
    if state.get('mode') != before.get('mode', 'narration'):
        target = state['mode']
    elif fighting != fought:
        target = 'combat' if fighting else 'exploration'
    else:
        return state
    return dict(state, ambiance=dict(ambiance, ambiance=target, track=None, manual=False, scene_id=None))


def pick_music(catalog, ambiance, style):
    """PA-4 : première musique de l'ambiance dans le style de l'univers, sinon dans le style par défaut de la
    bibliothèque, sinon la première de l'ambiance. Même règle que les écrans (`pickMusic`, useAmbiance.ts)."""
    music = [t for t in (catalog or {}).get('items', []) if t.get('kind') == 'music' and ambiance in t.get('ambiances', [])]
    for wanted in (style, (catalog or {}).get('default_style')):
        found = next((t for t in music if wanted and t.get('style') == wanted), None)
        if found:
            return found
    return music[0] if music else None


def candidate_of(current: dict, ambiance: dict):
    from rpg_table.state import State
    state = {k: v for k, v in current.items() if k in State.model_fields}
    state['tokens'] = [{k: v for k, v in t.items() if k != 'owner_sub'} for t in state['tokens']]
    return State.model_validate(dict(state, ambiance=ambiance))


def apply(current: dict, command: AmbianceSet, actor, *, human_present=False, assistant=False) -> tuple[dict, dict]:
    """The new ambiance and the public `change`; the AI GM never overrides the human GM's lock or console, and only
    suggests when a human GM is present (lot 2). Only the host chooses the music source (lot 4)."""
    fields = command.model_fields_set - {'operation_id', 'expected_version'}
    ambiance = Ambiance.model_validate(current.get('ambiance') or {}).model_dump(mode='json')
    if not human(actor):
        if fields - {'ambiance', 'track'}:
            raise TableError(403, code='human_gm_required')
        if human_present:
            raise TableError(409, code='human_gm_present')
        if ambiance['locked']:
            raise TableError(409, code='ambiance_locked')
    if 'ambiance' in fields:
        ambiance.update(ambiance=command.ambiance, track=None)
    if 'track' in fields:
        ambiance['track'] = command.track
    if fields & {'ambiance', 'track'}:
        ambiance['manual'] = human(actor)
        ambiance['scene_id'] = None
        if human(actor):
            # Le MJ humain qui choisit une ambiance veut l'entendre ; le MJ IA ne relance jamais une musique coupée.
            ambiance['music'] = 'playing'
    if command.music is not None:
        ambiance['music'] = command.music
    if command.locked is not None:
        ambiance['locked'] = command.locked
    if command.tv is not None:
        ambiance['tv'] = command.tv.model_dump(mode='json')
    if command.player is not None:
        ambiance['player'] = command.player
    if command.source is not None:
        ambiance['source'] = command.source
    if ambiance['source'] == 'music_assistant' and fields & {'source', 'player'}:
        if not assistant:
            raise TableError(422, code='source_unavailable')
        if not ambiance['player']:
            raise TableError(422, code='player_required')
    return candidate_of(current, ambiance), {'type': 'ambiance.audio', 'fields': sorted(fields)}


class AmbianceService:
    def __init__(self, rooms, *, transport=None):
        self.rooms, self.store, self.hub, self.sources = rooms, rooms.store, rooms.hub, rooms.sources
        self.transport = transport
        self.catalog = None  # (expiry, body)
        self.played = OrderedDict()  # (session, sujet, operation_id) des bruitages déjà diffusés
        self.music_assistant = None  # option de déploiement (lot 4, music_assistant.py)
        self.status = {}  # session -> (source, statut) annoncé aux écrans
        self.pending = {}  # session -> dernière ambiance à jouer sur la source
        self.workers = {}  # session -> tâche qui l'envoie
        self.universe_files = OrderedDict()  # (univers, morceau) -> (expiration, (octets, type)) : les deux derniers joués
        self.offered = OrderedDict()  # (univers, campagne) -> (expiration, morceaux proposés)

    def room(self, session) -> Room:
        return self.rooms.rooms.setdefault(session, Room())

    async def change(self, actor, session, command: AmbianceSet, rid, *, view='default'):
        from rpg_table.auth import scope
        if view == 'tv':
            raise TableError(403)  # la TV affiche, elle ne pilote rien, même ouverte avec un compte de MJ
        if command.track is not None and UNIVERSE_TRACK.fullmatch(command.track):
            # Morceau de l'univers : il doit être gardé ou « à écouter » dans le codex, jamais rejeté.
            context = await self.hub.authorize(actor, session, rid, permission='write', gm=True)
            if not any(t['id'] == command.track for t in await self.universe_tracks(context, rid)):
                raise TableError(422)
        elif command.track is not None:
            await self.check_track(command.track, 'music', rid)  # hors du verrou : rpg-media peut être lent
        room = self.room(session)
        async with room.lock:
            context = await self.hub.authorize(actor, session, rid, permission='write', gm=True)
            scope(actor, 'write')
            old = self.store.state_operation(session, context['campaign_ref'], actor['sub'], command, action='ambiance.audio')
            if old:
                event, created = old, False
            else:
                current = self.store.snapshot(session, context['campaign_ref'], role='gm')
                # L'hôte qui reprend la main suspend le MJ IA : la table le refuse déjà (`ai_gm_suspended`).
                candidate, change = apply(current, command, actor, human_present=context['gm_type'] != 'ai',
                                          assistant=self.music_assistant is not None)
                owners = await self.hub.owners(context, session, rid)
                event, created = self.store.update_state(session, context['campaign_ref'], actor['sub'], command, owners,
                    action='ambiance.audio', transform=lambda state: candidate, change=change)
            if created:
                await self.rooms.broadcast(room, event)
        return {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq'], 'ambiance': event['payload']['state']['ambiance']}

    async def follow_scene(self, actor, session, context, scene_id, music, operation_id, rid):
        """PA-2 : la scène lancée (ou sa musique jouée) met son ambiance préparée : son ton (`data.ambiance` de la
        musique) et sa musique sur les écrans (`scene_id`). Ni ton ni fichier : l'ambiance reste, mais ne suit plus la
        scène précédente (`scene_id` à null). Verrouillée : rien ne change."""
        from rpg_table.scenes import assets
        data = (music or {}).get('data')
        tone = data.get('ambiance') if isinstance(data, dict) else None
        tone = tone if tone in AMBIANCES else None
        prepared = music is not None and (tone is not None or bool(assets(music)))
        room = self.room(session)
        async with room.lock:
            current = self.store.snapshot(session, context['campaign_ref'], role='gm')
            ambiance = Ambiance.model_validate(current.get('ambiance') or {}).model_dump(mode='json')
            wanted = (dict(ambiance, scene_id=scene_id, track=None, manual=False, ambiance=tone or ambiance['ambiance'])
                      if prepared else dict(ambiance, scene_id=None))
            if ambiance['locked'] or wanted == ambiance:
                return
            # Opération dérivée du lancement : un lancement rejoué ne change rien une seconde fois.
            command = Versioned(operation_id=uuid5(operation_id, 'ambiance'), expected_version=current['version'])
            candidate = candidate_of(current, wanted)
            owners = await self.hub.owners(context, session, rid)
            event, created = self.store.update_state(session, context['campaign_ref'], actor['sub'], command, owners,
                action='ambiance.scene', transform=lambda state: candidate, change={'type': 'ambiance.scene', 'scene_id': scene_id})
            if created:
                await self.rooms.broadcast(room, event)

    # ---- Lot 4 : source musicale de l'hôte (PA-11 à PA-13) ----
    def poke(self, session, state):
        """Appelé à chaque `state.updated` : la source suit l'ambiance en tâche de fond, sans jamais retarder la table."""
        ambiance = (state or {}).get('ambiance')
        if not isinstance(ambiance, dict):
            return
        previous = self.music_assistant.sent.get(session) if self.music_assistant else None
        if ambiance.get('source') != 'music_assistant' and not (previous and previous[0] == 'play') \
                and self.status.get(session, ('library', 'ok')) == ('library', 'ok'):
            return
        self.pending[session] = ambiance
        if session not in self.workers:
            self.workers[session] = asyncio.get_running_loop().create_task(self.work(session))

    async def work(self, session):
        """Un seul travailleur par partie, qui joue le dernier état reçu : une panne de Music Assistant n'empile pas de
        commandes (une à la fois, 3 s au plus)."""
        try:
            while session in self.pending:
                await self.sync(session, self.pending.pop(session))
        finally:
            self.workers.pop(session, None)

    async def sync(self, session, ambiance):
        assistant, source, status = self.music_assistant, ambiance.get('source', 'library'), 'ok'
        try:
            previous = assistant.sent.get(session) if assistant else None
            if source == 'music_assistant':
                if assistant is None or not ambiance.get('player'):
                    raise TableError(503)
                wanted = await self.wanted(ambiance)
                if previous and previous[0] == 'play' and previous[1] != ambiance['player']:
                    await assistant.apply(session, ('stop', previous[1]))  # autre enceinte : l'ancienne se tait
                await assistant.apply(session, wanted or ('stop', ambiance['player']))
                if wanted is None:
                    raise TableError(503)  # rien à jouer sur l'enceinte : la TV reprend la bibliothèque
            elif previous and previous[0] == 'play':
                await assistant.apply(session, ('stop', previous[1]))  # retour à la bibliothèque : l'enceinte se tait
        except Exception as error:  # noqa: BLE001 — une panne de la source ne doit jamais toucher la partie
            status = 'unavailable' if source == 'music_assistant' else 'ok'
            log.warning('ambiance.source_unavailable', extra={'session_id': session, 'error': type(error).__name__})
        if self.status.get(session, ('library', 'ok')) != (source, status):
            self.status[session] = (source, status)
            event = {'v': 1, 'type': 'ambiance.source', 'event_id': str(uuid4()),
                'created_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z',
                'payload': {'source': source, 'status': status}}
            await self.rooms.broadcast(self.room(session), event)

    async def wanted(self, ambiance):
        """Ce que joue l'enceinte : la piste du pupitre, sinon la musique de l'ambiance dans le style de l'univers. La
        musique préparée d'une scène n'a pas d'adresse publique : l'enceinte joue la bibliothèque pour son ton. None :
        rien à jouer (piste sans adresse publique, bibliothèque vide)."""
        player = ambiance['player']
        if ambiance.get('music') == 'stopped':
            return ('stop', player)
        catalog = await self.load(request_id())
        item = (next((t for t in catalog['items'] if t['id'] == ambiance.get('track')), None) if ambiance.get('track')
                else pick_music(catalog, ambiance.get('ambiance'), ambiance.get('style')))
        if not item or not str(item.get('source_url', '')).startswith('https://'):
            return None
        return ('play', player, item['source_url'], int((ambiance.get('tv') or {}).get('music', 70)))

    async def source(self, actor, session, rid):
        """Source de la partie et son état, pour la TV (repli) et le pupitre. Encore inconnu (table redémarrée) :
        `pending`, la TV joue la bibliothèque, et la synchronisation part en tâche de fond."""
        context = await self.hub.authorize(actor, session, rid, permission='read')
        state = self.store.snapshot(session, context['campaign_ref'], role='gm')
        current = (state.get('ambiance') or {}).get('source', 'library')
        known, status = self.status.get(session, ('library', 'ok'))
        if known == current:
            return {'source': current, 'status': status}
        if current == 'library':
            return {'source': current, 'status': 'ok'}
        self.poke(session, state)
        return {'source': current, 'status': 'pending'}

    async def source_options(self, actor, session, rid):
        """Sources proposées à l'hôte et lecteurs de Music Assistant ; Deezer n'en fait pas partie."""
        if not human(actor):
            raise TableError(403)
        await self.hub.authorize(actor, session, rid, permission='write', gm=True)
        result = {'sources': [{'id': 'library', 'available': True}], 'players': []}
        if self.music_assistant is not None:
            try:
                players = await self.music_assistant.players()
            except TableError:
                players = None
            result['sources'].append({'id': 'music_assistant', 'available': players is not None})
            result['players'] = players or []
        return result

    async def check_track(self, track, kind, rid):
        """Une piste doit exister dans la bibliothèque, du bon type ; rpg-media absent : acceptée (le son suivra)."""
        try:
            items = (await self.load(rid))['items']
        except TableError:
            return
        item = next((t for t in items if t['id'] == track), None)
        if item is None or item.get('kind') != kind:
            raise TableError(422)

    async def sfx(self, actor, session, body: Sfx, rid, *, view='default'):
        """PA-8 : un bruitage du MJ, joué une fois sur la TV et chez les joueurs à distance qui ont activé le son."""
        from rpg_table.auth import scope
        if view == 'tv':
            raise TableError(403)
        await self.hub.authorize(actor, session, rid, permission='write', gm=True)
        scope(actor, 'write')
        item = next((t for t in (await self.load(rid))['items'] if t['id'] == body.track), None)
        if item is None or item.get('kind') != 'sfx':
            raise TableError(422)
        key = (session, actor['sub'], str(body.operation_id))
        if key in self.played:
            return self.played[key]
        event = {'v': 1, 'type': 'ambiance.sfx', 'event_id': str(uuid4()),
            'created_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z', 'payload': {'track': body.track}}
        result = {'operation_id': str(body.operation_id), 'event_id': event['event_id'], 'track': body.track}
        self.played[key] = result
        while len(self.played) > 500:
            self.played.popitem(last=False)
        await self.rooms.broadcast(self.room(session), event)
        return result

    async def library(self, actor, session, rid):
        """Catalogue de la bibliothèque libre (lot 0), relu au plus toutes les 5 min ; 503 si rpg-media manque."""
        await self.hub.authorize(actor, session, rid, permission='read')
        return await self.load(rid)

    async def load(self, rid):
        if self.catalog and self.catalog[0] > time.monotonic():
            return self.catalog[1]
        body = await self.sources.read('media', '/api/v1/library', rid)
        try:
            items = [{key: item[key] for key in ('id', 'kind', 'ambiances', 'style', 'title', 'author', 'duration_seconds',
                    'license', 'attribution', 'source_url', 'cues') if key in item}
                for item in body['items'] if item.get('available') and isinstance(item.get('id'), str)
                and item['id'].startswith('track/')]
            result = {'ambiances': body.get('ambiances', []), 'styles': body.get('styles', []),
                      'default_style': body.get('default_style'), 'items': items}
        except (KeyError, TypeError, AttributeError):
            raise TableError(503) from None
        self.catalog = time.monotonic() + LIBRARY_TTL, result
        return result

    # ---- Musique générée, lot 2 : bibliothèque musicale de l'univers (rpg-codex, docs/music.md) ----
    async def universe_music(self, actor, session, rid):
        """Morceaux de l'univers que le MJ peut jouer : gardés, puis « à écouter » (MG-10) ; jamais les rejetés."""
        if not human(actor):
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='write', gm=True)
        return {'items': await self.universe_tracks(context, rid)}

    async def universe_tracks(self, context, rid):
        """Morceaux jouables de l'univers. Une chanson (lot 5) dont un thème est une ligne, celle d'un joueur de la
        campagne ou retirée du scénario, n'est pas proposée, même gardée avant la ligne (MG-14) ; limites illisibles :
        aucune chanson. Ses thèmes ne sortent jamais de la table."""
        body = await self.rooms.scenes.codex('/music', context, rid)
        items = body.get('items') if isinstance(body, dict) else None
        if not isinstance(items, list):
            raise TableError(503)
        items = [item for item in items if isinstance(item, dict) and isinstance(item.get('id'), str)
                 and UNIVERSE_TRACK.fullmatch(item['id']) and item.get('status') in ('kept', 'to_review')]
        lines = None
        if any(item.get('song') for item in items):
            try:
                lines = set(await self.rooms.random_tables.lines(context, rid))
            except (TableError, AttributeError):
                lines = None
        tracks = []
        for item in items:
            track = {key: item[key] for key in ('id', 'title', 'status', 'duration_seconds', 'scene_id', 'model', 'license')
                     if key in item}
            song = item.get('song')
            if song:
                themes = song.get('themes') if isinstance(song, dict) else None
                if lines is None or not isinstance(themes, list) or set(themes) & lines:
                    continue
                track['song'] = {key: song[key] for key in ('lang', 'lyrics') if isinstance(song.get(key), str)}
            tracks.append(track)
        return tracks

    async def universe_audio(self, actor, session, ident, rid, byte_range=None, *, view='default'):
        """Fichier d'un morceau de l'univers, relayé depuis le codex. Le MJ écoute tout morceau proposé ; un joueur, la TV
        ou un observateur seulement le morceau que joue la partie (rien d'autre de la bibliothèque du MJ)."""
        from rpg_table.hub import public_screen
        track = 'music/' + ident
        context = await self.hub.authorize(actor, session, rid, permission='read')
        if context.get('role') != 'gm' or view == 'tv' or public_screen(actor):
            ambiance = (self.store.snapshot(session, context['campaign_ref'], role='gm').get('ambiance') or {})
            if ambiance.get('track') != track or ambiance.get('music') == 'stopped':
                raise TableError(404)
        if track not in await self.offered_ids(context, rid):
            raise TableError(404)  # chanson qui touche désormais une ligne (lot 5, MG-14), ou morceau retiré
        raw, mime = await self.universe_file(context, ident, rid)
        return sliced(raw, byte_range), mime

    async def offered_ids(self, context, rid):
        """Morceaux encore proposés pour cette campagne, relus au plus toutes les 30 s (requêtes `Range` répétées)."""
        key = (context['universe_ref'], context['campaign_ref'])
        cached = self.offered.get(key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        ids = {track['id'] for track in await self.universe_tracks(context, rid)}
        self.offered[key] = (time.monotonic() + OFFERED_TTL, ids)
        self.offered.move_to_end(key)
        while len(self.offered) > 64:
            self.offered.popitem(last=False)
        return ids

    async def universe_file(self, context, ident, rid):
        key = (context['universe_ref'], ident)
        cached = self.universe_files.get(key)
        if cached and cached[0] > time.monotonic():
            self.universe_files.move_to_end(key)
            return cached[1]
        scenes = self.rooms.scenes
        url = (scenes.sources.origins['codex'] + '/api/v1/universes/' + scenes.universe(context) + '/music/' + ident + '/file')
        try:
            token = await scenes.sources._token('codex', rid)
            async with httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False,
                                         transport=scenes.sources.transports.get('codex', scenes.sources.transport)) as client:
                async with client.stream('GET', url, params={'campaign_ref': context['campaign_ref']},
                                         headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}) as response:
                    if response.status_code != 200:
                        raise TableError(404 if response.status_code in (403, 404, 422) else 503)
                    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    if mime not in UNIVERSE_MIMES:
                        raise TableError(503)
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > UNIVERSE_AUDIO_MAXIMUM:
                            raise TableError(503)
        except (httpx.HTTPError, KeyError):
            raise TableError(503) from None
        if not raw:
            raise TableError(503)
        # Gardé une minute : les plages de Safari et les autres écrans n'y retournent pas, et un morceau rejeté entre-temps
        # par le créateur est refusé par le codex à la relecture suivante.
        self.universe_files[key] = time.monotonic() + UNIVERSE_TTL, (bytes(raw), mime)
        while len(self.universe_files) > 2:  # 20 Mo chacun : seuls les derniers morceaux joués restent en mémoire
            self.universe_files.popitem(last=False)
        return self.universe_files[key][1]

    async def audio(self, actor, session, slug, rid, byte_range=None):
        """MP3 d'une piste, relayé en flux avec l'identité de service de la table. `Range` est transmis : Safari et
        iOS demandent les fichiers audio par morceaux (206)."""
        await self.hub.authorize(actor, session, rid, permission='read')
        if not any(t['id'] == 'track/' + slug for t in (await self.load(rid))['items']):
            raise TableError(404)
        headers = {'X-Request-ID': rid}
        if byte_range is not None and RANGE.match(byte_range):
            headers['Range'] = byte_range  # une plage mal formée est ignorée : fichier entier
        client = httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False,
            transport=self.transport or self.sources.transports.get('media', self.sources.transport))
        try:
            headers['Authorization'] = 'Bearer ' + await self.sources._token('media', rid)
            request = client.build_request('GET', f"{self.sources.origins['media']}/api/v1/library/tracks/{slug}/audio",
                headers=headers)
            response = await client.send(request, stream=True)
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, TableError):
            await client.aclose()
            raise TableError(503) from None
        mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
        if response.status_code not in (200, 206) or mime != 'audio/mpeg':
            status = response.status_code
            await response.aclose(); await client.aclose()
            raise TableError(404 if status == 404 else 422 if status == 416 else 503)
        kept = {key: response.headers[key] for key in ('content-length', 'content-range', 'accept-ranges')
                if key in response.headers}
        if 'content-encoding' in response.headers:
            kept.pop('content-length', None)  # le flux est décompressé : la longueur annoncée ne vaut plus
        closed = False

        async def close():
            nonlocal closed
            if not closed:
                closed = True
                await response.aclose(); await client.aclose()

        async def body():
            sent = 0
            try:
                async for chunk in response.aiter_bytes():
                    sent += len(chunk)
                    if sent > AUDIO_MAXIMUM:
                        break
                    yield chunk
            except (httpx.HTTPError, OSError):
                pass  # flux coupé : l'écran reste muet, la partie continue
            finally:
                await close()
        # Fermé aussi si le navigateur abandonne avant la lecture du corps (Safari annule souvent une plage).
        return response.status_code, kept, body(), close


def sliced(raw, byte_range):
    """`(statut, octets, en-têtes)` d'une demande `Range` (Safari et iOS lisent l'audio par plages) ; une plage mal
    formée donne le fichier entier, une plage hors du fichier 416."""
    size = len(raw)
    if not byte_range or not RANGE.match(byte_range):
        return 200, raw, {}
    first, last = byte_range.removeprefix('bytes=').split('-')
    if not first and not last:
        return 200, raw, {}
    start, end = (max(size - int(last), 0), size - 1) if not first else (int(first), min(int(last), size - 1) if last else size - 1)
    if first and last and int(first) > int(last):
        return 200, raw, {}  # plage mal formée : ignorée (RFC 9110)
    if start > end or start >= size:
        raise TableError(416, code='range_not_satisfiable')
    return 206, raw[start:end + 1], {'content-range': f'bytes {start}-{end}/{size}'}


def attach_ambiance(app, rooms, actor, query, settings=None):
    service = AmbianceService(rooms)
    rooms.ambiance = service
    if settings is not None and settings.music_assistant_url:
        from rpg_table.music_assistant import MusicAssistant
        service.music_assistant = MusicAssistant(settings.music_assistant_url, settings.music_assistant_token_file)

    @app.get('/api/v1/sessions/{ident}/ambiance/source')
    async def ambiance_source(ident: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        return await service.source(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/ambiance/sources')
    async def ambiance_sources(ident: UUID, request: Request):
        query(request, set())
        return await service.source_options(await actor(request), str(ident), request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/ambiance/audio')
    async def ambiance_audio(ident: UUID, body: AmbianceSet, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await service.change(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/ambiance/sfx')
    async def ambiance_sfx(ident: UUID, body: Sfx, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await service.sfx(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/ambiance/library')
    async def ambiance_library(ident: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        return await service.library(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/ambiance/tracks/{slug}')
    async def ambiance_track(ident: UUID, slug: str, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        if not re.match(SLUG, slug) or len(slug) > 100:
            raise TableError(404)
        principal = await actor(request)
        status, headers, body, close = await service.audio(principal, str(ident), slug, request.state.request_id,
            request.headers.get('range'))
        return StreamingResponse(body, status_code=status, media_type='audio/mpeg', background=BackgroundTask(close),
            headers=headers | {'Cache-Control': 'private, max-age=86400', 'X-Content-Type-Options': 'nosniff'})

    @app.get('/api/v1/sessions/{ident}/ambiance/universe-music')
    async def ambiance_universe_music(ident: UUID, request: Request):
        query(request, set())
        return await service.universe_music(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/ambiance/universe-music/{track}')
    async def ambiance_universe_track(ident: UUID, track: str, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        if not re.fullmatch(r'[0-9a-f]{12}', track):
            raise TableError(404)
        (status, raw, headers), mime = await service.universe_audio(await actor(request), str(ident), track,
            request.state.request_id, request.headers.get('range'), view=view)
        return Response(raw, status_code=status, media_type=mime, headers=headers | {
            'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    return service
