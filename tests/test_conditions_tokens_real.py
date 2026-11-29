"""États sur les jetons, lots 1–2, avec les VRAIS services (hub, rpg-rules, rpg-codex, rpg-characters, rpg-media).

Critères du §14 du CDC États vérifiés ici :
1. un état posé par un joueur s'applique, ou non, selon la sauvegarde calculée par rpg-rules (stat block du monstre),
   sans IA ; immunité du stat block ;
5. un état caché reste invisible des joueurs (REST et journal) jusqu'à sa révélation ;
6. rien de D&D dans la table : états, effets, caractéristiques et durée du round viennent de rpg-rules.
"""
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from tests.support.battlemap_stack import EDITION
from tests.test_rules_engine_real import session, table_app  # noqa: F401 (fixture)


def test_conditions_posed_saved_hidden_and_revealed_end_to_end(session):
    stack, tmp_path, ident = session
    codex = stack.user_token('admin', 'codex')
    for slug, monster in (('bandit-goblin', 'goblin-warrior'), ('crypt-zombie', 'zombie')):
        stack.api('codex', 'POST', '/api/v1/universes/aria/entities', codex, json={
            'id': f'npc/{slug}', 'type': 'npc', 'universe_id': 'universe/aria', 'visibility': 'players',
            'name': {'en': slug}, 'body': {'en': 'A foe'},
            'data': {'stat_block': {'base': {'ref': f'rules:monster/{monster}', 'edition_id': EDITION}}}})
    gm = {'Authorization': 'Bearer ' + stack.user_token('admin', 'table')}
    player = {'Authorization': 'Bearer ' + stack.user_token('alice', 'table')}
    base = '/api/v1/sessions/' + stack.seed['session_id']
    character = 'characters:character/' + ident
    with TestClient(table_app(stack, tmp_path)) as client:
        assert client.post(base + '/table', headers=gm).status_code == 201

        def state(auth=gm):
            response = client.get(base + '/state', headers=auth)
            assert response.status_code == 200, response.text
            return response.json()

        def post(suffix, body, auth=gm, status=200):
            response = client.post(base + suffix, headers=auth, json=body)
            assert response.status_code == status, response.text
            return response.json()

        def command(**values):
            return {'operation_id': str(uuid4()), 'expected_version': state()['version'], **values}

        def ids(token, auth=gm):
            found = next(t for t in state(auth)['tokens'] if t['id'] == token)
            return [c['id'] for c in (found.get('rules') or {}).get('conditions', [])]

        post('/tokens', command(source_ref=character, name={'en': 'Elarion'}, x=0, y=0, visibility='public'))
        for index, slug in enumerate(('bandit-goblin', 'crypt-zombie')):
            post('/tokens', command(source_ref=f'codex:npc/{slug}', name={'en': slug}, x=4 + index, y=0, visibility='public'))
        tokens = {t['source_ref']: t['id'] for t in state()['tokens']}
        wizard, goblin, zombie = tokens[character], tokens['codex:npc/bandit-goblin'], tokens['codex:npc/crypt-zombie']

        # The catalog of the rules system: names, effects, save abilities and round length come from rpg-rules (ET-0).
        catalog = client.get(base + '/conditions/catalog', headers=player, params={'lang': 'fr'}).json()
        assert catalog['available'] is True and catalog['round_seconds'] == 6
        names = {c['id']: c['name'] for c in catalog['conditions']}
        assert names['condition/restrained'] == 'Entravé' and {a['id'] for a in catalog['abilities']} >= {'dex', 'con'}

        # 1. The player's web: the goblin's Dexterity save, computed by rpg-rules from its stat block, decides (§5).
        web = {'target': goblin, 'condition': 'condition/restrained', 'source': wizard, 'label': 'Toile d’araignée',
               'save': {'ability': 'dex', 'dc': 15}, 'dice': 'manual', 'lang': 'fr'}
        asked = post('/conditions', command(**web), player)
        assert asked['outcome'] == 'roll_required' and [r['id'] for r in asked['rules']['rolls']] == ['saving_throw:' + goblin]
        modifier = asked['rules']['rolls'][0]['modifier']
        saved = post('/conditions', command(**web, rolls=[{'id': 'saving_throw:' + goblin, 'dice': [20]}]), player)
        assert saved['rules']['effects'][0]['success'] is True and saved['rules']['notes'][0]['code'] == 'saved'
        assert ids(goblin) == []
        failed = post('/conditions', command(**web, rolls=[{'id': 'saving_throw:' + goblin, 'dice': [1]}]), player)
        test = failed['rules']['effects'][0]
        assert test['brick'] == 'outcome.d20_test' and test['total'] == 1 + modifier and test['success'] is False
        assert ids(goblin) == ids(goblin, player) == ['condition/restrained']
        meta = next(t for t in state(player)['tokens'] if t['id'] == goblin)['rules']['condition_meta']
        assert meta['condition/restrained@' + wizard]['posed_by'] == 'player' and meta['condition/restrained@' + wizard]['visibility'] == 'known'

        # Immunity from the zombie's stat block: no die, no condition (ET-2).
        immune = post('/conditions', command(target=zombie, condition='condition/poisoned', source=wizard,
                                             save={'ability': 'con', 'dc': 12}), player)
        assert immune['server_rolls'] == [] and immune['rules']['effects'][0]['brick'] == 'effect.condition_immunity'
        assert ids(zombie) == []

        # 5. The GM's hidden condition: never sent to the player, then revealed with the conditions it includes.
        post('/conditions', command(target=zombie, condition='condition/unconscious', source=goblin, visibility='hidden'))
        assert ids(zombie) == ['condition/unconscious', 'condition/incapacitated', 'condition/prone']
        assert ids(zombie, player) == []
        journal = client.get(base + '/events', headers=player).json()
        assert 'unconscious' not in json.dumps(journal) and 'incapacitated' not in json.dumps(journal)
        post('/conditions/reveal', command(token_id=zombie, instance='condition/unconscious@' + goblin))
        assert ids(zombie, player) == ['condition/unconscious', 'condition/incapacitated', 'condition/prone']

        # The GM removes it through rpg-rules: prone persists alone (included state rule), still revealed.
        post('/conditions/remove', command(token_id=zombie, instance='condition/unconscious@' + goblin))
        assert ids(zombie, player) == ['condition/prone']


