"""Préparation du scénario, lots 4 et 6 (CDC v1.0, §13) : scène préparée jouée sans appel IA, textes d'attente pendant
la réflexion du MJ IA sans silence de plus d'une seconde ni répétition, contenu « MJ seul » avant sa diffusion, hors
scénario avec suggestions et improvisations réintégrées dans le codex."""
import asyncio
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest

from rpg_table.scenes import Waiting, reading_seconds
from tests.test_agents import bridge, frame  # noqa: F401 - fixture partagée (file des tours)
from tests.test_rooms import auth, live, path  # noqa: F401 - fixture partagée (vrai hub)

SCENE = 'prepared/dock'


class VirtualClock:
    """Temps virtuel : une réflexion de 20 s se joue sans attendre."""

    def __init__(self, answer_at):
        self.now, self.answer_at = 0.0, answer_at

    async def wait(self, stop, seconds):
        await asyncio.sleep(0)
        if stop.is_set():
            return True
        if self.now + seconds >= self.answer_at:
            self.now = self.answer_at
            stop.set()
            return True
        self.now += seconds
        return False


def run_waiting(texts, answer_at, used=None):
    used = set() if used is None else used
    clock, shown = VirtualClock(answer_at), []

    async def emit(kind, payload):
        shown.append((clock.now, kind, payload))

    def take(ident):
        if ident in used:
            return False
        used.add(ident)
        return True

    async def scenario():
        stop = asyncio.Event()
        task = asyncio.create_task(Waiting(lambda: asyncio.sleep(0, texts), take, emit, clock=clock).run(stop))
        await task
    asyncio.run(scenario())
    return shown, used


def silences(shown, end):
    """Plus long intervalle sans texte nouveau ni affiché pendant la réflexion (l'indicateur compte comme texte)."""
    covered, last = [], 0.0
    for at, kind, payload in shown:
        if kind == 'waiting.text':
            covered.append((at, at + payload['duration_ms'] / 1000))
        elif kind == 'waiting.thinking':
            covered.append((at, end))
    gap = 0.0
    for start, stop in sorted(covered):
        gap = max(gap, start - last)
        last = max(last, stop)
    return max(gap, end - last)


def test_a_twenty_second_reflection_chains_waiting_texts_without_silence_or_repetition():
    scene = [{'id': f'prepared/dock-waiting-{i}', 'text': 'La brume s’épaissit autour du quai, les cordages grincent.'} for i in range(3)]
    stock = [{'id': f'prepared/stock-{i}', 'text': 'Quelque part, une cloche sonne.'} for i in range(3)]
    shown, used = run_waiting(scene + stock, 20)
    texts = [payload['element_id'] for _, kind, payload in shown if kind == 'waiting.text']
    assert texts[:3] == [item['id'] for item in scene]  # ceux de la scène d'abord, puis le stock de l'univers
    assert len(texts) == len(set(texts))
    first = next(at for at, kind, _ in shown if kind == 'waiting.text')
    assert first <= 1 and silences(shown, 20) <= 1
    assert shown[0][1] == 'waiting.started' and shown[-1][1] == 'waiting.stopped' and shown[-1][0] == 20
    # Même session : un autre tour ne relit jamais ces textes ; il garde l'indicateur sur la musique de la scène.
    again, _ = run_waiting(scene + stock, 20, used)
    assert not [p for _, kind, p in again if kind == 'waiting.text'] or set(texts) & {
        p['element_id'] for _, kind, p in again if kind == 'waiting.text'} == set()
    assert silences(again, 20) <= 1


def test_waiting_stops_as_soon_as_the_answer_arrives_and_a_quick_answer_shows_no_text():
    texts = [{'id': 'prepared/a', 'text': 'Un instant de silence.'}]
    shown, used = run_waiting(texts, .5)
    assert [kind for _, kind, _ in shown] == ['waiting.started', 'waiting.stopped'] and not used
    shown, _ = run_waiting(texts * 1, 3)
    assert [kind for _, kind, _ in shown] == ['waiting.started', 'waiting.text', 'waiting.stopped']
    assert reading_seconds('x') == 2.5 and reading_seconds('x' * 1000) == 7


# ---------------------------------------------------------------- table réelle (hub réel), codex simulé

