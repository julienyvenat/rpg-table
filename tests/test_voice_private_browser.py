"""Chat vocal, lot 2 dans un vrai Chromium : échanges privés à la voix entre un joueur et le MJ (CV-8, CV-9, CDC §7, §11).

Même banc que test_voice_chat_browser.py (faux micro au bip continu, signalisation relayée à son seul destinataire, chaque
trame notée dans le journal du relais). Le MJ, deux joueurs à distance et la télé du salon sont dans le chat vocal. Pendant
qu'Alice maintient « Parler au MJ », le MJ l'entend sur la piste privée ; Bob et la télé ne reçoivent d'elle que du
silence sur la piste publique, aucune piste privée, et aucune trame (ni signalisation, ni indicateur) : rien ne passe par
la table. Idem quand le MJ parle à Alice. Relâcher rétablit la piste publique.
"""
import base64
import json
from uuid import uuid4

import pytest

from tests.test_modes_browser import ALICE, GM, server  # noqa: F401 (fixture)
from tests.test_voice_chat_browser import BOB, Relay, browser, heard, open_screen  # noqa: F401 (fixture)

sync_api = pytest.importorskip('playwright.sync_api')

# Énergie audio reçue par lecteur : `<peer_id>` pour la piste publique d'un pair, `private:<peer_id>` pour sa piste privée.
ENERGY = """async () => {const ids = {};
document.querySelectorAll('audio[data-voice-peer], audio[data-voice-private]').forEach(a => {
  const track = a.srcObject && a.srcObject.getAudioTracks()[0];
  if (track) ids[track.id] = a.dataset.voicePrivate ? 'private:' + a.dataset.voicePrivate : a.dataset.voicePeer;});
const out = {};
for (const pc of window.voicePcs) {if (pc.connectionState === 'closed') continue;
  (await pc.getStats()).forEach(s => {if (s.type === 'inbound-rtp' && s.kind === 'audio' && ids[s.trackIdentifier])
    out[ids[s.trackIdentifier]] = s.totalAudioEnergy || 0;});}
return out;}"""
# Le bip du faux micro donne environ 0,35 en 1,5 s ; une piste coupée envoie du silence (énergie nulle, à la traîne du
# tampon de gigue près, 1e-5 au plus).
LOUD, SILENT = .05, 1e-3


def energy(page, window_ms=1500):
    """Énergie reçue sur chaque piste pendant `window_ms` (après un court délai pour vider le tampon de gigue)."""
    page.wait_for_timeout(400)
    before = page.evaluate(ENERGY)
    page.wait_for_timeout(window_ms)
    after = page.evaluate(ENERGY)
    return {key: after[key] - before.get(key, 0) for key in after}


def peer_of(relay, subject):
    return next(ident for ident, value in relay.peers.items() if value[2] == subject)


def table(browser, server, **overrides):
    relay = Relay()
    gm = open_screen(browser, server, relay, GM, gm=True, **overrides)
    alice = open_screen(browser, server, relay, ALICE, **overrides)
    bob = open_screen(browser, server, relay, BOB, **overrides)
    tv = open_screen(browser, server, relay, None, tv=True, **overrides)
    for screen in (gm, alice, bob, tv):
        heard(screen.page, 3)
    return relay, gm, alice, bob, tv


