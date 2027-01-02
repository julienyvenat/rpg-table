"""YVE-552 (écrans simplifiés, lot 1) : l'écran du joueur, 390 × 844 et 1280 × 800, contre la table scriptée de test_modes_browser.

Trois éléments en haut (☰, la partie et son mode, la carte X), plus de barre d'onglets : le récit est l'écran, avec en bas le
champ « Que fais-tu ? » et un seul bouton doré. Tout le reste est dans ☰ ou arrive dans le récit sous forme de carte.
Le tutoriel de 3 cartes ne s'ouvre qu'une fois par joueur. Le chat vocal et sa pastille ◉ sont dans test_voice_chat_browser.py."""
import json

import pytest

from tests.test_hidden_rolls_browser import ASKED, listing, player_roll
from tests.test_notebook_browser import Book
from tests.test_modes_browser import ALICE, COMBAT, HERO, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)
from tests.test_zones_browser import CLOUD, active_zones

pytest.importorskip('playwright.sync_api')

# Le banc scripté marque le tutoriel « déjà vu » ; ici, à la première arrivée, on l'efface une fois (pas à chaque rechargement).
FIRST_ARRIVAL = "if (!sessionStorage.getItem('first-arrival')) { sessionStorage.setItem('first-arrival', '1'); localStorage.removeItem('rpg-table.help:user/alice'); }"
GOLD = 'rgb(212, 175, 100)'


def arrive(browser, server, mode='narration', *, wide=False, tutorial=False, path='', **context):
    """Le joueur arrive sur la table ; sans `tutorial`, il a déjà vu le tutoriel (banc scripté)."""
    page = browser.new_page(viewport={'width': 1280, 'height': 800} if wide else {'width': 390, 'height': 844}, is_mobile=not wide, has_touch=not wide)
    table = Table(page, 'player', ALICE, state(mode, combat=COMBAT if mode == 'combat' else None), **context)
    if tutorial:
        page.add_init_script(FIRST_ARRIVAL)
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}{path}')
    page.locator('.composer').wait_for()
    return page, table


def open_menu(page):
    page.get_by_role('button', name='Menu', exact=True).click()
    return page.get_by_role('dialog', name='Menu')


def gold_buttons(page, within='body'):
    return page.evaluate("""within => [...document.querySelector(within).querySelectorAll('button')].filter(b => b.offsetParent
        && getComputedStyle(b).backgroundColor === '%s').map(b => b.textContent.trim())""" % GOLD, within)


@pytest.mark.parametrize('wide', [False, True], ids=['phone-390', 'pc-1280'])
@pytest.mark.parametrize('mode', ['narration', 'exploration', 'combat'])
def test_three_elements_on_top_no_tabs_and_one_gold_button(server, browser, mode, wide):
    page, table = arrive(browser, server, mode, wide=wide)
    bar = page.locator('.bar > *')
    assert bar.count() == 3, bar.evaluate_all('nodes => nodes.map(n => n.outerHTML.slice(0, 60))')
    assert page.locator('.bar').get_by_role('button', name='Menu', exact=True).is_visible()
    assert page.locator('.bar h1').inner_text() == 'Tonight'
    assert page.locator('.bar .mode-pill').inner_text().lower().startswith(mode[:4])
    assert page.locator('.bar').get_by_role('button', name='Carte X').is_visible()
    # Plus d'onglets : le récit est l'écran.
    assert page.get_by_role('tab').count() == 0 and page.locator('nav.tabs').count() == 0
    field = page.get_by_role('textbox', name='Que fais-tu ?')
    assert field.is_visible()
    assert page.locator('.composer').get_by_role('button', name='Maintenir pour parler').is_visible()
    assert page.locator('.composer button.primary').is_visible()
    assert gold_buttons(page, '.composer') == ['Agir' if mode != 'narration' else 'Envoyer'], gold_buttons(page, '.composer')
    # Hors combat, un seul bouton doré à l'écran ; en combat, à son tour, « Attaquer » dans la carte de tour (lot 2) et le bouton du champ.
    assert gold_buttons(page) == (['Attaquer Gobelin', 'Agir'] if mode == 'combat' else ['Agir' if mode != 'narration' else 'Envoyer']), gold_buttons(page)
    # « En direct » et le voyant de santé ne s'affichent plus quand tout va bien.
    assert page.get_by_text('En direct').count() == 0 and page.locator('.health, .connection').count() == 0
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot(f'joueur-{mode}-{"1280" if wide else "390"}')
    assert not table.errors, table.errors
    page.close()