def test_condition_effects_on_rolls_and_durations_end_to_end(session):
    """Lots 3 et 4 avec le vrai rpg-rules : désavantage signalé et second vrai dé (acceptation 2), état en rounds,
    concentration rompue et durée en heures notifiée (acceptations 3 et 4)."""
    stack, tmp_path, ident = session
    codex = stack.user_token('admin', 'codex')
    stack.api('codex', 'POST', '/api/v1/universes/aria/entities', codex, json={
        'id': 'npc/rolls-goblin', 'type': 'npc', 'universe_id': 'universe/aria', 'visibility': 'players',
        'name': {'en': 'rolls-goblin'}, 'body': {'en': 'A foe'},
        'data': {'stat_block': {'base': {'ref': 'rules:monster/goblin-warrior', 'edition_id': EDITION}}}})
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

        def ids(token, auth=gm):
            found = next(t for t in state(auth)['tokens'] if t['id'] == token)
            return [c['id'] for c in (found.get('rules') or {}).get('conditions', [])]

        post('/tokens', command(source_ref=character, name={'en': 'Elarion'}, x=0, y=0, visibility='public'))
        post('/tokens', command(source_ref='codex:npc/rolls-goblin', name={'en': 'rolls-goblin'}, x=1, y=0, visibility='public'))
        post('/tokens', command(source_ref='codex:npc/rolls-goblin', name={'en': 'shaman'}, x=3, y=0, visibility='public'))
        hero = next(t['id'] for t in state()['tokens'] if t['source_ref'] == character)
        goblin, shaman = [t['id'] for t in state()['tokens'] if t['source_ref'] == 'codex:npc/rolls-goblin']

        # 2. Poisoned: the player's attack with real dice asks for a second die, keeps the lowest and says why.
        post('/conditions', command(target=hero, condition='condition/poisoned', source=goblin))
        attack = {'action': {'kind': 'attack_roll', 'user': hero, 'rollers': [{'creature': hero, 'modifier': 5}], 'target': goblin},
                  'dice': 'manual', 'lang': 'fr'}
        asked = post('/resolve', command(**attack), player)
        assert asked['outcome'] == 'roll_required' and asked['notices'][0]['reroll'] is True
        assert asked['notices'][0]['message'] == 'Désavantage appliqué : Empoisonné ; relance ton dé et saisis le second résultat'
        roll = 'attack_roll:' + hero
        one = post('/resolve', command(**attack, rolls=[{'id': roll, 'dice': [15]}]), player)
        assert one['outcome'] == 'roll_required' and one['reroll'][0]['entered'] == [15]
        both = post('/resolve', command(**attack, rolls=[{'id': roll, 'dice': [15, 4]}]), player)
        assert both['notices'][0]['message'] == 'Désavantage appliqué : Empoisonné ; dés 15 et 4 : 4 gardé (le plus bas)'
        post('/conditions/remove', command(token_id=hero, instance='condition/poisoned@' + goblin))

        # 3. A one-round condition ends at the start of the next round; a broken concentration ends its conditions.
        # (The fixture's wizard is above level 2: out of the initiative projection, so two goblins fight.)
        post('/combat/start', command(token_ids=[goblin, shaman]))
        post('/conditions', command(target=goblin, condition='condition/prone', source=shaman, end_triggers=[{'brick': 'end.rounds', 'count': 1}]))
        post('/conditions', command(target=goblin, condition='condition/restrained', source=shaman,
                                    end_triggers=[{'brick': 'end.concentration', 'creature': 'source'}]))
        assert sorted(ids(goblin)) == ['condition/prone', 'condition/restrained']
        for _ in range(2):
            post('/combat/next', command())
        assert state()['combat']['round'] == 2 and ids(goblin) == ['condition/restrained']
        post('/concentration/end', command(token_id=shaman, lang='fr'))
        assert ids(goblin) == []
        post('/combat/end', command())

        # 4. An hour-long condition is not removed by the clock: the GM is told and decides.
        post('/conditions', command(target=goblin, condition='condition/poisoned', source=hero,
                                    end_triggers=[{'brick': 'end.duration', 'amount': 1, 'unit': 'hour'}]))
        advanced = post('/clock', command(duration={'amount': 2, 'unit': 'hour'}))
        assert [d['condition'] for d in advanced['due']] == ['condition/poisoned'] and advanced['expired'] == []
        assert ids(goblin) == ['condition/poisoned']
        assert [d['condition'] for d in client.get(base + '/conditions/due', headers=gm).json()['items']] == ['condition/poisoned']
        post('/conditions/remove', command(token_id=goblin, instance='condition/poisoned@' + hero))
        assert ids(goblin) == []