class FakeCodex:
    """Routes du codex que lit et écrit la table (préparation, entités, usage, improvisations)."""

    def __init__(self, universe='aria'):
        self.base = f'/api/v1/universes/{universe}'
        self.calls = []
        voice = {'assets': ['media:asset/' + str(uuid4())]}
        self.elements = [
            {'id': 'prepared/dock-narration', 'owner_id': 'scene/dock', 'kind': 'narration', 'key': 'main',
             'text': {'fr': 'Le bac accoste dans la brume.'}, 'media': voice, 'status': 'ready'},
            {'id': 'prepared/dock-image', 'owner_id': 'scene/dock', 'kind': 'image', 'key': 'main', 'text': None,
             'data': {'prompt': 'PROMPT_SECRET'}, 'media': {'assets': ['media:asset/' + str(uuid4())]}, 'status': 'ready'},
            {'id': 'prepared/dock-music', 'owner_id': 'scene/dock', 'kind': 'music', 'key': 'main', 'text': None,
             'media': {'assets': ['media:asset/' + str(uuid4())]}, 'status': 'ready',
             'license': {'source': 'freesound', 'license': 'CC0', 'attribution': 'harbor by X', 'url': 'https://freesound.org/s/1'}},
            {'id': 'prepared/dock-line', 'owner_id': 'scene/dock', 'kind': 'npc_line', 'key': 'npc/mara#1', 'npc_id': 'npc/mara',
             'text': {'fr': 'LIGNE_PAS_ENCORE_JOUEE'}, 'media': None, 'status': 'ready'},
            {'id': 'prepared/dock-waiting-1', 'owner_id': 'scene/dock', 'kind': 'waiting_text', 'key': '1',
             'text': {'fr': 'La brume s’épaissit…'}, 'status': 'ready'},
            {'id': 'prepared/aria-waiting-1', 'owner_id': 'universe/aria', 'kind': 'waiting_text', 'key': '1',
             'text': {'fr': 'Une cloche sonne au loin.'}, 'status': 'ready'},
        ]
        # Bibliothèque musicale de l'univers (Musique générée, lot 2) ; le codex n'y met jamais les rejetés par défaut.
        self.music, self.music_bytes = [], b'RIFF-music'
        self.entities = {'scene/dock': {'id': 'scene/dock', 'type': 'scene', 'name': {'text': 'Le quai'},
                                        'data': {'act_id': 'act/arrival', 'position': 0}},
                         'npc/mara': {'id': 'npc/mara', 'type': 'npc', 'name': {'text': 'Mara'}}}

    def __call__(self, request):
        url = urlsplit(str(request.url))
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, url.path.removeprefix(self.base), params, body))
        route = url.path.removeprefix(self.base)
        if request.method == 'GET' and route == '/prepared':
            items = [e for e in self.elements if e['owner_id'] == params['owner_id'] and (not params.get('kind') or e['kind'] == params['kind'])]
            return httpx.Response(200, json={'items': items, 'total': len(items)})
        if request.method == 'GET' and route.startswith('/prepared/') and '/media/' in route:
            mime = 'image/png' if 'image' in route else 'audio/mpeg'
            content = self.big_music if 'music' in route and getattr(self, 'big_music', None) else b'FILE:' + route.encode()
            return httpx.Response(200, content=content, headers={'content-type': mime})
        if request.method == 'GET' and route == '/music':
            return httpx.Response(200, json={'items': self.music, 'requests': []})
        if request.method == 'GET' and route.startswith('/music/') and route.endswith('/file'):
            track = next((t for t in self.music if t['id'] == 'music/' + route.split('/')[2]), None)
            if track is None or track['status'] == 'rejected':
                return httpx.Response(404, json={})
            return httpx.Response(200, content=self.music_bytes, headers={'content-type': 'audio/wav'})
        if request.method == 'GET' and route == '/entities':
            items = [e for e in self.entities.values() if e['type'] == params['types']]
            return httpx.Response(200, json={'items': items, 'total': len(items)})
        if request.method == 'GET' and route == '/preparation/progress':
            return httpx.Response(200, json={'scenes': [{'owner_id': 'scene/dock', 'state': 'ready'}]})
        if request.method == 'GET' and route == '/scenario-usage':
            return httpx.Response(200, json={'unused': {'npc': [{'id': 'npc/brom', 'name': 'Brom', 'in_scenario': True, 'improvised': False}],
                                                        'location': [], 'scene': [{'id': 'scene/cliff', 'name': 'La falaise', 'in_scenario': True}]}})
        if request.method == 'POST' and route == '/entities':
            self.entities[body['id']] = body
            return httpx.Response(201, json=body)
        if request.method == 'POST' and route in ('/improvisations', '/scenario-usage'):
            return httpx.Response(201, json={'ok': True})
        if request.method == 'POST' and route == '/prepared':
            return httpx.Response(201, json={'id': f"prepared/dock-{body['kind']}-live", **body})
        return httpx.Response(404, json={})