def test_an_unhealthy_platform_still_shows_its_light_and_a_cut_shows_the_red_banner(server, browser):
    page, table = arrive(browser, server)
    table.push('health.status', {'level': 'orange', 'message': {'fr': 'La table de jeu est lente en ce moment.', 'en': 'The game table is slow right now.'},
                                 'notice': None}, 6)
    page.locator('.health-orange').wait_for()
    assert page.locator('.bar > *').count() == 3
    table.socket.close()
    lost = page.locator('.connection-lost[data-case="connection_lost"]')
    lost.get_by_text('Ta connexion est coupée. On te reconnecte…').wait_for(timeout=2000)
    lost.wait_for(state='detached', timeout=8000)
    assert not table.errors, table.errors
    page.close()


def test_the_menu_holds_every_entry_grouped_and_each_one_opens_its_content(server, browser):
    page, table = arrive(browser, server, 'exploration', gm_type='ai', agents_ready=True)
    Book(page)
    table.push('state.updated', {'state': state('exploration') | {'clock': {'seconds': 93784, 'visible': True}}, 'version': 6}, 4)
    menu = open_menu(page)
    groups = menu.locator('h2').all_inner_texts()
    assert [g.lower() for g in groups] == ['mon personnage', 'la partie', 'réglages et aide']
    entries = menu.locator('li button').evaluate_all('nodes => nodes.map(n => n.querySelector(".menu-label").textContent)')
    assert entries == ['Ma fiche et mes jets', 'Inventaire', 'Sorts et zones', 'Carte', 'Découvertes et lore', 'Carnet', 'Résumé de la séance',
                       'Chat vocal', 'Corriger le MJ', 'Réglages', 'Comment jouer', 'Signaler un problème', 'Changer de partie', 'À propos de cette partie'], entries
    menu.get_by_text('🕰').wait_for()  # l'heure du jeu est le sous-titre de « Ma fiche »
    assert 'Lyra' in menu.inner_text() and 'CA 15' in menu.inner_text()
    table.shot('joueur-menu-390')
    page.keyboard.press('Escape')
    assert page.get_by_role('dialog', name='Menu').count() == 0

    def visit(entry, *content, title=None):
        open_menu(page).get_by_role('button', name=entry, exact=False).first.click()
        assert page.locator('.bar .screen-name').inner_text().lower() == (title or entry).lower()
        assert page.locator('.bar > *').count() == 3
        for check in content:
            check(page)
        page.get_by_role('button', name='Retour au récit').click()
        page.get_by_role('textbox', name='Que fais-tu ?').wait_for()

    # YVE-553 : les jets d'abord, puis une section repliée (états, ressources, initiative, « Poser un état »).
    visit('Ma fiche et mes jets', lambda p: p.get_by_role('heading', name='Lyra').wait_for(),
          lambda p: p.get_by_role('heading', name='🎲 Lancer un jet').wait_for(),
          lambda p: p.get_by_text('États · Ressources · Initiative').click(), lambda p: p.get_by_role('heading', name='États').wait_for(),
          lambda p: p.get_by_role('heading', name='Poser un état').wait_for(), title='Ma fiche')
    visit('Inventaire', lambda p: p.get_by_text('Rope', exact=False).wait_for())
    visit('Sorts et zones', lambda p: p.get_by_text('Fire bolt', exact=False).wait_for(), lambda p: p.get_by_role('button', name='Placer une zone').wait_for())
    visit('Découvertes et lore', lambda p: p.get_by_text('Traces de griffes').wait_for())
    visit('Carnet', lambda p: p.get_by_role('heading', name='Carnet').first.wait_for())
    visit('Résumé de la séance', lambda p: p.get_by_text('Aucun résumé pour l’instant.').wait_for())
    visit('Chat vocal', lambda p: p.get_by_role('button', name='Rejoindre le chat vocal').wait_for())
    visit('Corriger le MJ', lambda p: p.get_by_label('Quelle erreur dans le dernier récit').wait_for())
    visit('Réglages', lambda p: p.get_by_role('checkbox', name='Audio privé', exact=False).wait_for(), lambda p: p.get_by_label('Animations de jeu').wait_for(),
          lambda p: p.get_by_label('Envoyer directement ce que je dis', exact=False).wait_for())
    visit('Signaler un problème', lambda p: p.get_by_label('Que s’est-il passé ?').wait_for())
    visit('Changer de partie', lambda p: p.get_by_text('Aucune autre partie en cours.').wait_for())
    visit('À propos de cette partie', lambda p: p.get_by_role('heading', name='À propos de cette partie').wait_for())
    # « Carte » ouvre la carte plein écran ; « Comment jouer » rouvre le tutoriel.
    open_menu(page).get_by_role('button', name='Carte', exact=True).click()
    page.locator('.map-screen').wait_for()
    page.get_by_role('button', name='Fermer la carte').click()
    open_menu(page).get_by_role('button', name='Comment jouer').click()
    page.get_by_role('dialog', name='Tutoriel').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_a_human_gm_game_has_no_correct_entry(server, browser):
    page, table = arrive(browser, server)
    assert open_menu(page).get_by_role('button', name='Corriger le MJ').count() == 0
    page.close()


