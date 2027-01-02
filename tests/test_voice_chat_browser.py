"""Chat vocal, lots 0 et 4 dans un vrai Chromium : deux joueurs à distance et la télé du salon s'entendent (CV-1, CV-2,
CV-11) ; connexion trop faible ou coupée, l'audio se coupe proprement et le joueur continue à l'écrit (CV-13).

Bundle construit, faux micro de Chromium (`--use-fake-device-for-media-stream`, un bip continu) ; l'API et la WebSocket
de la table sont scriptées comme dans test_modes_browser.py, et la signalisation y est relayée comme le fait la table
(une trame `voice.signal` à son seul destinataire). Les droits et l'adressage côté serveur sont couverts par
test_voice_chat.py ; ici, le son passe vraiment de navigateur à navigateur (WebRTC, DTLS-SRTP).
"""
import json
from time import monotonic
from uuid import uuid4

import pytest

from tests.test_modes_browser import open_tool, ALICE, GM, SESSION, Table, assert_live, server, state  # noqa: F401 (fixture)

sync_api = pytest.importorskip('playwright.sync_api')
BOB = 'user/bob'

# Chaque RTCPeerConnection et chaque micro ouvert par la page, pour lire leurs statistiques et leur état (le code de la
# table n'expose rien).
RECORD = """(() => {const Base = window.RTCPeerConnection; window.voicePcs = [];
window.RTCPeerConnection = class extends Base {constructor(...args) {super(...args); window.voicePcs.push(this);}};
const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices); window.voiceStreams = [];
navigator.mediaDevices.getUserMedia = async constraints => {const stream = await open(constraints); window.voiceStreams.push(stream); return stream;};})();"""
RELEASED = "window.voiceStreams.length > 0 && window.voiceStreams.every(s => s.getTracks().every(t => t.readyState === 'ended'))"
# Statistiques simulées : par défaut celles du navigateur ; `window.voiceFake = {loss: 0.4}` fait perdre 40 % des paquets,
# `{rtt: 1.5}` allonge l'aller-retour, `{jitter: .3}` la gigue ; `{state: 'disconnected'|'failed'}` coupe l'ICE.
FAKE = """(() => {const real = RTCPeerConnection.prototype.getStats; const count = new WeakMap();
RTCPeerConnection.prototype.getStats = async function(...args) {const fake = window.voiceFake; const report = await real.apply(this, args);
  if (!fake || fake.loss === undefined && fake.rtt === undefined && fake.jitter === undefined) return report;
  const n = (count.get(this) || {received: 0, lost: 0}); n.received += fake.loss === 1 ? 0 : 50; n.lost += Math.round(50 * (fake.loss || 0)); count.set(this, n);
  const rows = [{type: 'inbound-rtp', kind: 'audio', packetsReceived: n.received, packetsLost: n.lost, jitter: fake.jitter || 0},
    {type: 'candidate-pair', nominated: true, state: 'succeeded', currentRoundTripTime: fake.rtt || .01}];
  return {forEach: callback => rows.forEach(callback)};};})();"""
