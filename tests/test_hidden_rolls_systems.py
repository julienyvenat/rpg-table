"""Jets cachés selon le module de la campagne (CDC Systèmes de règles multiples, SR-1 et SR-3, lot 5 bis).

L'issue d'un jet caché qui a une difficulté vient du moteur de règles (`POST …/resolve`, action `ability_check`) ; la
table n'y met ni « total ≥ DD » ni degré de la 5e. Sans moteur, le repli réussite ou échec reste, signalé."""
import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import httpx
from sqlmodel import Session, select

from rpg_table.hidden_rolls import group_outcome
from rpg_table.store import JournalDelivery
from tests.support.rules_module import FACETS, SF2E, module_response
from tests.test_hidden_rolls import auth, no_leak, path, requested, secret, step
from tests.test_rooms import live  # noqa: F401 (fixture)

DEGREES = ['critical_failure', 'failure', 'success', 'critical_success']


def sf_degree(total, dc, natural):
    """Les quatre degrés de Starfinder 2e : ±10 autour du DD, un 20 ou un 1 naturel déplace d'un degré."""
    index = 3 if total >= dc + 10 else 2 if total >= dc else 0 if total <= dc - 10 else 1
    return DEGREES[max(0, min(3, index + {20: 1, 1: -1}.get(natural, 0)))]


class Engine:
    """Un rpg-rules qui sert le module et résout `ability_check` ; `system` : `sf2e` (degrés) ou `5e` (réussite ou non)."""

    def __init__(self, system='sf2e', down=False, facets=None):
        self.system, self.down, self.facets, self.requests = system, down, facets, []

    def __call__(self, request):
        response = module_response(request, self.facets or (SF2E if self.system == 'sf2e' else FACETS))
        if response is not None:
            return response
        if self.down or not request.url.path.endswith('/resolve'):
            raise httpx.ConnectError('down')
        body = json.loads(request.content)
        self.requests.append(body)
        action = body['action']
        assert action['kind'] == 'ability_check'
        modifiers = {r['creature']: r['modifier'] for r in action['rollers']}
        effects = []
        for roll in body['rolls']:
            creature = roll['id'].split(':', 1)[1]
            natural = roll['dice'][0]
            total = natural + modifiers[creature]
            effect = {'brick': 'outcome.d20_test', 'roll_id': roll['id'], 'creature': creature, 'total': total,
                      'natural': None, 'target': {'kind': 'dc', 'value': action['dc']}}
            if self.system == 'sf2e':
                degree = sf_degree(total, action['dc'], natural)
                effect |= {'degree': degree, 'success': DEGREES.index(degree) >= 2}
            else:
                effect |= {'degree': None, 'success': total >= action['dc']}
            effects.append(effect)
        return httpx.Response(200, json={'data': {'contract_version': '1', 'outcome': 'effects', 'effects': effects}})


def engine(live, **options):
    from tests.test_combat import Mechanics
    metrics, double = Mechanics(), Engine(**options)
    metrics.origins = {'rules': 'https://rules.test'}
    metrics.transports, metrics.transport = {'rules': httpx.MockTransport(double)}, None
    live.app.state.rooms.sources = metrics
    return double


def die(monkeypatch, face):
    monkeypatch.setattr('rpg_table.dice.secrets.randbelow', lambda sides: face - 1)


def gm_roll(live, **extra):
    response = live.client.post(path(live, 'hidden-rolls'), headers=auth(live),
                                json=secret(expression='1d20+15', difficulty=15, **extra))
    assert response.status_code == 200, response.text
    return response.json()


def test_a_starfinder_hidden_roll_takes_its_degree_from_the_engine(live, monkeypatch):
    double = engine(live)
    die(monkeypatch, 10)  # +15 contre DD 15 : total 25, dix de plus que le DD
    best = gm_roll(live)
    assert best['outcome'] == 'critical_success' and best['result']['total'] == 25
    assert best['result']['outcome_source'] == 'rules' and best['result']['outcome_label'] == 'Succès critique'
    action = double.requests[0]['action']
    assert action['dc'] == 15 and action['rollers'][0]['modifier'] == 15
    assert sorted(r['dice'][0] for r in double.requests[0]['rolls']) == list(range(1, 21))  # une réponse par face du d20
    assert len(double.requests) == 1 and {r['modifier'] for r in action['rollers']} == {15}
    die(monkeypatch, 1)  # un 1 naturel : total 16, un degré de moins
    worst = gm_roll(live)
    assert worst['outcome'] == 'failure' and worst['result']['outcome_label'] == 'Échec'