def test_the_private_audio_question_is_a_card_in_the_story_until_answered_and_stays_in_the_settings(server, browser):
    page, table = arrive(browser, server)
    card = page.get_by_role('region', name='Audio privé')
    card.wait_for()
    assert card.get_by_role('button', name='Non, texte seulement').is_visible()
    with page.expect_request(lambda r: r.url.endswith('/private-audio') and r.method == 'PUT') as put:
        card.get_by_role('button', name='Oui, j’ai un audio privé').click()
    assert json.loads(put.value.post_data) == {'enabled': True}
    assert page.get_by_role('region', name='Audio privé').count() == 0
    page.reload()
    page.locator('.composer').wait_for()
    assert page.get_by_role('region', name='Audio privé').count() == 0  # une seule fois par appareil
    open_menu(page).get_by_role('button', name='Réglages').click()
    audio = page.get_by_role('checkbox', name='Audio privé', exact=False)
    assert audio.is_checked()
    with page.expect_request(lambda r: r.url.endswith('/private-audio') and r.method == 'PUT') as put:
        audio.uncheck()
    assert json.loads(put.value.post_data) == {'enabled': False}
    assert not table.errors, table.errors
    page.close()


# Espion : au moment où html-to-image clone la page, on note si le récit est affiché (il doit l'être, pas le formulaire).
SPY = """
const clone = Element.prototype.cloneNode;
window.__captures = [];
Element.prototype.cloneNode = function (...args) {
  if (this === document.body) {
    const story = document.querySelector('.screen-recit');
    window.__captures.push({story: !!story && getComputedStyle(story).display !== 'none', form: !!document.querySelector('.report-form'), menu: !!document.querySelector('.player-menu')});
  }
  return clone.apply(this, args);
};
"""


