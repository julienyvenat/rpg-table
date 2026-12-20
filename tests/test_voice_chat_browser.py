"""Chat vocal, lot 0 dans un vrai Chromium : deux joueurs à distance et la télé du salon s'entendent (CV-1, CV-2, CV-11).

Bundle construit, faux micro de Chromium (`--use-fake-device-for-media-stream`, un bip continu) ; l'API et la WebSocket
de la table sont scriptées comme dans test_modes_browser.py, et la signalisation y est relayée comme le fait la table
(une trame `voice.signal` à son seul destinataire). Les droits et l'adressage côté serveur sont couverts par
test_voice_chat.py ; ici, le son passe vraiment de navigateur à navigateur (WebRTC, DTLS-SRTP).
"""
import json
from time import monotonic
from uuid import uuid4

import pytest

from tests.test_modes_browser import ALICE, GM, SESSION, Table, server, state  # noqa: F401 (fixture)

sync_api = pytest.importorskip('playwright.sync_api')
BOB = 'user/bob'

# Chaque RTCPeerConnection et chaque micro ouvert par la page, pour lire leurs statistiques et leur état (le code de la
# table n'expose rien).
RECORD = """(() => {const Base = window.RTCPeerConnection; window.voicePcs = [];
window.RTCPeerConnection = class extends Base {constructor(...args) {super(...args); window.voicePcs.push(this);}};
const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices); window.voiceStreams = [];
navigator.mediaDevices.getUserMedia = async constraints => {const stream = await open(constraints); window.voiceStreams.push(stream); return stream;};})();"""
RELEASED = "window.voiceStreams.length > 0 && window.voiceStreams.every(s => s.getTracks().every(t => t.readyState === 'ended'))"
REFUSE = """navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('Permission denied', 'NotAllowedError'));"""
STATS = """async () => {const out = [];
for (const pc of window.voicePcs) {if (pc.connectionState === 'closed') continue;
  const row = {state: pc.connectionState, packets: 0, energy: 0, sent: 0, rtt: null, buffer: null};
  (await pc.getStats()).forEach(s => {
    // Lot 2 : une connexion joueur ↔ MJ reçoit deux pistes (publique, privée muette) ; on garde la plus parlante.
    if (s.type === 'inbound-rtp' && s.kind === 'audio' && (s.totalAudioEnergy || 0) >= row.energy) {row.packets = s.packetsReceived; row.energy = s.totalAudioEnergy || 0;
      row.buffer = s.jitterBufferEmittedCount ? s.jitterBufferDelay / s.jitterBufferEmittedCount : null;}
    if (s.type === 'outbound-rtp' && s.kind === 'audio') row.sent = s.packetsSent;
    if (s.type === 'candidate-pair' && s.nominated && s.state === 'succeeded') row.rtt = s.currentRoundTripTime;});
  out.push(row);}
return out;}"""


@pytest.fixture(scope='module')
def browser():
    with sync_api.sync_playwright() as p:
        try:
            instance = p.chromium.launch(headless=True, args=['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'])
        except Exception as error:  # Missing system libraries or browser download.
            pytest.skip(f'Chromium unavailable: {error}')
        yield instance
        instance.close()


class Pipe:
    """La WebSocket d'un écran, chaque trame qui en part ou y arrive notée dans le journal du relais."""

    def __init__(self, ws, who, log):
        self.ws, self.who, self.log = ws, who, log

    def send(self, raw):
        self.log.append((self.who, 'to', json.loads(raw)['type']))
        self.ws.send(raw)


class Relay:
    """La signalisation de la table, réduite à l'adressage : qui est entré, et chaque trame à son seul destinataire."""

    def __init__(self, capacity=8):
        self.peers, self.order, self.delivered, self.capacity, self.log = {}, [], [], capacity, []

    def listing(self):
        return [{'peer_id': ident, 'kind': self.peers[ident][1], 'subject': self.peers[ident][2]} for ident in self.order]

    def attach(self, screen, kind, subject):
        def socket(raw_ws):
            ws = Pipe(raw_ws, subject or kind, self.log)

            def message(raw):
                command = json.loads(raw)
                if command['type'] != 'ping':
                    self.log.append((ws.who, 'from', command['type']))
                reply = {'v': 1, 'request_id': command['request_id']}
                if command['type'] == 'resume':
                    ws.send(json.dumps(reply | {'type': 'session.ready', 'payload': {'role': screen.role}}))
                    ws.send(json.dumps({'v': 1, 'type': 'state.snapshot', 'payload': screen.snapshot}))
                elif command['type'] == 'voice.join' and len(self.peers) >= self.capacity:
                    ws.send(json.dumps(reply | {'type': 'error', 'payload': {'error': {'code': 'voice_full', 'message': 'State changed', 'details': []}}}))
                elif command['type'] == 'voice.join':
                    ident = str(uuid4())
                    self.peers[ident] = (ws, kind, subject)
                    self.order.append(ident)
                    ws.send(json.dumps({'v': 1, 'type': 'voice.joined', 'payload': {'peer_id': ident, 'ice_servers': [], 'peers': self.listing()}}))
                    ws.send(json.dumps(reply | {'type': 'ack', 'payload': {'peer_id': ident}}))
                    for other, *_ in self.peers.values():
                        other.send(json.dumps({'v': 1, 'type': 'voice.peers', 'payload': {'peers': self.listing()}}))
                elif command['type'] == 'voice.leave':
                    ident = next(i for i, value in self.peers.items() if value[0] is ws)
                    del self.peers[ident]
                    self.order.remove(ident)
                    ws.send(json.dumps(reply | {'type': 'ack', 'payload': {}}))
                    for other, *_ in self.peers.values():
                        other.send(json.dumps({'v': 1, 'type': 'voice.peers', 'payload': {'peers': self.listing()}}))
                elif command['type'] == 'voice.signal':
                    sender = next(i for i, value in self.peers.items() if value[0] is ws)
                    body = command['payload']
                    target = self.peers[body['to']][0]
                    self.delivered.append((sender, body['to'], body['kind']))
                    target.send(json.dumps({'v': 1, 'type': 'voice.signal', 'payload': {'from': sender, **{k: v for k, v in body.items() if k != 'to'}}}))
            raw_ws.on_message(message)
        screen.page.route_web_socket('**/ws', socket)