@pytest.fixture
def table(live):
    from rpg_table.sources import Sources
    codex = FakeCodex()
    scenes = live.app.state.rooms.scenes
    sources = Sources(live.settings, hub=live.app.state.hub, transport=httpx.MockTransport(codex))

    async def token(service, rid, **kwargs):
        return 'codex-token'
    sources._token = token
    scenes.sources = sources
    hub = live.app.state.hub
    original = hub.authorize

    async def authorize(*args, **kwargs):
        context = await original(*args, **kwargs)
        context['scenario_ref'] = 'codex:scenario/light'
        return context
    hub.authorize = authorize
    agents = live.app.state.agents

    async def no_ai(*args, **kwargs):
        raise AssertionError('No AI call while playing prepared content')
        yield  # pragma: no cover
    agents.client.stream = no_ai
    return SimpleNamespace(live=live, codex=codex, scenes=scenes)


def post(live, suffix, body=None, who='gm'):
    return live.client.post(path(live, 'scenes' + suffix), headers=auth(live, who), json={'operation_id': str(uuid4())} | (body or {}))


def test_a_prepared_scene_plays_without_any_ai_call_and_its_files_follow_diffusion(table):
    live, codex = table.live, table.codex
    narration_file = path(live, 'scenes/files/dock-narration/0')
    image_file = path(live, 'scenes/files/dock-image/0')
    # MJ seul avant diffusion : ni la liste, ni les fichiers, ni la scène ne sortent vers un joueur.
    assert live.client.get(path(live, 'scenes'), headers=auth(live, 'alice')).status_code == 403
    assert live.client.get(path(live, 'scenes/dock'), headers=auth(live, 'alice')).status_code == 403
    assert live.client.get(image_file, headers=auth(live, 'alice')).status_code == 404
    content = live.client.get(path(live, 'scenes/dock'), headers=auth(live)).json()
    assert {e['kind'] for e in content['elements']} == {'narration', 'image', 'music', 'npc_line'} and content['waiting_texts'] == 1
    catalog = live.client.get(path(live, 'scenes'), headers=auth(live)).json()
    assert catalog['scenes'] == [{'id': 'scene/dock', 'title': 'Le quai', 'state': 'ready'}] and catalog['current'] is None

    launched = post(live, '/dock/launch')
    assert launched.status_code == 200, launched.text
    events = live.client.get(path(live, 'events') + '?limit=200', headers=auth(live, 'alice')).json()['items']
    narration = next(e for e in events if e['type'] == 'narration.published')
    assert narration['payload']['text'] == 'Le bac accoste dans la brume.'
    assert narration['payload']['prepared']['voice'] == {'element_id': 'prepared/dock-narration', 'index': 0}
    stage = live.client.get(path(live, 'scenes/stage'), headers=auth(live, 'alice')).json()
    assert stage['scene'] == {'id': 'scene/dock', 'title': 'Le quai'}
    assert stage['image']['url'] == 'scenes/files/dock-image/0' and stage['music']['license']['license'] == 'CC0'
    played = live.client.get(image_file, headers=auth(live, 'bob'))
    assert played.status_code == 200 and played.headers['content-type'] == 'image/png'
    # La voix enregistrée de la narration suit les consentements de la voix du MJ (VOX) : voix désactivée ici.
    assert live.client.get(narration_file, headers=auth(live, 'alice') | {'X-Voice-Consent': 'true'}).status_code == 409
    text = json.dumps(events) + json.dumps(stage)
    assert 'PROMPT_SECRET' not in text and 'LIGNE_PAS_ENCORE_JOUEE' not in text  # la réplique n'est pas encore jouée
    assert live.client.get(path(live, 'scenes/files/dock-line/0'), headers=auth(live, 'alice')).status_code == 404
    settled(table)  # le suivi d'usage suit la réponse au MJ (YVE-512)
    usage = [c for c in codex.calls if c[0] == 'POST' and c[1] == '/scenario-usage']
    assert usage and usage[0][3]['scenario_id'] == 'scenario/light' and 'scene/dock' in usage[0][3]['resource_ids']
    # Même opération rejouée : même reçu, rien de diffusé deux fois.
    body = {'operation_id': str(uuid4())}
    first = live.client.post(path(live, 'scenes/dock/launch'), headers=auth(live), json=body).json()
    assert live.client.post(path(live, 'scenes/dock/launch'), headers=auth(live), json=body).json() == first
    assert post(live, '/dock/launch', who='alice').status_code == 403