def test_player_talks_privately_to_the_gm_and_nobody_else_hears_or_sees_it(browser, server):
    relay, gm, alice, bob, tv = table(browser, server)
    a, g = peer_of(relay, ALICE), peer_of(relay, GM)
    # Les pistes privées n'existent qu'entre un joueur et le MJ : ni entre joueurs, ni avec la télé.
    assert tv.page.locator('audio[data-voice-private]').count() == 0
    assert bob.page.locator(f'audio[data-voice-private="{a}"]').count() == 0
    assert gm.page.locator(f'audio[data-voice-private="{a}"]').count() == 1
    assert gm.page.get_by_role('button', name='Parler en privé à Lyra (maintenir)').is_visible()
    assert tv.page.get_by_role('button', name='Parler au MJ en privé (maintenir)').count() == 0
    talk = alice.page.get_by_role('button', name='Parler au MJ en privé (maintenir)')
    # Hors échange : la piste privée est muette, la piste publique porte la voix.
    assert energy(gm.page)[f'private:{a}'] < SILENT

    talk.hover()
    seen = len(relay.log)
    alice.page.mouse.down()  # au doigt ou à la souris : maintenir
    alice.page.locator('.voice-private small', has_text='En privé').wait_for()
    heard_by = {name: energy(screen.page) for name, screen in (('gm', gm), ('bob', bob), ('tv', tv))}
    assert heard_by['gm'][f'private:{a}'] > LOUD, heard_by  # le MJ l'entend
    assert heard_by['gm'][a] < SILENT, heard_by  # sur la seule piste privée : la publique est coupée, pas baissée
    assert heard_by['bob'][a] < SILENT and heard_by['tv'][a] < SILENT, heard_by
    assert heard_by['bob'][g] > LOUD and heard_by['tv'][g] > LOUD, heard_by  # le reste de la table s'entend toujours
    alice.page.mouse.up()
    alice.page.locator('.voice-private small', has_text='En privé').wait_for(state='detached')
    # Ni signalisation ni indicateur : aucune trame n'est partie d'Alice ni n'est arrivée à quiconque pendant l'échange.
    assert relay.log[seen:] == []

    # Relâcher rétablit le canal public : Bob et la télé entendent Alice de nouveau, la piste privée se tait.
    assert energy(bob.page)[a] > LOUD and energy(tv.page)[a] > LOUD
    assert energy(gm.page)[f'private:{a}'] < SILENT
    for screen in (gm, alice, bob, tv):
        assert screen.errors == []
        screen.page.context.close()


def test_gm_talks_privately_to_one_player_with_the_keyboard(browser, server):
    relay, gm, alice, bob, tv = table(browser, server)
    a, b, g = peer_of(relay, ALICE), peer_of(relay, BOB), peer_of(relay, GM)
    talk = gm.page.get_by_role('button', name='Parler en privé à Lyra (maintenir)')
    talk.focus()
    seen = len(relay.log)
    gm.page.keyboard.down(' ')
    gm.page.locator('.voice-private small', has_text='En privé').wait_for()
    heard_by = {name: energy(screen.page) for name, screen in (('alice', alice), ('bob', bob), ('tv', tv))}
    assert heard_by['alice'][f'private:{g}'] > LOUD and heard_by['alice'][g] < SILENT, heard_by
    assert heard_by['bob'][g] < SILENT and heard_by['tv'][g] < SILENT, heard_by
    assert heard_by['bob'].get(f'private:{g}', 0) < SILENT, heard_by  # la piste privée de Bob reste muette
    assert heard_by['bob'][a] > LOUD and heard_by['tv'][b] > LOUD, heard_by
    gm.page.keyboard.up(' ')
    gm.page.locator('.voice-private small', has_text='En privé').wait_for(state='detached')
    assert relay.log[seen:] == []
    assert energy(bob.page)[g] > LOUD and energy(alice.page)[f'private:{g}'] < SILENT
    for screen in (gm, alice, bob, tv):
        assert screen.errors == []
        screen.page.context.close()


def test_the_public_track_stays_cut_until_release_when_the_listener_leaves(browser, server):
    """Le MJ parle à Alice, qui quitte le chat vocal en pleine phrase : Bob et la télé n'entendent pas la suite (§11)."""
    relay, gm, alice, bob, tv = table(browser, server)
    a, g = peer_of(relay, ALICE), peer_of(relay, GM)
    gm.page.get_by_role('button', name='Parler en privé à Lyra (maintenir)').hover()
    gm.page.mouse.down()
    gm.page.locator('.voice-private small', has_text='En privé').wait_for()
    alice.page.get_by_role('button', name='Quitter le chat vocal').click()
    gm.page.locator(f'audio[data-voice-peer="{a}"]').wait_for(state='detached')
    # Le bouton d'Alice a disparu sous le pointeur ; le MJ parle toujours : la piste publique reste coupée.
    assert energy(bob.page)[g] < SILENT and energy(tv.page)[g] < SILENT
    gm.page.mouse.move(5, 5)
    gm.page.mouse.up()  # relâcher, où que soit le pointeur
    gm.page.locator('.voice-private small', has_text='En privé').wait_for(state='detached')
    assert energy(bob.page)[g] > LOUD and energy(tv.page)[g] > LOUD
    for screen in (gm, alice, bob, tv):
        assert screen.errors == []
        screen.page.context.close()


