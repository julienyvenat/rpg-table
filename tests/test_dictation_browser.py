"""Saisie vocale, lot 2 (SV-1, SV-2, SV-7, SV-11 côté écran), téléphone 390 px, FR et EN, contre la table scriptée de
test_modes_browser. Le micro est simulé (getUserMedia et MediaRecorder) : on vérifie ce que l'écran fait de l'audio, du texte
rendu et des pannes ; le relais serveur, les noms connus et l'absence de trace de l'audio sont dans test_transcription.py."""
import base64
import json

import pytest

from tests.test_modes_browser import back_to_story, open_entry, ALICE, SESSION, Table, browser, server, state, touch_targets_ok  # noqa: F401
from tests.test_notebook_browser import Book, open_notebook

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect  # noqa: E402

MIC = '''(() => {
  window.__mic = {denied: null, opened: 0, stopped: 0};
  if (!navigator.mediaDevices) Object.defineProperty(navigator, 'mediaDevices', {value: {}, configurable: true});
  navigator.mediaDevices.getUserMedia = async () => {
    if (window.__mic.denied) throw new DOMException('refusé', window.__mic.denied);
    window.__mic.opened++;
    return {getTracks: () => [{stop: () => { window.__mic.stopped++; }}]};
  };
  window.MediaRecorder = class {
    static isTypeSupported(type) { return type === 'audio/webm;codecs=opus'; }
    constructor(stream, options) { this.mimeType = options && options.mimeType || ''; this.state = 'inactive'; }
    start() { this.state = 'recording'; }
    stop() { this.state = 'inactive'; this.ondataavailable({data: new Blob([new Uint8Array(4000)], {type: this.mimeType})}); this.onstop(); }
  };
})()'''
SPEECH = '''(() => {
  window.__speech = null;
  window.SpeechRecognition = class { constructor() { window.__speech = this; } start() { window.__speech.started = true; } stop() { if (this.onend) this.onend(); } };
})()'''
NO_SPEECH = 'window.SpeechRecognition = undefined; window.webkitSpeechRecognition = undefined;'
FRENCH, ENGLISH = '/sessions/%s', '/sessions/%s?lang=en'


class Service:
    """La route de transcription de la table : un texte, ou le code d'erreur qu'on lui demande de renvoyer."""

    def __init__(self, page, text="Je m'approche du tavernier."):
        self.text, self.failure, self.requests, self.consents, self.external = text, None, [], [], False
        page.route(f'**/api/v1/sessions/{SESSION}/transcription', self.handle)
        page.route(f'**/api/v1/sessions/{SESSION}/transcription/consent', self.consent)

    def consent(self, route):
        """Lot 3 : la table garde la réponse du joueur ; accepté, la phrase suivante passe par le secours extérieur."""
        answer = route.request.post_data_json
        self.consents.append((route.request.method, answer))
        self.external = answer['external']
        self.failure = None if self.external else (503, 'transcription_saturated')
        route.fulfill(status=200, content_type='application/json', body=json.dumps(answer))

    def handle(self, route):
        self.requests.append(route.request.post_data_json)
        if self.failure:
            status, code = self.failure
            return route.fulfill(status=status, content_type='application/json', body=json.dumps({'error': {'code': code}, 'request_id': 'x'}))
        route.fulfill(status=200, content_type='application/json', body=json.dumps(
            {'text': self.text, 'lang': 'fr', 'provider': 'openrouter-transcription' if self.external else 'local-whisper',
             'model': 'large-v3-turbo', 'external': self.external}))


def start(server, browser, *, url=FRENCH, scripts=(MIC,), text="Je m'approche du tavernier.", **overrides):
    context = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    for script in scripts:
        context.add_init_script(script)
    page = context.new_page()
    table = Table(page, 'player', ALICE, state(), **overrides)
    service = Service(page, text)
    page.goto(server + url % SESSION)
    return context, page, table, service


def hold(page, name):
    button = page.get_by_role('button', name=name)
    button.scroll_into_view_if_needed()
    box = button.bounding_box()
    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.mouse.down()
    page.get_by_role('button', name='🎙 Parlez… relâchez pour finir' if 'Maintenir' in name else '🎙 Speak… release to finish').wait_for()
    page.mouse.up()