CUT = """state => {for (const pc of window.voicePcs) {Object.defineProperty(pc, 'connectionState', {value: state, configurable: true});
  pc.dispatchEvent(new Event('connectionstatechange'));}}"""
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
            instance = p.chromium.launch(headless=True, args=['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream', '--autoplay-policy=no-user-gesture-required'])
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
        self.peers, self.order, self.delivered, self.capacity, self.log, self.muted = {}, [], [], capacity, [], set()
        self.quality, self.reported = {}, []

    def announce(self):
        for other, *_ in self.peers.values():
            other.send(json.dumps({'v': 1, 'type': 'voice.peers', 'payload': {'peers': self.listing()}}))

    def listing(self):
        return [{'peer_id': ident, 'kind': self.peers[ident][1], 'subject': self.peers[ident][2], 'quality': self.quality.get(ident, 'ok'),
                 'muted': self.peers[ident][2] in self.muted} for ident in self.order]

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
                    self.announce()
                elif command['type'] == 'voice.quality':
                    ident = next(i for i, value in self.peers.items() if value[0] is ws)
                    self.quality[ident] = command['payload']['state']
                    self.reported.append((ident, command['payload']['state']))
                    ws.send(json.dumps(reply | {'type': 'ack', 'payload': {}}))
                    self.announce()
                elif command['type'] == 'voice.leave':
                    ident = next((i for i, value in self.peers.items() if value[0] is ws), None)
                    self.peers.pop(ident, None), self.quality.pop(ident, None)
                    self.order = [i for i in self.order if i != ident]
                    ws.send(json.dumps(reply | {'type': 'ack', 'payload': {}}))
                    self.announce()
                elif command['type'] == 'voice.mute':
                    # Comme la table : seul le MJ coupe un joueur ; tenu par compte, annoncé à tous.
                    target = self.peers[command['payload']['peer_id']]
                    if kind == 'gm' and target[1] == 'player':
                        (self.muted.add if command['payload']['muted'] else self.muted.discard)(target[2])
                        ws.send(json.dumps(reply | {'type': 'ack', 'payload': {}}))
                        self.announce()
                elif command['type'] == 'voice.signal':
                    sender = next(i for i, value in self.peers.items() if value[0] is ws)
                    body = command['payload']
                    target = self.peers[body['to']][0]
                    self.delivered.append((sender, body['to'], body['kind']))
                    target.send(json.dumps({'v': 1, 'type': 'voice.signal', 'payload': {'from': sender, **{k: v for k, v in body.items() if k != 'to'}}}))
                elif command['type'] != 'ping':
                    screen.sent.append(command)
            raw_ws.on_message(message)
        screen.page.route_web_socket('**/ws', socket)


def open_screen(browser, server, relay, who, *, tv=False, gm=False, refuse=False, lang='fr', **context_overrides):
    wide = tv or gm
    context = browser.new_context(viewport={'width': 1280, 'height': 720} if wide else {'width': 390, 'height': 844}, permissions=['microphone'])
    context.add_init_script(RECORD + FAKE + (REFUSE if refuse else ''))
    page = context.new_page()
    role = 'gm' if gm else 'player'
    screen = Table(page, role, GM if tv else who, state('exploration', gm=gm), **({'tv': True} if tv else {}), **context_overrides)
    screen.role, screen.snapshot = role, state('exploration', gm=gm)
    relay.attach(screen, 'tv' if tv else role, None if tv else who)
    page.goto(f'{server}/sessions/{SESSION}' + ('/tv' if tv else '') + ('?lang=en' if lang == 'en' else ''))
    names = ('Turn on the room microphone and sound', 'Join voice chat') if lang == 'en' else ('Activer le micro et le son du salon', 'Rejoindre le chat vocal')
    if not (tv or gm):  # YVE-552 : sur le téléphone du joueur, le chat vocal est une entrée de ☰
        page.get_by_role('button', name='Menu', exact=True).click()
        page.get_by_role('button', name='Chat vocal').click()
    if gm:  # YVE-554 : côté MJ aussi, le chat vocal est une entrée de ☰ Outils (l'écran reste ouvert)
        open_tool(page, 'Chat vocal')
    page.get_by_role('button', name=names[0] if tv else names[1]).click()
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
    assert assert_live(bob.page) and bob.errors == []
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
    assert assert_live(bob.page) and bob.errors == []
    for screen in (alice, bob):
        screen.page.context.close()


def voice_screen(page):
    page.get_by_role('button', name='Menu', exact=True).click()
    page.get_by_role('button', name='Chat vocal').click()


def settled_in_writing(screen, case):
    """Audio coupé proprement, message guidé, saisie écrite au premier plan, reconnexion proposée ; la partie continue."""
    page = screen.page
    page.locator(f'.voice-fallback [data-case="{case}"]').wait_for(timeout=20000)
    assert page.locator('audio[data-voice-peer]').count() == 0  # plus aucune connexion
    assert page.evaluate("window.voicePcs.every(pc => pc.signalingState === 'closed')")  # (connectionState est simulé ici)
    assert page.evaluate(RELEASED)  # le micro est rendu : son voyant s'éteint
    focused = page.evaluate("document.activeElement && document.activeElement.hasAttribute('data-written-input')")
    assert focused, ('la saisie écrite doit avoir le focus', page.evaluate("[document.activeElement.outerHTML.slice(0, 200), document.querySelectorAll('[data-written-input]').length, document.querySelectorAll('textarea').length]"))
    # La saisie n'est pas masquée par le message.
    assert page.evaluate("""() => {const box = document.querySelector('[data-written-input]').getBoundingClientRect();
        return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2).hasAttribute('data-written-input');}""")
    assert page.get_by_role('button', name='Reconnecter le chat vocal').is_visible()
    assert screen.errors == []
    # Le joueur écrit : rien ne bloque.
    page.locator('[data-written-input]').fill('Je continue par écrit.')
    page.locator('.composer button.primary').click()
    assert screen.command('chat.send')['payload']['text'] == 'Je continue par écrit.'


