"""Lot 9 (moteur de règles) : session de test de bout en bout avec un MJ humain et les VRAIS services.

Hub, rpg-rules, rpg-codex, rpg-characters et rpg-media tournent dans leurs propres processus (tests/support/battlemap_stack).
Critères du §14 du CDC vérifiés ici :
1. Boule de feu au niveau 4 suivant le parcours du §5, avec dés virtuels (tirage de la table) puis vrais dés ;
2. états du SRD posés, cumulés et terminés par rpg-rules, sans IA (épuisement par niveaux, état à durée qui expire
   avec l'horloge du round) ;
3. sort non traduit renvoyé au MJ avec son texte, sans bloquer le tour, visible dans la console de l'hôte (RM-31) ;
6. rien de D&D dans la table : tout vient des réponses de rpg-rules.
"""
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from rpg_table.api.app import create_app
from rpg_table.config import Settings
from tests.support.battlemap_stack import EDITION, Stack, missing_reason
from tests.support.wizard_levels import wizard_advance


def bricks(result, name):
    return [e for e in result['rules'].get('effects', []) if e['brick'] == name]


@pytest.fixture
def session(tmp_path):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    stack = Stack(tmp_path).start()
    try:
        assert stack.hub_cmd(op='configure_services', origins=stack.urls) == {'ok': True}
        ident = level_seven_wizard(stack)
        stack.seed.update(stack.hub_cmd(op='table_setup'))
        ref = 'characters:character/' + ident
        assert stack.hub_cmd(op='assign_character', session_id=stack.seed['session_id'], character_ref=ref) == {'ok': True}
        stack.api('codex', 'POST', '/api/v1/universes/aria/service-grants', stack.user_token('admin', 'codex'),
                  json={'service_sub': 'service/table', 'campaign_ref': stack.hub['campaign_id'], 'operations': ['read']})
        yield stack, tmp_path, ident
    finally:
        stack.stop()


def level_seven_wizard(stack):
    """The player creates a wizard, levels it to 7 through the characters API (choices valid for the real
    catalogue), initializes its game state and plays it in the session."""
    from tests.support.creation_choices import valid_choices
    snapshot = httpx.get(stack.urls['rules'] + f'/api/v1/editions/{EDITION}/character-mechanics',
                         params={'lang': 'en', 'version': '1.2.0'}, timeout=30, trust_env=False).json()
    token = stack.user_token('alice', 'characters')
    current = stack.api('characters', 'POST', '/api/v1/characters', token, json={
        'name': 'Mage', 'universe_ref': 'codex:universe/aria', 'campaign_ref': stack.hub['campaign_id'],
        'expected_version': 0, 'operation_id': str(uuid4()),
        'choices': valid_choices(snapshot, 'wizard', 'human', 'sage')}).json()
    ident = current['id'].split('/')[-1]
    for level in range(2, 8):
        current = stack.api('characters', 'POST', f'/api/v1/characters/{ident}/level-up', token,
                            json=wizard_advance(snapshot, current, level)).json()
    initialized = stack.api('characters', 'POST', f'/api/v1/characters/{ident}/state', token, json={
        'kind': 'initialize', 'expected_version': current['version'], 'operation_id': str(uuid4())}).json()
    # The campaign GM hands over a component pouch (audited grant): Fireball needs a material component.
    stack.api('characters', 'POST', f'/api/v1/characters/{ident}/inventory/grants', stack.user_token('admin', 'characters'), json={
        'kind': 'grant_item', 'ref': 'equipment/component-pouch', 'reason': 'Sacoche du magicien',
        'expected_version': initialized['version'], 'operation_id': str(uuid4())})
    return ident


def table_app(stack, tmp_path):
    secret = tmp_path / 'table.secret'
    secret.touch(mode=0o600)
    secret.write_text(stack.seed['table_secret'])
    settings = Settings(database_url='sqlite:///' + str(tmp_path / 'table.sqlite'), development=True,
        issuer=stack.urls['hub'], jwks_url=stack.urls['hub'] + '/.well-known/jwks.json',
        hub_origin=stack.urls['hub'], hub_secret_file=secret,
        **{name + '_origin': stack.urls[name] for name in ('characters', 'codex', 'media', 'rules')})
    return create_app(settings)