def test_the_gm_journal_names_the_degree_of_the_module(live, monkeypatch):
    engine(live)
    die(monkeypatch, 10)
    gm_roll(live)
    with Session(live.app.state.store.engine) as db:
        entries = [row.entry for row in db.exec(select(JournalDelivery)).all()]
    assert any('DD 15' in e['text'] and 'Succès critique' in e['text'] for e in entries if e['visibility'] == 'gm')


def test_in_5e_the_outcome_is_still_a_success_or_a_failure(live, monkeypatch):
    engine(live, system='5e')
    die(monkeypatch, 10)  # total 25 contre DD 15
    assert gm_roll(live)['outcome'] == 'success'
    die(monkeypatch, 1)  # total 16 contre DD 15
    assert gm_roll(live)['outcome'] == 'success'
    low = live.client.post(path(live, 'hidden-rolls'), headers=auth(live),
                           json=secret(expression='1d20+2', difficulty=15)).json()
    assert low['outcome'] == 'failure' and low['result']['outcome_source'] == 'rules'
    assert low['result']['outcome_label'] == 'Échec'


def test_without_the_engine_the_hidden_roll_falls_back_and_says_so(live, monkeypatch):
    engine(live, down=True)
    die(monkeypatch, 10)
    rolled = gm_roll(live)
    assert rolled['outcome'] == 'success' and rolled['result']['outcome_source'] == 'fallback'
    assert 'outcome_label' not in rolled['result']
    die(monkeypatch, 1)
    assert gm_roll(live)['outcome'] == 'success'  # 16 contre 15 : le repli ne connaît pas les degrés


def test_a_roll_without_difficulty_asks_nothing_of_the_engine(live, monkeypatch):
    double = engine(live)
    die(monkeypatch, 10)
    rolled = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret(difficulty=None)).json()
    assert rolled['outcome'] is None and 'outcome_source' not in rolled['result'] and double.requests == []


def test_a_requested_starfinder_roll_keeps_difficulty_and_degree_from_the_player_until_the_reveal(live, monkeypatch):
    engine(live)
    die(monkeypatch, 10)
    created = live.client.post(path(live, 'hidden-rolls'), headers=auth(live),
                               json=requested(live, expression='1d20+15', difficulty=15)).json()
    rolled = step(live, created['hidden_roll_id'], 'roll', 'alice')
    assert rolled.status_code == 200, rolled.text
    no_leak(rolled.json())
    for who in ('alice', 'bob'):
        for suffix in ('hidden-rolls', 'rolls', 'events'):
            seen = live.client.get(path(live, suffix), headers=auth(live, who)).json()
            no_leak(seen)
            assert 'critical' not in json.dumps(seen) and 'Succès critique' not in json.dumps(seen)
    gm_item = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items'][0]
    assert gm_item['outcome'] == 'critical_success'
    with Session(live.app.state.store.engine) as db:
        entries = [row.entry for row in db.exec(select(JournalDelivery)).all()]
    for entry in entries:
        if entry['visibility'] != 'gm':
            no_leak(entry)
            assert 'Succès critique' not in json.dumps(entry)
    assert step(live, created['hidden_roll_id'], 'reveal').status_code == 200
    shown = next(i for i in live.client.get(path(live, 'hidden-rolls'), headers=auth(live, 'bob')).json()['items']
                 if i['hidden_roll_id'] == created['hidden_roll_id'])
    assert shown['outcome'] == 'critical_success' and shown['difficulty'] == 15
    assert shown['result']['outcome_label'] == 'Succès critique' and 'outcome_source' not in shown['result']


def test_a_group_counts_every_degree_of_success():
    rule = {'numerator': 1, 'denominator': 2}
    members = [SimpleNamespace(outcome=o) for o in ('critical_success', 'failure', 'critical_failure', 'success')]
    outcome, summary = group_outcome(rule, members)
    assert outcome == 'success' and summary == {'members': 4, 'successes': 2, 'required': 2}
    assert group_outcome(rule, members[1:3])[0] == 'failure'


