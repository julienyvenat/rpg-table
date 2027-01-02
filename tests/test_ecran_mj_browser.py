"""YVE-554 (écrans simplifiés, lot 3) : l'écran du MJ, 1280 × 800 (tablette/PC) et 390 × 844 (téléphone), contre la table scriptée
de test_modes_browser.

En haut : ☰ Outils, le nom de la partie, « Télé reliée », les trois modes, la carte X (et un point rouge pendant un
enregistrement). En narration : le récit, le champ « Raconter… » (« À : … »), ⚄ Demander un jet et Publier ; à droite la scène
en cours, la scène suivante, les joueurs et le conseil du MJ IA. Tout ce qui a quitté l'écran est dans ☰ Outils.
Le message « À : Brunhild » ne part qu'à ce joueur : la preuve côté second joueur est dans test_ecran_mj_private_browser.py."""
import json

import pytest

from tests.test_hidden_rolls_browser import listing
from tests.test_modes_browser import ALICE, COMBAT, GM, SESSION, Table, back_to_table, open_tool, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

GROUPS = ['Table', 'Préparation', 'Règles', 'Joueurs', 'Séance', 'Réglages']
ENTRIES = {  # l'entrée de ☰ Outils → le titre de l'écran qu'elle ouvre (chaque entrée ouvre l'outil existant)
    'Relier une télé': 'Relier une télé', 'Présentation': 'Présentation', 'Pupitre d’ambiance et musique': 'Pupitre d’ambiance et musique',
    'Scénario': 'Scénario', 'Contenu préparé et à venir': 'Contenu préparé et à venir', 'Tables aléatoires': 'Tables aléatoires',
    'Jets cachés et demandes de jet': 'Jets cachés et demandes de jet', 'Dés et jets de règles': 'Dés et jets de règles', 'Poser un état': 'Poser un état',
    'Temps et repos': 'Temps et repos', 'Butin': 'Butin', 'Marché': 'Marché', 'Message privé': 'Message privé', 'Discussion de la partie (dont hors-jeu)': 'Discussion de la partie (dont hors-jeu)', 'Remettre un document': 'Remettre un document',
    'Élément caché à révéler': 'Élément caché à révéler', 'Mémoire de campagne': 'Mémoire de campagne',
    'Enregistrement et transcriptions': 'Enregistrement et transcriptions', 'Résumé et observateurs': 'Résumé et observateurs',
    'Demander conseil': 'Demander conseil', 'Terminer la séance': 'Terminer la séance', 'Effets visuels': 'Effets visuels', 'Chat vocal': 'Chat vocal',
    'Signaler un problème': 'Signaler un problème', 'Changer de partie': 'Changer de partie',
}
NOTES = {'scenario': 'Le nécromancien attend au fond.', 'next_step': 'La salle des urnes', 'goal': 'Récupérer la relique', 'current_scene': 'Les urnes sont scellées.'}
SCENES = {'scenario_id': 'scenario/s', 'current': {'scene_id': 'scene/a', 'title': 'Les urnes'}, 'off_script': {'active': False, 'since': None, 'minutes': 0, 'return_delay_minutes': 30, 'due': False},
          'scenes': [{'id': 'scene/a', 'title': 'Les urnes', 'state': 'ready'}, {'id': 'scene/b', 'title': 'Le phare', 'state': 'ready'}]}


def gm_state(mode='narration', **kw):
    value = state(mode, gm=True, **kw)
    value['notes'] = NOTES
    return value


def arrive(browser, server, mode='narration', *, wide=True, tv=None, recording='off', **context):
    page = browser.new_page(viewport={'width': 1280, 'height': 800} if wide else {'width': 390, 'height': 844}, is_mobile=not wide, has_touch=not wide)
    table = Table(page, 'gm', GM, gm_state(mode, combat=COMBAT if mode == 'combat' else None), **context)
    page.route('**/tv-pairings', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': tv or []})))
    page.route('**/recording', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'state': recording, 'mine': None, 'accepted': 0, 'expected': 2, 'role': 'gm'})))
    page.route('**/scenes?*', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(SCENES)))
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.gm-bar').wait_for()
    return page, table


def open_tools(page):
    page.get_by_role('button', name='Outils', exact=True).click()
    return page.get_by_role('dialog', name='Outils')