def open_screen(browser, server, relay, who, *, tv=False, gm=False, refuse=False, **context_overrides):
    wide = tv or gm
    context = browser.new_context(viewport={'width': 1280, 'height': 720} if wide else {'width': 390, 'height': 844}, permissions=['microphone'])
    context.add_init_script(RECORD + (REFUSE if refuse else ''))
    page = context.new_page()
    role = 'gm' if gm else 'player'
    screen = Table(page, role, GM if tv else who, state('exploration', gm=gm), **({'tv': True} if tv else {}), **context_overrides)
    screen.role, screen.snapshot = role, state('exploration', gm=gm)
    relay.attach(screen, 'tv' if tv else role, None if tv else who)
    page.goto(f'{server}/sessions/{SESSION}' + ('/tv' if tv else ''))
    page.get_by_role('button', name='Activer le micro et le son du salon' if tv else 'Rejoindre le chat vocal').click()
    return screen


def heard(page, count, timeout=20):
    """Attend `count` connexions établies dont le son arrive (paquets et énergie reçus) ; leurs statistiques."""
    deadline = monotonic() + timeout
    while True:
        rows = page.evaluate(STATS)
        if len([r for r in rows if r['state'] == 'connected' and r['packets'] > 20 and r['energy'] > 0]) >= count:
            return rows
        assert monotonic() < deadline, rows
        page.wait_for_timeout(250)


def test_two_remote_players_and_the_room_tv_hear_each_other(browser, server):
    relay = Relay()
    alice = open_screen(browser, server, relay, ALICE)
    bob = open_screen(browser, server, relay, BOB)
    tv = open_screen(browser, server, relay, None, tv=True)
    for screen in (alice, bob, tv):
        rows = heard(screen.page, 2)
        connected = [r for r in rows if r['state'] == 'connected']
        assert len(connected) == 2 and all(r['sent'] > 0 for r in connected), rows
        # Délai : aller-retour réseau et tampon de gigue du navigateur, bien sous les 300 ms en local.
        assert all((r['rtt'] or 0) + (r['buffer'] or 0) < .3 for r in connected), rows
        screen.page.locator('.voice-chat small', has_text='Chat vocal : 3 participants').wait_for()
        assert screen.page.locator('audio[data-voice-peer]').count() == 2
        assert screen.errors == []
    # Chaque trame est allée à un participant du chat vocal, jamais à son auteur.
    assert relay.delivered and all(sender != to and to in relay.peers for sender, to, _ in relay.delivered)
    # Quitter : la connexion se ferme, le micro est rendu (son voyant s'éteint).
    alice.page.get_by_role('button', name='Quitter le chat vocal').click()
    assert alice.page.evaluate("window.voicePcs.every(pc => pc.connectionState === 'closed')")
    assert alice.page.evaluate(RELEASED)
    assert alice.page.locator('audio[data-voice-peer]').count() == 0
    for screen in (alice, bob, tv):
        screen.page.context.close()


def test_refused_microphone_still_hears_the_table_and_the_game_goes_on(browser, server):
    relay = Relay()
    alice = open_screen(browser, server, relay, ALICE)
    bob = open_screen(browser, server, relay, BOB, refuse=True)
    bob.page.locator('.voice-chat small', has_text='Micro refusé : vous entendez la table').wait_for()
    rows = heard(bob.page, 1)
    assert [r['sent'] for r in rows if r['state'] == 'connected'] == [0]  # Bob écoute sans rien envoyer
    alice.page.wait_for_function("window.voicePcs.some(pc => pc.connectionState === 'connected')", timeout=20000)
    alice.page.wait_for_timeout(1000)
    assert all(r['packets'] == 0 for r in alice.page.evaluate(STATS))  # rien ne vient d'un micro refusé
    # La partie continue : l'écran de Bob reste en direct, sans erreur de partie.
    assert bob.page.locator('.connection.live').is_visible() and bob.errors == []
    for screen in (alice, bob):
        screen.page.context.close()


def test_full_voice_chat_gives_the_microphone_back_and_the_game_goes_on(browser, server):
    """Neuvième écran (ici, le deuxième d'un chat vocal limité à un) : message clair, micro rendu, partie en direct."""
    relay = Relay(capacity=1)
    alice = open_screen(browser, server, relay, ALICE)
    alice.page.locator('.voice-chat small', has_text='Chat vocal : vous êtes seul').wait_for()
    bob = open_screen(browser, server, relay, BOB)
    bob.page.locator('.voice-chat small', has_text='Chat vocal complet (8 participants)').wait_for()
    assert bob.page.evaluate(RELEASED)
    assert bob.page.locator('.connection.live').is_visible() and bob.errors == []
    for screen in (alice, bob):
        screen.page.context.close()
