"""YVE-554 (écrans simplifiés, lot 3), skill jdr-revue-fuites : le message « À : Brunhild » du champ « Raconter… » du MJ
n'arrive qu'au joueur de Brunhild, vérifié côté second joueur.

Vraie table (uvicorn, bundle construit, WebSocket) comme tests/test_hidden_tab_browser.py : le MJ, Brunhild et Bram ont
chacun leur navigateur ; seuls le hub (contexte, appartenance, présence) et la vérification des jetons sont remplacés."""
from time import time
from types import SimpleNamespace
from uuid import uuid4

from rpg_table.browser import digest
from tests.test_hidden_tab_browser import BRUNHILD, PLAYER, open_as, seat
from tests.test_tv_browser import HOST, browser, shot, table  # noqa: F401 (fixtures)

BOB = 'user/' + str(uuid4())
BRAM = 'characters:character/' + str(uuid4())
SECRET = 'La clé est sous le tapis (pour toi seule).'
PUBLIC = 'La porte du phare est fermée.'


def seat_three(table):
    cookies, beats = seat(table)
    app = table.app
    verify, membership = app.state.identity.verify, app.state.hub.membership
    table.names[BRAM] = 'Bram'
    table.context['participants'].append({'user_id': BOB, 'role': 'player', 'character_ref': BRAM})
    table.context['total'] = 3

    async def identity(token, audience='rpg-table'):
        if token == 'bob-token':
            return {'sub': BOB, 'token_use': 'user', 'exp': time() + 900, 'campaigns': {table.context['campaign_ref']: 'player'},
                    'scope': ['table:read', 'table:state', 'table:write']}
        return await verify(token, audience)

    async def member(subject, campaign, rid):
        if subject == BOB:
            return SimpleNamespace(active=True, role='player')
        return await membership(subject, campaign, rid)
    app.state.identity.verify, app.state.hub.membership = identity, member
    value = 'bob-cookie-' + str(uuid4())
    with app.state.browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)', (digest(value), 'bob-token', BOB, time() + 900))
        db.execute('INSERT INTO browser_presence VALUES (?,?,?,?,?,?,0)',
                   (digest(value), 'session/' + table.session, 'bob-presence', BOB, BRAM, time() + 900))
    cookies['bob'] = {'name': app.state.browser.cookie, 'value': value, 'url': table.origin}
    return cookies


def test_a_message_to_brunhild_reaches_only_brunhild_and_a_public_one_reaches_both(table, browser):
    cookies = seat_three(table)
    contexts = []
    try:
        gm_context, gm = open_as(table, browser, cookies['gm'])
        contexts.append(gm_context)
        brunhild_context, brunhild = open_as(table, browser, cookies['player'], viewport=(390, 844))
        contexts.append(brunhild_context)
        bram_context, bram = open_as(table, browser, cookies['bob'], viewport=(390, 844))
        contexts.append(bram_context)
        for page in (brunhild, bram):  # première arrivée : le tutoriel de 3 cartes
            page.get_by_role('button', name='Passer', exact=True).click(timeout=15000)
        composer = gm.get_by_role('form', name='Raconter')
        composer.get_by_role('combobox', name='À').select_option(label='À : Brunhild (privé) · texte seul')
        composer.get_by_role('textbox', name='Raconter…').fill(SECRET)
        composer.get_by_role('button', name='Publier').click()
        brunhild.get_by_text(SECRET).first.wait_for(timeout=15000)
        gm.get_by_text(SECRET).first.wait_for()  # le MJ garde sa trace
        # Le message public suivant arrive aux deux : quand Bram l'a, tout ce qui précédait lui est arrivé aussi.
        composer.get_by_role('combobox', name='À').select_option(label='À : toute la table')
        composer.get_by_role('textbox', name='Raconter…').fill(PUBLIC)
        composer.get_by_role('button', name='Publier').click()
        bram.get_by_text(PUBLIC).first.wait_for(timeout=15000)
        brunhild.get_by_text(PUBLIC).first.wait_for(timeout=15000)
        assert SECRET not in bram.content(), 'le second joueur a reçu le message privé'
        assert bram.get_by_text(SECRET).count() == 0
        # Ni dans l'historique que le second joueur relit : l'API des évènements de sa session.
        rows = bram.evaluate(f"fetch('/api/v1/sessions/{table.session}/events?limit=200').then(r => r.text())")
        assert SECRET not in rows and PUBLIC in rows
        assert not any(page.errors for page in (gm, brunhild, bram))
    finally:
        for context in contexts:
            context.close()


DRAFT = 'Un mot à Brunhild seule, écrit avant d’ouvrir un outil.'
OOC = 'Pause de cinq minutes, on reprend à la porte.'