def post_roll(live, **fields):
    response = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=secret(**fields))
    assert response.status_code == 200, response.text
    return response.json()


def test_a_roll_the_engine_was_not_asked_about_is_not_called_a_fallback(live, monkeypatch):
    double = engine(live)
    die(monkeypatch, 10)
    two_dice = post_roll(live, expression='2d6+3', difficulty=10)
    assert two_dice['outcome'] == 'success' and two_dice['result']['outcome_source'] == 'not_judged'
    assert double.requests == []  # pas un seul d20 : le moteur n'est pas interrogé
    engine(live, down=True)
    asked = post_roll(live, expression='1d20+15', difficulty=15)
    assert asked['result']['outcome_source'] == 'fallback'  # interrogé, sans réponse : seul ce cas est un repli


def test_a_degree_the_module_does_not_name_is_a_success_or_a_failure_in_the_journal(live, monkeypatch):
    facets = deepcopy(SF2E)
    for lang in ('en', 'fr'):
        kernel = facets[f'resolution/{lang}']['data']['kernel']
        kernel['degrees'] = [d for d in kernel['degrees'] if d != 'critical_success']
    engine(live, facets=facets)
    die(monkeypatch, 10)
    rolled = post_roll(live, expression='1d20+15', difficulty=15)
    assert rolled['outcome'] == 'critical_success' and 'outcome_label' not in rolled['result']
    with Session(live.app.state.store.engine) as db:
        texts = [row.entry['text'] for row in db.exec(select(JournalDelivery)).all() if row.entry['visibility'] == 'gm']
    assert any('DD 15' in text and text.endswith('réussite') for text in texts), texts


def test_the_ai_gm_is_not_told_of_a_critical_for_a_natural_20_that_only_succeeds(live, monkeypatch):
    from rpg_table.claude_gm import ClaudeGm
    engine(live)
    die(monkeypatch, 20)
    rolled = post_roll(live, expression='1d20+0', difficulty=25)  # 20 contre 25 : un 20 naturel ne fait que réussir
    assert rolled['outcome'] == 'success' and rolled['result']['natural'] == 20
    item = ClaudeGm.roll_item(rolled, {})
    assert item['natural'] == 20 and item['outcome'] == 'success' and 'crit' not in item


def test_a_text_only_campaign_is_not_judged_and_is_not_called_a_fallback(live, monkeypatch):
    from tests.test_text_only import text_only
    double = engine(live)
    text_only(live)
    die(monkeypatch, 10)
    rolled = post_roll(live, expression='1d20+15', difficulty=15)
    assert rolled['outcome'] == 'success' and rolled['result']['outcome_source'] == 'not_judged'
    assert double.requests == []  # pas de moteur de règles en texte seul : rien n'est demandé


def test_a_module_without_a_d20_is_not_judged_and_is_not_called_a_fallback(live, monkeypatch):
    facets = deepcopy(SF2E)
    for lang in ('en', 'fr'):
        facets[f'resolution/{lang}']['data']['kernel']['dice'] = {'count': 2, 'faces': 6}
    double = engine(live, facets=facets)
    die(monkeypatch, 4)
    rolled = post_roll(live, expression='1d20+15', difficulty=15)
    assert rolled['result']['outcome_source'] == 'not_judged' and double.requests == []


def test_the_gm_view_of_a_hidden_roll_carries_no_crit(live, monkeypatch):
    engine(live)
    die(monkeypatch, 20)
    rolled = post_roll(live, expression='1d20+0', difficulty=25)  # un 20 naturel qui ne fait que réussir
    assert rolled['outcome'] == 'success' and 'crit' not in rolled['result']
    listed = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
    assert listed and all('crit' not in (item['result'] or {}) for item in listed)


def test_the_ai_gm_is_not_told_of_a_critical_in_5e_either(live, monkeypatch):
    from rpg_table.claude_gm import ClaudeGm
    engine(live, system='5e')
    die(monkeypatch, 20)
    rolled = post_roll(live, expression='1d20+0', difficulty=10)
    item = ClaudeGm.roll_item(rolled, {})
    assert item['natural'] == 20 and item['outcome'] == 'success' and 'crit' not in item and 'crit' not in rolled['result']
