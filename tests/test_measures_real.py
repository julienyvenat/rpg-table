"""Mesure des distances, lot 1, avec les VRAIS services (hub, rpg-rules 1.8.0, rpg-codex, rpg-characters).

Critères du lot vérifiés ici, sans double :
- « 9 m (6 cases) » du jeton du joueur à la porte, calculé par `measure_path` de rpg-rules (MD-1) ; trajet qui tourne (MD-2) ;
- la méthode des diagonales du système, puis celle d'une règle maison validée de l'univers dans rpg-codex ;
- une mesure privée n'apparaît que chez son auteur ; partagée, elle apparaît sur la télé (MD-8, MD-9, test par rôle).
"""
from uuid import uuid4

from fastapi.testclient import TestClient

from tests.test_rules_engine_real import session, table_app  # noqa: F401 (fixture)


def test_ruler_from_the_token_to_the_door_with_the_real_engine(session):
    stack, tmp_path, ident = session
    gm = {'Authorization': 'Bearer ' + stack.user_token('admin', 'table')}
    player = {'Authorization': 'Bearer ' + stack.user_token('alice', 'table')}
    base = '/api/v1/sessions/' + stack.seed['session_id']
    with TestClient(table_app(stack, tmp_path)) as client:
        assert client.post(base + '/table', headers=gm).status_code == 201
        version = client.get(base + '/state', headers=gm).json()['version']
        assert client.post(base + '/tokens', headers=gm, json={'operation_id': str(uuid4()), 'expected_version': version,
                    'source_ref': 'characters:character/' + ident, 'name': {'en': 'Mage'}, 'x': 2, 'y': 3, 'visibility': 'public'}).status_code == 200

        def measure(points, auth=player, shared=False):
            response = client.post(base + '/measures', headers=auth, json={
                'measure_id': ident_of[0], 'points': [{'x': x, 'y': y} for x, y in points], 'shared': shared, 'lang': 'fr'})
            assert response.status_code == 200, response.text
            return response.json()

        ident_of = [str(uuid4())]
        door = measure([(2, 3), (8, 3)])
        assert door['distance'] == {'cells': 6, 'feet': 30.0, 'meters': 9.0}, door
        assert door['approximate'] is False and door['diagonal_method'] == 'equal'
        # MD-2: through a waypoint; diagonals cost one cell each in the SRD.
        turning = measure([(2, 3), (6, 7), (6, 9)])
        assert turning['distance']['cells'] == 6 and turning['distance']['meters'] == 9.0

        # Private: the TV and the GM list nothing; shared: the TV view lists it.
        assert client.get(base + '/measures?view=tv', headers=gm).json()['items'] == []
        assert client.get(base + '/measures', headers=gm).json()['items'] == []
        measure([(2, 3), (6, 7), (6, 9)], shared=True)
        [shown] = client.get(base + '/measures?view=tv', headers=gm).json()['items']
        assert shown['distance']['meters'] == 9.0 and shown['shared'] is True

        # A house rule of the universe: diagonals alternate 1-2 (5-10-5 ft), validated in rpg-codex.
        codex = stack.user_token('admin', 'codex')
        rule = {'id': 'house-rule/diagonales-alternees', 'target': 'parameter/distances-diagonal-method', 'mode': 'replace',
                'recipe': {'value': 'alternate'}, 'title': {'fr': 'Diagonales alternées'}}
        created = stack.api('codex', 'POST', '/api/v1/universes/aria/house-rules', codex, json=rule).json()
        stack.api('codex', 'POST', '/api/v1/universes/aria/house-rules/diagonales-alternees/decision', codex,
                  json={'decision': 'validate', 'expected_revision': created['revision']})
        client.app.state.zones.house.clear()  # the table re-reads the universe's house rules every 30 s
        ident_of[0] = str(uuid4())
        alternate = measure([(2, 3), (6, 7)])
        assert alternate['diagonal_method'] == 'alternate' and alternate['distance']['cells'] == 6, alternate