@pytest.mark.parametrize('wide', [True, False], ids=['pc-1280', 'phone-390'])
@pytest.mark.parametrize('mode', ['narration', 'exploration', 'combat'])
def test_the_frame_on_top_in_every_mode(server, browser, mode, wide):
    page, table = arrive(browser, server, mode, wide=wide)
    bar = page.locator('.gm-bar')
    assert bar.get_by_role('button', name='Outils', exact=True).is_visible()
    assert bar.locator('h1').inner_text() == 'Tonight'
    assert bar.get_by_role('status').filter(has_text='Télé non reliée').is_visible()
    modes = bar.get_by_role('group', name='Mode de la table').get_by_role('button')
    assert [m.strip().lower() for m in modes.all_inner_texts()] == ['narration', 'exploration', 'combat']
    assert bar.get_by_role('group', name='Mode de la table').locator('.current').inner_text().lower() == mode
    assert bar.get_by_role('button', name='Carte X').is_visible()
    # Plus rien d'autre en haut : ni liens TV, ni effets, ni chat vocal, ni « En direct », ni horloge, ni changer de partie.
    assert bar.get_by_role('link').count() == 0 and bar.get_by_text('En direct').count() == 0 and bar.locator('.fx-settings, .voice-chat, .game-switcher, .health').count() == 0
    assert page.locator('.rec-dot').count() == 0
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot(f'mj-{mode}-{"1280" if wide else "390"}')
    assert not table.errors, table.errors
    page.close()


def test_the_pill_says_when_a_tv_is_linked_and_a_red_dot_shows_a_recording(server, browser):
    page, table = arrive(browser, server, tv=[{'id': 'tv/1', 'paired_at': '2027-01-02T10:00:00Z', 'last_seen_at': None}], recording='on')
    page.locator('.gm-bar').get_by_role('status').filter(has_text='Télé reliée').wait_for()
    page.get_by_role('status', name='Enregistrement en cours').wait_for()
    assert page.locator('.gm-bar .rec-dot').is_visible()
    page.close()


def test_a_card_x_played_alerts_the_gm_until_read_and_the_gm_can_play_one(server, browser):
    page, table = arrive(browser, server)
    table.push('x_card.played', {}, 4)
    alert = page.get_by_role('alert').filter(has_text='carte X')
    alert.wait_for()
    alert.get_by_role('button', name='Compris').click()
    alert.wait_for(state='detached')
    table.push('x_card.played', {}, 5)  # une autre carte, plus tard : elle alerte de nouveau
    alert.wait_for()
    alert.get_by_role('button', name='Compris').click()
    alert.wait_for(state='detached')
    page.get_by_role('button', name='Carte X').click()
    assert table.command('x_card.play')
    page.close()


def test_tools_menu_holds_six_groups_and_each_entry_opens_its_tool(server, browser):
    page, table = arrive(browser, server)
    menu = open_tools(page)
    assert [t.strip() for t in menu.get_by_role('heading', level=2).all_text_contents()] == GROUPS
    assert menu.get_by_role('link', name='Ouvrir l’écran TV').get_attribute('href') == f'/sessions/{SESSION}/tv'
    assert menu.get_by_role('link', name='Écran de présentation').get_attribute('href') == f'/sessions/{SESSION}/screen'
    assert menu.get_by_role('button', name='Reprendre la main').count() == 0  # MJ humain : rien à reprendre
    page.get_by_role('button', name='Fermer le menu').click()
    for entry, title in ENTRIES.items():
        if entry == 'Demander conseil':
            continue  # agents non reliés : l'entrée n'existe que pour un MJ humain, testée à part
        menu = open_tools(page)
        menu.get_by_role('button', name=entry).click()
        bar_title = page.locator('.gm-bar .screen-name')
        bar_title.wait_for()
        assert bar_title.text_content().strip() == title
        assert page.get_by_role('dialog', name='Outils').count() == 0
        page.get_by_role('button', name='Retour à la table').click()
        page.get_by_role('textbox', name='Raconter…').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_tools_menu_holds_the_consult_form_with_linked_agents_and_its_answer_is_a_card_on_the_right(server, browser):
    page, table = arrive(browser, server, agents_ready=True)
    page.route('**/consult/narrator', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'action_id': 'action/abc'})))
    page.route('**/actions/abc', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'status': 'completed', 'result': {'narrative': 'Maëlle pourrait avouer.'}})))
    open_tools(page).get_by_role('button', name='Demander conseil').click()
    page.get_by_label('Votre question').fill('Que fait Maëlle ?')
    page.get_by_role('button', name='Demander', exact=True).click()
    page.get_by_role('button', name='Retour à la table').click()
    card = page.get_by_role('region', name='Conseil du MJ IA')
    card.get_by_text('Maëlle pourrait avouer.').wait_for()
    assert card.bounding_box()['x'] > 640  # à droite de l'écran
    page.close()