def test_hold_check_correct_and_send_arrives_like_a_written_message(server, browser):
    """SV-1, SV-7 : maintenir → phrase en vérification → corrigée → envoyée par le chemin du message écrit."""
    context, page, table, service = start(server, browser)
    page.get_by_role('button', name='🎤 Maintenir pour parler').wait_for()
    assert touch_targets_ok(page, '.party-chat button, .party-chat input, .party-chat select, .party-chat textarea')
    hold(page, '🎤 Maintenir pour parler')
    check = page.get_by_role('group', name='Vérifiez ce que vous avez dit')
    expect(check.get_by_label('Phrase dictée')).to_have_value("Je m'approche du tavernier.")
    assert not [c for c in table.sent if c['type'] == 'chat.send']  # rien ne part avant la vérification
    body = service.requests[-1]
    assert body['lang'] == 'fr' and set(body) == {'lang', 'audio'} and len(base64.b64decode(body['audio'])) == 4000
    assert page.evaluate('window.__mic.opened') == 1 and page.evaluate('window.__mic.stopped') == 1  # le micro est rendu
    check.get_by_label('Phrase dictée').fill("Je m'approche du tavernier et je lui demande son nom.")
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    table.shot('dictation-check-390')
    check.get_by_role('button', name='Envoyer').click()
    sent = table.command('chat.send')['payload']
    assert sent['text'] == "Je m'approche du tavernier et je lui demande son nom." and sent['channel'] == 'adventure' and len(sent['operation_id']) == 36
    expect(check).to_have_count(0)
    assert not table.errors, table.errors
    context.close()


def test_cancel_sends_nothing(server, browser):
    context, page, table, service = start(server, browser)
    hold(page, '🎤 Maintenir pour parler')
    check = page.get_by_role('group', name='Vérifiez ce que vous avez dit')
    check.get_by_role('button', name='Annuler').click()
    expect(check).to_have_count(0)
    page.wait_for_timeout(300)
    assert not [c for c in table.sent if c['type'] == 'chat.send']
    context.close()


def test_direct_send_skips_the_check_and_is_kept_for_the_player(server, browser):
    """SV-7 : envoi direct en option, réglage gardé pour le joueur (rechargement compris), propre à chaque compte."""
    context, page, table, service = start(server, browser)
    direct = page.get_by_label('Envoyer directement ce que je dis, sans le relire')
    open_entry(page, 'Réglages')  # YVE-552 : le réglage est dans ☰ Réglages
    direct.check()
    back_to_story(page)
    hold(page, '🎤 Maintenir pour parler')
    assert table.command('chat.send')['payload']['text'] == "Je m'approche du tavernier."
    expect(page.get_by_role('group', name='Vérifiez ce que vous avez dit')).to_have_count(0)
    page.reload()
    open_entry(page, 'Réglages')
    expect(direct).to_be_checked()
    assert page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('rpg-table-dictation-direct:'))") == ['rpg-table-dictation-direct:' + ALICE]
    direct.uncheck()
    page.reload()  # l'écran ouvert est gardé au rechargement : on est toujours dans les réglages
    expect(direct).not_to_be_checked()
    context.close()


@pytest.mark.parametrize('code', ['transcription_saturated', 'transcription_unavailable', 'hub_unavailable'])
def test_busy_service_falls_back_to_the_browser_recognition(server, browser, code):
    """SV-11 : service saturé ou en panne → reconnaissance du navigateur, la phrase passe par la même vérification."""
    context, page, table, service = start(server, browser, scripts=(MIC, SPEECH))
    service.failure = (503, code)
    hold(page, '🎤 Maintenir pour parler')
    page.get_by_role('button', name='🎙 Je vous écoute · toucher pour arrêter').wait_for()
    page.get_by_text('La dictée est occupée : parlez de nouveau, le navigateur vous écoute.').wait_for()
    assert page.evaluate('window.__speech.started') and page.evaluate('window.__speech.lang') == 'fr-FR'
    page.evaluate("""() => window.__speech.onresult({resultIndex: 0, results: [Object.assign([{transcript: 'Je pousse la porte'}], {isFinal: true})]})""")
    expect(page.get_by_label('Phrase dictée')).to_have_value('Je pousse la porte')
    context.close()