def test_with_an_ai_gm_the_clip_is_transcribed_once_then_forgotten(browser, server):
    """Lots 2 et 3 : avec un MJ IA, le geste coupe la piste publique et enregistre l'extrait sur l'appareil ; au relâchement,
    il part une seule fois à la table, en REST et jamais par le chat vocal, qui en fait un message privé au MJ (CV-10).
    Transcription en panne : message guidé, la saisie privée au MJ passe au premier plan et le joueur écrit."""
    relay = Relay()
    alice = open_screen(browser, server, relay, ALICE, gm_type='ai')
    bob = open_screen(browser, server, relay, BOB, gm_type='ai')
    posted = []
    def transcription(route):
        posted.append(route.request.post_data_json)
        if len(posted) == 1:
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(
                {'operation_id': posted[-1]['operation_id'], 'event_id': str(uuid4()), 'seq': 3, 'text': 'Je fouille la poche du garde.'}))
        route.fulfill(status=503, content_type='application/json', body=json.dumps(
            {'error': {'code': 'transcription_unavailable', 'message': 'Service unavailable', 'details': []}, 'request_id': str(uuid4())}))
    alice.page.route('**/voice/transcriptions', transcription)
    heard(alice.page, 1)
    heard(bob.page, 1)
    a = peer_of(relay, ALICE)
    talk = alice.page.get_by_role('button', name='Parler au MJ en privé (maintenir)')
    talk.hover()
    seen = len(relay.log)
    alice.page.mouse.down()
    alice.page.locator('.voice-private small', has_text='Enregistré sur cet appareil').wait_for()
    assert energy(bob.page)[a] < SILENT
    assert posted == []  # rien ne part pendant l'échange
    alice.page.mouse.up()
    alice.page.locator('.voice-private small', has_text='Transmis au MJ IA, en privé').wait_for()
    assert relay.log[seen:] == []  # aucune trame du chat vocal : les autres écrans ne savent rien
    assert energy(bob.page)[a] > LOUD
    assert len(posted) == 1 and set(posted[0]) == {'operation_id', 'lang', 'audio'} and posted[0]['lang'] == 'fr'
    assert len(base64.b64decode(posted[0]['audio'])) > 100
    alice.page.wait_for_timeout(500)
    assert len(posted) == 1  # l'extrait n'est remis qu'une fois, puis oublié
    # Transcription en panne : message guidé, le joueur écrit son message privé au MJ.
    talk.hover()
    alice.page.mouse.down()
    alice.page.locator('.voice-private small', has_text='Enregistré sur cet appareil').wait_for()
    alice.page.mouse.up()
    alice.page.locator('[data-case="voice_transcription_unavailable"]').wait_for()
    assert len(posted) == 2 and posted[1]['operation_id'] != posted[0]['operation_id']
    assert alice.page.evaluate("document.activeElement?.hasAttribute('data-written-input') === true")
    alice.page.keyboard.type('Je fouille la poche du garde.')
    alice.page.keyboard.press('Enter')
    for _ in range(40):
        chats = [c['payload'] for c in alice.sent if c['type'] == 'chat.send']
        if chats:
            break
        alice.page.wait_for_timeout(250)
    assert chats[-1]['text'] == 'Je fouille la poche du garde.' and chats[-1]['to'] == 'gm'
    for screen in (alice, bob):
        assert screen.errors == []
        screen.page.context.close()
