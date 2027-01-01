"""Lot 9 (moteur de règles) : la table et rpg-rules, avec le vrai hub et un double HTTP de rpg-rules.

Le double ne lance aucun dé et ne connaît aucune règle : il répond comme le contrat (roll_required, effects,
gm_referral). Le parcours complet avec le vrai rpg-rules est dans test_rules_engine_real.py.
"""
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4, uuid5

import httpx
import pytest

from rpg_table.errors import TableError
from tests.support.real_hub import StateReferences
from tests.support.rules_module import module_response
from tests.test_battlemap import operation, owned
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_state import body


class Rules:
    """rpg-rules double: records each request, answers by action kind."""

    def __init__(self):
        self.requests, self.down = [], False
        self.facets = None  # the 5e module; a test may serve another one (tests/support/rules_module.py)

    def __call__(self, request):
        if self.down:
            raise httpx.ConnectError('down')
        module = module_response(request, self.facets)  # the campaign's rules module: rests, action pips (SR-3)
        if module is not None:
            return module
        payload = json.loads(request.content)
        self.requests.append(payload)
        action, rolls = payload['action'], {r['id']: r for r in payload.get('rolls', [])}
        envelope = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': action.get('label')}}
        kind = action['kind']
        if kind == 'saving_throw':
            rid = 'saving_throw:' + action['rollers'][0]
            if rid not in rolls:
                data = {'outcome': 'roll_required', 'rolls': [{'id': rid, 'creature': action['rollers'][0], 'test': 'saving_throw',
                        'ability': action['ability'], 'dice': {'count': 1, 'faces': 20, 'keep': 'single'}, 'modifier': 5}]}
            else:
                data = {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'creature': action['rollers'][0], 'roll_id': rid,
                        'dice': rolls[rid]['dice'], 'kept': rolls[rid]['dice'][0], 'modifier': 5, 'total': rolls[rid]['dice'][0] + 5,
                        'success': rolls[rid]['dice'][0] >= 10}]}
        elif kind == 'apply_condition':
            instance = {'id': action['condition'], 'instance': action['condition'], 'applied_at': payload['context']['clock_seconds'],
                        'expires_at': payload['context']['clock_seconds'] + 6, 'end_triggers': [{'brick': 'end.rounds', 'count': 1}]}
            data = {'outcome': 'effects', 'effects': [{'brick': 'effect.apply_condition', 'creature': action['target'], **instance}],
                    'conditions': {action['target']: [instance]}}
        elif kind == 'expire_conditions':
            clock, effects, conditions = payload['context']['clock_seconds'], [], {}
            for creature in payload['context']['creatures']:
                kept = [c for c in creature['conditions'] if (c.get('expires_at') or clock + 1) > clock]
                if len(kept) != len(creature['conditions']):
                    effects += [{'brick': 'effect.remove_condition', 'creature': creature['id'], 'condition': c['id']}
                                for c in creature['conditions'] if c not in kept]
                    conditions[creature['id']] = kept
            data = {'outcome': 'effects', 'effects': effects, 'conditions': conditions}
        elif kind == 'condition_event':
            data = {'outcome': 'effects', 'effects': [], 'conditions': {}}
        elif kind == 'convert_duration':
            units = {'round': 6, 'minute': 60, 'hour': 3600, 'short_rest': 3600}
            duration = action['duration']
            data = {'outcome': 'effects', 'effects': [{'brick': 'time.duration', 'seconds': duration['amount'] * units[duration['unit']]}]}
        elif kind == 'recipe':
            data = {'outcome': 'effects', 'effects': [{'brick': 'usage.consume', 'creature': action['user'], 'recipe': action['recipe'],
                    'limit': {'kind': 'recharge', 'min': 5}}]}
        else:
            data = {'outcome': 'gm_referral', 'referral': {'reason': 'recipe_not_validated', 'rules': [
                {'ref': 'recipe:spell/' + action.get('spell', 'x'), 'title': 'Untranslated', 'text_md': 'Rule text ' * 1000}]}}
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