def test_weak_connection_cuts_the_audio_and_the_player_goes_on_in_writing_then_reconnects(browser, server):
    """CV-13 : perte de paquets élevée, de façon durable → repli à l'écrit ; les autres voient l'état ; reconnexion manuelle."""
    relay = Relay()
    alice = open_screen(browser, server, relay, ALICE)
    bob = open_screen(browser, server, relay, BOB)
    tv = open_screen(browser, server, relay, None, tv=True)
    for screen in (alice, bob, tv):
        heard(screen.page, 2)
    # Une mesure mauvaise isolée ne coupe rien (hystérésis) : le son continue.
    alice.page.evaluate('window.voiceFake = {loss: .5}')
    alice.page.wait_for_timeout(2500)
    alice.page.evaluate('window.voiceFake = null')
    alice.page.wait_for_timeout(6500)
    assert alice.page.locator('.voice-fallback').count() == 0 and relay.reported == []
    # Dégradation durable : Alice coupe son audio et passe à l'écrit.
    alice.page.evaluate('window.voiceFake = {loss: .5}')
    settled_in_writing(alice, 'voice_weak')
    assert 'trop faible pour la voix' in alice.page.locator('.voice-fallback').inner_text()
    assert [state for _, state in relay.reported] == ['weak']
    # Les autres voient l'état de ce joueur et ferment la connexion vers lui ; le reste du chat vocal continue (Bob ↔ télé).
    for screen in (bob, tv):
        screen.page.locator('.voice-chat small', has_text='connexion trop faible').wait_for(timeout=10000)
        screen.page.wait_for_function("window.voicePcs.filter(pc => pc.connectionState !== 'closed').length === 1")
        assert screen.errors == [] and (screen is tv or assert_live(screen.page))
    heard(bob.page, 1)
    # Reconnexion manuelle : micro redemandé, nouvelle connexion, plus de message.
    alice.page.evaluate('window.voiceFake = null')
    alice.page.get_by_role('button', name='Reconnecter le chat vocal').click()
    voice_screen(alice.page)  # repliée à l'écrit, Alice est sur le récit : le chat vocal est dans ☰
    alice.page.locator('.voice-chat small', has_text='Chat vocal : 3 participants').wait_for(timeout=10000)
    heard(alice.page, 2)
    assert alice.page.locator('.voice-fallback').count() == 0
    for screen in (alice, bob, tv):
        screen.page.context.close()


def test_a_cut_ice_connection_falls_back_to_writing_in_english(browser, server):
    """CV-13 : ICE coupé (« disconnected » qui dure) → même repli, message en anglais ; une coupure brève se rétablit seule."""
    relay = Relay()
    alice = open_screen(browser, server, relay, ALICE, lang='en')
    bob = open_screen(browser, server, relay, BOB)
    heard(alice.page, 1)
    # Coupure brève : l'ICE revient avant 5 s, rien ne change.
    alice.page.evaluate(CUT, 'disconnected')
    alice.page.wait_for_timeout(2500)
    alice.page.evaluate(CUT, 'connected')
    alice.page.wait_for_timeout(5000)
    assert alice.page.locator('.voice-fallback').count() == 0
    # Coupure qui dure.
    alice.page.evaluate(CUT, 'disconnected')
    alice.page.locator('.voice-fallback [data-case="voice_lost"]').wait_for(timeout=20000)
    assert 'The connection dropped' in alice.page.locator('.voice-fallback').inner_text()
    assert alice.page.get_by_role('button', name='Reconnect voice chat').is_visible()
    assert alice.page.evaluate(RELEASED) and alice.page.locator('audio[data-voice-peer]').count() == 0
    assert [state for _, state in relay.reported] == ['lost']
    assert alice.page.evaluate("document.activeElement.hasAttribute('data-written-input')")
    bob.page.locator('.voice-chat small', has_text='connexion trop faible').wait_for(timeout=10000)
    assert assert_live(bob.page) and alice.errors == [] and bob.errors == []
    for screen in (alice, bob):
        screen.page.context.close()