def test_the_gm_triggers_a_prepared_line_and_adds_live_content_reintegrated_in_the_codex(table):
    live, codex = table.live, table.codex
    assert post(live, '/play', {'element_id': 'prepared/dock-line'}).status_code == 404  # scène pas encore lancée
    assert post(live, '/dock/launch').status_code == 200
    played = post(live, '/play', {'element_id': 'prepared/dock-line'})
    assert played.status_code == 200, played.text
    events = live.client.get(path(live, 'events') + '?limit=200', headers=auth(live, 'alice')).json()['items']
    line = [e for e in events if e['type'] == 'narration.published'][-1]
    assert line['payload']['text'] == 'LIGNE_PAS_ENCORE_JOUEE' and line['payload']['speaker'] == 'Mara'
    assert post(live, '/play', {'element_id': 'prepared/dock-waiting-1'}).status_code == 404
    live_line = post(live, '/live', {'kind': 'npc_line', 'npc_id': 'npc/mara', 'text': 'Pas un pas de plus.'})
    assert live_line.status_code == 200 and live_line.json()['reintegrated'] == 'prepared/dock-npc_line-live'
    added = next(c for c in codex.calls if c[0] == 'POST' and c[1] == '/prepared')
    assert added[3] == {'owner_id': 'scene/dock', 'kind': 'npc_line', 'npc_id': 'npc/mara', 'text': {'fr': 'Pas un pas de plus.'},
                        'session_ref': 'session/' + live.session_id, 'author_kind': 'human_gm'}
    assert added[2]['campaign_ref'] == live.campaign.id


def test_off_script_alerts_the_gm_with_unused_elements_and_an_improvised_npc_is_marked(table):
    live, codex = table.live, table.codex
    assert post(live, '/off-script', {'off_script': True}, who='alice').status_code == 403
    flagged = post(live, '/off-script', {'off_script': True})
    assert flagged.status_code == 200, flagged.text
    assert flagged.json()['off_script']['active'] and flagged.json()['off_script']['return_delay_minutes'] == 15
    state = live.client.get(path(live, 'state'), headers=auth(live)).json()
    assert state['notes']['off_script'] is True
    suggestions = live.client.get(path(live, 'scenes/suggestions'), headers=auth(live)).json()
    assert suggestions['npc'][0]['name'] == 'Brom' and suggestions['scene'][0]['id'] == 'scene/cliff'
    assert live.client.get(path(live, 'scenes/suggestions'), headers=auth(live, 'alice')).status_code == 403
    improvised = post(live, '/improvise', {'type': 'npc', 'name': 'Le Passeur', 'description': 'Un vieil homme au chapeau.'})
    assert improvised.status_code == 200, improvised.text
    ident = improvised.json()['resource_id']
    assert ident.startswith('npc/le-passeur-')
    created = next(c for c in codex.calls if c[0] == 'POST' and c[1] == '/entities')[3]
    assert created['id'] == ident and created['name'] == {'fr': 'Le Passeur'} and created['visibility'] == 'gm'
    mark = next(c for c in codex.calls if c[0] == 'POST' and c[1] == '/improvisations')[3]
    assert mark == {'resource_id': ident, 'session_ref': 'session/' + live.session_id, 'author_kind': 'human_gm'}
    assert post(live, '/improvise', {'type': 'scene', 'name': 'La crique'}).status_code == 409  # aucune scène en cours
    # Le bouton du MJ (notes.update) ramène au scénario : le délai repart de zéro.
    version = live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
    back = live.client.patch(path(live, 'notes'), headers=auth(live), json={'operation_id': str(uuid4()),
                             'expected_version': version, 'notes': {'off_script': False}})
    assert back.status_code == 200
    assert live.client.get(path(live, 'scenes'), headers=auth(live)).json()['off_script']['active'] is False


def test_waiting_texts_of_a_real_session_are_never_repeated(table):
    live, scenes = table.live, table.scenes
    assert post(live, '/dock/launch').status_code == 200
    seen = []
    original = scenes.rooms.broadcast

    async def broadcast(room, event):
        if event.get('type') == 'waiting.text':
            seen.append(event['payload']['element_id'])
        return await original(room, event)

    async def scenario():
        context = {'universe_ref': 'codex:universe/aria', 'campaign_ref': live.campaign.id}
        for _ in range(2):  # deux tours du MJ IA dans la même session
            scenes.clock = VirtualClock(20)
            _, task = scenes.thinking(live.session_id, context, 'rid')
            await task
    scenes.rooms.broadcast = broadcast
    try:
        asyncio.run(scenario())
    finally:
        scenes.rooms.broadcast = original
    assert seen == ['prepared/dock-waiting-1', 'prepared/aria-waiting-1']


