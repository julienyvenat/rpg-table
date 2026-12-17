"""Hauteur et altitude, lot 1, avec les VRAIS services (hub, rpg-rules 1.9.0, rpg-codex, rpg-characters).

Critères du lot vérifiés ici, sans double :
- le MJ fait s'envoler un aigle géant à 9 m : `measure_path` en vol l'accepte (vitesse de vol du stat block, HA-3) ;
- un loup, sans vol, grimpe de 3 m, puis ne peut pas monter au-delà de ce que permet l'escalade (vitesse du stat block) ;
- le magicien multiclassé du joueur, dont la fiche ne donne pas de vitesse, ne grimpe pas : le MJ tranche ;
- l'aigle jeté à terre en vol tombe : `effect.falls` puis l'action `fall`, dés tirés par la table, dégâts et état à terre
  du moteur, altitude remise à 0 (HA-10).
"""
from uuid import uuid4

from fastapi.testclient import TestClient

from tests.test_rules_engine_real import EDITION, session, table_app  # noqa: F401 (fixture)


def test_flyer_climber_and_fall_with_the_real_engine(session):
    stack, tmp_path, ident = session
    codex = stack.user_token('admin', 'codex')
    stack.api('codex', 'POST', '/api/v1/universes/aria/entities', codex, json={
        'id': 'npc/eagle', 'type': 'npc', 'universe_id': 'universe/aria', 'visibility': 'players',
        'name': {'en': 'Eagle'}, 'body': {'en': 'A giant eagle'},
        'data': {'stat_block': {'base': {'ref': 'rules:monster/giant-eagle', 'edition_id': EDITION}}}})
    stack.api('codex', 'POST', '/api/v1/universes/aria/entities', codex, json={
        'id': 'npc/wolf', 'type': 'npc', 'universe_id': 'universe/aria', 'visibility': 'players',
        'name': {'en': 'Wolf'}, 'body': {'en': 'A wolf'},
        'data': {'stat_block': {'base': {'ref': 'rules:monster/wolf', 'edition_id': EDITION}}}})
    gm = {'Authorization': 'Bearer ' + stack.user_token('admin', 'table')}
    player = {'Authorization': 'Bearer ' + stack.user_token('alice', 'table')}
    base = '/api/v1/sessions/' + stack.seed['session_id']
    character = 'characters:character/' + ident
    with TestClient(table_app(stack, tmp_path)) as client:
        assert client.post(base + '/table', headers=gm).status_code == 201

        def state():
            return client.get(base + '/state', headers=gm).json()

        def command(**values):
            return {'operation_id': str(uuid4()), 'expected_version': state()['version'], **values}

        def send(method, suffix, body, auth=gm, status=200):
            response = client.request(method, base + suffix, headers=auth, json=body)
            assert response.status_code == status, response.text
            return response.json()

        send('POST', '/tokens', command(source_ref=character, name={'en': 'Elarion'}, x=2, y=3, visibility='public'))
        send('POST', '/tokens', command(source_ref='codex:npc/eagle', name={'en': 'Eagle'}, x=8, y=3, visibility='public'))
        tokens = {t['source_ref']: t for t in state()['tokens']}
        wizard, eagle = tokens[character]['id'], tokens['codex:npc/eagle']['id']

        # The eagle flies up 9 m (6 cells): its fly speed of 80 ft allows it, without the GM's free placement.
        send('POST', f'/tokens/{eagle[6:]}/move', command(x=8, y=3, altitude_m=9))
        assert next(t for t in state()['tokens'] if t['id'] == eagle)['altitude_m'] == 9

        # A wolf of the GM, without flying, climbs 3 m; 9 m more cost twice as much as its 40 ft: refused.
        send('POST', '/tokens', command(source_ref='codex:npc/wolf', name={'en': 'Wolf'}, x=4, y=3, visibility='public'))
        wolf = next(t['id'] for t in state()['tokens'] if t['source_ref'] == 'codex:npc/wolf')
        send('POST', f'/tokens/{wolf[6:]}/move', command(x=4, y=3, altitude_m=3))
        refused = send('POST', f'/tokens/{wolf[6:]}/move', command(x=4, y=3, altitude_m=12), status=409)
        assert refused['error']['code'] == 'altitude_out_of_reach'
        assert next(t for t in state()['tokens'] if t['id'] == wolf)['altitude_m'] == 3
        # This multiclass wizard's sheet gives no speed (unsupported class effects): the player asks the GM.
        refused = send('POST', f'/tokens/{wizard[6:]}/move', command(x=2, y=3, altitude_m=1.5), auth=player, status=409)
        assert refused['error']['code'] == 'insufficient_data'

        # Knocked prone in flight, the eagle falls 9 m: 3d6 bludgeoning rolled by the table, prone, back on the ground.
        rolls = client.get(base + '/rolls', headers=gm).json()['total']
        send('POST', '/resolve', command(action={'kind': 'apply_condition', 'condition': 'prone', 'target': eagle}))
        after = next(t for t in state()['tokens'] if t['id'] == eagle)
        assert 'altitude_m' not in after, after
        hit_points = after['rules']['hit_points']
        assert 3 <= hit_points['max'] - hit_points['current'] <= 18, hit_points
        assert any(c['id'] == 'condition/prone' for c in after['rules']['conditions'])
        assert client.get(base + '/rolls', headers=gm).json()['total'] == rolls + 1