class Sources(StateReferences):
    """Fixed-origin sources: the rules double, no sheet service (sheets unreachable), narrative NPCs."""

    def __init__(self, rules):
        self.origins = {'rules': 'https://rules.test', 'characters': 'https://characters.test'}
        self.transports, self.transport = {'rules': httpx.MockTransport(rules)}, None

    async def read(self, service, path, rid, *, params=None):
        raise TableError(503)

    async def npc(self, ref, context, rid, **kwargs):
        raise TableError(422)

    async def combat_mechanics(self, token, context, rid, *, owners=None):
        return {'bonus': 1, 'walk_speed_ft': 30, 'provenance': {'edition_id': context['edition_id'],
                'sources': {'license': 'CC-BY-4.0', 'attribution': 'SRD'}}}


@pytest.fixture
def table(live):
    rules = Rules()
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    tokens = [t['id'] for t in command['state']['tokens']]
    return live, rules, tokens


def state(live, who='gm'):
    return live.client.get(path(live, 'state'), headers=auth(live, who)).json()


def resolve(live, action, who='gm', status=200, **extra):
    response = live.client.post(path(live, 'resolve'), headers=auth(live, who),
                                json=operation(state(live)['version']) | {'action': action} | extra)
    assert response.status_code == status, response.text
    return response.json()