def test_a_private_draft_stays_private_after_a_tool_and_the_gm_still_writes_out_of_game(table, browser):
    cookies = seat_three(table)
    contexts = []
    try:
        gm_context, gm = open_as(table, browser, cookies['gm'])
        contexts.append(gm_context)
        brunhild_context, brunhild = open_as(table, browser, cookies['player'], viewport=(390, 844))
        contexts.append(brunhild_context)
        bram_context, bram = open_as(table, browser, cookies['bob'], viewport=(390, 844))
        contexts.append(bram_context)
        for page in (brunhild, bram):
            page.get_by_role('button', name='Passer', exact=True).click(timeout=15000)
        composer = gm.get_by_role('form', name='Raconter')
        composer.get_by_role('combobox', name='À').select_option(label='À : Brunhild (privé) · texte seul')
        composer.get_by_role('textbox', name='Raconter…').fill(DRAFT)
        gm.get_by_role('button', name='⚄ Demander un jet').click()  # le champ est démonté pendant l'outil
        gm.get_by_role('button', name='Retour à la table').click()
        composer = gm.get_by_role('form', name='Raconter')
        assert composer.get_by_role('combobox', name='À').input_value().startswith('user/')  # toujours Brunhild, pas « toute la table »
        composer.get_by_role('button', name='Publier').click()
        brunhild.get_by_text(DRAFT).first.wait_for(timeout=15000)
        # Le MJ écrit aussi en hors-jeu, depuis ☰ Outils, et le second joueur le lit dans son salon.
        gm.get_by_role('button', name='Outils', exact=True).click()
        gm.get_by_role('dialog', name='Outils').get_by_role('button', name='Discussion de la partie (dont hors-jeu)').click()
        gm.get_by_role('button', name='# Hors-jeu').click()
        gm.get_by_role('textbox', name='Votre message').fill(OOC)
        gm.get_by_role('button', name='Envoyer le message').click()
        bram.wait_for_function("""async ([session, text]) => (await (await fetch(`/api/v1/sessions/${session}/chat?channel=ooc`)).text()).includes(text)""",
                               arg=[table.session, OOC], timeout=15000)
        rows = bram.evaluate(f"fetch('/api/v1/sessions/{table.session}/events?limit=200').then(r => r.text())")
        assert DRAFT not in rows and DRAFT not in bram.content(), 'le brouillon privé est parti à toute la table'
        assert not any(page.errors for page in (gm, brunhild, bram))
    finally:
        for context in contexts:
            context.close()


HIDDEN = 'Trappe sous le varech'


def test_a_hidden_element_reaches_no_player_before_reveal_and_reaches_both_after(table, browser):
    """YVE-555, skill jdr-revue-fuites : « Caché ici » ne révèle qu'au clic de « Révéler ». Avant, ni la page ni l'API des évènements
    des deux joueurs ne portent le nom de l'élément ; après, les deux le reçoivent."""
    cookies = seat_three(table)
    contexts = []
    try:
        gm_context, gm = open_as(table, browser, cookies['gm'])
        contexts.append(gm_context)
        brunhild_context, brunhild = open_as(table, browser, cookies['player'], viewport=(390, 844))
        contexts.append(brunhild_context)
        bram_context, bram = open_as(table, browser, cookies['bob'], viewport=(390, 844))
        contexts.append(bram_context)
        for page in (brunhild, bram):
            page.get_by_role('button', name='Passer', exact=True).click(timeout=15000)
        gm.get_by_role('group', name='Mode de la table').get_by_role('button', name='Exploration').click()
        gm.get_by_role('button', name='Outils', exact=True).click()
        gm.get_by_role('dialog', name='Outils').get_by_role('button', name='Éléments et lieux').click()
        gm.get_by_label('Nom').fill(HIDDEN)
        gm.get_by_role('button', name='Ajouter (caché)').click()
        gm.get_by_role('button', name='Retour à la table').click()
        hidden = gm.get_by_role('region', name='Caché ici')
        hidden.get_by_text(HIDDEN).wait_for(timeout=15000)
        for page in (brunhild, bram):
            page.locator('.mode-pill, .bar').first.wait_for()
        brunhild.wait_for_timeout(1500)  # le temps à la création cachée d'arriver, si elle fuyait
        for page in (brunhild, bram):
            assert HIDDEN not in page.content(), 'l’élément caché est arrivé au joueur avant « Révéler »'
            rows = page.evaluate(f"fetch('/api/v1/sessions/{table.session}/events?limit=200').then(r => r.text())")
            assert HIDDEN not in rows
        hidden.get_by_role('button', name=f'Révéler {HIDDEN}').click()
        shot(gm, 'yve555-reveal-1280')
        for page in (brunhild, bram):
            page.get_by_text(HIDDEN).first.wait_for(timeout=15000)
        assert hidden.get_by_text(HIDDEN).count() == 0  # plus caché : il quitte la liste
        assert not any(page.errors for page in (gm, brunhild, bram))
    finally:
        for context in contexts:
            context.close()
