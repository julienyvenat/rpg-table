"""Chat vocal, lot 0 (CDC Chat vocal, CV-1, CV-2, CV-11) : signalisation WebRTC par la WebSocket de la table.

Le son passe directement d'un navigateur à l'autre (maillage, chiffré DTLS-SRTP par le navigateur), ou par le relais
TURN de la plateforme pour les connexions difficiles. La table ne voit passer que les offres, réponses et candidats ICE,
chacun adressé à un seul écran du chat vocal de la même partie ; elle n'en garde rien et n'en journalise rien.
Contrat : `docs/voice-chat.md`.
"""
import base64
import hashlib
import hmac
from time import time
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictInt, model_validator

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

# Jusqu'à 8 participants audio par partie, la télé du salon comptée pour un (CDC, exigences non fonctionnelles).
MAX_PEERS = 8
# Durée des identifiants TURN : une longue séance ; une reconnexion en redonne de neufs.
DEFAULT_TTL_S = 8 * 3600


class Candidate(Strict):
    candidate: str = Field(max_length=1000, strict=True)
    sdpMid: str | None = Field(default=None, max_length=64, strict=True)
    sdpMLineIndex: StrictInt | None = Field(default=None, ge=0, le=64)
    # Fragment d'identifiant ICE : présent dans `RTCIceCandidate.toJSON()` de tous les navigateurs (RFC 8445, 4 à 256).
    usernameFragment: str | None = Field(default=None, max_length=256, strict=True)


class Signal(Strict):
    to: UUID
    kind: Literal['offer', 'answer', 'candidate']
    sdp: str | None = Field(default=None, min_length=1, max_length=30000, strict=True)
    candidate: Candidate | None = None

    @model_validator(mode='after')
    def one_body(self):
        if (self.kind == 'candidate') != (self.candidate is not None) or (self.kind != 'candidate') != (self.sdp is not None):
            raise ValueError('An offer or answer carries an sdp, a candidate a candidate')
        return self


class Quality(Strict):
    """CV-13 : « weak » (perte, gigue ou aller-retour trop hauts) ou « lost » (ICE coupé) ; l'écran a coupé l'audio."""
    state: Literal['ok', 'weak', 'lost']


class Mute(Strict):
    peer_id: UUID
    muted: bool = Field(strict=True)


def ice_servers(settings, label, now=None):
    """Identifiants éphémères du relais (coturn `use-auth-secret`) : `<expiration>:<pair>` signé HMAC-SHA1 par le secret
    partagé ; seuls l'identifiant et sa signature partent au navigateur."""
    if not settings.turn_urls:
        return []
    username = f'{int(time() if now is None else now) + settings.turn_ttl_s}:{label}'
    credential = base64.b64encode(hmac.new(settings.turn_secret.encode(), username.encode(), hashlib.sha1).digest()).decode()
    return [{'urls': list(settings.turn_urls), 'username': username, 'credential': credential}]


def kind_of(peer):
    return 'tv' if peer.view == 'tv' else 'gm' if peer.role == 'gm' else 'player'


class VoiceChat:
    def __init__(self, rooms, settings):
        self.rooms, self.settings = rooms, settings

    def peers(self, room):
        return [{'peer_id': ident, 'kind': kind_of(peer), 'subject': None if peer.view == 'tv' else peer.actor['sub'],
                 'quality': peer.voice_quality,
                 'muted': peer.view != 'tv' and peer.actor['sub'] in room.voice_muted}
                for ident, peer in room.voice.items()]

    async def announce(self, room):
        """Qui est dans le chat vocal, à tous les écrans de la partie (indicateur, maillage) ; éphémère, sans seq."""
        await self.rooms.broadcast(room, {'v': 1, 'type': 'voice.peers', 'transient': True, 'payload': {'peers': self.peers(room)}})

    async def command(self, peer, room, kind, payload, rid):
        if kind == 'voice.signal':
            try:
                # Une rafale de candidats ICE vers chaque pair à l'entrée ; au-delà, la trame (même mal formée) est perdue
                # sans couper la WebSocket (chat vocal en panne, partie qui continue).
                self.rooms.take(self.rooms.voice_rates, peer.actor['sub'], 240, 60)
            except TableError:
                return None
            await self.signal(peer, room, Signal.model_validate(payload))
            return None
        if kind == 'voice.quality':
            return await self.quality(peer, room, Quality.model_validate(payload))
        if kind == 'voice.mute':
            return await self.mute(peer, room, Mute.model_validate(payload))
        if payload:
            raise TableError(422)
        if kind == 'voice.leave':
            await self.leave(peer, room)
            return {}
        # Une personne connectée avec son compte (joueur ou MJ) ou la télé appairée du salon ; pas un service (MJ IA,
        # MCP), ni une vue publique ouverte sans télé appairée (spectateur).
        tv = peer.actor.get('token_use') == 'tv'
        if not tv and (peer.actor.get('token_use') != 'user' or peer.view == 'tv'):
            raise TableError(403)
        if peer.voice is None:
            if len(room.voice) >= MAX_PEERS:
                raise TableError(409, code='voice_full')
            peer.voice, peer.voice_quality = str(uuid4()), 'ok'
            room.voice[peer.voice] = peer
        await self.rooms.queue(peer, {'v': 1, 'type': 'voice.joined', 'transient': True, 'payload': {
            'peer_id': peer.voice, 'ice_servers': ice_servers(self.settings, peer.voice), 'peers': self.peers(room)}})
        await self.announce(room)
        return {'peer_id': peer.voice}

    async def mute(self, peer, room, mute):
        """CV-3 : le MJ coupe (ou rend) le micro d'un joueur. Le son passe de navigateur à navigateur : la table ne peut que
        le dire à tous, et chaque écran coupe alors ce joueur chez lui. Tenu par compte, pour qu'un retour ne le lève pas."""
        if peer.voice is None or peer.actor.get('token_use') != 'user' or peer.role != 'gm':
            raise TableError(403)
        target = room.voice.get(str(mute.peer_id))
        if target is None or kind_of(target) != 'player':
            raise TableError(422)  # parti entre-temps, télé ou MJ ; pas un 404 : la WebSocket le prendrait pour une partie disparue
        (room.voice_muted.add if mute.muted else room.voice_muted.discard)(target.actor['sub'])
        await self.announce(room)
        return {}

    async def signal(self, peer, room, signal):
        if peer.voice is None:
            raise TableError(403)
        target = room.voice.get(str(signal.to))
        if target is None or target is peer:
            return  # parti entre-temps, ou d'une autre partie : rien ne part, et rien n'en dit l'existence
        body = {'from': peer.voice, 'kind': signal.kind}
        if signal.candidate is not None:
            body['candidate'] = signal.candidate.model_dump(exclude_none=True)
        else:
            body['sdp'] = signal.sdp
        await self.rooms.queue(target, {'v': 1, 'type': 'voice.signal', 'transient': True, 'payload': body})

    async def quality(self, peer, room, quality):
        """Connexion trop faible (CV-13) : l'écran a coupé son audio et suit à l'écrit ; les autres le savent par
        `voice.peers` (ils ferment leur connexion vers lui), il reste dans le chat vocal et peut se reconnecter."""
        if peer.voice is None:
            raise TableError(403)
        if peer.voice_quality != quality.state:
            peer.voice_quality = quality.state
            await self.announce(room)
        return {}

    async def leave(self, peer, room):
        if peer.voice is not None and room.voice.pop(peer.voice, None) is not None:
            peer.voice, peer.voice_quality = None, 'ok'
            await self.announce(room)