def test_without_any_recognition_the_keyboard_stays_available(server, browser):
    """SV-11 : ni service ni navigateur → message court, le clavier écrit et envoie normalement."""
    context, page, table, service = start(server, browser, scripts=(MIC, NO_SPEECH))
    service.failure = (503, 'transcription_saturated')
    hold(page, '🎤 Maintenir pour parler')
    page.get_by_text('La dictée est indisponible pour le moment. Écrivez au clavier.').wait_for()
    page.get_by_label('Que fais-tu ?').fill('Je tape au clavier.')
    page.get_by_role('button', name='Envoyer', exact=True).click()
    assert table.command('chat.send')['payload']['text'] == 'Je tape au clavier.'
    context.close()


@pytest.mark.parametrize('failure,message', [((413, 'audio_too_large'), 'Phrase trop longue. Dites-la en plus court, ou écrivez-la.'),
    ((422, 'audio_too_long'), 'Phrase trop longue. Dites-la en plus court, ou écrivez-la.'),
    ((422, 'audio_invalid'), 'L’enregistrement n’a pas pu être lu. Écrivez au clavier.'),
    ((429, 'transcription_quota_exceeded'), 'Trop de phrases dictées à la suite. Écrivez au clavier un instant.')])
def test_refusals_of_the_service_leave_the_keyboard_with_a_short_message(server, browser, failure, message):
    context, page, table, service = start(server, browser, scripts=(MIC, SPEECH))
    service.failure = failure
    hold(page, '🎤 Maintenir pour parler')
    page.get_by_text(message).wait_for()
    assert page.evaluate('window.__speech') is None  # un refus n'est pas une panne : pas de seconde reconnaissance
    page.get_by_label('Que fais-tu ?').fill('Au clavier.')
    expect(page.get_by_role('button', name='Envoyer', exact=True)).to_be_enabled()
    context.close()


def test_a_microphone_refused_by_the_browser_says_so_clearly(server, browser):
    context, page, table, service = start(server, browser)
    page.evaluate("window.__mic.denied = 'NotAllowedError'")
    page.get_by_role('button', name='🎤 Maintenir pour parler').click(delay=100)
    page.get_by_text('Le micro est refusé par votre navigateur. Autorisez-le pour ce site, ou écrivez au clavier.').wait_for()
    assert not service.requests
    page.get_by_label('Que fais-tu ?').fill('Au clavier.')
    expect(page.get_by_role('button', name='Envoyer', exact=True)).to_be_enabled()
    context.close()


def test_english_player_gets_english_labels_and_language(server, browser):
    context, page, table, service = start(server, browser, url=ENGLISH, text='I walk up to the innkeeper.')
    hold(page, '🎤 Hold to speak')
    check = page.get_by_role('group', name='Check what you said')
    expect(check.get_by_label('Dictated sentence')).to_have_value('I walk up to the innkeeper.')
    assert service.requests[-1]['lang'] == 'en'
    check.get_by_role('button', name='Send').click()
    assert table.command('chat.send')['payload']['text'] == 'I walk up to the innkeeper.'
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    context.close()


def test_dictation_in_the_notebook_uses_the_same_button(server, browser):
    """SV-2 : la phrase s'ajoute à la note, qu'on relit dans le champ avant « Enregistrer »."""
    context, page, table, service = start(server, browser, text='Il vend des cartes du puits')
    book = Book(page)
    panel = open_notebook(page)
    panel.get_by_role('button', name='＋ Écrire une note').click()
    panel.get_by_label('Titre').fill('Le marchand balafré')
    hold(page, '🎤 Maintenir pour parler')
    expect(panel.get_by_label('Texte')).to_have_value('Il vend des cartes du puits')
    panel.get_by_text('Brouillon enregistré').wait_for()
    assert book.drafts[-1]['content'] == 'Il vend des cartes du puits'
    assert touch_targets_ok(page, '.notebook button, .notebook input, .notebook select, .menu-button')
    assert not [c for c in table.sent if c['type'] == 'chat.send']
    context.close()


