import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from itertools import count
import json
from statistics import median
from time import monotonic, time
from typing import Literal
from uuid import UUID

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import Field, StrictInt, ValidationError

from rpg_table.schemas import Strict
from rpg_table.auth import bearer
from rpg_table.errors import SessionClosed, TableError, envelope, request_id
from rpg_table.hub import OBSERVER_COMMANDS, public_screen, witnessed
from rpg_table.last_known import LastKnown
from rpg_table.logging_utils import CONTEXT, begin, log_event
from rpg_table.timings import Timing, Timings

# Cost of difficult terrain, a rules parameter the universe may set in a house rule (CDC Mesure des distances, lot 4).
TERRAIN_MULTIPLIER = 'parameter/distances-difficult-terrain-multiplier'


DISPLAY_FIELDS = ('mode', 'fog', 'elements', 'notes', 'scene', 'clock', 'effects', 'range_requests', 'player_drawing')
PREVIEW_RECHECK = 2
# Live frames relayed without acknowledgement: zone templates, the pointer and strokes being drawn (CDC Dessin, lot 0).
LIVE_FRAMES = ('zone.preview', 'pointer.show', 'drawing.stroke')
# What the room receives of them: only the latest frame per placement or stroke waits in a screen's queue.
COALESCED = {'zone.preview': 'placement_id', 'drawing.stroke': 'drawing_id'}
X_CARD_RECHECK = 60


# YVE-543 : commands whose button shows its refusal (see the WebSocket handler).
REFUSED_IN_PLACE = {'combat.start', 'combat.next', 'combat.end', 'token.delete'}

# Lectures du thème en cours (direction artistique, lot 6) : gardées jusqu'à leur fin.
THEME_TASKS: set = set()


class Command(Strict):
    v: StrictInt = Field(ge=1, le=1)
    type: Literal['resume', 'ping', 'chat.send', 'state.replace', 'roll.request', 'map.update', 'token.create', 'token.update', 'token.delete', 'token.move', 'combat.start', 'combat.next', 'combat.end', 'combat.end_turn', 'combat.spend', 'mode.set', 'fog.update', 'element.create', 'element.update', 'element.delete', 'notes.update', 'action.submit', 'action.cancel', 'narration.publish', 'consult.request', 'hidden_roll.create', 'hidden_roll.roll', 'hidden_roll.resolve', 'hidden_roll.reveal', 'hidden_roll.cancel', 'zone.preview', 'timing', 'x_card.play', 'walls.update', 'vision.explore', 'ambiance.set', 'terrain.update', 'light.toggle', 'door.update', 'scene3d.prop', 'door.use', 'loot.open', 'loot.claim', 'loot.coins', 'loot.ready', 'loot.resolve', 'loot.assign', 'market.open', 'market.set', 'market.close', 'market.haggle', 'market.trade', 'effects.set', 'effects.replay', 'ambiance.audio', 'ambiance.sfx', 'pointer.show', 'drawing.stroke', 'drawing.create', 'drawing.pin', 'drawing.delete', 'drawing.show', 'drawing.clear', 'screen.set', 'voice.join', 'voice.leave', 'voice.signal', 'voice.quality', 'voice.mute', 'observer_chat.send']
    request_id: UUID
    payload: dict


class Resume(Strict):
    after_seq: StrictInt = Field(default=0, ge=0)
    lang: Literal['en', 'fr'] = 'en'
    # The shared TV never receives GM or private data, whoever signed in on it.
    view: Literal['default', 'tv'] = 'default'


class ObserverSay(Strict):
    """Chat des observateurs (OB-8) : un texte, sans destinataire ni canal ; il n'écrit pas à la table."""
    operation_id: UUID
    text: str = Field(min_length=1, max_length=2000, strict=True)


class Chat(Strict):
    operation_id: UUID
    channel: Literal['adventure', 'ooc'] = 'adventure'
    text: str = Field(min_length=1, max_length=2000, strict=True)
    # Private recipient: 'gm' for every current GM, or a participant subject or character ref (GM only).
    to: str | None = Field(default=None, min_length=1, max_length=200, strict=True)
    # Carnet du joueur (CJ-4): the human GM hands this private message over as a document, kept in the recipient's notebook.
    document_title: str | None = Field(default=None, min_length=1, max_length=200, strict=True)


@dataclass(eq=False)
class Peer:
    socket: WebSocket
    actor: dict
    session_id: str
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=100))
    task: asyncio.Task | None = None
    role: str = 'player'
    view: str = 'default'
    campaign: str = ''
    # Live zone templates (CDC Zones d'effet, ZE-4): only the latest frame per placement waits in the queue, and
    # the membership check is reused for PREVIEW_RECHECK seconds so a drag reaches the TV in well under 150 ms.
    previews: dict = field(default_factory=dict)
    checked: float = -1e9
    delivered: float = -1e9
    seen_role: str = 'player'
    # Trames déjà en file lors du dernier contrôle d'accès : produites avant lui, il les couvre (YVE-500, reprise à 0).
    covered: int = 0
    # Aller-retour ping/pong mesuré par le client et renvoyé dans le ping suivant (page santé lot 1).
    latency_ms: int | None = None
    # Chat vocal (lot 0) : identifiant de cet écran dans le chat vocal de la partie, tant qu'il y est.
    voice: str | None = None
    # Chat vocal (lot 4) : état de la connexion de cet écran, annoncé aux autres (« ok », « weak » ou « lost »).
    voice_quality: str = 'ok'

    def audience(self, role):
        """Projection role and subject; the TV view is always a public, subject-less audience."""
        return ('player', None) if self.view == 'tv' else (role, self.actor['sub'])

    def seer(self, role):
        """Whose eyes on a map with walls: the party only for a paired TV (or a GM); a player who asks for the TV view
        keeps their own characters' vision (MV-5), so the public screen never adds what they do not see."""
        return None if public_screen(self.actor) or role == 'gm' else self.actor['sub']


ARRIVALS = count()


class Room:
    def __init__(self):
        self.peers = set()
        self.lock = asyncio.Lock()
        # Subjects who declared a private audio (earpiece, remote play): private GM voice may reach them (lot 5).
        self.private_audio = set()
        # Remplaçant de l'hôte (messages d'erreur guidés, ME-15, ME-16) : ordre d'arrivée des personnes connectées et
        # hôte/remplaçant désigné, relus du contexte du hub à chaque contrôle de présence.
        self.arrivals = {}
        self.host = None
        # Un MJ humain est venu dans la salle : avant, l'hôte n'est pas « déconnecté », il n'est pas encore arrivé.
        self.host_seen = False
        # Chat vocal (lot 0) : écrans entrés dans le chat vocal, par identifiant de pair (rpg_table.voice_chat).
        self.voice = {}
        # Chat vocal (lot 1) : sujets dont le MJ a coupé le micro ; tient tant que la partie est ouverte, même après un retour.
        self.voice_muted = set()


def stand_in(room):
    """Qui tient les boutons de l'hôte : personne tant qu'un MJ humain est connecté ; sinon le remplaçant désigné au
    hub s'il est là, à défaut le premier joueur arrivé parmi ceux qui sont là. Rendu à l'hôte dès sa reconnexion."""
    # Un observateur n'est pas un joueur (CDC Rôle observateur) : il ne tient jamais les boutons de l'hôte.
    people = [peer for peer in tuple(room.peers) if peer.actor.get('token_use') == 'user' and not public_screen(peer.actor)]
    if not room.host_seen or any(peer.role == 'gm' for peer in people):
        return None
    players = {peer.actor['sub'] for peer in people if peer.role == 'player'}
    chosen = (room.host or {}).get('substitute_id')
    if chosen in players:
        return chosen
    return min(players, key=lambda sub: room.arrivals.get(sub, float('inf')), default=None)


def corners(cells):
    """The cells where a path turns, its ends included: the same path in fewer points for rpg-rules."""
    kept = [cells[0]]
    for a, b, c in zip(cells, cells[1:], cells[2:]):
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
            kept.append(b)
    return kept + [cells[-1]]


def closing(error):
    """Code de fermeture d'une WebSocket refusée : 4410 séance close (le front affiche la fin, YVE-544), 1013 réessayer."""
    return 4410 if isinstance(error, SessionClosed) else 1013 if error.status in (429,503) else 1008


