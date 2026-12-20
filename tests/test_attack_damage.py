"""Jets en un clic, lot 2 : enchaînement attaque → dégâts (JU-9, JU-10, JU-12, JU-14).

Vrai hub ; double HTTP de rpg-rules : une attaque contre la CA de la cible (avantage proposé, cible à terre), puis les
dégâts de l'arme de la fiche, dés doublés sur un critique. Les dégâts suivent une attaque touchée, enregistrée par la
table : c'est elle, pas le téléphone, qui dit à rpg-rules la cible et le critique.
"""
import json

import httpx
import pytest

from tests.test_battlemap import operation
from tests.test_one_click import AC, OPTIONS, Characters, Rules
from tests.test_ranges import table as ranges_table, version  # noqa: F401 (fixture)
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)

DAMAGE = OPTIONS['attacks'][0]['damage']
HP = 7


class Engine(Rules):
    """Attack as in lot 1 (a natural 20 is a critical hit), and the inline damage of an attack (`kind: damage`)."""

    def __call__(self, request):
        if request.method == 'GET' or json.loads(request.content)['action']['kind'] != 'damage':
            response = super().__call__(request)
            if request.method == 'POST':
                data, target = response.json()['data'], json.loads(request.content)['action']['target']
                for spec in [*(data.get('rolls') or []), *(data.get('effects') or [])]:
                    spec['target'] = spec['target'] | {'creature': target}  # as rpg-rules names it
                for effect in data.get('effects') or []:
                    if effect.get('kept') == 20:
                        effect.update(success=True, critical=True, natural='critical_hit')
                return httpx.Response(200, json=response.json() | {'data': data})
            return response
        payload = json.loads(request.content)
        self.requests.append(payload)
        action = payload['action']
        [target] = action['targets']
        count = 2 if action.get('critical') else 1
        spec = {'id': f'damage:{target}:0', 'creature': action['user'], 'dice': {'count': count, 'faces': 8, 'keep': 'sum'}}
        envelope = {'contract_version': '1', 'catalog': {'version': '1.11.0', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': 'damage', 'label': action.get('label')}}
        rolled = next((r for r in payload['rolls'] if r['id'] == spec['id']), None)
        if rolled is None:
            data = {'outcome': 'roll_required', 'rolls': [spec]}
        else:
            value = rolled['total'] if 'total' in rolled else sum(rolled['dice'])
            total = value + action['damage'][0]['bonus']
            data = {'outcome': 'effects', 'effects': [{'brick': 'outcome.damage', 'creature': target, 'source': action['user'],
                    'result': 'full', 'critical': bool(action.get('critical')), 'total': total,
                    'components': [{'rolled': value, 'bonus': action['damage'][0]['bonus'], 'amount': total}],
                    'hit_points': {'before': {'current': HP, 'max': HP, 'temp': 0},
                                   'after': {'current': max(0, HP - total), 'max': HP, 'temp': 0}},
                    'dropped_to_zero': total >= HP}]}
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'fr', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


@pytest.fixture
def table(ranges_table):
    live, _, t = ranges_table
    engine = Engine()
    live.app.state.rooms.sources = Characters(engine)
    return live, engine, t


def resolve(live, who='alice', status=200, **body):
    response = live.client.post(path(live, 'resolve'), headers=auth(live, who),
                                json=operation(version(live)) | {'lang': 'fr'} | body)
    assert response.status_code == status, response.text
    return response.json()


def attack(live, t, dice, who='alice'):
    action = {'kind': 'attack_roll', 'user': t['hero'], 'target': t['rat'], 'label': 'Épée longue',
              'rollers': [{'creature': t['hero'], 'modifier': 5}]}
    [roll] = resolve(live, who, action=action, dice='manual', apply=False)['rules']['rolls']
    return resolve(live, who, action=action, dice='manual', rolls=[{'id': roll['id'], 'dice': dice}])


def damage(t, **extra):
    return {'kind': 'damage', 'user': t['hero'], 'label': 'Épée longue', 'damage': DAMAGE} | extra


def rat(live, who='gm'):
    snapshot = live.client.get(path(live, 'state'), headers=auth(live, who)).json()
    return next(x for x in snapshot['tokens'] if x['source_ref'] == 'codex:monster/rat')


def test_hit_lights_damage_then_applied_to_the_target_with_virtual_dice(table):
    """Parcours au dé virtuel : avantage proposé (cible à terre) gardé, « Touché », dégâts tirés par la table, appliqués."""
    live, engine, t = table
    hit = attack(live, t, [14, 7])
    [test] = [e for e in hit['rules']['effects'] if e['brick'] == 'outcome.d20_test']
    assert test['success'] is True and test['critical'] is False
    done = resolve(live, action=damage(t), attack=hit['resolution_id'])
    sent = engine.requests[-1]['action']
    # The table names the target and the critical of the recorded attack; the phone does not.
    assert sent['targets'] == [t['rat']] and sent['critical'] is False and sent['damage'] == DAMAGE
    assert done['outcome'] == 'effects' and done['server_rolls']
    assert done['applied'] == [{'brick': 'outcome.damage', 'creature': t['rat'], 'total': done['rules']['effects'][0]['total']}]
    after = (rat(live)['rules'] or {})['hit_points']
    assert after['current'] == max(0, HP - done['rules']['effects'][0]['total'])
    # A creature's hit points stay with the GM, in the state as in the damage result.
    assert 'hit_points' not in (rat(live, 'alice').get('rules') or {})
    assert 'hit_points' not in done['rules']['effects'][0]


def test_real_dice_14_and_7_then_damage_total_typed(table):
    """Parcours au vrai dé : 14 et 7, le 14 gardé, « Touché » ; « Lance 1d8 », total tapé, dégâts appliqués."""
    live, engine, t = table
    hit = attack(live, t, [14, 7])
    [ask] = resolve(live, action=damage(t), attack=hit['resolution_id'], dice='manual', apply=False)['rules']['rolls']
    assert ask['dice'] == {'count': 1, 'faces': 8, 'keep': 'sum'}
    done = resolve(live, action=damage(t), attack=hit['resolution_id'], dice='manual', rolls=[{'id': ask['id'], 'total': 6}])
    assert done['rules']['effects'][0]['total'] == 9 and not done['server_rolls']
    assert rat(live)['rules']['hit_points']['current'] == 0


def test_natural_20_doubles_the_damage_dice_announced(table):
    """JU-12, JU-14 : 20 naturel → critique ; la table le dit au moteur, qui demande deux d8 au lieu d'un."""
    live, engine, t = table
    hit = attack(live, t, [20, 3])
    # The phone claims no critical: the recorded attack decides.
    preview = resolve(live, action=damage(t, critical=False), attack=hit['resolution_id'], dice='manual', apply=False)
    assert engine.requests[-1]['action']['critical'] is True
    assert preview['rules']['rolls'][0]['dice']['count'] == 2


def test_damage_only_after_a_hit_of_mine_once(table):
    """Les dégâts suivent une attaque touchée du même personnage, contre sa cible, une seule fois."""
    live, engine, t = table
    missed = attack(live, t, [2, 1])
    resolve(live, action=damage(t), attack=missed['resolution_id'], status=409)
    hit = attack(live, t, [14, 7])
    resolve(live, action=damage(t, check={'test': 'attack_roll', 'bonus': 5}), attack=hit['resolution_id'], status=422)
    resolve(live, action=damage(t, targets=[t['goblin']]), attack=hit['resolution_id'], status=422)
    resolve(live, action={'kind': 'healing', 'user': t['hero'], 'healing': DAMAGE}, attack=hit['resolution_id'], status=422)
    resolve(live, 'bob', action=damage(t), attack=hit['resolution_id'], status=403)  # not Bob's character
    resolve(live, action=damage(t), attack='resolution/00000000-0000-0000-0000-000000000000', status=404)
    # Without an attack, a player deals no damage (the GM still may, e.g. a trap).
    resolve(live, action=damage(t, targets=[t['rat']], critical=True), status=403)
    assert resolve(live, 'gm', action=damage(t, targets=[t['rat']]), apply=False)['outcome'] == 'effects'
    first = operation(version(live)) | {'lang': 'fr', 'action': damage(t), 'attack': hit['resolution_id']}
    done = live.client.post(path(live, 'resolve'), headers=auth(live, 'alice'), json=first).json()
    calls = len(engine.requests)
    resolve(live, action=damage(t), attack=hit['resolution_id'], status=409)
    # The same operation replayed gives back its answer, without dealing the damage again.
    again = live.client.post(path(live, 'resolve'), headers=auth(live, 'alice'), json=first)
    assert again.status_code == 200 and again.json()['resolution_id'] == done['resolution_id']
    assert len(engine.requests) == calls


def test_a_look_ahead_attack_is_never_a_hit(table):
    """Un aperçu (`apply: false`) d'une attaque, même un 20 naturel tapé, ne donne pas de dégâts."""
    live, engine, t = table
    action = {'kind': 'attack_roll', 'user': t['hero'], 'target': t['rat'], 'rollers': [{'creature': t['hero'], 'modifier': 5}]}
    [roll] = resolve(live, action=action, dice='manual', apply=False)['rules']['rolls']
    look = resolve(live, action=action, dice='manual', apply=False, rolls=[{'id': roll['id'], 'dice': [20, 20]}])
    assert look['rules']['effects'][0]['critical'] is True
    resolve(live, action=damage(t), attack=look['resolution_id'], status=422)


def test_no_defense_nor_margin_reaches_a_player_rest_and_websocket(table):
    """JU-9, test par rôle : ni CA ni marge dans ce que reçoit un joueur (réponse, rejeu, WebSocket) ; le MJ voit la CA."""
    live, engine, t = table

    def leaks(value):
        text = json.dumps(value)
        return '"value": %d' % AC in text or 'margin' in text or '"armor_class"' in text

    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(alice), resume(gm)
        hit = attack(live, t, [14, 7])
        done = resolve(live, action=damage(t), attack=hit['resolution_id'])
        seen = [alice.receive_json()]
        while seen[-1]['type'] != 'rules.resolved' or seen[-1]['payload']['resolution_id'] != done['resolution_id']:
            seen.append(alice.receive_json())
        assert not leaks(hit) and not leaks(done) and not any(leaks(e) for e in seen)
        assert any(e['type'] == 'state.updated' for e in seen)  # the damage reached the state
        event = until(gm, 'rules.resolved')
        while event['payload']['resolution_id'] != done['resolution_id']:
            event = until(gm, 'rules.resolved')
        assert event['payload']['applied'][0]['creature'] == t['rat']
    gm_view = resolve(live, 'gm', action={'kind': 'attack_roll', 'user': t['hero'], 'target': t['rat'],
                                          'rollers': [{'creature': t['hero'], 'modifier': 5}]}, dice='manual', apply=False)
    assert gm_view['rules']['rolls'][0]['target']['value'] == AC