# Lot 3 (SV-5) : avant le premier envoi à l'extérieur de la séance, le joueur est prévenu et choisit.
WARNING = 'Le PC de la table est occupé. Pour cette séance, votre voix peut partir à un service extérieur payant (OpenRouter), ' \
          'avec votre clé et sous vos plafonds. Sinon, le navigateur ou le clavier prend le relais.'


def test_the_player_is_warned_before_the_voice_leaves_and_accepting_sends_the_same_sentence(server, browser):
    context, page, table, service = start(server, browser, scripts=(MIC, SPEECH))
    service.failure = (503, 'external_consent_needed')
    hold(page, '🎤 Maintenir pour parler')
    warning = page.get_by_role('alertdialog', name=WARNING)
    warning.wait_for()
    expect(page.get_by_role('button', name='🎤 Maintenir pour parler')).to_be_disabled()
    expect(warning.get_by_role('button', name='Accepter pour cette séance')).to_be_focused()
    assert service.consents == [] and len(service.requests) == 1  # rien ne repart avant la réponse
    assert page.evaluate('window.__speech') is None
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    assert touch_targets_ok(page, '.external-consent button')
    table.shot('dictation-external-consent-390')
    warning.get_by_role('button', name='Accepter pour cette séance').click()
    expect(page.get_by_label('Phrase dictée')).to_have_value("Je m'approche du tavernier.")
    assert service.consents == [('PUT', {'external': True})]
    first, again = service.requests
    assert again == first and set(again) == {'lang', 'audio'}  # la même phrase, et jamais l'accord dans l'envoi
    expect(warning).to_have_count(0)
    hold(page, '🎤 Maintenir pour parler')  # accepté pour la séance : plus de question
    page.get_by_role('button', name='🎤 Maintenir pour parler').wait_for()
    for _ in range(50):
        if len(service.requests) == 3:
            break
        page.wait_for_timeout(100)
    assert len(service.requests) == 3 and len(service.consents) == 1
    expect(warning).to_have_count(0)
    assert not table.errors, table.errors
    context.close()


def test_refusing_keeps_the_voice_here_and_falls_back_to_the_browser(server, browser):
    context, page, table, service = start(server, browser, scripts=(MIC, SPEECH))
    service.failure = (503, 'external_consent_needed')
    hold(page, '🎤 Maintenir pour parler')
    page.get_by_role('alertdialog', name=WARNING).get_by_role('button', name='Non merci').click()
    page.get_by_role('button', name='🎙 Je vous écoute · toucher pour arrêter').wait_for()
    assert service.consents == [('PUT', {'external': False})] and len(service.requests) == 1
    page.evaluate("""() => window.__speech.onresult({resultIndex: 0, results: [Object.assign([{transcript: 'Je reste ici'}], {isFinal: true})]})""")
    expect(page.get_by_label('Phrase dictée')).to_have_value('Je reste ici')
    context.close()


@pytest.mark.parametrize('code', ['external_key_missing', 'external_cap_reached', 'external_unavailable'])
def test_no_key_or_cap_reached_falls_back_to_the_browser(server, browser, code):
    context, page, table, service = start(server, browser, scripts=(MIC, SPEECH))
    service.failure = (503, code)
    hold(page, '🎤 Maintenir pour parler')
    page.get_by_role('button', name='🎙 Je vous écoute · toucher pour arrêter').wait_for()
    context.close()


def test_the_warning_in_english(server, browser):
    context, page, table, service = start(server, browser, url=ENGLISH, scripts=(MIC, SPEECH), text='I walk up.')
    service.failure = (503, 'external_consent_needed')
    hold(page, '🎤 Hold to speak')
    warning = page.get_by_role('alertdialog', name='The table’s PC is busy. For this session, your voice can go to an outside '
                               'paid service (OpenRouter), with your key and within your limits. Otherwise, your browser or the keyboard takes over.')
    warning.get_by_role('button', name='Accept for this session').click()
    expect(page.get_by_label('Dictated sentence')).to_have_value('I walk up.')
    context.close()