def test_failed_ice_falls_back_at_once(browser, server):
    relay = Relay()
    alice = open_screen(browser, server, relay, ALICE)
    bob = open_screen(browser, server, relay, BOB)
    heard(alice.page, 1)
    alice.page.evaluate(CUT, 'failed')
    settled_in_writing(alice, 'voice_lost')
    for screen in (alice, bob):
        screen.page.context.close()


def test_high_round_trip_and_jitter_count_as_weak(browser, server):
    relay = Relay()
    alice = open_screen(browser, server, relay, ALICE)
    bob = open_screen(browser, server, relay, BOB)
    heard(alice.page, 1)
    # Aller-retour trop haut, de façon durable : repli de Bob ; Alice le voit.
    bob.page.evaluate('window.voiceFake = {rtt: 1.5}')
    bob.page.locator('.voice-fallback [data-case="voice_weak"]').wait_for(timeout=20000)
    assert bob.page.evaluate(RELEASED)
    alice.page.locator('.voice-chat small', has_text='connexion trop faible').wait_for(timeout=10000)
    for screen in (alice, bob):
        screen.page.context.close()


# Piste publique seulement (première transceiver) : la piste privée joueur ↔ MJ (lot 2) reste ouverte et muette hors échange.
SENDERS = "window.voicePcs.filter(pc => pc.connectionState !== 'closed').map(pc => { const s = pc.getTransceivers()[0].sender; return s.track ? s.track.readyState : null })"


def packets_sent(page):
    return sum(r['sent'] for r in page.evaluate(STATS))


def settled(page, count=2):
    """Les connexions sont établies et le son passe ; rend la page pour enchaîner."""
    heard(page, count)
    return page


def test_muting_the_microphone_stops_sending_and_unmuting_resumes(browser, server):
    """CV-3 : un geste coupe le micro ; plus aucune piste n'est envoyée (aucun paquet), et un geste le rend."""
    relay = Relay()
    alice, bob = open_screen(browser, server, relay, ALICE), open_screen(browser, server, relay, BOB)
    settled(alice.page, 1), settled(bob.page, 1)
    assert alice.page.evaluate(SENDERS) == ['live']
    alice.page.get_by_role('button', name='Couper mon micro').click()
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'[null]\'')
    before = (packets_sent(alice.page), sum(r['packets'] for r in bob.page.evaluate(STATS)))
    alice.page.wait_for_timeout(1200)
    assert (packets_sent(alice.page), sum(r['packets'] for r in bob.page.evaluate(STATS)))[0] - before[0] <= 2  # rien ne part
    assert sum(r['packets'] for r in bob.page.evaluate(STATS)) - before[1] <= 5  # et Bob ne reçoit plus rien de neuf
    assert alice.page.locator('.voice-dock [aria-pressed=true]').count() == 1
    alice.page.get_by_role('button', name='Réactiver mon micro').click()
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'["live"]\'')
    deadline = monotonic() + 10
    while packets_sent(alice.page) - before[0] < 20:
        assert monotonic() < deadline
        alice.page.wait_for_timeout(200)
    assert alice.errors == [] and bob.errors == []