def test_an_ai_gm_turn_plays_waiting_texts_until_its_answer_arrives(bridge):
    """Tour réel de la file : les textes d'attente partent au début de la réflexion et s'arrêtent à la narration."""
    from rpg_table.scenes import Clock, Scenes
    from tests.test_agents import command

    class Fast(Clock):
        @staticmethod
        async def wait(stop, seconds):
            return await Clock.wait(stop, seconds / 40)  # 20 s de réflexion = 0,5 s

    class Codex:
        async def read(self, service, route, rid, *, params=None):
            assert service == 'codex' and route == '/api/v1/universes/aria/prepared' and params['kind'] == 'waiting_text'
            return {'items': [{'id': f'prepared/aria-waiting-{i}', 'owner_id': 'universe/aria', 'kind': 'waiting_text',
                               'status': 'ready', 'text': {'fr': f'Texte {i}'}} for i in range(9)]}
    b = bridge
    rooms = b.agents.rooms
    rooms.scenes = Scenes(rooms, clock=Fast)
    rooms.scenes.sources = Codex()
    shown = []
    original = rooms.broadcast

    async def broadcast(room, event):
        shown.append(event['type'])
        return await original(room, event)
    rooms.broadcast = broadcast
    turn = str(uuid4())

    async def stream(session, body, rid):
        yield frame(turn, 1, 'turn.started')
        await asyncio.sleep(.5)
        yield frame(turn, 2, 'narration', text='La porte cède.')
        yield frame(turn, 3, 'turn.completed')
    b.remote.stream = stream

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
    asyncio.run(run())
    answer = shown.index('agent.narration')
    assert shown.index('waiting.started') < shown.index('waiting.text') < answer
    assert 'waiting.text' not in shown[answer:] and 'waiting.stopped' in shown
    assert shown.count('waiting.text') >= 2


def test_the_ai_gm_uses_the_same_tools_through_mcp(table):
    """PS-11, PS-18 : le MJ IA (identité de service de gm-agents) lance la scène et signale le hors scénario par MCP."""
    from tests.test_gm_views_v12 import tool
    from tests.test_voice_private import gm_agents_token
    live, codex = table.live, table.codex
    live.tokens['ai'] = gm_agents_token(live)
    listed = tool(live, 'ai', 'get_prepared_scene', {'session_id': live.session_id, 'scene_id': 'scene/dock'})
    assert not listed.get('isError'), listed
    assert 'prepared/dock-line' in [e['id'] for e in listed['structuredContent']['elements']]
    launched = tool(live, 'ai', 'launch_prepared_scene', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                                                         'scene_id': 'scene/dock'})
    assert not launched.get('isError'), launched
    line = tool(live, 'ai', 'play_prepared_element', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                                                     'element_id': 'prepared/dock-line'})
    assert not line.get('isError'), line
    flagged = tool(live, 'ai', 'set_off_script', {'session_id': live.session_id, 'operation_id': str(uuid4()), 'off_script': True})
    assert not flagged.get('isError') and flagged['structuredContent']['off_script']['active']
    scenes = tool(live, 'ai', 'get_prepared_scenes', {'session_id': live.session_id})['structuredContent']
    assert scenes['current']['scene_id'] == 'scene/dock' and scenes['off_script']['due'] is False
    npc = tool(live, 'ai', 'improvise_element', {'session_id': live.session_id, 'operation_id': str(uuid4()), 'type': 'npc',
                                                'name': 'Le Passeur'})
    assert not npc.get('isError'), npc
    assert next(c for c in codex.calls if c[1] == '/improvisations')[3]['author_kind'] == 'ai_gm'
    assert tool(live, 'alice', 'get_prepared_scene', {'session_id': live.session_id, 'scene_id': 'scene/dock'})['isError']


# ---------------------------------------------------------------- revue : arrêts, latence du codex, codex en panne

def test_an_answer_during_the_codex_read_consumes_no_waiting_text():
    used, shown = set(), []

    async def scenario():
        stop = asyncio.Event()

        async def texts():
            stop.set()  # la réponse arrive pendant la lecture des textes
            return [{'id': 'prepared/a', 'text': 'Un instant.'}]

        async def emit(kind, payload):
            shown.append(kind)
        await Waiting(texts, lambda ident: used.add(ident) or True, emit, clock=VirtualClock(20), first=0).run(stop)
    asyncio.run(scenario())
    assert shown == ['waiting.started', 'waiting.stopped'] and not used