def test_server_dice_are_table_rolls_and_a_retry_never_rolls_again(table):
    live, rules, (hero, dragon) = table
    command = operation(state(live)['version']) | {'action': {'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [hero]}}
    first = live.client.post(path(live, 'resolve'), headers=auth(live), json=command).json()
    assert first['outcome'] == 'effects' and len(first['server_rolls']) == 1
    rolled = first['server_rolls'][0]
    sent = rules.requests[-1]
    assert sent['rolls'] == [{'id': 'saving_throw:' + hero, 'dice': rolled['dice']}]
    # Full context: positions, grid, phase and clock from the table; the sheet is unreachable here.
    creatures = {c['id']: c for c in sent['context']['creatures']}
    assert creatures[hero]['position'] == {'x': 2, 'y': 3} and creatures[dragon]['kind'] == 'npc'
    assert sent['context']['phase'] == 'out_of_combat' and sent['context']['clock_seconds'] == 0
    assert sent['context']['grid'] == {'distance_per_cell': 5, 'unit': 'ft'}
    rolls = live.client.get(path(live, 'rolls'), headers=auth(live)).json()
    assert [r['payload']['roll_id'] for r in rolls['items']] == [rolled['roll_id']]
    count = len(rules.requests)
    assert live.client.post(path(live, 'resolve'), headers=auth(live), json=command).json() == first
    assert len(rules.requests) == count and live.client.get(path(live, 'rolls'), headers=auth(live)).json()['total'] == 1
    changed = command | {'action': {**command['action'], 'dc': 15}}
    assert live.client.post(path(live, 'resolve'), headers=auth(live), json=changed).status_code == 409


def journal(live):
    from sqlmodel import Session, select
    from rpg_table.store import JournalDelivery
    with Session(live.app.state.store.engine) as db:
        return [row.entry for row in db.exec(select(JournalDelivery)).all() if row.entry['type'] == 'roll']


@pytest.mark.parametrize('dice', ['server', 'manual'])
def test_a_rules_roll_shows_the_same_total_everywhere_with_a_readable_name(table, dice):
    """YVE-542 (test de Julien) : la sauvegarde de Force de Brunhild, 14 + 5 = 19 au téléphone, 14 au fil du MJ. Le jet
    enregistré porte le bonus appliqué par rpg-rules et se nomme « Sauvegarde de Force · <personnage> », jamais par
    l'identifiant du jet ; le journal donne le détail et le total."""
    live, rules, (hero, _) = table
    action = {'kind': 'saving_throw', 'ability': 'str', 'dc': 10, 'rollers': [hero], 'label': 'Force'}
    extra = {'dice': 'manual', 'rolls': [{'id': 'saving_throw:' + hero, 'dice': [14]}]} if dice == 'manual' else {}
    done = resolve(live, action, lang='fr', **extra)
    test = done['rules']['effects'][0]
    [roll] = [r['payload'] for r in live.client.get(path(live, 'rolls'), headers=auth(live)).json()['items']]
    assert (roll['kept'], roll['modifier'], roll['total']) == ([test['kept']], 5, test['total'])
    assert roll['reason'] == 'Sauvegarde de Force · Aubergiste'
    [entry] = journal(live)
    assert entry['text'] == f"Sauvegarde de Force · Aubergiste : {test['kept']} + 5 = {test['total']}"
    assert 'saving_throw' not in json.dumps([roll['reason'], entry['text']])


def test_a_roll_of_a_hidden_creature_stays_the_gms_name_included(table):
    """YVE-542 : le nom d'une créature cachée n'apparaît que dans un jet secret, que ni les joueurs ni la télé ne reçoivent."""
    live, rules, (_, dragon) = table
    resolve(live, {'kind': 'saving_throw', 'ability': 'wis', 'dc': 10, 'rollers': [dragon]}, lang='en')
    [roll] = [r['payload'] for r in live.client.get(path(live, 'rolls'), headers=auth(live)).json()['items']]
    assert roll['visibility'] == 'gm' and roll['reason'] == 'Wisdom saving throw · GM_SECRET_DRAGON'
    assert live.client.get(path(live, 'rolls'), headers=auth(live, 'alice')).json()['total'] == 0
    assert [e['visibility'] for e in journal(live)] == ['gm']


def test_a_public_roll_of_a_creature_never_names_it(live):
    """YVE-542, revue : un PNJ public peut être hors de vue (mur, pénombre) : sa sauvegarde publique ne le nomme ni au
    joueur, ni au journal. Rejouée avec un autre nom, l'étape garde le jet déjà fait."""
    rules = Rules()
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    command['state']['tokens'][1].update(visibility='public', name={'en': 'Chef gobelin'})
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    goblin = command['state']['tokens'][1]['id']
    resolve(live, {'kind': 'saving_throw', 'ability': 'wis', 'dc': 10, 'rollers': [goblin]}, lang='fr')
    [roll] = live.client.get(path(live, 'rolls'), headers=auth(live, 'alice')).json()['items']
    assert roll['payload']['visibility'] == 'public' and roll['payload']['reason'] == 'Sauvegarde de Sagesse'
    assert 'gobelin' not in json.dumps(journal(live))
    from uuid import UUID
    from sqlmodel import Session
    from rpg_table.dice import RollCommand
    from rpg_table.store import RoomRecord
    store, session, payload = live.app.state.store, path(live, 'state').split('/')[-2], roll['payload']
    with Session(store.engine) as db:
        campaign = db.get(RoomRecord, session).campaign_ref
    # Rejouée avec un autre nom et un autre bonus, l'étape garde son jet.
    again = RollCommand(operation_id=UUID(payload['operation_id']), expression='1d20+2', reason='Autre nom', lang='fr')
    replayed, created = store.roll(session, campaign, payload['actor_sub'], again, internal=True)
    assert not created and replayed['payload']['roll_id'] == payload['roll_id']
    # Un jet envoyé par un client sous l'opération d'une étape à venir ne devient jamais le dé de cette étape.
    forged = str(uuid5(UUID(payload['operation_id']), 'forged'))
    response = live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'),
                                json={'operation_id': forged, 'expression': '1d20', 'entered': [20]})
    assert response.status_code in (200, 201), response.text
    step = RollCommand(operation_id=UUID(forged), expression='1d20', reason='Sauvegarde de Sagesse', lang='fr')
    with pytest.raises(TableError):
        store.roll(session, campaign, live.alice.id, step, internal=True)
    with pytest.raises(TableError):
        store.roll(session, campaign, payload['actor_sub'], again)  # sans la marque : l'empreinte d'un client, 409


def test_a_public_roll_names_only_player_characters():
    """YVE-542 : un jet public ne nomme que les personnages ; une créature peut être hors de vue du groupe, derrière un
    mur ou non identifiée, et son nom n'apparaît que dans un jet du MJ. L'arme nommée par l'action suit le test, le
    libellé qui répète la caractéristique disparaît."""
    from rpg_table.rules import roll_reason
    tokens = [{'id': 'token/1', 'name': {'en': 'Gwen'}, 'source_ref': 'codex:npc/gwen'},
              {'id': 'token/2', 'name': {'en': 'Brunhild'}, 'source_ref': 'characters:character/b'}]
    attack = {'kind': 'attack_roll', 'label': 'Cimeterre'}
    roll = {'id': 'attack_roll:token/2', 'creature': 'token/1', 'test': 'attack_roll'}
    assert roll_reason(attack, roll, tokens, 'fr', 'public') == 'Attaque · Cimeterre'
    assert roll_reason(attack, roll, tokens, 'fr', 'gm') == 'Attaque · Cimeterre · Gwen'
    assert roll_reason(attack, roll | {'creature': 'token/2'}, tokens, 'fr', 'public') == 'Attaque · Cimeterre · Brunhild'
    check = {'kind': 'ability_check', 'ability': 'intelligence', 'label': 'Intelligence'}
    assert roll_reason(check, {'creature': 'token/9', 'test': 'ability_check'}, tokens, 'fr', 'public') == 'Test d’Intelligence'
    skill = {'kind': 'ability_check', 'ability': 'str', 'skill': 'athletics'}
    assert roll_reason(skill, {'test': 'ability_check'}, tokens, 'en', 'public') == 'Athletics check'


@pytest.mark.parametrize('source', [None, {'item': 'equipment/longbow'}])
def test_a_frozen_codex_never_holds_a_resolution(table, monkeypatch, source):
    """YVE-326 : codex figé, chaque profil puis les règles maison étaient attendus l'un après l'autre, 5 s chacun."""
    import time
    live, _, (hero, dragon) = table
    sources, read, asked = live.app.state.rooms.sources, live.app.state.rooms.sources.read, []

    async def frozen(ref, context, rid, **kwargs):
        asked.append(ref)
        await asyncio.sleep(30)

    async def reads(service, path, rid, **kwargs):
        return await (frozen(path, None, rid) if service == 'codex' else read(service, path, rid, **kwargs))
    monkeypatch.setattr(sources, 'npc', frozen)
    monkeypatch.setattr(sources, 'read', reads)
    begin = time.monotonic()
    resolve(live, {'kind': 'attack_roll', 'user': hero, 'target': dragon, 'modifier': 5}, **({'range': source} if source else {}))
    assert 1.9 < time.monotonic() - begin < 3
    assert len(asked) == (2 if source else 1), asked  # the profile, and the house rules an attack with a range needs


def test_npc_profiles_are_read_together_once_each(monkeypatch):
    from rpg_table import last_known
    from rpg_table.rules import Resolver
    asked, mode, running = [], {'now': 'ok'}, {'now': 0, 'most': 0}

    async def npc(ref, context, rid, *, lang):
        asked.append(ref)
        running['now'] += 1
        running['most'] = max(running['most'], running['now'])
        try:
            await asyncio.sleep(30 if mode['now'] == 'frozen' else 0.01)
        finally:
            running['now'] -= 1
        if mode['now'] in (422, 503):
            raise TableError(mode['now'])
        return {'id': ref, 'data': {'stat_block': {'base': {'ref': 'monster/' + lang}}, 'secret': 'GM_SECRET'}}
    monkeypatch.setattr(last_known, 'PATIENCE', 0.1)
    reads = last_known.LastKnown()
    resolver = Resolver(SimpleNamespace(sources=SimpleNamespace(npc=npc), codex_reads=reads), None)
    guard, wolf = 'codex:npc/guard', 'codex:npc/wolf'

    def read(refs, campaign='campaign/a', lang='fr'):
        return asyncio.run(resolver.npc_profiles(refs, {'campaign_ref': campaign, 'universe_ref': 'codex:universe/u'}, 'r', lang))
    known = read([guard, wolf, guard, guard])
    assert asked == [guard, wolf] and running['most'] == 2  # three guards on the map: one read, along with the wolf's
    assert known[guard] == {'data': {'stat_block': {'base': {'ref': 'monster/fr'}}}}
    for mode['now'] in ('frozen', 503):
        assert read([guard, wolf]) == known
        assert read([guard], campaign='campaign/b') == {guard: None} == read([guard], lang='en')  # never another campaign's
    mode['now'] = 422  # deleted or taken out of the campaign: forgotten
    assert read([guard]) == {guard: None}
    mode['now'] = 'frozen'
    assert read([guard, wolf]) == {guard: None, wolf: known[wolf]}
    mode['now'] = 'ok'
    monkeypatch.setattr(last_known, 'KEPT', 1)
    read([guard, wolf])
    assert len(reads.values) == 1 and reads.running == {}


def test_a_slow_read_ends_in_the_background_and_waits_never_add_up(monkeypatch):
    from time import monotonic
    from rpg_table import last_known
    monkeypatch.setattr(last_known, 'PATIENCE', 0.2)
    monkeypatch.setattr(last_known, 'BRIEF', 0.02)
    loads = []

    async def scenario():
        reads = last_known.LastKnown()

        async def slow(value):
            loads.append(value)
            await asyncio.sleep(0.5)
            return value
        begin = monotonic()
        for value in 'abca':  # the second `a` joins the read already running
            with pytest.raises(TableError):
                await reads.read(value, lambda value=value: slow(value), 'r')
        assert 0.2 <= monotonic() - begin < 0.4 and loads == ['a', 'b', 'c']
        await asyncio.sleep(0.6)
        assert reads.values == {'a': 'a', 'b': 'b', 'c': 'c'} and reads.running == {} and reads.slow_until == 0
        with pytest.raises(ValueError):  # an unexpected answer is not a slow codex: raised, never replaced
            await reads.read('a', broken, 'r')
        assert 'a' not in reads.values

    async def broken():
        raise ValueError()
    asyncio.run(scenario())


def test_real_dice_round_trip(table):
    live, rules, (hero, _) = table
    asked = resolve(live, {'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [hero]}, dice='manual')
    assert asked['outcome'] == 'roll_required' and asked['server_rolls'] == []
    done = resolve(live, {'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [hero]}, dice='manual',
                   rolls=[{'id': 'saving_throw:' + hero, 'dice': [17]}])
    assert done['rules']['effects'][0]['success'] is True
    # The typed die becomes a roll of the table (JU-16), never a die the table rolled itself.
    [roll] = live.client.get(path(live, 'rolls'), headers=auth(live)).json()['items']
    assert (roll['payload']['source'], roll['payload']['dice']) == ('manual', [17])


def test_players_resolve_only_their_character_with_what_they_see(table):
    live, rules, (hero, dragon) = table
    resolve(live, {'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [dragon], 'user': dragon}, who='alice', status=403)
    resolve(live, {'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [hero], 'user': hero}, who='bob', status=403)
    own = resolve(live, {'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [hero], 'user': hero}, who='alice')
    assert own['outcome'] == 'effects'
    assert {c['id'] for c in rules.requests[-1]['context']['creatures']} == {hero}  # the hidden dragon is never sent
    assert 'GM_SECRET' not in json.dumps(rules.requests[-1])


def test_conditions_are_stored_as_returned_and_expire_with_the_clock(table):
    live, rules, (hero, dragon) = table
    applied = resolve(live, {'kind': 'apply_condition', 'target': dragon, 'condition': 'condition/prone'})
    assert applied['applied'] == [{'brick': 'conditions', 'creature': dragon}]
    token = next(t for t in state(live)['tokens'] if t['id'] == dragon)
    assert token['rules']['conditions'][0]['id'] == 'condition/prone' and token['rules']['conditions'][0]['expires_at'] == 6
    response = live.client.post(path(live, 'clock'), headers=auth(live),
                                json=operation(state(live)['version']) | {'duration': {'amount': 1, 'unit': 'hour'}})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['clock'] == {'seconds': 3600, 'visible': True} and result['ask_rest'] is True
    assert result['expired'] == [{'brick': 'effect.remove_condition', 'creature': dragon, 'condition': 'condition/prone'}]
    assert next(t for t in state(live)['tokens'] if t['id'] == dragon)['rules']['conditions'] == []
    # The GM hides the clock: players get no time, the GM keeps it.
    hide = live.client.post(path(live, 'clock'), headers=auth(live), json=operation(state(live)['version']) | {'visible': False})
    assert hide.status_code == 200 and state(live, 'alice')['clock'] == {'seconds': None, 'visible': False}
    assert state(live)['clock'] == {'seconds': 3600, 'visible': False}
    assert live.client.post(path(live, 'clock'), headers=auth(live, 'alice'),
                            json=operation(state(live)['version']) | {'seconds': 5}).status_code == 403


def test_a_hidden_clock_hides_the_expiry_of_player_conditions(table):
    live, rules, (hero, dragon) = table
    resolve(live, {'kind': 'apply_condition', 'target': hero, 'condition': 'condition/prone'})
    def condition(who):
        return next(t for t in state(live, who)['tokens'] if t['id'] == hero)['rules']['conditions'][0]
    assert condition('alice')['expires_at'] == 6
    hide = live.client.post(path(live, 'clock'), headers=auth(live), json=operation(state(live)['version']) | {'visible': False})
    assert hide.status_code == 200, hide.text
    assert condition('alice')['id'] == 'condition/prone' and 'expires_at' not in condition('alice')
    assert condition('gm')['expires_at'] == 6


def test_limited_uses_are_counted_by_the_table_and_hidden_from_players(table):
    live, rules, (hero, dragon) = table
    resolve(live, {'kind': 'recipe', 'recipe': 'monster/dragon/breath', 'user': dragon, 'targets': [hero]})
    token = next(t for t in state(live)['tokens'] if t['id'] == dragon)
    assert token['rules']['usages'] == {'monster/dragon/breath': {'used': 1, 'limit': {'kind': 'recharge', 'min': 5}}}
    assert all('usages' not in (t.get('rules') or {}) for t in state(live, 'alice')['tokens'])


def test_referrals_reach_the_gm_queue_only_in_play_and_never_block(table):
    live, rules, (hero, _) = table
    version = state(live)['version']
    dry = resolve(live, {'kind': 'cast_spell', 'spell': 'wish', 'user': hero}, apply=False)
    assert dry['outcome'] == 'gm_referral' and 'referral_id' not in dry
    sent = resolve(live, {'kind': 'cast_spell', 'spell': 'wish', 'user': hero, 'label': 'Souhait'})
    assert sent['outcome'] == 'gm_referral' and state(live)['version'] == version
    listed = live.client.get(path(live, 'referrals'), headers=auth(live)).json()
    assert listed['total'] == 1 and listed['items'][0]['id'] == sent['referral_id']
    assert listed['items'][0]['label'] == 'Souhait' and listed['items'][0]['subject'] == 'wish'
    assert len(listed['items'][0]['referral']['rules'][0]['text_md']) == 4000  # bounded rule text
    assert live.client.get(path(live, 'referrals'), headers=auth(live, 'alice')).status_code == 403
    ident = sent['referral_id'].removeprefix('referral/')
    decision = {'operation_id': str(uuid4()), 'decision': 'Le souhait échoue.'}
    decided = live.client.post(path(live, f'referrals/{ident}/decision'), headers=auth(live), json=decision)
    assert decided.status_code == 200 and decided.json()['status'] == 'decided'
    assert live.client.post(path(live, f'referrals/{ident}/decision'), headers=auth(live), json=decision).json() == decided.json()
    other = decision | {'operation_id': str(uuid4())}
    assert live.client.post(path(live, f'referrals/{ident}/decision'), headers=auth(live), json=other).status_code == 409
    assert live.client.get(path(live, 'referrals'), headers=auth(live), params={'status': 'open'}).json()['total'] == 0
    # rpg-rules unreachable: a referral, not an error (CDC §7).
    rules.down = True
    down = resolve(live, {'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [hero]})
    assert down['rules']['referral']['reason'] == 'rules_unavailable'
    assert live.client.get(path(live, 'referrals'), headers=auth(live), params={'status': 'open'}).json()['total'] == 1


def test_round_advances_the_clock_and_ends_timed_conditions(table):
    live, rules, (hero, dragon) = table
    start = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(state(live)['version']) | {'token_ids': [hero, dragon]})
    assert start.status_code == 200, start.text
    resolve(live, {'kind': 'apply_condition', 'target': dragon, 'condition': 'condition/frightened'})
    assert state(live)['tokens'][1]['rules']['conditions']
    for _ in range(2):
        assert live.client.post(path(live, 'combat/next'), headers=auth(live), json=operation(state(live)['version'])).status_code == 200
    current = state(live)
    assert current['combat']['round'] == 2 and current['clock']['seconds'] == 6
    assert current['tokens'][1]['rules']['conditions'] == []
    events = [e['payload'].get('change', {}).get('type') for e in live.client.get(path(live, 'events'), headers=auth(live)).json()['items']]
    assert 'rules.turn' in events and 'rules.applied' in events
    kinds = [r['action']['kind'] for r in rules.requests]
    assert 'condition_event' in kinds and 'expire_conditions' in kinds


def test_light_of_each_creature_reaches_the_rules_engine(table):
    """MV-18: on a lit map, the light of each creature's cell and its darkvision go to rpg-rules (lot 4)."""
    live, rules, (hero, dragon) = table
    throw = {'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [hero]}
    resolve(live, throw)
    assert all('light' not in c for c in rules.requests[-1]['context']['creatures'])  # no lighting: nothing changes
    lamp = {'id': 'lamp', 'x': 2.5 / 20, 'y': 3.5 / 12, 'bright': 5, 'dim': 10}  # on the hero's cell
    walls = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(state(live)['version'])
                            | {'walls': [{'id': 'w', 'c': [.99, 0, .99, 1]}], 'lights': [lamp]})
    assert walls.status_code == 200, walls.text
    dark = live.client.post(path(live, 'ambiance'), headers=auth(live), json=operation(state(live)['version'])
                            | {'ambiance': 'underground'})
    assert dark.status_code == 200, dark.text
    patched = live.client.patch(path(live, 'tokens/' + dragon[6:]), headers=auth(live),
                                json=operation(state(live)['version']) | {'senses': {'darkvision_ft': 60}})
    assert patched.status_code == 200, patched.text
    resolve(live, throw)
    creatures = {c['id']: c for c in rules.requests[-1]['context']['creatures']}
    assert creatures[hero]['light'] == 'bright' and 'darkvision_ft' not in creatures[hero]
    assert creatures[dragon]['light'] == 'darkness' and creatures[dragon]['darkvision_ft'] == 60  # 14 ft away
