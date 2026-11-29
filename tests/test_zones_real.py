"""Zones d'effet avec les VRAIS services (hub, rpg-rules, rpg-codex, rpg-characters, rpg-media).

Critères du §14 du CDC vérifiés ici, sans double :
1. une Boule de feu placée par le joueur : forme, taille et portée lues dans la recette, créatures touchées par rpg-rules ;
2. une case couverte à 30 % ne compte pas avec le seuil du système (40 %), puis compte quand le MJ de l'univers valide
   une règle maison « seuil 25 % » dans rpg-codex ;
3. le MJ retire un loup de la liste : la Boule de feu ne touche que la liste confirmée ;
6b. hors de portée → refus ; replacé à portée → validé.
"""
from uuid import uuid4

from fastapi.testclient import TestClient

from tests.test_rules_engine_real import session, table_app  # noqa: F401 (fixture)


def test_fireball_zone_threshold_house_rule_and_gm_correction(session):
    stack, tmp_path, ident = session
    codex = stack.user_token('admin', 'codex')
    for index in range(3):
        stack.api('codex', 'POST', '/api/v1/universes/aria/entities', codex, json={
            'id': f'npc/zone-wolf-{index}', 'type': 'npc', 'universe_id': 'universe/aria', 'visibility': 'players',
            'name': {'en': f'Wolf {index}'}, 'body': {'en': 'A wolf'},
            'data': {'stat_block': {'base': {'ref': 'rules:monster/wolf', 'edition_id': 'dnd5e-srd-5.2.1'}}}})
    gm = {'Authorization': 'Bearer ' + stack.user_token('admin', 'table')}
    player = {'Authorization': 'Bearer ' + stack.user_token('alice', 'table')}
    base = '/api/v1/sessions/' + stack.seed['session_id']
    character = 'characters:character/' + ident
    with TestClient(table_app(stack, tmp_path)) as client:
        assert client.post(base + '/table', headers=gm).status_code == 201

        def state():
            return client.get(base + '/state', headers=gm).json()

        def post(suffix, body, auth=gm, status=200):
            response = client.post(base + suffix, headers=auth, json=body)
            assert response.status_code == status, response.text
            return response.json()

        def command(**values):
            return {'operation_id': str(uuid4()), 'expected_version': state()['version'], **values}

        post('/tokens', command(source_ref=character, name={'en': 'Elarion'}, x=0, y=0, visibility='public'))
        for index, (x, y) in enumerate([(10, 0), (11, 1), (14, 6)]):
            post('/tokens', command(source_ref=f'codex:npc/zone-wolf-{index}', name={'en': f'Wolf {index}'}, x=x, y=y,
                                    visibility='public'))
        tokens = {t['source_ref']: t['id'] for t in state()['tokens']}
        wizard, wolves = tokens[character], [tokens[f'codex:npc/zone-wolf-{i}'] for i in range(3)]

        # Shapes come from the rules package; the spell's template from its recipe.
        catalog = client.get(base + '/zones/catalog', headers=player).json()
        assert catalog['available'] and {'cone', 'line', 'sphere'} <= set(catalog['shapes'])
        assert catalog['coverage_threshold'] == 0.4 and 'zones-coverage-threshold' in catalog['parameters']
        template = post('/zones/template', {'user': wizard, 'spell': 'spell/fireball', 'slot_level': 4}, player)
        assert template['available'] and template['area'] == {'shape': 'sphere', 'size_feet': 20} and template['range_feet'] == 150

        # 6b. Out of range (150 ft = 30 cells): red and refused; back in range: green and accepted.
        placement = str(uuid4())
        fireball = {'placement_id': placement, 'user': wizard, 'spell': 'spell/fireball', 'slot_level': 4, 'label': 'Boule de feu'}
        far = fireball | {'template': {'shape': 'sphere', 'origin': {'x': 40, 'y': 0}}}
        assert post('/zones/check', far, player)['in_range'] is False
        post('/zones', far | {'operation_id': str(uuid4())}, player, status=422)
        near = fireball | {'template': {'shape': 'sphere', 'origin': {'x': 11, 'y': 0}}}
        green = post('/zones/check', near, player)
        assert green['in_range'] is True and set(green['touched']) == set(wolves[:2]) and green['coverage_threshold'] == 0.4

        # 2. A 5-foot line whose edge covers 30 % of the third wolf's cell: not touched at 40 %, touched at 25 %.
        line = {'placement_id': str(uuid4()), 'template': {'shape': 'line', 'size_feet': 30, 'width_feet': 5,
                                                           'origin': {'x': 10, 'y': 7.2}, 'direction': {'x': 1, 'y': 0}}}
        assert wolves[2] not in post('/zones/check', line)['touched']
        rule = {'id': 'house-rule/generous-zones', 'target': 'parameter/zones-coverage-threshold', 'mode': 'replace',
                'recipe': {'value': 0.25}, 'title': {'fr': 'Zones généreuses'}}
        created = stack.api('codex', 'POST', '/api/v1/universes/aria/house-rules', codex, json=rule).json()
        stack.api('codex', 'POST', '/api/v1/universes/aria/house-rules/generous-zones/decision', codex,
                  json={'decision': 'validate', 'expected_revision': created['revision']})
        client.app.state.zones.house.clear()  # the table re-reads the universe's house rules every 30 s
        generous = post('/zones/check', line)
        assert wolves[2] in generous['touched'] and generous['coverage_threshold'] == 0.25
        assert generous['house_rules'] == ['parameter/zones-coverage-threshold']

        # 3. The player validates; the GM removes the second wolf; only the first one burns.
        zone = post('/zones', near | {'operation_id': str(uuid4())}, player, status=201)
        assert zone['status'] == 'pending'
        done = post(f"/zones/{zone['id'].removeprefix('zone/')}/apply", command(targets=[wolves[0]], confirm_consumption=True))
        assert done['status'] == 'applied' and done['targets'] == [wolves[0]], done
        hit = [e['creature'] for e in done['rules']['effects'] if e['brick'] == 'outcome.damage']
        assert hit == [wolves[0]]
        after = {t['id']: t for t in state()['tokens']}
        assert after[wolves[0]]['rules']['hit_points']['current'] < after[wolves[0]]['rules']['hit_points']['max']
        assert 'hit_points' not in (after[wolves[1]].get('rules') or {}) or after[wolves[1]]['rules']['hit_points'] is None