def test_a_slow_codex_still_shows_the_first_waiting_text_within_one_second():
    """Lecture du codex lente (0,5 s) : elle part dès le début de la réflexion, le premier texte reste sous 1 s."""
    from time import monotonic
    from rpg_table.scenes import Clock
    shown = []

    async def scenario():
        stop, start = asyncio.Event(), monotonic()

        async def texts():
            await asyncio.sleep(.5)
            return [{'id': 'prepared/a', 'text': 'La brume s’épaissit.'}]

        async def emit(kind, payload):
            shown.append((kind, monotonic() - start))
            if kind == 'waiting.text':
                stop.set()
        await Waiting(texts, lambda ident: True, emit, clock=Clock).run(stop)
    asyncio.run(scenario())
    first = next(at for kind, at in shown if kind == 'waiting.text')
    assert first <= 1.0


def test_the_ai_gm_playing_prepared_content_mid_turn_stops_the_waiting_texts(bridge):
    """Le MJ IA lance du contenu préparé pendant son tour : l'attente s'arrête là, pas à sa narration finale."""
    from rpg_table.actions import Operation
    from rpg_table.scenes import Clock, Scenes
    from tests.test_agents import command

    class Fast(Clock):
        @staticmethod
        async def wait(stop, seconds):
            return await Clock.wait(stop, seconds / 40)

    class Codex:
        async def read(self, service, route, rid, *, params=None):
            return {'items': [{'id': f'prepared/aria-waiting-{i}', 'owner_id': 'universe/aria', 'kind': 'waiting_text',
                               'status': 'ready', 'text': {'fr': f'Texte {i}'}} for i in range(9)]}
    b = bridge
    rooms = b.agents.rooms
    rooms.scenes = scenes = Scenes(rooms, clock=Fast)
    scenes.sources = Codex()
    shown = []
    original = rooms.broadcast

    async def broadcast(room, event):
        shown.append(event['type'])
        return await original(room, event)
    rooms.broadcast = broadcast
    turn = str(uuid4())
    ai = {'sub': 'service/gm-agents', 'scope': ['table:read', 'table:state', 'table:write'], 'token_use': 'service',
          'exp': 4102444800}

    async def stream(session, body, rid):
        yield frame(turn, 1, 'turn.started')
        await asyncio.sleep(.15)
        await scenes.publish(b.session, {'campaign_ref': b.campaign}, ai, 'scene.live', Operation(operation_id=uuid4()),
                             lambda data: [('narration.published', {'actor_sub': None, 'text': 'Le bac accoste.', 'lang': 'fr'})],
                             lambda data: data)
        await asyncio.sleep(.3)
        yield frame(turn, 2, 'narration', text='La porte cède.')
        yield frame(turn, 3, 'turn.completed')
    b.remote.stream = stream

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
    asyncio.run(run())
    played = shown.index('narration.published')
    assert 'waiting.text' in shown[:played] and 'waiting.text' not in shown[played:]
    assert shown.index('waiting.stopped') < shown.index('agent.narration')
    assert scenes.stops == {}


def test_a_codex_outage_never_blocks_the_scene_nor_the_off_script_state(table):
    live, codex = table.live, table.codex
    assert post(live, '/dock/launch').status_code == 200
    before = len([c for c in codex.calls if c[0] == 'GET'])
    context = {'universe_ref': 'codex:universe/aria', 'campaign_ref': live.campaign.id}

    async def thinking():
        table.scenes.clock = VirtualClock(20)
        _, task = table.scenes.thinking(live.session_id, context, 'rid')
        await task
    asyncio.run(thinking())
    assert len([c for c in codex.calls if c[0] == 'GET']) == before  # textes d'attente déjà en mémoire au lancement
    original = codex.__call__
    codex.__class__.__call__ = lambda self, request: httpx.Response(503, json={})
    try:
        table.scenes.decks.clear()
        assert post(live, '/off-script', {'off_script': True}).status_code == 200
        catalog = live.client.get(path(live, 'scenes'), headers=auth(live))
        assert catalog.status_code == 200 and catalog.json()['scenes'] == [] and catalog.json()['off_script']['active']
        relaunched = post(live, '/dock/launch')
        assert relaunched.status_code == 200, relaunched.text
    finally:
        codex.__class__.__call__ = original.__func__  # la méthode d'origine : FakeCodex.__call__ est déjà la panne
    assert original