def test_push_to_talk_by_key_and_by_touch_at_390_px(browser, server):
    """CV-6 : « appuyer pour parler » ; la piste ne part que tant que la touche ou le bouton est tenu (clavier, tactile 390 px)."""
    relay = Relay()
    alice, bob = open_screen(browser, server, relay, ALICE), open_screen(browser, server, relay, BOB)
    settled(alice.page, 1)
    assert alice.page.viewport_size['width'] == 390
    alice.page.get_by_role('button', name='Réglages du chat vocal').click()
    alice.page.get_by_label('Appuyer pour parler').check()
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'[null]\'')
    assert alice.page.evaluate("JSON.parse(localStorage.getItem('rpg-table.voice.push-to-talk'))") is True
    # Clavier : V tenu.
    alice.page.locator('body').click(position={'x': 5, 'y': 400})
    alice.page.keyboard.down('v')
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'["live"]\'')
    alice.page.keyboard.up('v')
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'[null]\'')
    # Tactile : le bouton tenu, au doigt (événements tactiles), à 390 px sans débordement.
    hold = alice.page.get_by_role('button', name='Maintenir pour parler (touche V)')
    box = hold.bounding_box()
    assert box['height'] >= 44 and box['x'] >= 0 and box['x'] + box['width'] <= 390, box
    finger = {'x': box['x'] + box['width'] / 2, 'y': box['y'] + box['height'] / 2}
    cdp = alice.page.context.new_cdp_session(alice.page)
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [finger]})
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'["live"]\'')
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'[null]\'')
    # Rien n'a été envoyé hors des deux prises de parole : le réglage se retire d'un geste.
    alice.page.get_by_label('Appuyer pour parler').uncheck()
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'["live"]\'')
    assert alice.errors == [] and bob.errors == []

def test_who_speaks_is_shown_and_the_volume_per_person_is_kept_on_this_device(browser, server):
    """CV-7, CV-4 : indicateur de parole par détection de niveau ; volume par personne, enregistré localement seulement."""
    relay = Relay()
    alice, bob = open_screen(browser, server, relay, ALICE), open_screen(browser, server, relay, BOB)
    settled(alice.page, 1), settled(bob.page, 1)
    bob.page.get_by_role('button', name='Réglages du chat vocal').click()
    row = bob.page.locator('.voice-panel li', has_text='Lyra')
    bob.page.locator('.voice-panel li[data-speaking=true]', has_text='Lyra').wait_for(timeout=10000)  # le bip du faux micro d'Alice
    bob.page.locator('.voice-panel li[data-speaking=true]', has_text='Vous').wait_for(timeout=10000)  # le faux micro bipe par intervalles
    # Volume : le curseur de Lyra règle son flux chez Bob, et rien d'autre ; enregistré dans cet appareil.
    row.get_by_label('Volume de Lyra').fill('30')
    assert bob.page.evaluate("document.querySelector('audio[data-voice-peer]').volume") == pytest.approx(.3)
    assert bob.page.evaluate("JSON.parse(localStorage.getItem('rpg-table.voice.volumes'))") == {ALICE: .3}
    assert alice.page.evaluate("localStorage.getItem('rpg-table.voice.volumes')") is None
    assert all(f['payload'].get('volume') is None for f in bob.sent) and relay.delivered
    # Alice coupe son micro : l'indicateur s'éteint chez Bob.
    alice.page.get_by_role('button', name='Couper mon micro').click()
    bob.page.wait_for_function("![...document.querySelectorAll('.voice-panel li[data-speaking=true]')].some(li => li.textContent.includes('Lyra'))", timeout=5000)
    # Alice se réécoute elle-même : sa propre ligne n'a pas de curseur.
    alice.page.get_by_role('button', name='Réglages du chat vocal').click()
    assert alice.page.locator('.voice-panel li', has_text='Vous').locator('input[type=range]').count() == 0
    for screen in (alice, bob):
        screen.page.context.close()


def test_the_music_ducks_when_a_player_speaks_and_comes_back(browser, server):
    """CV-5 : comme PA-7, la musique de cet appareil baisse quand un joueur parle, puis remonte quand il se tait."""
    relay = Relay()
    alice, bob = open_screen(browser, server, relay, ALICE), open_screen(browser, server, relay, BOB)
    bob.page.evaluate('window.rpgAmbiance.enable(true)')
    settled(alice.page, 1), settled(bob.page, 1)
    bob.page.wait_for_function('window.rpgAmbiance.probe().ducking.voices >= 1', timeout=10000)
    bob.page.wait_for_function('window.rpgAmbiance.probe().gains.duck < 0.27', timeout=3000)  # DUCK_GAIN 0,25
    # Tout le monde se tait : la musique remonte.
    for screen in (alice, bob):
        screen.page.get_by_role('button', name='Couper mon micro').click()
    bob.page.wait_for_function('window.rpgAmbiance.probe().ducking.voices === 0', timeout=5000)
    bob.page.wait_for_function('window.rpgAmbiance.probe().gains.duck > 0.9', timeout=5000)
    for screen in (alice, bob):
        screen.page.context.close()


