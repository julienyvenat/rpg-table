"""Test de Julien (YVE-543), sur la vraie table : Brunhild, Corentin (sans statistiques) et Gwen sont sur la carte. Le MJ
voit Corentin signalé avant de lancer l'initiative, le refus nomme Corentin s'il le garde, les autres combattent sans lui ;
après le combat la table propose de revenir en exploration, et un pion retiré disparaît aussi du téléphone de la joueuse.

Vraie table (uvicorn, bundle construit, cookies de session navigateur, WebSocket) ; seuls le hub, la vérification des
jetons et les sources de statistiques sont remplacés (voir test_hidden_tab_browser.py). TABLE_SCREENSHOTS=<dossier>
garde les captures.
"""
from uuid import uuid4

from rpg_table.errors import TableError
from tests.test_drawing_live_browser import until
from tests.test_hidden_tab_browser import BRUNHILD, open_as, seat
from tests.test_modes_browser import HELP_SEEN_ANY, open_tool, see_map
from tests.test_tv_browser import browser, shot, table  # noqa: F401 (fixtures)

CORENTIN, GWEN = 'codex:npc/corentin', 'codex:npc/gwen'
VERSION = '''() => document.querySelector('.map-panel rpg-battlemap')?.snapshot?.version'''
TOKENS = '''() => (document.querySelector('rpg-battlemap')?.snapshot?.tokens || []).map(t => t.name.fr)'''


def place(table):
    """Corentin n'a pas de `stat_block` (comme dans la démo) ; Gwen, cachée aux joueurs, en a un."""
    sources = table.app.state.sources

    async def npc(ref, context, rid, **options):
        return {'name': {'fr': ref.split('/')[-1].title()}}

    async def mechanics(token, context, rid, *, owners=None):
        if token['source_ref'] == CORENTIN:
            raise TableError(422, code='insufficient_data')
        return {'bonus': 2, 'walk_speed_ft': 30, 'provenance': {'edition_id': context['edition_id'],
                'sources': {'license': 'CC-BY-4.0', 'attribution': 'Test'}}}
    sources.npc, sources.combat_mechanics = npc, mechanics
    version = table.host.get('/state').json()['version']
    tokens = [{'id': 'token/' + str(uuid4()), 'source_ref': ref, 'name': {'fr': name}, 'x': x, 'y': 2, 'visibility': seen}
              for ref, name, x, seen in ((BRUNHILD, 'Brunhild', 1, 'public'), (CORENTIN, 'Corentin', 3, 'public'), (GWEN, 'Gwen', 5, 'gm'))]
    state = {'map': {'width': 12, 'height': 8, 'cell_size': 32, 'distance_per_cell': 5, 'unit': 'ft'}, 'tokens': tokens, 'phase': 'narrative'}
    answer = table.host.put('/state', json={'operation_id': str(uuid4()), 'expected_version': version, 'state': state})
    assert answer.status_code == 200, answer.text
    mode(table, 'exploration')
    return {t['name']['fr']: t['id'] for t in tokens}


def mode(table, value):
    version = table.host.get('/state').json()['version']
    assert table.host.post('/mode', json={'operation_id': str(uuid4()), 'expected_version': version, 'mode': value}).status_code == 200


def row(page, name):
    return page.locator('.combat-launcher .participants li', has_text=name)