def test_a_slow_codex_still_shows_the_launched_scene_within_one_second(table):
    """Démo de recette, étape arrivee-scene-preparee (YVE-323) : la scène lancée s'affiche en moins d'une seconde même si
    chaque lecture du codex prend 0,4 s ; seules celles dont l'affichage a besoin passent avant la diffusion, ensemble."""
    from datetime import datetime, timezone
    live, codex = table.live, table.codex

    async def slow(request):
        if request.method == 'GET' and '/media/' not in request.url.path:
            await asyncio.sleep(.4)
        return codex(request)
    table.scenes.sources.transport = httpx.MockTransport(slow)
    begin = datetime.now(timezone.utc)
    assert post(live, '/dock/launch').status_code == 200
    events = live.client.get(path(live, 'events') + '?limit=200', headers=auth(live, 'alice')).json()['items']
    shown = [e for e in events if e['type'] in ('narration.published', 'scene.stage')]
    assert {e['type'] for e in shown} == {'narration.published', 'scene.stage'}
    seconds = max((datetime.fromisoformat(e['created_at'].replace('Z', '+00:00')) - begin).total_seconds() for e in shown)
    assert seconds < 1.0, f'scène affichée en {seconds:.1f} s'
    stage = live.client.get(path(live, 'scenes/stage'), headers=auth(live, 'alice')).json()
    assert stage['scene'] == {'id': 'scene/dock', 'title': 'Le quai'}
    # Les textes d'attente de l'univers sont lus après la diffusion, toujours au lancement (mémoire pour le tour suivant).
    assert any(c[2].get('owner_id') == 'universe/aria' for c in codex.calls if c[1] == '/prepared')


def test_a_launch_over_one_second_says_which_step_was_slow(table):
    """Le lancement au-delà d'une seconde laisse un WARNING relevable par `journaux` : durée du hub, du codex, de l'écriture."""
    from rpg_table.logging_utils import JOURNAL
    live, codex = table.live, table.codex

    async def slow(request):
        if request.method == 'GET' and request.url.path.endswith('/prepared'):
            await asyncio.sleep(1.1)
        return codex(request)
    table.scenes.sources.transport = httpx.MockTransport(slow)
    assert post(live, '/dock/launch').status_code == 200
    slow_lines = [json.loads(text) for _, text in JOURNAL.lines if '"scene.launch_slow"' in text]
    assert slow_lines and slow_lines[-1]['level'] == 'WARNING' and slow_lines[-1]['codex_ms'] >= 1000
    assert slow_lines[-1]['authorize_ms'] < 1000 and slow_lines[-1]['publish_ms'] < 1000


def settled(table):
    """Attend les travaux lancés après la réponse au MJ (préchargement, suivi d'usage)."""
    async def wait():
        while table.scenes.background:
            await asyncio.gather(*table.scenes.background, return_exceptions=True)
    table.live.client.portal.call(wait)


def test_the_launch_answers_after_diffusion_without_waiting_for_files_or_usage(table):
    """Correction préprod YVE-512 : le MJ a sa réponse dès la diffusion ; le préchargement des fichiers et le suivi d'usage
    suivent, un échec n'y touche ni la scène ni la partie, et ils s'arrêtent proprement avec le service."""
    from time import monotonic
    from rpg_table.logging_utils import JOURNAL
    live, codex = table.live, table.codex
    held = []

    async def slow(request):
        if '/media/' in request.url.path or request.url.path.endswith('/scenario-usage') and request.method == 'POST':
            held.append(request.url.path)
            await asyncio.sleep(30)
        return codex(request)
    table.scenes.sources.transport = httpx.MockTransport(slow)
    begin = monotonic()
    assert post(live, '/dock/launch').status_code == 200
    assert monotonic() - begin < 5, 'le lancement attend encore le préchargement ou le suivi d’usage'
    stage = live.client.get(path(live, 'scenes/stage'), headers=auth(live, 'alice')).json()
    assert stage['scene'] == {'id': 'scene/dock', 'title': 'Le quai'}
    pending = tuple(table.scenes.background)
    assert pending and all(not task.done() for task in pending)
    live.client.portal.call(table.scenes.close)
    assert all(task.cancelled() for task in pending) and not table.scenes.background

    # Un échec inattendu du préchargement : journalisé, la scène et la partie continuent.
    async def broken(request):
        if '/media/' in request.url.path:
            raise RuntimeError('panne inattendue')
        return codex(request)
    table.scenes.sources.transport = httpx.MockTransport(broken)
    table.scenes.files.clear()
    assert post(live, '/dock/launch').status_code == 200
    settled(table)
    failed = [json.loads(text) for _, text in JOURNAL.lines if '"scene.background_failed"' in text]
    assert failed and failed[-1]['level'] == 'WARNING' and 'panne' not in failed[-1].get('message', '')
    assert live.client.get(path(live, 'scenes/stage'), headers=auth(live, 'alice')).json()['scene']['id'] == 'scene/dock'
    assert post(live, '/off-script', {'off_script': True}).status_code == 200