def test_the_gm_mutes_a_player_who_sees_it_and_cannot_reopen_the_microphone(browser, server):
    """CV-3 : le MJ coupe Alice ; elle le voit, ne peut pas se réactiver, plus rien ne part ni ne s'entend, jusqu'à ce que le MJ lève."""
    relay = Relay()
    alice = open_screen(browser, server, relay, ALICE)
    gm = open_screen(browser, server, relay, GM, gm=True)
    bob = open_screen(browser, server, relay, BOB)
    settled(alice.page, 2), settled(bob.page, 2)
    gm.page.get_by_role('button', name='Réglages du chat vocal').click()
    assert bob.page.get_by_role('button', name='Réglages du chat vocal').count() == 1
    bob.page.get_by_role('button', name='Réglages du chat vocal').click()
    assert bob.page.get_by_role('button', name='Couper le micro de Lyra').count() == 0  # un joueur ne coupe personne
    gm.page.get_by_role('button', name='Couper le micro de Lyra').click()
    alice.page.get_by_role('button', name='Le MJ a coupé votre micro').wait_for()
    assert alice.page.get_by_role('button', name='Le MJ a coupé votre micro').is_disabled()
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'[null,null]\'')
    # Bob ne l'entend plus chez lui (son flux est coupé), et le voit.
    bob.page.wait_for_function("[...document.querySelectorAll('audio[data-voice-peer]')].filter(a => a.muted).length === 1")
    bob.page.locator('.voice-panel li[data-muted=true]', has_text='micro coupé par le MJ').wait_for()
    # Elle ne peut pas contourner : ni la touche, ni le réglage « appuyer pour parler ».
    alice.page.get_by_role('button', name='Réglages du chat vocal').click()
    alice.page.get_by_label('Appuyer pour parler').check()
    alice.page.keyboard.down('v')
    alice.page.wait_for_timeout(500)
    assert alice.page.evaluate(SENDERS) == [None, None]
    alice.page.keyboard.up('v')
    gm.page.get_by_role('button', name='Rendre la parole à Lyra').click()
    alice.page.wait_for_function("!document.querySelector('.voice-dock [aria-label=\"Le MJ a coupé votre micro\"]')")
    alice.page.get_by_label('Appuyer pour parler').uncheck()
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'["live","live"]\'')
    bob.page.wait_for_function("[...document.querySelectorAll('audio[data-voice-peer]')].every(a => !a.muted)")
    assert alice.errors == [] and bob.errors == [] and gm.errors == []
    for screen in (alice, bob, gm):
        screen.page.context.close()


def test_during_a_call_a_pill_above_the_field_cuts_the_microphone(browser, server):
    """YVE-552 : le chat vocal est dans ☰ ; pendant l'appel, une pastille ◉ flotte au-dessus du champ pour couper son micro."""
    relay = Relay()
    alice, bob = open_screen(browser, server, relay, ALICE), open_screen(browser, server, relay, BOB)
    settled(alice.page, 1), settled(bob.page, 1)
    alice.page.get_by_role('button', name='Retour au récit').click()  # l'appel continue quand on change d'écran
    pill = alice.page.locator('.composer .voice-pill')
    pill.wait_for()
    assert pill.inner_text() == '◉' and pill.get_attribute('aria-pressed') == 'false'
    assert alice.page.evaluate(SENDERS) == ['live']
    pill.click()
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'[null]\'')
    assert pill.get_attribute('aria-pressed') == 'true'
    alice.page.get_by_role('button', name='Réactiver mon micro').click()
    alice.page.wait_for_function(f'JSON.stringify({SENDERS}) === \'["live"]\'')
    assert alice.page.locator('.composer .voice-pill').get_attribute('aria-pressed') == 'false'
    # Raccrocher retire la pastille.
    alice.page.get_by_role('button', name='Menu', exact=True).click()
    alice.page.get_by_role('button', name='Chat vocal').click()
    alice.page.get_by_role('button', name='Quitter le chat vocal').click()
    alice.page.get_by_role('button', name='Retour au récit').click()
    assert alice.page.locator('.voice-pill').count() == 0
    assert alice.errors == [] and bob.errors == []