def test_the_gm_leaves_out_a_token_without_stats_fights_then_removes_it_everywhere(table, browser):
    cookies, _ = seat(table)
    ids = place(table)
    gm_context, gm = open_as(table, browser, cookies['gm'])
    phone_context, phone = open_as(table, browser, cookies['player'], viewport=(390, 844), init=HELP_SEEN_ANY)  # YVE-552 : tutoriel déjà vu
    gm.get_by_role('button', name='Combat', exact=True).click()
    launcher = gm.locator('.combat-launcher')
    launcher.wait_for(timeout=15000)
    # En vue dès l'entrée en combat : le bouton est dans la fenêtre sans défiler.
    launch = launcher.get_by_role('button', name='Lancer l’initiative')
    box = launch.bounding_box()
    assert box and 0 <= box['y'] and box['y'] + box['height'] <= 900, box
    until(gm, lambda: 'sans statistiques' in row(gm, 'Corentin').inner_text())
    assert not row(gm, 'Corentin').get_by_role('checkbox').is_checked()
    assert row(gm, 'Brunhild').get_by_role('checkbox').is_checked() and row(gm, 'Gwen').get_by_role('checkbox').is_checked()
    assert 'sans statistiques' not in row(gm, 'Gwen').inner_text()
    shot(gm, 'yve543-1-participants')

    # Le MJ garde Corentin quand même : le refus, en français, le nomme sous le bouton ; rien n'est lancé.
    row(gm, 'Corentin').get_by_role('checkbox').check()
    launch.click()
    refusal = launcher.locator('.refusal')
    refusal.wait_for(timeout=10000)
    assert '« Corentin »' in refusal.inner_text() and 'statistiques de combat' in refusal.inner_text()
    assert 'insufficient_data' not in refusal.inner_text()
    assert table.host.get('/state').json()['phase'] != 'combat'
    assert not gm.locator('.notice').count()  # pas de second message, général, en haut de l'écran
    shot(gm, 'yve543-2-refus')

    # Sans Corentin, Brunhild et Gwen combattent.
    row(gm, 'Corentin').get_by_role('checkbox').uncheck()
    launch.click()
    gm.get_by_role('button', name='Tour suivant').wait_for(timeout=10000)
    order = [e['token_id'] for e in table.host.get('/state').json()['combat']['order']]
    assert sorted(order) == sorted([ids['Brunhild'], ids['Gwen']])
    assert not launcher.locator('.refusal').count()
    version = table.host.get('/state').json()['version']
    gm.get_by_role('button', name='Tour suivant').click()
    assert until(gm, lambda: (gm.evaluate(VERSION) or 0) > version)
    # Pendant le combat aussi, le MJ retire un pion : il quitte l'initiative, le combat continue.
    card = gm.get_by_role('region', name='Combat en cours')  # YVE-555 : pendant le combat, la carte Initiative remplace le lanceur
    card.locator('summary', has_text='Pions sur la carte').click()
    gm.once('dialog', lambda dialog: dialog.accept())
    card.get_by_role('button', name='Retirer Gwen').click()
    assert until(gm, lambda: [e['token_id'] for e in table.host.get('/state').json()['combat']['order']] == [ids['Brunhild']])
    assert until(gm, lambda: not card.get_by_role('button', name='Retirer Gwen').count())
    gm.get_by_role('button', name='Fin du combat').click()

    # Après le combat : la table propose de revenir en exploration, en un clic.
    back = launcher.get_by_role('button', name='Revenir en exploration')
    assert until(gm, lambda: 'Combat terminé' in launcher.inner_text())
    shot(gm, 'yve543-3-fin')
    back.click()
    until(gm, lambda: table.host.get('/state').json()['mode'] == 'exploration')
    assert not gm.locator('.combat-launcher').count()

    # Retirer un pion : annuler la confirmation ne retire rien ; confirmer le retire de tous les écrans.
    see_map(phone)  # YVE-552 : ☰ Carte
    phone.locator('rpg-battlemap').wait_for(timeout=15000)
    assert until(phone, lambda: 'Corentin' in phone.evaluate(TOKENS))
    open_tool(gm, 'Pions')  # YVE-555 : la liste des pions (et « Retirer ») est dans ☰ Préparation
    remove = gm.get_by_role('button', name='Retirer Corentin')
    gm.once('dialog', lambda dialog: dialog.dismiss())
    remove.click()
    gm.wait_for_timeout(300)
    assert len(table.host.get('/state').json()['tokens']) == 2
    messages = []
    gm.once('dialog', lambda dialog: (messages.append(dialog.message), dialog.accept()))
    remove.click()
    assert until(gm, lambda: not gm.get_by_role('button', name='Retirer Corentin').count())
    assert 'Corentin' in messages[0] and 'tous les écrans' in messages[0]
    assert [t['name']['fr'] for t in table.host.get('/state').json()['tokens']] == ['Brunhild']
    assert until(phone, lambda: phone.evaluate(TOKENS) == ['Brunhild'])
    shot(phone, 'yve543-4-telephone')
    assert gm.errors == [] and phone.errors == []
    gm_context.close()
    phone_context.close()