def test_narration_has_the_story_and_the_field_with_a_recipient_a_roll_and_publish(server, browser):
    page, table = arrive(browser, server)
    composer = page.get_by_role('form', name='Raconter')
    select = composer.get_by_role('combobox', name='À')
    assert [o.strip().split(' · ')[0] for o in select.locator('option').all_inner_texts()] == ['À : toute la table', 'À : Lyra (privé)', 'À : Bram (privé)']
    assert composer.get_by_role('button', name='⚄ Demander un jet').is_visible() and composer.get_by_role('button', name='Publier').is_visible()
    assert page.get_by_role('log', name='Fil de l’aventure').is_visible()
    # Le formulaire à part du message privé a quitté l'écran ; l'ancienne barre rapide aussi.
    assert page.get_by_label('🔒 Message privé').count() == 0 and page.get_by_role('region', name='Actions rapides du MJ').count() == 0
    page.route('**/narrations', lambda route: (table.sent.append({'type': 'narration', 'payload': route.request.post_data_json}), route.fulfill(status=200, content_type='application/json', body='{}')))
    composer.get_by_role('textbox', name='Raconter…').fill('La porte du phare est fermée.')
    composer.get_by_role('button', name='Publier').click()
    assert table.command('narration')['payload'] | {'operation_id': None} == {'text': 'La porte du phare est fermée.', 'visibility': 'public', 'lang': 'fr'} | {'operation_id': None}
    page.close()


def test_a_private_message_goes_through_the_recipient_selector(server, browser):
    page, table = arrive(browser, server)
    composer = page.get_by_role('form', name='Raconter')
    composer.get_by_role('combobox', name='À').select_option(index=1)
    composer.get_by_role('textbox', name='Raconter…').fill('Tu remarques une clé rouillée.')
    composer.get_by_role('button', name='Publier').click()
    sent = table.command('chat.send')['payload']
    assert sent['text'] == 'Tu remarques une clé rouillée.' and sent['to'] == ALICE
    assert not [c for c in table.sent if c['type'] == 'narration'], table.sent  # jamais publié à toute la table
    page.close()


def test_a_chosen_recipient_survives_opening_a_tool_and_never_falls_back_to_the_whole_table(server, browser):
    page, table = arrive(browser, server)
    narrations = []
    page.on('request', lambda r: narrations.append(r.url) if r.url.split('?')[0].endswith('/narrations') and r.method == 'POST' else None)
    composer = page.get_by_role('form', name='Raconter')
    composer.get_by_role('combobox', name='À').select_option(index=1)
    composer.get_by_role('textbox', name='Raconter…').fill('SECRET pour Alice')
    page.get_by_role('button', name='⚄ Demander un jet').click()
    page.get_by_role('button', name='Retour à la table').click()
    composer = page.get_by_role('form', name='Raconter')
    assert composer.get_by_role('textbox', name='Raconter…').input_value() == 'SECRET pour Alice'
    assert composer.get_by_role('combobox', name='À').input_value() == ALICE  # le destinataire revient avec le brouillon
    composer.get_by_role('button', name='Publier').click()
    sent = table.command('chat.send')['payload']
    assert sent['text'] == 'SECRET pour Alice' and sent['to'] == ALICE
    assert not narrations, narrations  # aucune narration publique
    page.close()