def test_reporting_from_the_menu_captures_the_players_screen_not_the_form(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state('exploration'))
    page.add_init_script(SPY)
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.composer').wait_for()
    open_menu(page).get_by_role('button', name='Signaler un problème').click()
    page.get_by_label('Que s’est-il passé ?').wait_for()
    page.get_by_alt_text('Capture qui sera jointe').wait_for()
    assert page.evaluate('window.__captures') == [{'story': True, 'form': False, 'menu': False}]
    # Rechargé sur l'écran Signaler : pas de seconde capture (ce serait celle du formulaire).
    page.reload()
    page.get_by_label('Que s’est-il passé ?').wait_for()
    assert page.evaluate('window.__captures') == []
    assert page.get_by_alt_text('Capture qui sera jointe').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_the_tutorial_shows_three_cards_once_per_player_then_comes_back_from_the_menu(server, browser):
    page, table = arrive(browser, server, tutorial=True)
    tutorial = page.get_by_role('dialog', name='Tutoriel')
    tutorial.wait_for()
    assert 'bienvenue · 1 / 3' in tutorial.inner_text().lower() and 'Tu joues Lyra' in tutorial.inner_text()
    assert tutorial.get_by_role('button', name='Passer').is_visible()
    tutorial.get_by_role('button', name='Suivant').click()
    assert '2 / 3' in tutorial.inner_text() and 'Les dés' in tutorial.inner_text()
    tutorial.get_by_role('button', name='Suivant').click()
    assert '3 / 3' in tutorial.inner_text() and 'Le menu ☰' in tutorial.inner_text()
    table.shot('joueur-tutoriel-390')
    tutorial.get_by_role('button', name='Compris').click()
    assert page.get_by_role('dialog', name='Tutoriel').count() == 0
    # Les bulles d'aide éparses ont disparu.
    assert page.locator('.help-tip').count() == 0 and page.get_by_role('note', name='Bulle d’aide').count() == 0
    page.reload()
    page.locator('.composer').wait_for()
    assert page.get_by_role('dialog', name='Tutoriel').count() == 0  # une seule fois
    open_menu(page).get_by_role('button', name='Comment jouer').click()
    page.get_by_role('dialog', name='Tutoriel').wait_for()
    page.get_by_role('button', name='Passer').click()
    assert page.get_by_role('dialog', name='Tutoriel').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_a_player_who_skips_the_tutorial_does_not_see_it_again(server, browser):
    page, table = arrive(browser, server, tutorial=True)
    page.get_by_role('button', name='Passer').click()
    page.reload()
    page.locator('.composer').wait_for()
    assert page.get_by_role('dialog', name='Tutoriel').count() == 0
    page.close()


def test_quick_actions_are_pills_above_the_field_and_act_in_one_touch(server, browser):
    page, table = arrive(browser, server, 'exploration')
    pills = page.locator('.composer-chips .chip')
    assert [p.strip() for p in pills.all_inner_texts()][:4] == ['◎ Observer', '⌕ Fouiller', '➜ Aller vers…', '❝ Parler à…']
    field = page.get_by_role('textbox', name='Que fais-tu ?')
    page.get_by_role('button', name='Fouiller').click()
    assert table.command('chat.send')['payload']['text'] == 'Je fouille les lieux.'  # sans passer par le champ
    assert field.input_value() == ''
    # « Aller vers… » attend la suite : le champ se remplit, « Agir » envoie.
    page.get_by_role('button', name='Aller vers…').click()
    page.wait_for_function("document.querySelector('.composer textarea, .composer input[type=text]').value === 'Je me déplace vers '")
    field.fill('Je me déplace vers les rochers.')
    page.locator('.composer button.primary', has_text='Agir').click()
    assert table.command('chat.send')['payload']['text'] == 'Je me déplace vers les rochers.'
    # Ni champ vide envoyé, ni valeur étrange : « Agir » reste éteint tant qu'il n'y a rien à dire.
    assert page.locator('.composer button.primary').is_disabled()
    field.fill('<b>"Je" l’ouvre</b> \'vite\'')
    page.locator('.composer button.primary').click()
    assert table.command('chat.send')['payload']['text'] == '<b>"Je" l’ouvre</b> \'vite\''
    assert page.locator('.feed b, .events b').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_the_map_is_a_pill_next_to_the_place_in_exploration_and_combat_only(server, browser):
    for mode, shown in (('narration', False), ('exploration', True), ('combat', True)):
        page, table = arrive(browser, server, mode)
        assert page.get_by_role('button', name='◈ Carte').count() == (1 if shown else 0), mode
        assert page.get_by_role('button', name='🗺 Voir la carte').count() == 0
        if shown:
            assert page.locator('.place-row').get_by_role('button', name='◈ Carte').is_visible()
            page.get_by_role('button', name='◈ Carte').click()
            page.locator('.map-screen').wait_for()
            page.get_by_role('button', name='Fermer la carte').click()
        page.close()


