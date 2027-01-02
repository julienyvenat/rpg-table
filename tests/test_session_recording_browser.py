"""Saisie vocale, lot 5 (SV-12, SV-13), écrans : le MJ propose, le joueur répond sur son téléphone (390 px), tout le monde
voit que la séance est enregistrée, et le micro du chat vocal part par morceaux d'une minute tant qu'elle l'est. Contre la
table scriptée de test_modes_browser ; l'accord de tous, le refus et le relais sont vérifiés dans test_session_recording.py."""
import base64
import json

import pytest

from tests.test_modes_browser import open_tool, ALICE, SESSION, Table, browser, open_entry, server, state, touch_targets_ok  # noqa: F401

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect  # noqa: E402

# Un vrai micro de navigateur, sans périphérique : une piste audio d'un oscillateur.
MIC = '''(() => {
  if (!navigator.mediaDevices) Object.defineProperty(navigator, 'mediaDevices', {value: {}, configurable: true});
  navigator.mediaDevices.getUserMedia = async () => {
    const audio = new AudioContext(), tone = audio.createOscillator(), out = audio.createMediaStreamDestination();
    tone.connect(out); tone.start();
    return out.stream;
  };
})()'''


class Recording:
    """Les routes de l'enregistrement de séance : un état, et ce que l'écran envoie."""

    def __init__(self, page, current='off', mine=None):
        self.state = {'state': current, 'mine': mine, 'accepted': 0, 'expected': 2}
        self.calls, self.pieces = [], []
        page.route(f'**/api/v1/sessions/{SESSION}/recording', self.read)
        page.route(f'**/api/v1/sessions/{SESSION}/recording/**', self.write)

    def read(self, route):
        route.fulfill(status=200, content_type='application/json', body=json.dumps(self.state))

    def write(self, route):
        url, body = route.request.url, route.request.post_data_json
        if url.endswith('/transcripts'):  # la liste du MJ, vide ici
            return route.fulfill(status=200, content_type='application/json', body='{"items": []}')
        if url.endswith('/pieces'):
            self.pieces.append(body)
        else:
            self.calls.append((route.request.method, url.rsplit('/recording', 1)[1], body))
            if url.endswith('/consent'):
                self.state |= {'mine': body['accept'], 'accepted': 1, 'state': 'asking' if body['accept'] else 'refused'}
            elif url.endswith('/request'):
                self.state |= {'state': 'asking'}
        route.fulfill(status=200, content_type='application/json', body=json.dumps(self.state))


def open_screen(server, browser, role, subject, *, phone=True, **recording):
    context = browser.new_context(**({'viewport': {'width': 390, 'height': 844}, 'is_mobile': True, 'has_touch': True}
                                     if phone else {'viewport': {'width': 1280, 'height': 800}}))
    context.add_init_script(MIC)
    page = context.new_page()
    table = Table(page, role, subject, state(gm=role == 'gm'))
    service = Recording(page, **recording)
    page.goto(server + f'/sessions/{SESSION}')
    return context, page, table, service


def test_the_gm_offers_and_the_player_answers_on_the_phone(server, browser):
    context, page, table, service = open_screen(server, browser, 'gm', 'user/gm', phone=False)
    open_tool(page, 'Enregistrement et transcriptions')  # YVE-554 : ☰ Outils
    page.get_by_role('button', name='Proposer la transcription de la séance').click()
    expect(page.get_by_text('Transcription de la séance : 0 joueur sur 2 a accepté')).to_be_visible()
    assert service.calls == [('POST', '/request', None)]
    assert not table.errors, table.errors
    context.close()

    context, page, table, service = open_screen(server, browser, 'player', ALICE, current='asking')
    question = page.get_by_role('dialog', name='Proposer la transcription de la séance')
    expect(question).to_contain_text('Un seul refus suffit à l’annuler')
    assert touch_targets_ok(page, '.session-recording-question button')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    table.shot('session-recording-question-390')
    question.get_by_role('button', name='J’accepte').click()
    expect(question).to_have_count(0)
    assert service.calls == [('PUT', '/consent', {'accept': True})]
    service.state |= {'state': 'on', 'accepted': 2}
    table.socket.send(json.dumps({'v': 1, 'type': 'recording.updated', 'transient': True, 'payload': {'state': 'on'}}))
    expect(page.get_by_text('● Séance enregistrée pour la transcription', exact=False)).to_be_visible()
    assert not table.errors, table.errors
    context.close()


def test_a_refusal_shows_that_nothing_is_recorded(server, browser):
    context, page, table, service = open_screen(server, browser, 'player', ALICE, current='asking')
    page.get_by_role('button', name='Je refuse').click()
    expect(page.get_by_text('Transcription de la séance refusée : rien n’est enregistré')).to_be_visible()
    assert service.calls == [('PUT', '/consent', {'accept': False})]
    context.close()


def test_the_voice_chat_microphone_is_sent_minute_by_minute_while_recorded(server, browser):
    context, page, table, service = open_screen(server, browser, 'player', ALICE, current='on', mine=True)
    page.clock.install()
    open_entry(page, 'Chat vocal')  # YVE-552 : le chat vocal est dans ☰
    page.get_by_role('button', name='Rejoindre le chat vocal').click()
    table.command('voice.join')
    table.socket.send(json.dumps({'v': 1, 'type': 'voice.joined', 'transient': True, 'payload': {
        'peer_id': 'p1', 'ice_servers': [], 'peers': [{'peer_id': 'p1', 'kind': 'player', 'subject': ALICE,
                                                       'quality': 'ok', 'muted': False}]}}))
    expect(page.get_by_text('Votre micro du chat vocal est enregistré.')).to_be_visible()
    page.clock.run_for(61_000)
    for _ in range(50):
        if service.pieces:
            break
        page.wait_for_timeout(100)
    assert len(service.pieces) == 1, service.pieces
    piece = service.pieces[0]
    assert set(piece) == {'started_at', 'audio'} and base64.b64decode(piece['audio'])[:4] == b'\x1aE\xdf\xa3'
    # Plus enregistrée (refus, fin de séance) : l'écran arrête son micro de séance.
    service.state |= {'state': 'refused'}
    table.socket.send(json.dumps({'v': 1, 'type': 'recording.updated', 'transient': True, 'payload': {'state': 'refused'}}))
    expect(page.get_by_text('Votre micro du chat vocal est enregistré.')).to_have_count(0)
    page.clock.run_for(61_000)
    page.wait_for_timeout(500)
    assert len(service.pieces) == 1
    assert not table.errors, table.errors
    context.close()


def test_a_player_who_agreed_can_withdraw(server, browser):
    """SV-13 : un refus en cours de route suffit, même après avoir accepté."""
    context, page, table, service = open_screen(server, browser, 'player', ALICE, current='on', mine=True)
    page.get_by_role('button', name='Retirer mon accord (arrête et efface l’enregistrement)').click()
    expect(page.get_by_text('Transcription de la séance refusée : rien n’est enregistré')).to_be_visible()
    assert service.calls == [('PUT', '/consent', {'accept': False})]
    context.close()