def test_prepared_loot_is_never_played_to_players_and_improvised_loot_goes_to_the_campaign_version(table):
    """Butin, lot 2 (BU-8, BU-9) : un butin préparé n'est jamais diffusé par la table (il passe par l'inventaire du
    groupe) ; le butin improvisé par le MJ ou le MJ IA est écrit dans la version de la campagne, sans doublon."""
    live, codex = table.live, table.codex
    codex.elements.append({'id': 'prepared/dock-loot', 'owner_id': 'scene/dock', 'kind': 'loot', 'key': 'encounter/ambush',
                           'text': None, 'data': {'title': {'fr': 'COFFRE_SECRET'}, 'coins': {'gp': 12}}, 'status': 'ready'})
    assert post(live, '/improvise-loot', {'title': 'Bourse'}).status_code == 409  # aucune scène en cours
    assert post(live, '/dock/launch').status_code == 200
    assert post(live, '/play', {'element_id': 'prepared/dock-loot'}).status_code == 404
    listed = live.client.get(path(live, 'scenes/dock'), headers=auth(live)).json()
    assert 'prepared/dock-loot' not in [item['id'] for item in listed['elements']]
    events = live.client.get(path(live, 'events') + '?limit=200', headers=auth(live, 'alice')).json()['items']
    assert 'COFFRE_SECRET' not in json.dumps(events) and 'dock-loot' not in json.dumps(events)

    body = {'operation_id': str(uuid4()), 'title': 'Bourse du noyé', 'discovery': 'Dans la vase',
            'items': [{'name': 'Fiole trouble', 'identified': False, 'properties': {'on_use': {'consumable': True}}},
                      {'ref': 'rules:equipment/rope-hempen', 'quantity': 2}],
            'coins': {'gp': 3}}
    assert live.client.post(path(live, 'scenes/improvise-loot'), headers=auth(live, 'alice'), json=body).status_code == 403
    first = live.client.post(path(live, 'scenes/improvise-loot'), headers=auth(live), json=body)
    assert first.status_code == 200, first.text
    written = [c for c in codex.calls if c[0] == 'POST' and c[1] == '/prepared']
    assert len(written) == 1 and written[0][2]['campaign_ref'] == live.campaign.id
    sent = written[0][3]
    assert sent['owner_id'] == 'scene/dock' and sent['kind'] == 'loot' and sent['author_kind'] == 'human_gm'
    assert sent['session_ref'] == 'session/' + live.session_id and sent['key'].startswith('live-')
    assert sent['data'] == {'title': {'fr': 'Bourse du noyé'}, 'discovery': {'fr': 'Dans la vase'}, 'coins': {'gp': 3},
                            'items': [{'name': {'fr': 'Fiole trouble'}, 'identified': False, 'quantity': 1, 'price': {},
                                       'properties': {'on_use': {'consumable': True}}},
                                      {'ref': 'rules:equipment/rope-hempen', 'quantity': 2, 'identified': True, 'price': {},
                                       'properties': {}}]}
    assert first.json()['element_id'] == 'prepared/dock-loot-live' and first.json()['scene_id'] == 'scene/dock'
    # Même opération renvoyée : même réponse, aucune deuxième écriture ; même identifiant, autre contenu : refusé.
    again = live.client.post(path(live, 'scenes/improvise-loot'), headers=auth(live), json=body)
    assert again.json() == first.json() and len([c for c in codex.calls if c[0] == 'POST' and c[1] == '/prepared']) == 1
    assert live.client.post(path(live, 'scenes/improvise-loot'), headers=auth(live),
                            json=body | {'title': 'Autre'}).status_code == 409
    events = live.client.get(path(live, 'events') + '?limit=200', headers=auth(live, 'alice')).json()['items']
    assert 'Bourse du noyé' not in json.dumps(events)  # rien n'est diffusé : le butin passe par l'inventaire du groupe
