"""Zones durables et zones cachées avec les VRAIS services (hub, rpg-rules 1.4.0, rpg-codex, rpg-characters, rpg-media).

Critères du §14 du CDC vérifiés ici, sans double :
4. un Nuage puant reste affiché, agit selon le SRD 5.2.1 sur une créature qui commence son tour dedans (la table signale
   aussi l'entrée : la recette du SRD n'y réagit pas), et disparaît quand la concentration est rompue ;
5. un piège à gaz caché n'apparaît pas aux joueurs (REST ; WebSocket et MCP dans test_zones_durable.py) jusqu'à ce qu'il
   soit déclenché, puis il est découvert.
"""
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from tests.test_rules_engine_real import session, table_app  # noqa: F401 (fixture)


def test_stinking_cloud_lasts_acts_by_the_rules_and_ends_with_concentration(session):
    stack, tmp_path, ident = session
    codex = stack.user_token('admin', 'codex')
    for index in range(2):
        stack.api('codex', 'POST', '/api/v1/universes/aria/entities', codex, json={
            'id': f'npc/cloud-wolf-{index}', 'type': 'npc', 'universe_id': 'universe/aria', 'visibility': 'players',
            'name': {'en': f'Wolf {index}'}, 'body': {'en': 'A wolf'},
            'data': {'stat_block': {'base': {'ref': 'rules:monster/wolf', 'edition_id': 'dnd5e-srd-5.2.1'}}}})
    gm = {'Authorization': 'Bearer ' + stack.user_token('admin', 'table')}
    player = {'Authorization': 'Bearer ' + stack.user_token('alice', 'table')}
    base = '/api/v1/sessions/' + stack.seed['session_id']
    character = 'characters:character/' + ident
    with TestClient(table_app(stack, tmp_path)) as client:
        assert client.post(base + '/table', headers=gm).status_code == 201

        def state(auth=gm):
            return client.get(base + '/state', headers=auth).json()

        def post(suffix, body, auth=gm, status=200):
            response = client.post(base + suffix, headers=auth, json=body)
            assert response.status_code == status, response.text
            return response.json()

        def command(**values):
            return {'operation_id': str(uuid4()), 'expected_version': state()['version'], **values}

        def zones(auth=gm, status='active'):
            return client.get(base + '/zones', headers=auth, params={'status': status}).json()['items']

        def conditions(token):
            return [c for c in (next(t for t in state()['tokens'] if t['id'] == token).get('rules') or {}).get('conditions', [])]

        post('/tokens', command(source_ref=character, name={'en': 'Elarion'}, x=0, y=0, visibility='public'))
        for index, (x, y) in enumerate([(10, 0), (14, 1)]):
            post('/tokens', command(source_ref=f'codex:npc/cloud-wolf-{index}', name={'en': f'Wolf {index}'}, x=x, y=y,
                                    visibility='public'))
        tokens = {t['source_ref']: t['id'] for t in state()['tokens']}
        wizard, wolf, other = tokens[character], tokens['codex:npc/cloud-wolf-0'], tokens['codex:npc/cloud-wolf-1']

        # The spell's template and range come from its recipe; nobody stands in the cloud when it is cast.
        template = post('/zones/template', {'user': wizard, 'spell': 'spell/stinking-cloud'}, player)
        assert template['available'] and template['area'] == {'shape': 'sphere', 'size_feet': 20} and template['range_feet'] == 90, template
        cloud = {'placement_id': str(uuid4()), 'user': wizard, 'spell': 'spell/stinking-cloud', 'label': 'Nuage puant',
                 'template': {'shape': 'sphere', 'origin': {'x': 12, 'y': 8}}}
        checked = post('/zones/check', cloud, player)
        assert checked['in_range'] is True and checked['touched'] == [] and checked['cells']
        zone = post('/zones', cloud | {'operation_id': str(uuid4())}, player, status=201)
        ident_zone = zone['id'].removeprefix('zone/')
        clock = state()['clock']['seconds']
        done = post(f'/zones/{ident_zone}/apply', command(targets=[]))
        cast = next(e for e in done['rules']['effects'] if e['brick'] == 'spell.cast')
        assert cast['concentration'] is True and cast['lingering']['triggers'] == ['turn_start']
        # 4. The cloud stays on the map, for the GM, the player and the TV alike (ZE-12).
        assert done['status'] == 'active' and done['durable']['expires_at'] == clock + 60
        assert [z['id'] for z in zones(player)] == [zone['id']]
        caster = next(t for t in state()['tokens'] if t['id'] == wizard)
        assert caster['rules']['concentrating_on'] == 'spell/stinking-cloud'

        # The wolf walks into the cloud: the table signals the entry, the SRD 5.2.1 recipe does nothing then.
        post(f'/tokens/{wolf[6:]}/move', command(x=12, y=8, override_speed=True))
        assert conditions(wolf) == []
        # It starts its turn inside: the rules ask for a Constitution save against the caster's DC; the table rolls it.
        post('/combat/start', command(token_ids=[wolf]))
        # The wolf (Con +1) against DC 15 fails about two times in three: a few turns always show a failed save.
        for turn in range(2, 9):
            post('/combat/next', command())
            [active] = zones()
            assert active['durable']['hits'] == {wolf: f'{turn}:{wolf}'}
            poisoned = [c for c in conditions(wolf) if c['id'] == 'condition/poisoned']
            if poisoned:
                break
        # A failed save: Poisoned until the end of this turn, or until the concentration ends.
        ends = {t['brick'] for t in poisoned[0]['end_triggers']}
        assert {'end.turn_end', 'end.concentration'} <= ends and poisoned[0]['source'] == wizard
        rolls = client.get(base + '/rolls', headers=gm).json()
        assert any('saving_throw:' + wolf in json.dumps(r) for r in rolls['items'])  # the table's own die

        # 4. Concentration broken: the cloud disappears, and so does the Poisoned it caused.
        post('/concentration/end', command(token_id=wizard), player)
        assert zones() == [] and zones(player) == []
        [ended] = zones(status='ended')
        assert ended['durable']['end_reason'] == 'concentration'
        assert [c for c in conditions(wolf) if c['id'] == 'condition/poisoned'] == []