def test_fireball_conditions_and_gm_referral_end_to_end(session):
    stack, tmp_path, ident = session
    codex = stack.user_token('admin', 'codex')
    for index in range(3):
        stack.api('codex', 'POST', '/api/v1/universes/aria/entities', codex, json={
            'id': f'npc/fire-wolf-{index}', 'type': 'npc', 'universe_id': 'universe/aria', 'visibility': 'players',
            'name': {'en': f'Wolf {index}'}, 'body': {'en': 'A wolf'},
            'data': {'stat_block': {'base': {'ref': 'rules:monster/wolf', 'edition_id': EDITION}}}})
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

        def sheet():
            token = stack.user_token('alice', 'characters')
            try:
                return stack.api('characters', 'GET', f'/api/v1/characters/{ident}/rules-context', token).json()
            except RuntimeError as error:
                raise AssertionError(str(error) + '\n' + stack.log_tail('characters', 3000)) from None

        post('/tokens', command(source_ref=character, name={'en': 'Elarion'}, x=0, y=0, visibility='public'))
        for index, (x, y) in enumerate([(10, 0), (11, 1), (14, 6)]):
            post('/tokens', command(source_ref=f'codex:npc/fire-wolf-{index}', name={'en': f'Wolf {index}'}, x=x, y=y,
                                    visibility='public'))
        tokens = {t['source_ref']: t['id'] for t in state()['tokens']}
        wizard, wolves = tokens[character], [tokens[f'codex:npc/fire-wolf-{i}'] for i in range(3)]
        assert sheet()['creature']['spell_slots']['4'] == 1

        # 1. The player picks Fireball and a level-4 slot: real cost, components and upgraded preview (§5 steps 1-2).
        cast = {'kind': 'cast_spell', 'spell': 'fireball', 'user': wizard, 'slot_level': 4, 'label': 'Boule de feu'}
        preview = post('/resolve', command(action=cast, apply=False, lang='fr'), player)
        assert preview['outcome'] == 'effects' and len(bricks(preview, 'spell.preview')) == 1, __import__('json').dumps(preview['rules']['effects'])
        [plan] = bricks(preview, 'spell.preview')
        assert plan['cost']['kind'] == 'spell_slot' and plan['cost']['slot_level'] == 4
        assert plan['upgrade'] == {'from': ['8d6'], 'to': ['9d6']} and plan['check']['ability'] == 'dex'
        assert preview['rules']['catalog']['version'] and preview['applied'] == []

        # 2. Template placed: rpg-rules finds the wolves inside, the table rolls (virtual dice) and applies (§5 steps 3-5).
        before = state()
        placed_command = command(action=cast | {'area': {'origin': {'x': 11, 'y': 0}}}, lang='fr')
        placed = post('/resolve', placed_command, player)
        assert placed['outcome'] == 'effects', placed
        hits = {e['creature']: e for e in bricks(placed, 'outcome.damage')}
        assert set(hits) == set(wolves[:2])  # the third wolf stands outside the 20-foot sphere
        assert {r['id'] for r in placed['server_rolls']} == {f'saving_throw:{w}' for w in wolves[:2]} | {'damage:0'}
        assert placed['sheets'][character]['status'] == 'applied'
        after = state()
        for wolf in wolves[:2]:
            token = next(t for t in after['tokens'] if t['id'] == wolf)
            assert token['rules']['hit_points']['current'] == hits[wolf]['hit_points']['after']['current']
        assert sheet()['creature']['spell_slots']['4'] == 0  # rpg-characters removed the slot
        assert after['version'] == before['version'] + 1
        rolls = client.get(base + '/rolls', headers=gm).json()['items']
        assert {r['payload']['roll_id'] for r in rolls} >= {r['roll_id'] for r in placed['server_rolls']}
        # Same operation: same answer, no new dice.
        assert post('/resolve', placed_command, player) == placed
        assert len(client.get(base + '/rolls', headers=gm).json()['items']) == len(rolls)

        # 3. Real dice: a level-3 Fireball, the player reads their dice; the table forwards them to rpg-rules.
        real = cast | {'slot_level': 3, 'area': {'origin': {'x': 14, 'y': 6}}}
        asked = post('/resolve', command(action=real, dice='manual'), player)
        assert asked['outcome'] == 'roll_required' and asked['server_rolls'] == []
        ids = {r['id'] for r in asked['rules']['rolls']}
        assert ids == {f'saving_throw:{wolves[2]}', 'damage:0'}
        entered = [{'id': f'saving_throw:{wolves[2]}', 'dice': [2]}, {'id': 'damage:0', 'total': 30}]
        done = post('/resolve', command(action=real, dice='manual', rolls=entered), player)
        [burnt] = bricks(done, 'outcome.damage')
        assert burnt['creature'] == wolves[2] and burnt['total'] == 30 and burnt['hit_points']['after']['current'] == 0
        assert sheet()['creature']['spell_slots']['3'] == 2

        # Combat between the wolves (the initiative projection of rpg-characters covers levels 1-2 only).
        post('/combat/start', command(token_ids=wolves))

        # 4. SRD conditions applied, stacked and ended by rpg-rules (no AI): exhaustion levels, timed fear.
        for _ in range(2):
            post('/resolve', command(action={'kind': 'apply_condition', 'target': wolves[0], 'condition': 'condition/exhaustion'}))
        wolf = next(t for t in state()['tokens'] if t['id'] == wolves[0])
        [exhaustion] = [c for c in wolf['rules']['conditions'] if c['id'] == 'condition/exhaustion']
        assert exhaustion['level'] == 2
        timed = {'kind': 'apply_condition', 'target': wolves[1], 'condition': 'condition/frightened', 'source': wizard,
                 'end_triggers': [{'brick': 'end.rounds', 'count': 1}]}
        applied = post('/resolve', command(action=timed))
        assert applied['outcome'] == 'effects', applied
        frightened = lambda: [c for t in state()['tokens'] if t['id'] == wolves[1]
                              for c in (t.get('rules') or {}).get('conditions', []) if c['id'] == 'condition/frightened']
        assert frightened() and frightened()[0]['expires_at'] == state()['clock']['seconds'] + 6
        start_clock = state()['clock']['seconds']
        for _ in range(4):
            post('/combat/next', command())
            if state()['combat']['round'] == 2:
                break
        assert state()['clock']['seconds'] == start_clock + 6  # one round, length published by rpg-rules
        assert frightened() == []  # expired with the clock

        # 5. A spell without a validated recipe: referral with its text, the turn goes on, the host console lists it.
        prepared = sheet()['creature']['prepared_spells']
        referral = None
        for spell in prepared:
            probe = post('/resolve', command(action={'kind': 'cast_spell', 'spell': spell.removeprefix('spell/'),
                                                     'user': wizard, 'targets': [wolves[1]]}, apply=False))
            if probe['outcome'] == 'gm_referral' and probe['rules']['referral']['reason'] == 'recipe_not_validated':
                referral = spell
                break
        assert referral, 'no untranslated prepared spell'
        version = state()['version']
        slots = sheet()['creature']['spell_slots']
        sent = post('/resolve', command(action={'kind': 'cast_spell', 'spell': referral.removeprefix('spell/'), 'user': wizard,
                                                'targets': [wolves[1]], 'label': 'Sort non traduit'}, lang='fr'), player)
        assert sent['outcome'] == 'gm_referral' and sent['referral_id'].startswith('referral/')
        texts = sent['rules']['referral']['rules']
        assert texts and texts[0]['text_md']  # the rule text, in the requested language
        assert sum(sheet()['creature']['spell_slots'].values()) == sum(slots.values()) - 1  # cost spent anyway
        assert state()['combat'] is not None and state()['version'] >= version  # never blocked
        listed = client.get(base + '/referrals', headers=gm).json()
        assert [item['id'] for item in listed['items'] if item['status'] == 'open'] == [sent['referral_id']]
        assert listed['items'][0]['referral']['rules'][0]['text_md']
        assert client.get(base + '/referrals', headers=player).status_code == 403
        decision = post(f"/referrals/{sent['referral_id'].removeprefix('referral/')}/decision",
                        {'operation_id': str(uuid4()), 'decision': 'Le loup est repoussé de 3 m.'})
        assert decision['status'] == 'decided' and decision['decided_by']
        post('/combat/next', command())  # the turn continues

        # Rules unreachable: referral instead of an error (CDC §7).
        stack.procs['rules'].terminate()
        stack.procs['rules'].wait(10)
        down = post('/resolve', command(action={'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [wizard]}))
        assert down['outcome'] == 'gm_referral' and down['rules']['referral']['reason'] == 'rules_unavailable'
