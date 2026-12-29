"""Module de règles de la campagne lu par la table (CDC Systèmes de règles multiples, lot 2, SR-3 et SR-12).

La table ne garde aucune liste propre à la 5e : pastilles d'action, repos, dés, caractéristiques, compétences et pièces
viennent du module ; un autre module (trois actions par tour, sans réaction) change ce que la table accepte."""
import httpx

from tests.support.rules_module import SF2E, other_module, serving_module
from tests.test_battlemap import operation
from tests.test_combat import configured, next_turn, snapshot, start
from tests.test_identification import spend, with_module
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)

THREE_ACTIONS = [{'id': 'action', 'count': 3, 'timing': 'own_turn', 'label': 'Action', 'rules': []},
                 {'id': 'reaction', 'count': 1, 'timing': 'any_time', 'label': 'Réaction', 'rules': []}]


def module(live, who='gm', lang='fr'):
    response = live.client.get(path(live, 'rules/module'), headers=auth(live, who), params={'lang': lang})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_table_serves_the_module_of_the_campaign(live, monkeypatch):
    _, metrics = configured(live, monkeypatch)
    with_module(metrics)
    view = module(live, 'alice')
    assert view['available'] is True and view['module']['id'] == 'dnd5e-srd-5.2.1'
    assert [(s['id'], s['count'], s['timing'], s['label']) for s in view['per_turn']] == [
        ('action', 1, 'own_turn', 'Action'), ('bonus', 1, 'own_turn', 'Action bonus'), ('reaction', 1, 'any_time', 'Réaction')]
    assert view['movement'] == {'label': 'Déplacement'}
    assert [(r['id'], r['unit'], r['label']) for r in view['rests']] == [
        ('short', 'short_rest', 'Repos court'), ('long', 'long_rest', 'Repos long')]
    assert view['dice'] == {'count': 1, 'faces': 20} and view['modes'][0] == {'id': 'normal', 'label': 'Normal'}
    assert {m['id']: m['label'] for m in view['modes']}['advantage'] == 'Avantage'
    assert [d['id'] for d in view['degrees']] == ['failure', 'success']
    assert view['natural_results']['attack_roll']['20'] == {'id': 'critical_hit', 'label': 'Coup critique'}
    assert view['natural_always'] == {} and view['saves'] == []  # en 5e, le critique ne vaut que pour l'attaque
    assert view['abilities'][4] == {'id': 'wis', 'label': 'Sagesse', 'abbreviation': 'SAG'}
    assert {'id': 'stealth', 'ability': 'dex', 'label': 'Discrétion'} in view['skills'] and len(view['skills']) == 18
    assert [c['abbreviation'] for c in view['coins']] == ['pp', 'po', 'pe', 'pa', 'pc'] and view['coins'][1]['value'] == 100
    assert view['change'] == ['gp', 'sp', 'cp']  # a price is shown in these coins
    assert view['meters_per_foot'] == 0.3
    assert module(live, 'alice', 'en')['abilities'][4]['abbreviation'] == 'WIS'


def test_without_rpg_rules_nothing_is_assumed(live, monkeypatch):
    _, metrics = configured(live, monkeypatch)
    metrics.origins = {'rules': 'https://rules.test'}
    metrics.transports, metrics.transport = {'rules': httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError('down')))}, None
    assert module(live) == {'available': False}


def test_a_module_with_three_actions_and_no_bonus_drives_the_turn(live, monkeypatch):
    ids, metrics = configured(live, monkeypatch)
    with_module(metrics, other_module(THREE_ACTIONS))
    hero, wolf = ids
    start(live, ids)  # the wolf acts first
    for _ in range(4):  # three actions, a fourth tap changes nothing
        assert spend(live, wolf, 'action').status_code == 200
    assert snapshot(live)['combat']['spent'] == {wolf: ['action', 'action', 'action']}
    assert spend(live, wolf, 'bonus').status_code == 422  # no bonus action in this module
    assert spend(live, hero, 'reaction', 'alice').status_code == 200
    assert spend(live, wolf, 'action', used=False).status_code == 200
    assert snapshot(live)['combat']['spent'] == {wolf: ['action', 'action'], hero: ['reaction']}
    next_turn(live)
    assert snapshot(live)['combat']['spent'] == {wolf: ['action', 'action']}


def test_marking_a_pip_waits_for_rpg_rules(live, monkeypatch):
    ids, metrics = configured(live, monkeypatch)
    start(live, ids)
    response = spend(live, ids[1], 'action')  # no rules module reachable: nothing to check the pip against
    assert response.status_code == 503 and response.json()['error']['code'] == 'rules_unavailable'
    assert snapshot(live)['combat'].get('spent', {}) == {}


def test_a_starfinder_campaign_shows_three_actions_four_degrees_and_no_advantage(live, monkeypatch):
    """Test du CDC (§13, lot 4) : le module Starfinder 2e de rpg-rules, tel qu'il le sert, donne à la table trois actions et
    une réaction, quatre degrés de réussite nommés, un seul mode de jet (aucun avantage) et ses trois sauvegardes."""
    _, metrics = configured(live, monkeypatch)
    with_module(metrics, SF2E)
    view = module(live, 'alice')
    assert view['module']['id'] == 'sf2e-player-core'
    assert [(s['id'], s['count'], s['timing'], s['label']) for s in view['per_turn']] == [
        ('action', 3, 'own_turn', 'Action'), ('reaction', 1, 'any_time', 'Réaction')]
    assert view['movement'] == {'label': 'Marcher rapidement (1 action)'}
    assert [(d['id'], d['label']) for d in view['degrees']] == [
        ('critical_failure', 'Échec critique'), ('failure', 'Échec'), ('success', 'Succès'), ('critical_success', 'Succès critique')]
    assert view['modes'] == [{'id': 'normal', 'label': 'normal'}] and view['dice'] == {'count': 1, 'faces': 20}
    assert [s['label'] for s in view['saves']] == ['Vigueur', 'Réflexes', 'Volonté']
    assert {'id': 'computers', 'ability': 'int', 'label': 'Informatique'} in view['skills']
    # Un 20 naturel améliore le degré de tout test : la table peut le dire d'un dé lancé seul ; pas en 5e (attaque seule).
    assert view['natural_always'] == {'20': {'id': 'degree_up', 'label': '20 naturel : un degré de mieux'},
                                      '1': {'id': 'degree_down', 'label': '1 naturel : un degré de moins'}}
    assert [c['name'] for c in view['coins']] == ['Crédit'] and view['meters_per_foot'] is None  # module 1.0.0, sans grille


def test_moving_in_metres_converts_with_the_feet_of_the_module(live, monkeypatch):
    """SR-3 (YVE-506) : la table convertit les mètres de la carte avec `grid.zones.meters_per_foot` du module, et ne
    garde 0,3 m par pied qu'à défaut. Ici un module à 0,25 m par pied : une case de 1,5 m coûte 6 pieds, pas 5."""
    from copy import deepcopy
    from tests.support.rules_module import FACETS
    ids, metrics = configured(live, monkeypatch)
    facets = deepcopy(FACETS)
    for lang in ('en', 'fr'):
        facets[f'grid/{lang}']['data']['zones']['meters_per_foot'] = 0.25
    with_module(metrics, facets)
    start(live, ids)
    next_turn(live)  # the hero's turn
    route = path(live, 'tokens/' + ids[0][6:] + '/move')
    response = live.client.post(route, headers=auth(live, 'alice'), json=operation(snapshot(live)['version']) | {'x': 2, 'y': 1})
    assert response.status_code == 200, response.text
    assert snapshot(live)['combat']['moved_ft'] == 6