def test_a_request_from_the_gm_is_a_card_in_the_story_and_one_touch_rolls_the_asked_roll(server, browser):
    page, table = arrive(browser, server)
    table.push('hidden_roll.updated', player_roll(), 12)
    card = page.get_by_role('region', name='Jets du MJ')
    card.get_by_text('Le MJ te demande un jet · Perception').wait_for()
    assert page.locator('.screen-recit').get_by_role('region', name='Jets du MJ').count() == 1  # dans le récit, pas dans un onglet
    card.get_by_role('button', name='Lancer Perception').click()
    command = table.command('hidden_roll.roll')['payload']
    assert command['hidden_roll_id'] == ASKED
    assert not table.errors, table.errors
    page.close()


def test_a_private_message_a_discovery_and_a_document_come_as_cards_in_the_story(server, browser):
    page, table = arrive(browser, server, 'exploration')
    table.push('chat.message', {'text': 'Tu remarques une clé rouillée.', 'to': ALICE, 'actor_sub': 'user/gm', 'author_role': 'gm', 'channel': 'adventure'}, 5)
    page.locator('.event.private, .private').get_by_text('Tu remarques une clé rouillée.').wait_for()
    table.push('state.updated', {'state': state('exploration') | {'elements': state()['elements'] + [
        {'id': 'element/00000000-0000-4000-8000-0000000000e3', 'kind': 'clue', 'label': {'fr': 'Trappe sous le varech'}, 'detail': '', 'x': 3, 'y': 3, 'visibility': 'public'}]},
        'version': 6}, 6)
    card = page.get_by_role('region', name='Nouvelle découverte')
    card.get_by_text('Trappe sous le varech').wait_for()
    assert 'dans ☰ Découvertes' in card.inner_text()
    table.socket.send(json.dumps({'v': 1, 'type': 'notebook.document', 'transient': True,
                                  'payload': {'entry_id': 'notebook-entry/00000000-0000-4000-8000-0000000000d1', 'title': 'Carte du puits', 'kind': 'document'}}))
    page.get_by_role('button', name='📜 Nouveau document : Carte du puits · Lire').wait_for()
    assert page.get_by_role('tab').count() == 0
    page.close()


def test_a_lingering_zone_is_a_card_in_the_story_and_the_zones_are_in_the_menu(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state('combat', combat=COMBAT))
    moving = CLOUD | {'durable': CLOUD['durable'] | {'moves': True}}
    active_zones(page, [moving])
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    card = page.get_by_role('region', name='Zone active')
    card.get_by_text('Ta zone est active').wait_for()
    card.get_by_role('button', name='Déplacer').click()
    page.get_by_text('touchez la nouvelle position', exact=False).wait_for()
    page.get_by_role('button', name='Fermer').first.click()
    open_menu(page).get_by_role('button', name='Sorts et zones').click()
    page.get_by_role('region', name='Zones sur la carte').get_by_text('Nuage puant').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_combat_has_no_tab_its_turn_card_sits_above_the_story(server, browser):
    """Le combat n'a plus son onglet : la carte de tour (lot 2, test_ecran_joueur_lot2_browser.py) passe dans le récit."""
    page, table = arrive(browser, server, 'combat')
    page.get_by_role('region', name='C’est ton tour').wait_for()
    page.get_by_role('button', name='Fin du tour').click()
    assert table.command('combat.end_turn')['payload']['expected_version'] == 5
    assert page.get_by_role('textbox', name='Que fais-tu ?').is_visible()  # le champ du bas reste là
    assert not table.errors, table.errors
    page.close()


# --- YVE-569 (finitions, lot 3) ---------------------------------------------------------------------------------------

PNG = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc00000030101'
                    '00c9fe92ef0000000049454e44ae426082')
STORY = 'La porte s’ouvre sur une crypte froide.'