class Rooms:
    def __init__(self, identity, hub, store, sources=None):
        self.identity, self.hub, self.store = identity, hub, store
        self.sources = sources
        self.codex_reads = LastKnown()  # lectures du codex pendant une action de règles
        self.rooms = {}
        self.rates = {}
        self.preview_rates = {}
        self.voice_rates = {}
        # Accès rapide aux tables, lot 1 : temps d'ouverture et de changement de vue envoyés par les navigateurs.
        self.timings = Timings()
        self.browser = None
        self.preparation = None
        self.light = None
        self.measures = None  # Mesure des distances (rpg_table.measures), branchée par l'application
        self.notebook = None  # Carnet du joueur (rpg_table.notebook), branché par l'application
        self.ranges = None  # Mesure des distances, lot 2 (rpg_table.ranges) : portées et exceptions de portée
        self.drawings = None  # Dessin et pointeur partagé (rpg_table.drawings), branché par l'application
        self.one_click = None  # Jets en un clic, lot 1 (rpg_table.one_click) : jets de la fiche, mode de dés mémorisé
        self.voice_chat = None  # Chat vocal, lot 0 (rpg_table.voice_chat) : signalisation WebRTC, branchée par l'application

    async def resume_preparation(self, actor, session_id, context):
        """OT-3 : à la connexion d'un joueur, la table finit seule une préparation demandée par l'hôte."""
        if self.preparation is None or actor.get('token_use') != 'user':
            return
        with suppress(TableError):
            owners = await self.hub.owners(context, session_id, request_id())
            own = next((ref for ref, subject in owners.items() if subject == actor['sub']), None)
            await self.preparation.resume(session_id, request_id(), own)

    def connections(self):
        """Mesures de /healthz (page santé lot 1) : connexions ouvertes et latence déclarée, sans aucune identité."""
        def p50(values):
            return round(median(values)) if values else None
        sessions, latencies = [], []
        for session_id, room in list(self.rooms.items()):
            peers = list(room.peers)
            if peers:
                known = [peer.latency_ms for peer in peers if peer.latency_ms is not None]
                latencies += known
                sessions.append({'session_id': session_id, 'connections': len(peers), 'latency_ms_p50': p50(known)})
        return {'active_sessions': len(sessions), 'connections': sum(s['connections'] for s in sessions),
                'latency_ms_p50': p50(latencies), 'latency_ms_max': max(latencies, default=None), 'sessions': sessions}

    def rate(self, sub):
        self.take(self.rates, sub, 20, 10)

    def rate_preview(self, sub):
        """Own bucket for live zone frames (~20 per second while a finger drags): chat and moves keep theirs."""
        self.take(self.preview_rates, sub, 40, 30)

    @staticmethod
    def take(rates, sub, burst, per_second):
        now = monotonic()
        # Drop idle subjects; bound memory even if valid callers continually change.
        if len(rates) > 1024:
            for key in [k for k, v in rates.items() if now - v[1] >= 60]:
                del rates[key]
            if len(rates) > 1024 and sub not in rates:
                raise TableError(429)
        count, previous = rates.get(sub, (burst, now))
        count = min(burst, count + (now - previous) * per_second)
        if count < 1:
            rates[sub] = (count, now)
            raise TableError(429)
        rates[sub] = (count - 1, now)

    async def queue(self, peer, message):
        if message.get('type') in COALESCED and message.get('transient'):
            key = (message['type'], message['payload'][COALESCED[message['type']]])
            waiting = key in peer.previews
            peer.previews[key] = message
            if waiting:
                return  # the queued marker will deliver this newer frame
            message = {'type': 'zone.preview.marker', 'key': key}
        try:
            peer.queue.put_nowait(message)
        except asyncio.QueueFull:
            await peer.socket.close(code=1013)
            if peer.task:
                peer.task.cancel()

    async def sender(self, peer):
        try:
            while True:
                message = await peer.queue.get()
                covered, peer.covered = peer.covered > 0, max(0, peer.covered - 1)
                if message.get('type') == 'zone.preview.marker':
                    message = peer.previews.pop(message['key'], None)
                    if message is None:
                        continue
                # A live preview frame may replace its marker after the check: it keeps its own rule.
                if time() < peer.actor['exp'] and (monotonic() - peer.delivered < PREVIEW_RECHECK if message.get('transient')
                                                   else covered):
                    role = peer.seen_role
                else:
                    # Membership/session/expiration checked at delivery as well as command time. One check covers the
                    # frames already waiting, all produced before it: a resume at 0 replays its history (hundreds of
                    # frames, the queue holds 100) without one hub round trip per frame holding the table (YVE-500).
                    # Counted before the check: a frame produced during its round trips is checked again.
                    waiting = peer.queue.qsize()
                    if self.browser is not None:
                        await self.browser.validate_actor(peer.actor)
                    context = await self.hub.authorize(peer.actor, peer.session_id, request_id(), permission='read')
                    role, peer.seen_role, peer.delivered = context['role'], context['role'], monotonic()
                    peer.covered = waiting
                if str(message.get('type', '')).startswith('observer_chat.'):
                    # Chat des observateurs (OB-8) : un observateur admis le reçoit tel quel (contrôlé à l'instant), nul autre.
                    if '_observer' in peer.actor:
                        await asyncio.wait_for(peer.socket.send_json(message), timeout=5)
                    continue
                from rpg_table.state import project_event
                audience, subject = peer.audience(role)
                from rpg_table.vision_store import Audience
                projected = project_event(message, audience, subject,
                    vision=Audience(self.store, peer.session_id, peer.campaign, audience, peer.seer(role)))
                if projected is not None:
                    await asyncio.wait_for(peer.socket.send_json(projected), timeout=5)
        except (WebSocketDisconnect, RuntimeError, asyncio.TimeoutError):
            with suppress(RuntimeError):
                await peer.socket.close(code=1013)
        except TableError as error:
            with suppress(RuntimeError):
                await peer.socket.close(code=closing(error))

    async def broadcast(self, room, event):
        if str(event.get('type', '')).startswith('observer_chat.'):
            # Chat des observateurs (OB-8) : aux seuls pairs observateurs, avant tout réveil (Claude MJ, pauses, ambiance).
            for peer in tuple(room.peers):
                if '_observer' in peer.actor:
                    await self.queue(peer, event)
            return
        signal = getattr(room, 'claude_signal', None)
        if signal is not None:
            signal.set()  # réveille l'outil d'attente de Claude MJ (claude_gm.py)
        pauses = getattr(self, 'turn_pauses', None)
        if pauses is not None and event.get('type') in ('state.updated', 'presence.updated'):
            # Tour d'un joueur absent (messages guidés, lot 2) : réévalué à chaque changement d'état ou de présence.
            session_id = next((key for key, value in self.rooms.items() if value is room), None)
            if session_id is not None:
                pauses.poke(session_id)
        ambiance = getattr(self, 'ambiance', None)
        if ambiance is not None and event.get('type') == 'state.updated':
            # Source musicale de l'hôte (pupitre d'ambiance, lot 4) : suit l'ambiance en tâche de fond.
            session_id = next((key for key, value in self.rooms.items() if value is room), None)
            if session_id is not None:
                ambiance.poke(session_id, (event.get('payload') or {}).get('state'))
        for peer in tuple(room.peers):
            if event.get('type') in ('roll.result', 'roll.corrected') and event['payload']['visibility'] == 'gm' and (peer.role != 'gm' or peer.view == 'tv'):
                # JC-3 / IA-4: the table only learns that the GM is rolling, never the roll itself.
                if event['type'] == 'roll.result':
                    await self.queue(peer, {'v': 1, 'type': 'gm.rolling', 'payload': {}})
                continue
            await self.queue(peer, event)
        measures = getattr(self, 'measures', None)  # doubles de test sans __init__
        if measures is not None and event.get('type') == 'state.updated':
            # Mesure des distances : les règles quittent les écrans à la fin de la partie ou quand la carte change.
            session_id = next((key for key, value in self.rooms.items() if value is room), None)
            if session_id is not None:
                await measures.follow(session_id, event['payload'])
        drawings = getattr(self, 'drawings', None)
        if drawings is not None and event.get('type') == 'state.updated':
            # Dessin et pointeur : les dessins épinglés partent à la fin de la partie ou quand la carte change.
            session_id = next((key for key, value in self.rooms.items() if value is room), None)
            if session_id is not None:
                await drawings.follow(session_id, event['payload'])

    async def subjects(self, room):
        subjects = set()
        for peer in tuple(room.peers):
            try:
                context = await self.hub.authorize(peer.actor, peer.session_id, request_id(), permission='read')
                if peer.actor.get('token_use') == 'user':
                    room.host = context.get('host')
                if not context.get('observer'):  # un observateur n'est compté nulle part comme présent
                    subjects.add(peer.actor['sub'])
            except TableError as error:
                room.peers.discard(peer)
                with suppress(RuntimeError):
                    await peer.socket.close(code=closing(error))
                if peer.task:
                    peer.task.cancel()
        return sorted(subjects)

    async def presence(self, room):
        subjects = await self.subjects(room)
        await self.broadcast(room, {'v': 1, 'type': 'presence.updated',
                                    'payload': {'subjects': subjects, 'stand_in': stand_in(room)}})

    def stand_in(self, session_id):
        room = self.rooms.get(session_id)
        return stand_in(room) if room is not None else None

    async def chat(self, actor, session_id, body, rid, *, check_rate=True, spoken=False):
        if check_rate:
            self.rate(actor['sub'])
        # The AI GM (gm-agents service identity, GM of the campaign, table:write) may only whisper to one player;
        # its public narration goes through its turns.
        service = actor['token_use'] == 'service'
        if service and body.to in (None, 'gm'):
            raise TableError(403)
        context = await self.hub.authorize(actor, session_id, rid, permission='write' if service else 'state', gm=service)
        if actor['token_use'] != 'user' and not service:
            raise TableError(403)
        if not body.text.strip():
            raise TableError(422)
        room = self.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission='write' if service else 'state', gm=service)
            to = body.to
            if to is not None and to != 'gm':
                # Only a GM addresses one participant; players write privately to the GM role.
                if context['role'] != 'gm':
                    raise TableError(403)
                if to.startswith('characters:character/'):
                    # The scenario knows characters, not accounts: resolve the current owner server-side.
                    to = (await self.hub.owners(context, session_id, rid)).get(to)
                if to not in {p.get('user_id') for p in context.get('participants', [])}:
                    raise TableError(422)
            entry = None
            if body.document_title is not None:
                # The text becomes the document, written for the recipient in the GM's name before anything is stored: a
                # failed deposit leaves no message, and the same operation sent again never doubles it.
                if service or context['role'] != 'gm' or to in (None, 'gm'):
                    raise TableError(403)
                owners = await self.hub.owners(context, session_id, rid)
                character = next((ref for ref, subject in sorted(owners.items()) if subject == to), None)
                if character is None:
                    raise TableError(422)
                entry = await self.notebook.document(actor, character, body.operation_id, body.document_title.strip(), body.text, rid)
            participant = next((p for p in context.get('participants', []) if p.get('user_id') == actor['sub']), {})
            event, created = self.store.chat(session_id, context['campaign_ref'], actor['sub'], str(body.operation_id), body.text, to=to,
                channel=body.channel, author_role=context['role'], character_ref=participant.get('character_ref'), spoken=spoken)
            if created:
                await self.broadcast(room, event)
                if entry is not None:
                    # Only the recipient's screens are told (title and id, never the text): the book is read over REST.
                    await self.broadcast(room, {'v': 1, 'type': 'notebook.document', 'transient': True,
                        'payload': {'entry_id': entry, 'title': body.document_title.strip(), 'recipient_sub': to}})
        return {'operation_id': str(body.operation_id), 'event_id': event['event_id'], 'seq': event['seq'], 'journal_status': self.store.delivery_status(event['event_id'])}

    async def observer_chat(self, actor, session_id, body, rid):
        """Chat des observateurs (OB-8) : écrit par un observateur admis, diffusé aux seuls observateurs, hors du journal."""
        self.rate(actor['sub'])
        context = await self.hub.authorize(actor, session_id, rid, permission='read')
        if not context.get('observer') or actor['token_use'] != 'user':
            raise TableError(403)
        if not body.text.strip():
            raise TableError(422)
        room = self.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission='read')
            event, created = self.store.observer_say(session_id, context['campaign_ref'], actor['sub'], str(body.operation_id), body.text)
            if created:
                await self.broadcast(room, event)
        return {'operation_id': str(body.operation_id), 'event_id': event['event_id'], 'seq': event['seq']}

    async def replace_state(self, actor, session_id, command, rid):
        room = self.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission='write', gm=True)
            current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
            old = self.store.state_operation(session_id, context['campaign_ref'], actor['sub'], command)
            if old:
                event, created = old, False
            else:
                self.store.assert_running(session_id)
                if command.state.phase != 'narrative' or command.state.combat is not None:
                    raise TableError(422)
                if current['phase'] == 'combat':
                    raise TableError(409)
                if self.sources:
                    await self.sources.validate_state(command.state, context, rid, existing_tokens=current['tokens'])
                context = await self.hub.authorize(actor, session_id, rid, permission='write', gm=True)
                owners = await self.hub.owners(context, session_id, rid)
                from rpg_table.auth import scope
                scope(actor, 'write')
                # A full replacement omitting display fields keeps the GM's current mode, fog and notes.
                kept = {key: current[key] for key in DISPLAY_FIELDS if key not in command.state.model_fields_set}
                if actor.get('token_use') == 'service':
                    kept['effects'] = current['effects']  # the AI GM commands no visual effect (EV-5)
                from rpg_table.state import State
                merged = command.state.model_dump(mode='json') | kept
                # Pupitre d'ambiance : un remplacement complet ne touche jamais l'ambiance (verrou, curseurs de la TV) ;
                # seules les commandes `ambiance.audio` la changent, avec leurs droits.
                merged['ambiance'] = current.get('ambiance') or State().ambiance.model_dump(mode='json')
                # Écran salle (lot 1) : seul `screen.set` le change ; un remplacement complet ne l'impose ni ne le relâche.
                merged['screen'] = current.get('screen') or State().screen.model_dump(mode='json')
                # Rules data (conditions, hit points, counters) survive a replacement that does not restate them.
                previous = {token['id']: token.get('rules') for token in current['tokens']}
                for token, sent in zip(merged['tokens'], command.state.tokens):
                    if 'rules' not in sent.model_fields_set and previous.get(token['id']):
                        token['rules'] = previous[token['id']]
                merged = State.model_validate(merged)
                event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], command, owners,
                    transform=lambda state: merged)
            if created:
                await self.broadcast(room, event)
        return {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq']}

    async def battlemap(self, actor, session_id, command, rid, *, action, token_id=None):
        from rpg_table.battlemap import change_state
        from pydantic import ValidationError
        from rpg_table.auth import scope
        room = self.rooms.setdefault(session_id, Room())
        async with room.lock:
            # Move accepts the MJ write scope alone; other moves require state.
            gm = actor['campaigns'] and 'table:write' in actor['scope']
            context = await self.hub.authorize(actor, session_id, rid,
                permission='write' if action != 'move' or gm else 'state', gm=action != 'move')
            if action == 'move' and context['role'] == 'gm':
                scope(actor, 'write')
            scope(actor, 'write' if context['role'] == 'gm' else 'state')
            owners = await self.hub.owners(context, session_id, rid)
            scope(actor, 'write' if context['role'] == 'gm' else 'state')
            current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
            def check_owner(current_owners):
                if action == 'move' and context['role'] != 'gm':
                    token = next((t for t in current['tokens'] if t['id'] == token_id), None)
                    if token is None or token['visibility'] != 'public':
                        raise TableError(404)
                    if not token['source_ref'].startswith('characters:') or current_owners.get(token['source_ref']) != actor['sub']:
                        raise TableError(403)
            check_owner(owners)
            old = self.store.state_operation(session_id, context['campaign_ref'], actor['sub'], command,
                action=action, token_id=token_id)
            if old:
                event, created = old, False
            else:
                try:
                    if action == 'move' and current.get('combat') and not command.override_speed:
                        token = next(t for t in current['tokens'] if t['id'] == token_id)
                        metrics = await self.sources.combat_mechanics(token, context, rid, owners=owners)
                        speed = metrics['walk_speed_ft']
                        if getattr(self, 'resolver', None) is not None:
                            # Conditions that change speed (grappled, exhaustion…), as the rules describe them (ET-6).
                            speed = await self.resolver.speed(current, context, token, speed, rid)
                        for entry in current['combat']['order']:
                            if entry['token_id'] == token_id:
                                entry['walk_speed_ft'] = speed
                    cells = climb = altitude = None
                    per_foot = await self.meters_per_foot(context, rid) if action == 'move' and current.get('combat') else 0.3
                    if action in ('move', 'create'):
                        altitude = self.altitude_on_ground(context, current, token_id, command)
                    if action == 'move' and not (context['role'] == 'gm' and command.override_speed):
                        # Lot 6 (MV-24, MV-26): walls block the move; in combat it costs its path around them. The GM's
                        # free placement (`override_speed`) and a token let through walls (MV-25) go straight.
                        # Lot 4 of the distances: difficult terrain costs the universe's multiplier (MD-16).
                        multiplier = await self.terrain_multiplier(context, current, rid)
                        route = await self.route(session_id, context['campaign_ref'], token_id, command.x, command.y,
                                                 None if context['role'] == 'gm' else actor['sub'], multiplier)
                        cells = route[1] if route else None
                        token = next((t for t in current['tokens'] if t['id'] == token_id), None)
                        if context['role'] != 'gm' and token is not None and (command.altitude_m or 0) < min(
                                0, token.get('altitude_m') or 0):
                            raise TableError(422)  # deeper underground: the GM's call (a pit), never a player's climb
                        if token is not None and (altitude[0] != (token.get('altitude_m') or 0) or altitude[1]):
                            climb = await self.climb(context, current, token, route, command, rid, owners, altitude[0])
                    candidate = change_state(current, action, command, token_id, actor=actor, role=context['role'], owners=owners,
                                             cells=cells, climb=climb, altitude=altitude and altitude[0],
                                             meters_per_foot=per_foot)
                    target = candidate.tokens[-1] if action == 'create' else next(
                        (t for t in candidate.tokens if t.id == token_id), None) if action == 'patch' and \
                        'senses' in command.model_fields_set and command.senses is None else None
                    if target is not None and target.senses is None and getattr(self, 'resolver', None) is not None:
                        # MV-15, MV-23: what the vision reads of the creature, from its sheet or stat block (a new
                        # token, or the GM asks to read it again with `senses: null`).
                        from rpg_table.state import Senses
                        found = await self.resolver.senses(target.model_dump(mode='json'), context, rid)
                        if found:
                            target.senses = Senses.model_validate(found)
                    if self.sources:
                        await self.sources.validate_state(candidate, context, rid, existing_tokens=current['tokens'])
                    # Assignment can change while source/media validation is in flight.
                    context = await self.hub.authorize(actor, session_id, rid,
                        permission='write' if context['role'] == 'gm' else 'state', gm=action != 'move')
                    owners = await self.hub.owners(context, session_id, rid)
                    scope(actor, 'write' if context['role'] == 'gm' else 'state')
                    check_owner(owners)
                    event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], command, owners,
                        action=action, token_id=token_id, transform=lambda state: candidate,
                        change={'type': 'token.move', 'placement_gm': context['role'] == 'gm' and command.override_speed} if action == 'move' else None)
                except ValidationError:
                    raise TableError(422) from None
            if created:
                await self.broadcast(room, event)
            receipt = {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
                'version': event['payload']['version'], 'seq': event['seq']}
        zones = getattr(self, 'zones', None)
        if created and action == 'move' and zones is not None:
            # A creature that enters a lingering zone or a trap (ZE-13); resolved by the rules, never blocks the move.
            with suppress(Exception):
                await zones.after_move(actor, session_id, current, token_id, str(command.operation_id), rid)
        return receipt

    def altitude_on_ground(self, context, state, token_id, command):
        """HA-6: `(altitude, aloft)` of a token after a move or creation. On an altitude zone it takes the zone's altitude:
        a token on the ground follows the ground; one in the air keeps its altitude, never below the zone it flies over;
        the altitude asked (arrows, the GM) is kept, but never under the floor of a zone. `aloft`: off the ground before
        the move (lot 1: flying, in a pit). Without altitude zones the ground is 0 everywhere, as in lot 1."""
        campaign = context['campaign_ref']
        if token_id is None:
            ground = self.store.ground(campaign, state, command.x, command.y, command.size)
            return ground, False
        token = next((t for t in state['tokens'] if t['id'] == token_id), None)
        if token is None:
            return 0, False
        start = token.get('altitude_m') or 0
        before = self.store.ground(campaign, state, token['x'], token['y'], token.get('size', 1))
        ground = self.store.ground(campaign, state, command.x, command.y, token.get('size', 1))
        aloft = start != before
        if command.altitude_m is not None:
            target = command.altitude_m
        elif not aloft:
            target = ground
        else:
            target = max(start, ground) if start > before else start  # a pit keeps its depth, as in lot 1
        return (max(target, ground) if ground > 0 else target), aloft

    async def meters_per_foot(self, context, rid):
        """Metres per foot of the campaign's rules module (`grid` facet, SR-3); 0.3 when the module gives none or does
        not answer, as the « Mesurer » rule does."""
        resolver = getattr(self, 'resolver', None)
        module = await resolver.gateway.module(context['edition_id'], 'en', rid) if resolver is not None else None
        value = (module or {}).get('meters_per_foot')
        return value if type(value) in (int, float) and 0 < value <= 10 else 0.3

    async def climb(self, context, state, token, route, command, rid, owners, target):
        """HA-3: a move that changes altitude, or in the air, as rpg-rules allows it: flying if the creature can, otherwise
        climbing (each cell up or down costs more). Its path is the one around the walls; the altitude changes from the
        first step on. Beyond what its speed allows: `409 altitude_out_of_reach` (`movement_exceeded` in combat, past
        the turn's budget); a character without a known speed: `409 insufficient_data`; rpg-rules unreachable: `503`
        (the GM's free placement still works). In combat, returns `(cost in feet, speed of its mode)` for the budget.

        On foot, the movement left is the table's (`walk_speed_ft` of the sheet or stat block, conditions applied; less
        what the turn already spent): a character sheet gives rpg-rules no speed of its own."""
        resolver = getattr(self, 'resolver', None)
        if resolver is None:
            raise TableError(503)
        start = token.get('altitude_m') or 0
        cells = route[0] if route else [[token['x'], token['y']], [command.x, command.y]]
        kept = corners(cells)
        if len(kept) > 200:
            kept = [kept[0], kept[-1]]
        points = [{'x': kept[0][0], 'y': kept[0][1], 'altitude_m': start}] + [
            {'x': x, 'y': y, 'altitude_m': target} for x, y in kept[1:]]
        grid = state['map']
        cell_ft = grid['distance_per_cell'] / (await self.meters_per_foot(context, rid) if grid['unit'] == 'm' else 1)
        # Difficult terrain as the table counts it on the ground (MD-16), on top of what the engine measured.
        mud_ft = (route[1] - (len(route[0]) - 1)) * cell_ft if route else 0
        combat = state.get('combat')
        entry = next((e for e in combat['order'] if e['token_id'] == token['id']), None) if combat else None
        left = max(0, entry['walk_speed_ft'] - combat['moved_ft']) if entry else None
        stopped = False
        if self.sources:
            try:
                walk = (await self.sources.combat_mechanics(token, context, rid, owners=owners))['walk_speed_ft']
                effective = entry['walk_speed_ft'] if entry else await resolver.speed(state, context, token, walk, rid)
                # A condition that stops the creature (grappled, restrained) stops its flight too; a creature that never
                # walks (speed 0, a will-o'-wisp) still flies.
                stopped = walk > 0 and effective == 0
                left = left if entry else effective
            except TableError:
                pass  # no speed known: rpg-rules uses the stat block's (an NPC), a character asks the GM
        for mode in ('fly', 'walk'):
            effect = await resolver.ascent(state, context, token, points, mode, left if mode == 'walk' else None, rid)
            if effect is None:
                raise TableError(503)
            if not (mode == 'fly' and effect.get('refusal') == 'no_fly_speed'):
                break
        if effect.get('allowed') is False:
            raise TableError(409, code='altitude_out_of_reach')
        cost = effect['movement_feet'] + (mud_ft if mode == 'walk' else 0)
        speed = (entry['walk_speed_ft'] if entry else left) if mode == 'walk' and left is not None else effect.get('movement_left_feet')
        if mode == 'fly' and stopped:
            speed = 0
        if type(speed) not in (int, float) and token['source_ref'].startswith('characters:'):
            raise TableError(409, code='insufficient_data')  # the sheet gives no speed: the GM places the character
        if entry is None and type(speed) in (int, float) and cost > speed + 1e-9:
            raise TableError(409, code='altitude_out_of_reach')
        return (cost, speed if type(speed) in (int, float) else 0) if entry else None

    async def terrain_multiplier(self, context, state, rid):
        """MD-16: what a step into difficult terrain costs: the universe's house rule
        (`parameter/distances-difficult-terrain-multiplier`, checked by rpg-rules when the GM validated it), otherwise
        twice as in the SRD 5.2.1. Asked only on a map with difficult terrain; never blocks a move."""
        from rpg_table.vision_store import map_key
        zones = getattr(self, 'zones', None)
        if zones is None or self.store.map_terrain(context['campaign_ref'], map_key(state)) is None:
            return 2
        try:
            rules, _ = await zones.house_rules(context, rid, prefix=TERRAIN_MULTIPLIER)
        except TableError:
            return 2
        for rule in rules:
            value = (rule.get('recipe') or {}).get('value') if rule.get('target') == TERRAIN_MULTIPLIER else None
            if type(value) in (int, float) and 0 < value <= 10:
                return value
        return 2

    async def route(self, session_id, campaign, token_id, x, y, subject=None, multiplier=2):
        """Path of a token around the walls and the mud (`VisionStore.route`): `(path, movement cells)` or None, off
        the event loop (a big map takes a while); a failed computation never blocks the move."""
        import asyncio
        state = self.store.current_state(session_id)
        token = next((t for t in state['tokens'] if t['id'] == token_id), None)
        if token is None:
            return None
        try:
            return await asyncio.to_thread(self.store.route, campaign, state, token, x, y, subject, multiplier)
        except TableError:
            raise
        except Exception as exc:
            log_event('route_failed', 'Path computation failed', 'ERROR', campaign_ref=campaign,
                      error_type=type(exc).__name__)
            return None

    async def combat_readiness(self, actor, session_id, rid):
        """YVE-543 : before the GM launches the initiative, which tokens can fight (their sheet or stat block gives an
        initiative and a speed). GM only: hidden tokens are listed. `reason`: the code `combat.start` would refuse with;
        `rules_unavailable` when the source does not answer now."""
        from rpg_table.auth import scope
        context = await self.hub.authorize(actor, session_id, rid, permission='write', gm=True)
        scope(actor, 'write')
        current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        owners = await self.hub.owners(context, session_id, rid)
        items = []
        for token in current['tokens']:
            reason = None
            try:
                await self.sources.combat_mechanics(token, context, rid, owners=owners)
            except TableError as error:
                reason = 'insufficient_data' if error.code == 'insufficient_data' else 'rules_unavailable'
            items.append({'token_id': token['id'], 'ready': reason is None, 'reason': reason})
        return {'items': items}

    async def path(self, actor, session_id, token_id, x, y, rid):
        """MV-26: the path proposed for a move, before it is made: the GM for any token, a player for their character,
        planned through the cells their characters know, with the same verdict as the move. `path`: cells from the
        token to (x, y); without walls, or through walls, a straight line. `movement_cells`: what the move spends,
        difficult terrain counted (MD-16)."""
        from rpg_table.auth import scope
        writer = bool(actor['campaigns']) and 'table:write' in actor['scope']
        context = await self.hub.authorize(actor, session_id, rid, permission='write' if writer else 'state')
        gm = context['role'] == 'gm'
        scope(actor, 'write' if gm else 'state')
        current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        token = next((t for t in current['tokens'] if t['id'] == token_id), None)
        if token is None or not gm and token['visibility'] != 'public':
            raise TableError(404)
        if not gm:
            owners = await self.hub.owners(context, session_id, rid)
            if not token['source_ref'].startswith('characters:') or owners.get(token['source_ref']) != actor['sub']:
                raise TableError(403)
        grid = current['map']
        size = token.get('size', 1)
        if not (0 <= x <= grid['width'] - size and 0 <= y <= grid['height'] - size):
            raise TableError(422)
        multiplier = await self.terrain_multiplier(context, current, rid)
        route = await self.route(session_id, context['campaign_ref'], token_id, x, y, None if gm else actor['sub'], multiplier)
        if route is None:
            # No walls in the way: a straight line, as long as the move it proposes.
            straight = [[token['x'], token['y']]] + ([[x, y]] if (x, y) != (token['x'], token['y']) else [])
            cells = max(abs(x - token['x']), abs(y - token['y']))
            return {'token_id': token_id, 'path': straight, 'cells': cells, 'movement_cells': cells}
        return {'token_id': token_id, 'path': route[0], 'cells': len(route[0]) - 1, 'movement_cells': route[1]}

    async def combat(self, actor, session_id, command, rid, *, action):
        from copy import deepcopy
        from uuid import uuid5
        from rpg_table.state import State
        from rpg_table.combat import next_combat
        from rpg_table.auth import scope
        room = self.rooms.setdefault(session_id, Room())
        # A player may end only the turn of the character they currently own; the GM may end any.
        # Players also mark their own character's action, bonus action and reaction (CB-DA-5).
        own_turn = action in ('combat.end_turn', 'combat.spend')
        writer = bool(actor['campaigns']) and 'table:write' in actor['scope']
        permission = 'write' if not own_turn or writer else 'state'
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission=permission, gm=not own_turn)
            old = self.store.state_operation(session_id, context['campaign_ref'], actor['sub'], command, action=action)
            initiative_events = []
            if old:
                event, created = old, False
            else:
                current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
                current = {k: v for k, v in current.items() if k in State.model_fields}
                owners = await self.hub.owners(context, session_id, rid)
                metrics = {}
                if action == 'combat.start':
                    if current.get('combat'):
                        raise TableError(409)
                    selected = {t['id']: t for t in current['tokens'] if t['id'] in command.token_ids}
                    if len(selected) != len(command.token_ids):
                        raise TableError(404)
                    # YVE-543 : the refusal names every token without mechanics, so the GM can leave them all out at once.
                    missing = []
                    for ident, token in selected.items():
                        try:
                            metrics[ident] = await self.sources.combat_mechanics(token, context, rid, owners=owners)
                        except TableError as error:
                            if error.code != 'insufficient_data':
                                raise
                            missing.append({'token_id': ident, 'reason': error.code})
                    if missing:
                        raise TableError(422, code='insufficient_data', details=missing)
                elif not current.get('combat'):
                    raise TableError(409)
                economy = None
                if action == 'combat.spend':
                    # The pips come from the campaign's rules module (SR-3); none to mark while it does not answer.
                    resolver = getattr(self, 'resolver', None)
                    module = await resolver.gateway.module(context['edition_id'], 'en', rid) if resolver is not None else None
                    if not module or not module['per_turn']:
                        raise TableError(503, code='rules_unavailable')
                    economy = module['per_turn']
                def check_turn(state, current_owners):
                    if action == 'combat.end_turn' and context['role'] != 'gm':
                        active = next((t for t in state['tokens'] if t['id'] == state['combat']['active_token_id']), None)
                        if (active is None or active['visibility'] != 'public' or not active['source_ref'].startswith('characters:')
                                or current_owners.get(active['source_ref']) != actor['sub']):
                            raise TableError(403)
                check_turn(current, owners)
                context = await self.hub.authorize(actor, session_id, rid, permission=permission, gm=not own_turn)
                owners = await self.hub.owners(context, session_id, rid)
                scope(actor, 'write' if context['role'] == 'gm' else 'state')
                check_turn(current, owners)
                def prepare(db, record, state):
                    state = deepcopy(state)
                    # No client payload can replace combat state, initiative, budget or round.
                    if action == 'combat.start':
                        order = []
                        for token in state['tokens']:
                            if token['id'] not in metrics:
                                continue
                            metric = metrics[token['id']]
                            operation = str(uuid5(command.operation_id, token['id']))
                            roll = self.store.initiative(db, record, actor['sub'], operation, metric['bonus'], token['visibility'])
                            initiative_events.append(roll)
                            order.append({'token_id': token['id'], 'source_ref': token['source_ref'],
                                'initiative': roll['payload']['total'], 'roll_id': roll['payload']['roll_id'], **metric})
                        order.sort(key=lambda e: (-e['initiative'], -e['bonus'], e['token_id']))
                        state.update(phase='combat', combat={'round': 1, 'active_token_id': order[0]['token_id'], 'order': order, 'moved_ft': 0})
                    elif action in ('combat.next', 'combat.end_turn'):
                        next_combat(state)
                    elif action == 'combat.end':
                        state.update(phase='narrative', combat=None)
                    elif action == 'combat.spend':
                        from rpg_table.combat import spend
                        spend(state, command, role=context['role'], actor_sub=actor['sub'], owners=owners, economy=economy)
                    return state
                from pydantic import ValidationError
                def validated(state):
                    clean = deepcopy(state)
                    for token in clean['tokens']:
                        token.pop('owner_sub', None)
                    return State.model_validate(clean)
                try:
                    event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], command, owners,
                        action=action, transform=validated, prepare=prepare, change={'type': action})
                except ValidationError:
                    raise TableError(422) from None
            if created:
                for roll in initiative_events:
                    await self.broadcast(room, roll)
                await self.broadcast(room, event)
        receipt = {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq']}
        resolver = getattr(self, 'resolver', None)
        if created and resolver is not None and action in ('combat.next', 'combat.end_turn'):
            # Clock by one round and condition end triggers, resolved by rpg-rules (RM-8, RM-21); never blocks the turn.
            # The receipt stays the combat command's own, so a retry returns it unchanged; the follow-up is its own event.
            with suppress(Exception):
                await resolver.turn_changed(actor, session_id, current, str(command.operation_id), rid, permission=permission)
            zones = getattr(self, 'zones', None)
            if zones is not None:
                # Lingering zones at the end and the start of a turn (ZE-13).
                with suppress(Exception):
                    await zones.after_turn(actor, session_id, current, str(uuid5(command.operation_id, 'zones')), rid)
        return receipt

    async def lifecycle(self, actor, session_id, command, rid, *, action):
        """Pause, resume or end the table. Same authority, lock and transaction as combat: the saved state, roster and
        journal summary are committed with the sequenced state event, and nothing is emitted on rollback."""
        from copy import deepcopy
        from datetime import datetime, timezone
        from rpg_table.state import State
        from rpg_table.auth import scope
        from uuid import uuid4
        from rpg_table.store import SessionLifecycle, SessionSnapshot, JournalDelivery
        from sqlmodel import select
        from pydantic import ValidationError
        room = self.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission='write', gm=True, running=False)
            old = self.store.state_operation(session_id, context['campaign_ref'], actor['sub'], command, action=action)
            if old:
                event, created = old, False
            else:
                roster = await self.hub.roster(context, session_id, rid)
                owners = await self.hub.owners(context, session_id, rid)
                scope(actor, 'write')
                now = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
                def prepare(db, record, state):
                    status = self.store.lifecycle_status(db, session_id)
                    allowed = {'session.pause': ('running',), 'session.resume': ('paused',), 'session.end': ('running', 'paused')}[action]
                    if status not in allowed:
                        raise TableError(409, code='session_' + status)
                    if action == 'session.resume':
                        snap = db.exec(select(SessionSnapshot).where(SessionSnapshot.session_id == session_id,
                            SessionSnapshot.kind == 'pause').order_by(SessionSnapshot.seq.desc())).first()
                        if snap is None:
                            raise TableError(409)
                        return deepcopy(snap.state)  # restore the saved turns, tokens and map
                    return deepcopy(state)
                def validated(state):
                    clean = deepcopy(state)
                    for token in clean['tokens']:
                        token.pop('owner_sub', None)
                    return State.model_validate(clean)
                def finish(db, record, row, state):
                    new = {'session.pause': 'paused', 'session.resume': 'running', 'session.end': 'ended'}[action]
                    lifecycle = db.get(SessionLifecycle, session_id) or SessionLifecycle(session_id=session_id, status=new, updated_at=now)
                    lifecycle.status, lifecycle.updated_seq, lifecycle.updated_at = new, record.seq, now
                    db.add(lifecycle)
                    if action != 'session.resume':
                        db.add(SessionSnapshot(id=str(uuid4()), session_id=session_id, kind='pause' if action == 'session.pause' else 'end',
                            seq=record.seq, version=record.version, state=state, participants=roster,
                            journal=self.store.session_journal(db, session_id, record), created_at=now))
                    text = {'session.pause': 'Session paused', 'session.resume': 'Session resumed', 'session.end': 'Session ended'}[action]
                    db.add(JournalDelivery(event_id=row.id, session_id=session_id, entry={'event_id': row.id, 'type': 'message',
                        'text': text, 'visibility': 'public', 'data': {'source_ref': 'table:table/' + session_id,
                            'actor_sub': actor['sub'], 'operation_id': str(command.operation_id)}}))
                try:
                    event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], command, owners,
                        action=action, transform=validated, prepare=prepare, change={'type': action}, finish=finish)
                except ValidationError:
                    raise TableError(422) from None
            if created:
                await self.broadcast(room, event)
        if action == 'session.end' and created and self.browser is not None:
            # Fin de partie : les télés sont détachées tout de suite (CDC Écran salle, risque « écran laissé appairé »).
            # 4410 : la télé affiche « La partie est terminée » même si la fermeture passe avant l'événement (YVE-544).
            await self.drop_tvs(self.browser.release_session_tvs(session_id), code=4410)
        recording = getattr(self, 'session_recording', None)
        if action == 'session.end' and created and recording is not None:
            # Transcription de la séance (saisie vocale, lot 5) : l'enregistrement se ferme, rpg-media le transcrit la nuit.
            await recording.close(session_id, rid)
        return {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq'],
            'status': {'session.pause': 'paused', 'session.resume': 'running', 'session.end': 'ended'}[action]}

    async def drop_tvs(self, keys, code=4401):
        """Révocation immédiate des télés de ces clés : leurs WebSockets sont fermées (4401) ; leur front revient sur /tv.
        4410 à la fin de partie : leur front affiche la fin."""
        keys = set(keys)
        for room in tuple(self.rooms.values()):
            for peer in tuple(room.peers):
                if peer.actor.get('_tv_key') in keys:
                    room.peers.discard(peer)
                    with suppress(RuntimeError):
                        await peer.socket.close(code=code)
                    if peer.task:
                        peer.task.cancel()

    async def display(self, actor, session_id, command, rid, *, action, element_id=None):
        """GM-only display commands (mode, fog, elements, notes, effects), versioned like the battlemap."""
        from pydantic import ValidationError
        from rpg_table.auth import scope
        from rpg_table.table_modes import change_display
        if action == 'effects.set' and actor.get('token_use') == 'service':
            raise TableError(403)  # the AI GM commands no visual effect (CDC Effets visuels, EV-5)
        if action == 'screen.set' and actor.get('token_use') == 'service':
            raise TableError(403)  # l'écran salle se pilote depuis le téléphone du MJ (ES-8), jamais par le MJ IA
        room = self.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission='write', gm=True)
            scope(actor, 'write')
            old = self.store.state_operation(session_id, context['campaign_ref'], actor['sub'], command,
                action=action, token_id=element_id)
            if old:
                event, created = old, False
            else:
                current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
                if action == 'screen.set' and command.content is not None:
                    from rpg_table.media_events import published_image
                    if not published_image(self.store, session_id, command.content.asset_ref):
                        raise TableError(422, code='screen_media_unknown')
                try:
                    candidate = change_display(current, action, command, element_id)
                except ValidationError:
                    raise TableError(422) from None
                change = {'type': action}
                if action == 'mode.set':
                    change |= {'mode': command.mode, 'previous': current['mode']}
                context = await self.hub.authorize(actor, session_id, rid, permission='write', gm=True)
                owners = await self.hub.owners(context, session_id, rid)
                scope(actor, 'write')
                event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], command, owners,
                    action=action, token_id=element_id, transform=lambda state: candidate, change=change)
            if created:
                await self.broadcast(room, event)
            notices = getattr(self, 'memory_notices', None)
            if created and action == 'notes.update' and notices is not None:
                previous = (current.get('scene') or {}).get('title') or ''
                scene = (event['payload']['state'].get('scene') or {}).get('title') or ''
                if previous.strip() != scene.strip():  # fin de scène : la mémoire est relevée (mémoire, lot 1)
                    notices.send(session_id, context, actor['sub'], rid, scene=previous, next_scene=scene)
        if created and action == 'notes.update' and getattr(self, 'scenes', None) is not None:
            # PS-15, PS-18 : début ou fin du hors scénario, qu'il vienne du bouton du MJ ou de l'outil du MJ IA.
            await self.scenes.notes_changed(session_id, (current.get('notes') or {}).get('off_script'),
                                            (event['payload']['state'].get('notes') or {}).get('off_script'))
        return {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq'],
            'mode': event['payload']['state'].get('mode', 'narration')}

    async def vision_command(self, actor, session_id, command, rid, *, action):
        """GM only (CDC Murs, portes, vision, lot 3): walls of the current map (`walls.update`), revealing or resetting
        the party's exploration (`vision.explore`, MV-10). Versioned like the battlemap; every audience gets its view."""
        from rpg_table.auth import scope
        from rpg_table.state import State
        room = self.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission='write', gm=True)
            scope(actor, 'write')
            campaign = context['campaign_ref']
            old = self.store.state_operation(session_id, campaign, actor['sub'], command, action=action)
            if old:
                event, created = old, False
            else:
                walls = lights = terrain = elevation = scene3d = None
                senses = {}
                if action == 'terrain.update':
                    terrain = [zone.model_dump(mode='json') for zone in command.difficult_terrain]
                if action == 'walls.update':
                    from rpg_table.scene3d import scene_of_layout
                    from rpg_table.vision_store import codex_elevation, codex_lights, codex_terrain, codex_walls, wall_json
                    if command.source:
                        layout = await self.sources.map_layout(command.source, context, rid)
                        walls, lights = codex_walls(layout['walls'], layout.get('wall_height')), codex_lights(layout['lights'])
                        # Lot 4 of the distances (MD-15): the mud drawn in the Studio comes with the walls.
                        terrain = codex_terrain(layout.get('difficult_terrain', []))
                        # Heights, lot 3 (HA-6): so do the altitude zones.
                        elevation = codex_elevation(layout.get('elevation_zones', []))
                        # Decors in 3D, lot 2: so is the 3D scene (a 2D map takes the previous one away).
                        scene3d = scene_of_layout(command.source, layout)
                    else:
                        walls = [wall_json(wall) for wall in command.walls]
                        lights = None if command.lights is None else [light.model_dump(mode='json') for light in command.lights]
                    # MV-15, MV-23: the vision now applies; the creatures without senses get them from their sources.
                    resolver = getattr(self, 'resolver', None)
                    if resolver is not None:
                        for token in self.store.current_state(session_id)['tokens']:
                            if token.get('senses') is None:
                                senses[token['id']] = await resolver.senses(token, context, rid)
                    context = await self.hub.authorize(actor, session_id, rid, permission='write', gm=True)
                    scope(actor, 'write')
                owners = await self.hub.owners(context, session_id, rid)
                def finish(db, record, row, state):
                    if action == 'walls.update':
                        self.store.write_walls(db, campaign, state, walls)
                        if lights is not None:
                            self.store.write_lights(db, campaign, state, lights=lights)
                        if terrain is not None:
                            self.store.write_terrain(db, campaign, state, terrain)
                        if elevation is not None:
                            self.store.write_elevation(db, campaign, state, elevation)
                        if command.source:
                            self.store.write_scene(db, campaign, state, scene3d)
                    elif action == 'terrain.update':
                        self.store.write_terrain(db, campaign, state, terrain)
                    elif action == 'ambiance.set':
                        self.store.write_lights(db, campaign, state, ambiance=command.ambiance)
                    elif action == 'scene3d.prop':
                        self.store.write_prop(db, campaign, state, command.element, command.state)
                    elif action == 'door.update':
                        self.store.write_door(db, campaign, state, command.wall_id, **command.model_dump(
                            include={'door', 'discovered'}, exclude_none=True))
                    elif action == 'vision.explore':
                        self.store.edit_exploration(db, campaign, state, command)
                change = {'type': action} | ({'walls': len(walls)} if action == 'walls.update' else
                                             {'zones': len(terrain)} if action == 'terrain.update' else
                                             {'action': command.action} if action == 'vision.explore' else
                                             {'ambiance': command.ambiance} if action == 'ambiance.set' else {})
                def standing(state):
                    """HA-6: with the altitude zones of a copied map, the tokens on the ground, or under a zone's floor (never
                    in a pit), stand on them."""
                    from rpg_table.vision_store import ground_cells
                    if not elevation:
                        return {}
                    ground = ground_cells(elevation, state['map']['width'], state['map']['height'])
                    found = {}
                    for t in state['tokens']:
                        under = ground[t['y']:t['y'] + t.get('size', 1), t['x']:t['x'] + t.get('size', 1)]
                        if under.size and 0 <= (t.get('altitude_m') or 0) < under.max():
                            found[t['id']] = float(under.max())
                    return found
                def transform(state):
                    lifted = standing(state)
                    return State.model_validate({k: v for k, v in state.items() if k in State.model_fields}
                        | {'tokens': [{k: v for k, v in t.items() if k != 'owner_sub'}
                                      | ({'senses': senses[t['id']]} if senses.get(t['id']) and not t.get('senses') else {})
                                      | ({'altitude_m': lifted[t['id']]} if t['id'] in lifted else {})
                                      for t in state['tokens']]})
                event, created = self.store.update_state(session_id, campaign, actor['sub'], command, owners, action=action,
                    transform=transform,
                    finish=finish, change=change)
            if created:
                await self.broadcast(room, event)
        return {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq']}

    async def light_command(self, actor, session_id, command, rid):
        """MV-16: switch a light on or off. A light of the map: GM only. A carried light: the GM, or the player of that
        character (a public token of theirs). Versioned; every audience gets its new view."""
        from rpg_table.auth import scope
        from rpg_table.state import State
        room = self.rooms.setdefault(session_id, Room())
        writer = bool(actor['campaigns']) and 'table:write' in actor['scope']
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission='write' if writer else 'state')
            gm = context['role'] == 'gm'
            scope(actor, 'write' if gm else 'state')
            campaign = context['campaign_ref']
            old = self.store.state_operation(session_id, campaign, actor['sub'], command, action='light.toggle')
            if old:
                event, created = old, False
            else:
                owners = await self.hub.owners(context, session_id, rid)
                if command.light_id and not gm:
                    raise TableError(403)

                def transform(state):
                    state = {k: v for k, v in state.items() if k in State.model_fields}
                    tokens = [{k: v for k, v in t.items() if k != 'owner_sub'} for t in state['tokens']]
                    if command.token_id:
                        token = next((t for t in tokens if t['id'] == command.token_id), None)
                        if token is None or not gm and token['visibility'] != 'public':
                            raise TableError(404)
                        if not gm and (not token['source_ref'].startswith('characters:')
                                       or owners.get(token['source_ref']) != actor['sub']):
                            raise TableError(403)
                        if not token.get('light'):
                            raise TableError(422)
                        token['light'] = dict(token['light'], on=command.on)
                    return State.model_validate(state | {'tokens': tokens})

                def finish(db, record, row, state):
                    if command.light_id:
                        self.store.switch_light(db, campaign, state, command.light_id, command.on)
                event, created = self.store.update_state(session_id, campaign, actor['sub'], command, owners,
                    action='light.toggle', transform=transform, finish=finish,
                    # Never the token: a GM-only creature carrying the light must not be named to players.
                    change={'type': 'light.toggle', 'on': command.on})
            if created:
                await self.broadcast(room, event)
        return {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq']}

    async def door_command(self, actor, session_id, command, rid):
        """MV-20, MV-21: a player opens or closes, in one click, a door they know of next to their character; the GM
        any door. A locked door needs a method: the rules engine resolves the check, the table rolls the die in the
        open and keeps the difficulty to itself; success opens the door. A retry never rolls again."""
        from rpg_table.auth import scope
        from rpg_table.doors import adjacent, known
        from rpg_table.state import State
        room = self.rooms.setdefault(session_id, Room())
        writer = bool(actor['campaigns']) and 'table:write' in actor['scope']
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission='write' if writer else 'state')
            gm = context['role'] == 'gm'
            scope(actor, 'write' if gm else 'state')
            campaign = context['campaign_ref']
            old = self.store.state_operation(session_id, campaign, actor['sub'], command, action='door.use')
            if old:
                return {'operation_id': str(command.operation_id), 'event_id': old['event_id'],
                        'version': old['payload']['version'], 'seq': old['seq'], 'door': (old['payload'].get('change') or {}).get('door')}
            current = self.store.snapshot(session_id, campaign, role='gm')
            owners = await self.hub.owners(context, session_id, rid)
            token = next((t for t in current['tokens'] if t['id'] == command.token_id), None)
            if token is None or not gm and token['visibility'] != 'public':
                raise TableError(404)
            if not gm and (not token['source_ref'].startswith('characters:') or owners.get(token['source_ref']) != actor['sub']):
                raise TableError(403)
            door = self.store.door_of(campaign, current, command.wall_id)
            if door is None or door.get('kind') != 'door' or not gm and not known(door):
                raise TableError(404)  # a secret door does not exist for players until it is found
            grid = current['map']
            if not gm and not adjacent(token, door, grid['width'], grid['height']):
                raise TableError(409, code='door_not_adjacent')
            result = {}
            if door['door'] == 'locked':
                if command.method is None:
                    raise TableError(409, code='door_locked')
                if getattr(self, 'resolver', None) is None:
                    raise TableError(503)
                success, roll, events = await self.resolver.door_check(current, context, token, door, command, actor,
                                                                       session_id, rid)
                for event in events:
                    await self.broadcast(room, event)
                result = {'success': success, 'roll': roll}
                if success is None:
                    # The rules engine could not decide (referral, unavailable): the GM decides, told privately.
                    await self.broadcast(room, {'v': 1, 'type': 'door.referral', 'visibility': 'gm', 'payload': {
                        'wall_id': command.wall_id, 'token_id': token['id'], 'method': command.method, 'actor_sub': actor['sub']}})
                if not success:
                    # Still locked (or the GM decides when the engine cannot): no new version, the die stays rolled.
                    return {'operation_id': str(command.operation_id), 'door': 'locked'} | result
                new = 'open'
            else:
                new = 'closed' if door['door'] == 'open' else 'open'

            def finish(db, record, row, state):
                self.store.write_door(db, campaign, state, command.wall_id, door=new)
            event, created = self.store.update_state(session_id, campaign, actor['sub'], command, owners, action='door.use',
                transform=lambda state: State.model_validate({k: v for k, v in state.items() if k in State.model_fields}
                    | {'tokens': [{k: v for k, v in t.items() if k != 'owner_sub'} for t in state['tokens']]}),
                finish=finish, change={'type': 'door.use', 'door': new})
            if created:
                await self.broadcast(room, event)
        return {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq'], 'door': new} | result

    async def roll(self, actor, session_id, command, rid, *, check_rate=True):
        if check_rate:
            self.rate(actor['sub'])
        from rpg_table.auth import scope
        scope(actor, 'state')
        room = self.rooms.setdefault(session_id, Room())
        async with room.lock:
            secret = command.visibility == 'gm'
            context = await self.hub.authorize(actor, session_id, rid, permission='write' if secret else 'state', gm=secret)
            event, created = self.store.roll(session_id, context['campaign_ref'], actor['sub'], command)
            if created:
                await self.broadcast(room, event)
        return event['payload'] | {'event_id': event['event_id'], 'seq': event['seq'],
            'journal_status': self.store.delivery_status(event['event_id'])}

    async def correct_roll(self, actor, session_id, ident, command, rid):
        """A typo on a real die (JU-15): its author until the turn passes, the GM whenever; nobody else."""
        self.rate(actor['sub'])
        from rpg_table.auth import scope
        scope(actor, 'state')
        room = self.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.hub.authorize(actor, session_id, rid, permission='state')
            role = context['role']
            if role == 'gm':
                context = await self.hub.authorize(actor, session_id, rid, permission='write', gm=True)
            event, created = self.store.correct_roll(session_id, context['campaign_ref'], actor['sub'], role, ident, command)
            if created:
                await self.broadcast(room, event)
        return event['payload'] | {'event_id': event['event_id'], 'seq': event['seq']}

    async def read_command(self, socket, timeout, actor):
        frame = await asyncio.wait_for(socket.receive(), timeout=timeout)
        if frame['type'] == 'websocket.disconnect':
            raise WebSocketDisconnect()
        if self.browser is not None:
            await self.browser.validate_actor(actor)
        if frame.get('bytes') is not None:
            await socket.close(code=1003)
            raise WebSocketDisconnect()
        raw = frame.get('text', '')
        if len(raw.encode()) > 65536:
            await socket.close(code=1009)
            raise WebSocketDisconnect()
        try:
            command = Command.model_validate_json(raw)
        except ValidationError:
            self.rate(actor['sub'])
            # Unsupported versions are fatal; unknown types remain ordinary bad_request.
            try:
                value = json.loads(raw)
                if isinstance(value, dict) and value.get('v') != 1:
                    await socket.close(code=1002)
                    raise WebSocketDisconnect()
            except (ValueError, TypeError):
                pass
            raise TableError(400) from None
        if command.type in LIVE_FRAMES:
            self.rate_preview(actor['sub'])
        elif command.type != 'voice.signal':  # débit propre, compté par le chat vocal (rpg_table.voice_chat)
            self.rate(actor['sub'])
        return command

    async def send_theme(self, peer, context):
        try:
            theme = await self.sources.theme(context, request_id())
        except Exception:
            theme = None  # le thème est un plus : la charte
        # Toujours envoyé, `null` compris : une fiche retirée rend la charte à la reconnexion suivante.
        await self.queue(peer, {'v': 1, 'type': 'session.theme', 'payload': theme})

    async def connect(self, socket, session_id):
        peer = None
        room = None
        # The handshake is an action of its own (X-Request-ID as in REST); each command then opens its own context.
        handshake = begin(request_id(socket.headers.get('x-request-id')), session_id=session_id)
        try:
            if socket.query_params or 'rpg-table.v1' not in socket.scope.get('subprotocols', []):
                await socket.close(code=1002)
                return
            origin = socket.headers.get('origin')
            if origin is not None:
                if self.browser is None:
                    await socket.close(code=1008)
                    return
                actor = await self.browser.websocket_actor(socket, session_id)
            else:
                actor = await self.identity.verify(bearer(socket.headers))
            context = await self.hub.authorize(actor, session_id, request_id(), permission='read')
            from rpg_table.auth import scope
            scope(actor, 'read')
            await self.resume_preparation(actor, session_id, context)
            self.store.snapshot(session_id, context['campaign_ref'])
            await socket.accept(subprotocol='rpg-table.v1')
            command = await self.read_command(socket, 5, actor)
            if command.type != 'resume':
                raise TableError(400)
            resume = Resume.model_validate(command.payload)
            room = self.rooms.setdefault(session_id, Room())
            # Une TV appairée ou un observateur ne reçoivent jamais que la vue publique, quoi qu'ils demandent.
            peer = Peer(socket, actor, session_id, role=context['role'], campaign=context['campaign_ref'],
                view='tv' if public_screen(actor) else resume.view)
            peer.task = asyncio.create_task(self.sender(peer))
            audience, subject = peer.audience(context['role'])
            async with room.lock:
                snapshot = self.store.snapshot(session_id, context['campaign_ref'], role=audience, subject=peer.seer(context['role']),
                                               drawing=True)
                if getattr(self, 'drawings', None) is not None:
                    # Pinned drawings (CDC Dessin, DP-4): the group's, and this screen's author's private ones (none on a TV).
                    snapshot['drawings'] = self.drawings.pinned(session_id, subject)
                if resume.after_seq > snapshot['last_seq']:
                    raise TableError(409)
                if sum(len(r.peers) for r in self.rooms.values()) >= 500:
                    raise TableError(429)
                if self.light is not None:  # voyant de la plateforme (page santé, lot 3), avant tout le reste
                    await self.queue(peer, self.light.event())
                ready = {'session_id': session_id, 'role': context['role'], 'lang': resume.lang, 'view': peer.view}
                if context.get('observer'):
                    ready['observer'] = True
                if getattr(self, 'drawings', None) is not None and subject is not None:
                    # DP-3: this participant's colour for the game, given on arrival so the first gesture waits for nothing.
                    ready['drawing_color'] = self.drawings.color(session_id, actor['sub'])
                await self.queue(peer, {'v': 1, 'type': 'session.ready', 'request_id': str(command.request_id), 'payload': ready})
                await self.queue(peer, {'v': 1, 'type': 'state.snapshot', 'payload': snapshot})
                if self.sources:
                    # Thème de l'univers (direction artistique, lot 6) : envoyé dès qu'il est lu, l'entrée n'attend pas le codex.
                    task = asyncio.create_task(self.send_theme(peer, context))
                    THEME_TASKS.add(task)
                    task.add_done_callback(THEME_TASKS.discard)
                # Requests still awaiting a die survive a reconnection (JC-9); projected per audience by the sender.
                from rpg_table.hidden_rolls import OPEN
                hidden = [item for item in self.store.hidden_recent(session_id)
                          if item['status'] in OPEN or witnessed(actor, item['created_at'])]
                if hidden:
                    await self.queue(peer, {'v': 1, 'type': 'hidden_rolls.snapshot', 'payload': {'items': hidden}})
                after = resume.after_seq
                while after < snapshot['last_seq']:
                    # Read on the event loop on purpose: many writers broadcast outside the room lock, and a yield here
                    # would lose their live events for this screen (newer than the snapshot, before it joins the room).
                    # A full queue (over 100 frames) still yields below, as before.
                    events, _ = self.store.messages(session_id, after, limit=50, role=audience, subject=subject,
                                                    seer=peer.seer(context['role']), counted=False)
                    if not events:
                        break
                    for event in events:
                        if witnessed(actor, event.get('created_at')):
                            await asyncio.wait_for(peer.queue.put(event), timeout=5)
                    after = events[-1]['seq']
                if '_observer' in actor:
                    # Son chat, rien d'antérieur à son admission ; les plus récentes lignes si la file est courte.
                    for event in self.store.observer_after(session_id, resume.after_seq, lambda at: witnessed(actor, at))[-50:]:
                        await asyncio.wait_for(peer.queue.put(event), timeout=5)
                room.peers.add(peer)
                room.arrivals.setdefault(actor['sub'], next(ARRIVALS))
                if peer.role == 'gm' and actor.get('token_use') == 'user':
                    room.host_seen = True
                await self.presence(room)
            while True:
                remaining = actor['exp'] - time()
                if remaining <= 0:
                    raise TableError(401)
                rid = request_id()
                command, outcome, context_token = None, 'ok', None
                try:
                    command = await self.read_command(socket, min(30, remaining), actor)
                    rid = str(command.request_id)
                    if '_observer' in actor and command.type not in OBSERVER_COMMANDS:
                        # Liste blanche (OB-2) : un observateur ne fait rien à la table, ni jet, ni dessin, ni carte X.
                        raise TableError(403)
                    # Carte X (GF-10) : ni sujet ni identifiant du client dans le contexte de journal, et pas d'appel au hub
                    # daté de la carte tant que la connexion a été revérifiée récemment (ping toutes les 25 s).
                    anonymous = command.type == 'x_card.play'
                    context_token, started = (begin(request_id(), session_id=session_id) if anonymous else
                                              begin(rid, session_id=session_id, user_id=actor.get('sub'))), monotonic()
                    recheck = PREVIEW_RECHECK if command.type in (*LIVE_FRAMES, 'voice.signal') else X_CARD_RECHECK if anonymous else 0
                    if not recheck or monotonic() - peer.checked >= recheck:
                        context = await self.hub.authorize(actor, session_id, request_id() if anonymous else rid,
                                                           permission='read')
                        peer.checked, peer.role = monotonic(), context['role']
                    if command.type == 'zone.preview':
                        # Live template frames: relayed to the room, never acknowledged, never stored (ZE-4, ZE-5b).
                        from rpg_table.zones import Preview
                        from rpg_table.auth import scope
                        scope(actor, 'state')
                        await self.zones.preview(peer, actor, session_id, Preview.model_validate(command.payload))
                    elif command.type in LIVE_FRAMES:
                        # Pointer and stroke being drawn (DP-1, DP-2): relayed like the zone templates, never stored.
                        from rpg_table.auth import scope
                        scope(actor, 'state')
                        await self.drawings.live(peer, session_id, command.type, command.payload)
                    elif command.type.startswith('drawing.'):
                        from rpg_table.auth import scope
                        await self.hub.authorize(actor, session_id, rid, permission='state')
                        scope(actor, 'state')
                        result = await self.drawings.command(peer, session_id, command.type, command.payload)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type.startswith('voice.'):
                        # Chat vocal (CV-11) : offres, réponses et candidats ICE vers un seul écran ; jamais de son.
                        result = await self.voice_chat.command(peer, room, command.type, command.payload, rid)
                        if result is not None:
                            await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type == 'ping':
                        if set(command.payload) - {'latency_ms'}:
                            raise TableError(400)
                        # Mesure facultative : une valeur hors bornes est ignorée, le ping reste valide (anciens clients).
                        latency = command.payload.get('latency_ms')
                        if type(latency) is int and 0 <= latency <= 60000:
                            peer.latency_ms = latency
                        await self.queue(peer, {'v': 1, 'type': 'pong', 'request_id': rid, 'payload': {}})
                    elif command.type == 'timing':
                        # Mesure du navigateur (ART-6, SA-10b) : gardée sans identité, jamais acquittée.
                        value = Timing.model_validate(command.payload)
                        self.timings.add(value.kind, value.duration_ms)
                    elif command.type == 'chat.send':
                        result = await self.chat(actor, session_id, Chat.model_validate(command.payload), rid, check_rate=False)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type == 'observer_chat.send':
                        result = await self.observer_chat(actor, session_id, ObserverSay.model_validate(command.payload), rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type == 'roll.request':
                        from rpg_table.dice import RollCommand
                        result = await self.roll(actor, session_id, RollCommand.model_validate(command.payload), rid, check_rate=False)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type.startswith('hidden_roll.'):
                        # The shared TV is a public screen: it never drives a hidden roll, nor gets the GM's reply.
                        if peer.view == 'tv':
                            raise TableError(403)
                        result = await self.hidden.command(actor, session_id, command.type, command.payload, rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type in ('narration.publish', 'consult.request'):
                        from rpg_table.human import Narration, Consultation
                        payload = dict(command.payload)
                        if command.type == 'narration.publish':
                            result = await self.human.narrate(actor, session_id, Narration.model_validate(payload), rid)
                        else:
                            kind = payload.pop('kind')
                            result = await self.human.consult(actor, session_id, kind, Consultation.model_validate(payload), rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type in ('action.submit', 'action.cancel'):
                        from rpg_table.actions import ActionCommand, Operation
                        payload = dict(command.payload)
                        if command.type == 'action.submit':
                            result = await self.agents.enqueue(actor, session_id, ActionCommand.model_validate(payload), rid)
                        else:
                            ident = str(UUID(payload.pop('action_id').removeprefix('action/')))
                            result = await self.agents.cancel(actor, session_id, ident, Operation.model_validate(payload), rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type.startswith('combat.'):
                        from rpg_table.combat import Start, Spend
                        from rpg_table.battlemap import Versioned
                        model = {'combat.start': Start, 'combat.spend': Spend}.get(command.type, Versioned)
                        result = await self.combat(actor, session_id, model.model_validate(command.payload), rid, action=command.type)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type == 'effects.replay':
                        result = await self.resolver.replay(actor, session_id, rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type in ('mode.set', 'notes.update', 'effects.set', 'screen.set') or command.type.startswith('element.') or (
                            command.type == 'fog.update' and 'fog' not in command.payload):
                        # fog.update carries either lot 1's {enabled, revealed} or the NAS painter's {fog: [hidden areas]}.
                        from rpg_table.table_modes import MODELS, element_ref
                        payload = dict(command.payload)
                        element_id = None
                        if command.type in ('element.update', 'element.delete'):
                            element_id = element_ref(payload.pop('element_id'))
                        result = await self.display(actor, session_id, MODELS[command.type].model_validate(payload), rid,
                            action=command.type, element_id=element_id)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type.startswith(('map.', 'fog.', 'token.')):
                        from rpg_table.battlemap import MapPatch, FogPatch, TokenCreate, TokenPatch, Versioned, Move
                        action, model = {'map.update': ('map', MapPatch), 'fog.update': ('fog', FogPatch), 'token.create': ('create', TokenCreate),
                            'token.update': ('patch', TokenPatch), 'token.delete': ('delete', Versioned),
                            'token.move': ('move', Move)}[command.type]
                        payload = dict(command.payload)
                        token_id = None
                        if action in ('patch', 'delete', 'move'):
                            token_id = 'token/' + str(UUID(payload.pop('token_id')))
                        result = await self.battlemap(actor, session_id, model.model_validate(payload), rid,
                            action=action, token_id=token_id)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type in ('ambiance.audio', 'ambiance.sfx'):
                        # Pupitre d'ambiance (lots 1 et 3) : la TV ne pilote rien, même ouverte avec un compte de MJ.
                        from rpg_table.ambiance import AmbianceSet, Sfx
                        if command.type == 'ambiance.audio':
                            result = await self.ambiance.change(actor, session_id, AmbianceSet.model_validate(command.payload), rid, view=peer.view)
                        else:
                            result = await self.ambiance.sfx(actor, session_id, Sfx.model_validate(command.payload), rid, view=peer.view)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type in ('walls.update', 'vision.explore', 'ambiance.set', 'door.update', 'terrain.update', 'scene3d.prop'):
                        from rpg_table.doors import DoorUpdate
                        from rpg_table.vision_store import AmbianceSet, WallsUpdate, ExplorationEdit, PropSet, TerrainUpdate
                        model = {'walls.update': WallsUpdate, 'vision.explore': ExplorationEdit, 'ambiance.set': AmbianceSet,
                                 'door.update': DoorUpdate, 'terrain.update': TerrainUpdate, 'scene3d.prop': PropSet}[command.type]
                        result = await self.vision_command(actor, session_id, model.model_validate(command.payload), rid,
                            action=command.type)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type == 'door.use':
                        from rpg_table.doors import DoorUse
                        result = await self.door_command(actor, session_id, DoorUse.model_validate(command.payload), rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type == 'light.toggle':
                        from rpg_table.vision_store import LightToggle
                        result = await self.light_command(actor, session_id, LightToggle.model_validate(command.payload), rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type.startswith('loot.'):
                        # Écran du butin (CDC Butin, lot 1) : la télé ne fait qu'afficher.
                        if peer.view == 'tv':
                            raise TableError(403)
                        try:
                            result = await self.loot.command(actor, session_id, command.type, command.payload, rid)
                        except TableError as error:
                            if error.code != 'loot_share_interrupted':
                                raise
                            # rpg-characters injoignable pendant le partage : la connexion reste, l'écran propose de reprendre.
                            outcome = error.code
                            await self.queue(peer, {'v': 1, 'type': 'error', 'request_id': rid, 'payload': envelope(error, rid)})
                        else:
                            await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type.startswith('market.'):
                        # Étal du marchand (CDC Butin, lot 4) : la télé ne fait qu'afficher.
                        if peer.view == 'tv':
                            raise TableError(403)
                        result = await self.market.command(actor, session_id, command.type, command.payload, rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type == 'x_card.play':
                        # Carte X (garde-fous GF-8, GF-10) : anonyme, jamais de ligne de journal liée à son auteur.
                        result = await self.guard.x_card(actor, session_id, peer.role, rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    elif command.type == 'state.replace':
                        from rpg_table.state import Update
                        result = await self.replace_state(actor, session_id, Update.model_validate(command.payload), rid)
                        await self.queue(peer, {'v': 1, 'type': 'ack', 'request_id': rid, 'payload': result})
                    else:
                        raise TableError(400)
                except asyncio.TimeoutError:
                    await self.hub.authorize(actor, session_id, rid, permission='read')
                except (ValidationError, ValueError, KeyError, TypeError):
                    outcome = 'validation_error'
                    await self.queue(peer, {'v': 1, 'type': 'error', 'request_id': rid, 'payload': envelope(TableError(422), rid)})
                except TableError as error:
                    outcome = error.code
                    # YVE-543 : the GM's combat and « Retirer » buttons show their refusal in place. A token already gone
                    # or a source not answering is refused without closing the socket, which would resend the command at
                    # each reconnection; a session gone still closes it.
                    in_place = command.type in REFUSED_IN_PLACE and error.status in (404, 503)
                    if in_place and error.status == 404:
                        await self.hub.authorize(actor, session_id, rid, permission='read')
                    if error.status in (401,404,429,503) and not in_place:
                        raise
                    await self.queue(peer, {'v': 1, 'type': 'error', 'request_id': rid, 'payload': envelope(error, rid)})
                except BaseException as exc:
                    outcome = 'disconnected' if isinstance(exc, WebSocketDisconnect) else 'internal_error'
                    raise
                finally:
                    if context_token is not None:
                        # Live frames and heartbeats are too frequent to be worth a line each.
                        # x_card.play : l'auteur d'une carte X n'apparaît dans aucun journal (GF-10).
                        if command.type not in (*LIVE_FRAMES, 'ping', 'timing', 'x_card.play', 'voice.signal'):
                            log_event('ws.command', 'WebSocket command completed', 'INFO' if outcome == 'ok' else 'WARNING',
                                type=command.type, status=outcome, duration_ms=round((monotonic() - started) * 1000, 2))
                        CONTEXT.reset(context_token)
        except (WebSocketDisconnect, RuntimeError):
            pass
        except asyncio.TimeoutError:
            with suppress(RuntimeError):
                await socket.close(code=1013)
        except ValidationError:
            with suppress(RuntimeError):
                await socket.close(code=1008)
        except TableError as error:
            with suppress(RuntimeError):
                await socket.close(code=closing(error))
        except Exception:
            with suppress(RuntimeError):
                await socket.close(code=1011)
        finally:
            if peer:
                if room:
                    room.peers.discard(peer)
                    if peer.voice is not None and self.voice_chat is not None:
                        await self.voice_chat.leave(peer, room)
                    if not any(other.actor['sub'] == peer.actor['sub'] for other in tuple(room.peers)):
                        room.arrivals.pop(peer.actor['sub'], None)  # revenu plus tard, il arrive après les autres
                    if getattr(self, 'turn_pauses', None) is not None:
                        self.turn_pauses.poke(session_id)  # avant toute attente : la tâche peut être annulée
                    await self.presence(room)
                if peer.task:
                    peer.task.cancel()
                    with suppress(asyncio.CancelledError):
                        await peer.task
            CONTEXT.reset(handshake)

    async def close(self):
        if getattr(self, 'turn_pauses', None) is not None:
            await self.turn_pauses.close()
        for room in tuple(self.rooms.values()):
            for peer in tuple(room.peers):
                with suppress(RuntimeError):
                    await peer.socket.close(code=1001)
                if peer.task:
                    peer.task.cancel()


async def deliver_outbox(hub, store):
    while True:
        for row in store.pending(time()):
            try:
                result = await hub.append(row.session_id, row.entry, request_id())
                if result.get('event_id') != row.event_id:
                    raise TableError(503)
                store.delivery(row.event_id, sent=True)
            except TableError as error:
                store.delivery(row.event_id, failed=error.status == 409, now=time())
        await asyncio.sleep(1)