def test_hidden_gas_trap_stays_secret_until_it_goes_off(session):
    stack, tmp_path, ident = session
    codex = stack.user_token('admin', 'codex')
    stack.api('codex', 'POST', '/api/v1/universes/aria/entities', codex, json={
        'id': 'npc/trap-wolf', 'type': 'npc', 'universe_id': 'universe/aria', 'visibility': 'players',
        'name': {'en': 'Wolf'}, 'body': {'en': 'A wolf'},
        'data': {'stat_block': {'base': {'ref': 'rules:monster/wolf', 'edition_id': 'dnd5e-srd-5.2.1'}}}})
    gm = {'Authorization': 'Bearer ' + stack.user_token('admin', 'table')}
    player = {'Authorization': 'Bearer ' + stack.user_token('alice', 'table')}
    base = '/api/v1/sessions/' + stack.seed['session_id']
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

        post('/tokens', command(source_ref='codex:npc/trap-wolf', name={'en': 'Wolf'}, x=2, y=2, visibility='public'))
        wolf = state()['tokens'][0]['id']
        trap = {'placement_id': str(uuid4()), 'operation_id': str(uuid4()), 'label': 'Piège à gaz', 'hidden': True,
                'template': {'shape': 'sphere', 'size_feet': 5, 'origin': {'x': 8, 'y': 8}},
                'effect': {'triggers': ['enter'], 'save': {'ability': 'con', 'dc': 30}, 'condition': 'condition/poisoned'}}
        zone = post('/zones', trap, status=201)
        assert zone['status'] == 'active' and zone['durable']['visibility'] == 'hidden' and zone['check']['cells']
        # 5. Invisible to players and the TV, by REST and by list: not even its existence.
        for status in ('active', 'ended', 'pending', None):
            listed = client.get(base + '/zones', headers=player, params={'status': status} if status else {}).json()['items']
            assert listed == []
        assert client.post(base + f"/zones/{zone['id'][5:]}/end", headers=player, json={'operation_id': str(uuid4())}).status_code == 404
        # The wolf walks onto the trap: the rules resolve the save (DC 30: it fails) and pose Poisoned; the trap is discovered.
        cell = zone['check']['cells'][0]
        post(f'/tokens/{wolf[6:]}/move', command(x=cell[0], y=cell[1], override_speed=True))
        conditions = next(t for t in state()['tokens'] if t['id'] == wolf)['rules']['conditions']
        assert [c['id'] for c in conditions] == ['condition/poisoned']
        [shown] = client.get(base + '/zones', headers=player, params={'status': 'active'}).json()['items']
        assert shown['id'] == zone['id'] and shown['durable']['visibility'] == 'revealed'
        assert shown['durable']['revealed']['reason'] == 'triggered' and 'effect' not in shown['durable']