def test_nothing_is_shown_in_place_of_the_shared_image_until_the_gm_shows_one(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    shown = {'image': None}
    table = Table(page, 'player', ALICE, state())
    page.route('**/presentation/files/**', lambda route: route.fulfill(status=200, content_type='image/png', body=PNG))
    page.route('**/presentation', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({
        'version': 1, 'server_time': 1, 'voice_enabled': False, 'image': shown['image'], 'music': None, 'voice': None, 'npc': None})))
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.composer').wait_for()
    page.get_by_label('Activer les sons sur cet appareil').wait_for()  # l'écran partagé est monté et a lu l'état de la diffusion
    page.wait_for_timeout(300)
    assert page.get_by_text('Le MJ prépare la scène…').count() == 0
    table.shot('player-no-waiting-stage')
    assert page.locator('.stage-empty').count() == 0
    shown['image'] = {'asset_ref': 'media:asset/crypte', 'label': 'La crypte', 'sources': None}
    page.get_by_role('img', name='La crypte').wait_for(timeout=5000)
    assert not table.errors, table.errors
    page.close()


@pytest.mark.parametrize('wide', [False, True], ids=['phone-390', 'pc-1280'])
def test_a_published_narration_appears_once_also_after_a_reload(server, browser, wide):
    page, table = arrive(browser, server, wide=wide)
    history = {'items': []}
    page.route('**/chat?*', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': history['items'], 'next_before_seq': None})))

    def story_count():
        page.wait_for_timeout(400)
        return page.locator('.story-stage .typed', has_text=STORY).count() + page.locator('.party-chat .narration', has_text=STORY).count()
    table.push('narration.published', {'text': STORY, 'speaker': 'Le Maître de jeu'}, 4)
    page.locator('.story-stage .typed', has_text=STORY).wait_for()
    assert story_count() == 1
    history['items'] = [{'event_id': 'event-4', 'seq': 4, 'type': 'narration.published', 'created_at': '2026-11-23T20:00:00Z',
                         'payload': {'text': STORY, 'speaker': 'Le Maître de jeu'}}]
    page.reload()
    page.locator('.composer').wait_for()
    table.push('narration.published', {'text': STORY, 'speaker': 'Le Maître de jeu'}, 4)
    page.locator('.story-stage .typed', has_text=STORY).wait_for()
    assert story_count() == 1
    assert not table.errors, table.errors
    page.close()


def test_an_older_narration_from_the_history_page_stays_in_the_feed(server, browser):
    """Le fil ne retire que les récits montrés par l'écran du récit (événements du direct), pas ceux de l'historique REST."""
    page, table = arrive(browser, server, wide=True)
    old = 'Jadis, la crypte était un temple.'
    pages = {'first': {'items': [], 'next_before_seq': 3},
             'older': {'items': [{'event_id': 'event-1', 'seq': 1, 'type': 'narration.published', 'created_at': '2026-11-23T19:00:00Z',
                                  'payload': {'text': old, 'speaker': 'Le Maître de jeu'}}], 'next_before_seq': None}}
    page.route('**/chat?*', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(
        pages['older'] if 'before_seq' in route.request.url else pages['first'])))
    page.reload()
    page.locator('.composer').wait_for()
    page.get_by_role('button', name='Messages précédents').click()
    page.locator('.party-chat .narration', has_text=old).wait_for(timeout=5000)
    assert page.locator('.party-chat .narration', has_text=old).count() == 1
    assert not table.errors, table.errors
    page.close()


def test_the_map_without_any_map_says_so_and_a_map_with_a_token_is_drawn(server, browser):
    empty = state('exploration')
    empty['tokens'], empty['elements'] = [], []
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, empty)
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.composer').wait_for()
    page.get_by_role('button', name='◈ Carte').click()
    screen = page.locator('.map-screen')
    screen.get_by_text('Le MJ n’a pas encore montré de carte.').wait_for()
    assert screen.locator('canvas, .battlemap, svg').count() == 0
    table.shot('player-map-absent')
    page.close()
    page, table = arrive(browser, server, 'exploration')  # le jeton de Lyra est sur la carte : elle se dessine comme avant
    page.get_by_role('button', name='◈ Carte').click()
    page.locator('.map-screen').wait_for()
    assert page.get_by_text('Le MJ n’a pas encore montré de carte.').count() == 0
    page.close()
