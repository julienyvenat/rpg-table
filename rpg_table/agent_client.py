"""Bounded HTTP facade: fixed GM origin and dedicated hub-issued machine token."""
import asyncio
import json
import re
from uuid import UUID

import httpx

from rpg_table.auth import bounded_json
from rpg_table.errors import TableError
from rpg_table.config import DEFAULT_AGENT_TURN_TIMEOUT_S
from rpg_table.logging_utils import log_event

EVENTS = {'turn.started', 'intent', 'roll', 'rule.cited', 'effect.proposed', 'effect.applied',
    'effect.rejected', 'resolution.refused', 'resolution.warning', 'narration',
    'turn.completed', 'turn.cancelled', 'error', 'media.requested', 'media.failed',
    'x_card.applied', 'correction.applied', 'correction.refused',
    # Événements MJ d'un tour de joueur, que gm-agents envoie à la table liée (garde-fous GF-24) : pour le MJ seul.
    'narration.corrected', 'hidden_roll.narrated',
    # Messages d'erreur guidés, lot 1 (ME-11) : le fournisseur tarde, puis un nouvel essai part ; publics et sans détail.
    'provider.waiting', 'provider.retrying'}
PUBLIC = {'turn.started', 'turn.completed', 'turn.cancelled', 'narration', 'effect.applied', 'rule.cited', 'error', 'roll',
    'correction.applied', 'correction.refused', 'provider.waiting', 'provider.retrying'}


class TurnRefused(TableError):
    """gm-agents a refusé le tour avant de le créer (réponse 4xx au POST) : rien n'existe en amont, rien à relire.
    Vrai parce que la table n'envoie qu'un POST par opération (une reprise de la même opération pourrait trouver un tour)."""


async def refusal(response):
    """Page santé : la raison du refus (code court de l'enveloppe d'erreur, jamais le message), lue sur 4 Kio au plus.
    Le statut suffit à conclure : un corps illisible ou coupé ne donne simplement pas de raison."""
    reason, raw = None, b''
    try:
        async for chunk in response.aiter_bytes():
            raw += chunk[:4097 - len(raw)]
            if len(raw) > 4096:
                break
        code = json.loads(raw)['error']['details'][0]['code']
        reason = code if isinstance(code, str) and re.fullmatch(r'[a-z_]{1,64}', code) else None
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, RecursionError):
        pass
    log_event('upstream.refused', 'AI GM turn refused before it started', 'WARNING', upstream='rpg-gm-agents',
              status=response.status_code, reason=reason)
    return TurnRefused(response.status_code)


def unreachable(error):
    """Page santé : la cause d'un tour en échec, sous l'identifiant de l'action ; jamais le message brut ni la réponse."""
    log_event('upstream.failed', 'AI GM call failed', 'WARNING', upstream='rpg-gm-agents', error_type=type(error).__name__)
    return TableError(503)


