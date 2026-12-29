"""Module de règles de la campagne lu par la table (CDC Systèmes de règles multiples, lot 2, SR-3 et SR-12).

La table ne garde aucune liste propre à la 5e : pastilles d'action, repos, dés, caractéristiques, compétences et pièces
viennent du module ; un autre module (trois actions par tour, sans réaction) change ce que la table accepte."""
import httpx

from tests.support.rules_module import other_module, serving_module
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