def test_the_gm_writes_in_out_of_game_and_hands_a_document_even_after_visiting_it(server, browser):
    page, table = arrive(browser, server)
    open_tool(page, 'Discussion de la partie (dont hors-jeu)')
    page.get_by_role('button', name='# Hors-jeu').click()
    page.get_by_role('textbox', name='Votre message').fill('Pause dans dix minutes ?')
    page.get_by_role('button', name='Envoyer le message').click()
    sent = table.command('chat.send')['payload']
    assert sent['text'] == 'Pause dans dix minutes ?' and sent['channel'] == 'ooc' and not sent.get('to')
    back_to_table(page)
    # Le salon gardé est « Hors-jeu » : « Remettre un document » écrit quand même dans l'aventure, vers le joueur choisi.
    open_tool(page, 'Remettre un document')
    form = page.get_by_role('region', name='Chat de la partie')
    form.get_by_label('Destinataire').select_option(ALICE)
    form.get_by_label('Remettre comme document').check()
    form.get_by_label('Titre du document').fill('La carte du baron')
    page.get_by_role('textbox', name='🔒 Message privé').fill('Voici la carte.')
    page.get_by_role('button', name='Envoyer en privé').click()
    sent = [c for c in table.sent if c['type'] == 'chat.send'][-1]['payload']
    assert sent['channel'] == 'adventure' and sent['to'] == ALICE and sent['document_title'] == 'La carte du baron'
    page.close()


def test_ask_a_roll_opens_the_hidden_rolls_tool(server, browser):
    page, table = arrive(browser, server)
    page.get_by_role('button', name='⚄ Demander un jet').click()
    assert page.locator('.gm-bar .screen-name').text_content().strip() == 'Jets cachés et demandes de jet'
    page.close()


def test_narration_right_column_scene_next_scene_players_and_edit(server, browser):
    page, table = arrive(browser, server)
    scene = page.get_by_role('region', name='Scène en cours')
    assert scene.evaluate('e => getComputedStyle(e).position') == 'static'  # la carte n'est pas l'encart « Nouvelle scène » superposé
    assert 'Les urnes sont scellées.' in scene.inner_text() and 'La salle des urnes' in scene.inner_text() and 'Récupérer la relique' in scene.inner_text()
    assert scene.get_by_role('button', name='Scène suivante : Le phare').is_visible()
    page.route('**/scenes/b/launch', lambda route: (table.sent.append({'type': 'launch', 'payload': route.request.post_data_json}), route.fulfill(status=200, content_type='application/json', body='{}')))
    scene.get_by_role('button', name='Scène suivante : Le phare').click()
    assert table.command('launch')
    players = page.get_by_role('region', name='Joueurs')
    assert 'Lyra' in players.inner_text() and 'PV 9 / 24' in players.inner_text() and 'Bram' in players.inner_text()
    scene.get_by_role('button', name='Modifier').click()
    assert page.locator('.gm-bar .screen-name').text_content().strip() == 'Scénario'
    page.get_by_role('textbox', name='Scène en cours').fill('Les urnes sont ouvertes.')
    page.get_by_role('button', name='Enregistrer').click()
    assert table.command('notes.update')['payload']['notes']['current_scene'] == 'Les urnes sont ouvertes.'
    page.close()


def test_with_an_ai_gm_the_host_sees_the_same_screen_read_only_and_takes_over_from_the_menu(server, browser):
    page, table = arrive(browser, server, wide=False, gm_type='ai', agents_ready=True)
    page.route('**/console/ai/take-over', lambda route: (table.sent.append({'type': 'take-over', 'payload': route.request.post_data_json}), route.fulfill(status=200, content_type='application/json', body='{}')))
    assert page.get_by_role('form', name='Raconter').count() == 0  # lecture seule : pas de champ
    assert page.get_by_role('region', name='Scène en cours').get_by_role('button', name='Modifier').count() == 0
    assert page.get_by_text('Le MJ IA mène la partie : vous observez.').is_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')  # les trois modes de l'hôte tiennent en 390 px
    menu = open_tools(page)
    first = menu.locator('ul').first.get_by_role('button')
    assert first.text_content().strip().endswith('Reprendre la main')
    page.once('dialog', lambda dialog: dialog.accept())
    first.click()
    assert table.command('take-over')
    page.close()


def test_exploration_and_combat_keep_their_tools_in_the_new_frame(server, browser):
    for mode, marker in (('exploration', 'Éléments cachés'), ('combat', 'Initiative')):
        page, table = arrive(browser, server, mode)
        page.get_by_role('heading', name=marker, exact=True).wait_for()
        assert page.get_by_role('form', name='Raconter').is_visible()
        page.close()