class AgentClient:
    def __init__(self, settings, sources, *, transport=None):
        self.origin, self.sources, self.transport = settings.gm_agents_origin.rstrip('/'), sources, transport
        self.turn_timeout = getattr(settings, 'agent_turn_timeout_s', DEFAULT_AGENT_TURN_TIMEOUT_S)

    async def headers(self, rid, *, min_validity=0):
        token = await self.sources._token('gm-agents', rid, scopes=['gm-agents:run'], min_validity=min_validity)
        return {'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}

    session_timeout = 30
    metadata_timeout = 5
    # Silence maximal du flux d'un tour ; rpg-gm-agents envoie un signe de vie toutes les 5 s pendant l'appel au modèle.
    stream_read_timeout = 15

    async def request(self, method, path, rid, *, body=None, subject=None, timeout=None):
        budget = timeout if timeout is not None else (
            self.session_timeout if method == 'POST' and path == '/sessions' else self.metadata_timeout)

        async def send():
            headers = await self.headers(rid)
            async with httpx.AsyncClient(timeout=httpx.Timeout(5, read=budget), trust_env=False,
                    follow_redirects=False, transport=self.transport) as client:
                return await bounded_json(client, method, self.origin + '/api/v1' + path, headers=headers,
                    json=body, params={'subject_sub': subject} if subject else None)
        try:
            return await asyncio.wait_for(send(), timeout=budget)
        except TableError:
            raise
        except (asyncio.TimeoutError, httpx.HTTPError, ValueError, TypeError, OSError) as error:
            raise unreachable(error) from None

    @staticmethod
    def frame(event, value, seq=None):
        if event not in EVENTS or not isinstance(value, dict):
            raise TableError(503)
        try:
            turn = str(UUID(value['turn_id']))
            number = value['seq']
            visibility = value['event_visibility']
            if (type(number) is not int or number < 1 or seq is not None and str(number) != seq
                    or visibility not in ('all', 'gm')):
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise TableError(503) from None
        data = {k: v for k, v in value.items() if k not in ('turn_id', 'seq', 'event_visibility')}
        if len(json.dumps(data, ensure_ascii=False).encode()) > 48000:
            raise TableError(503)
        return {'turn_id': turn, 'seq': number, 'event': event, 'data': data,
            'visibility': 'public' if visibility == 'all' and event in PUBLIC else 'gm'}

    async def stream(self, gm_session, body, rid):
        # Freshness must cover the whole bounded turn, plus transport margin.
        headers = await self.headers(rid, min_validity=self.turn_timeout + 15)
        headers['Accept'] = 'text/event-stream'
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5, read=self.stream_read_timeout), trust_env=False,
                    follow_redirects=False, transport=self.transport) as client:
                async with client.stream('POST', self.origin + f'/api/v1/sessions/{gm_session}/turns',
                        json=body, headers=headers) as response:
                    if response.status_code in (401,403,404,409,422,429):
                        raise await refusal(response)
                    if response.status_code != 200:
                        raise TableError(503)
                    if response.headers.get('content-type', '').split(';')[0] != 'text/event-stream':
                        raise TableError(503)
                    event, seq, data, size = None, None, [], 0
                    buffer = b''
                    async for chunk in response.aiter_bytes():
                        buffer += chunk
                        if len(buffer) > 65536:
                            raise TableError(503)
                        while b'\n' in buffer:
                            line, buffer = buffer.split(b'\n', 1)
                            size += len(line) + 1
                            if size > 65536:
                                raise TableError(503)
                            text = line.rstrip(b'\r').decode('utf-8')
                            if not text:
                                if data:
                                    yield self.frame(event, json.loads('\n'.join(data)), seq)
                                event, seq, data, size = None, None, [], 0
                            elif text.startswith('event:'):
                                event = text[6:].strip()
                            elif text.startswith('id:'):
                                seq = text[3:].strip()
                            elif text.startswith('data:'):
                                data.append(text[5:].lstrip())
                    if buffer or data:
                        raise TableError(503)
        except TableError:
            raise
        except (httpx.HTTPError, ValueError, UnicodeError) as error:
            raise unreachable(error) from None

    async def lookup_turn(self, gm_session, operation, subject, rid):
        value = await self.request('GET', f'/sessions/{gm_session}/turn-operations/{operation}', rid, subject=subject)
        try:
            turn = str(UUID(value['turn_id']))
            if value['status'] not in ('running','completed','failed','cancelled') or not isinstance(value['events'], list) or len(value['events']) > 2000:
                raise ValueError()
            frames = []
            previous = 0
            for item in value['events']:
                number = item['seq']
                if type(number) is not int or number <= previous:
                    raise ValueError()
                previous = number
                frames.append(self.frame(item['event'], item['data'] | {
                    'turn_id': turn, 'seq': number, 'event_visibility': item['visibility']}))
            return value['status'], turn, frames
        except (KeyError, TypeError, ValueError):
            raise TableError(503) from None
