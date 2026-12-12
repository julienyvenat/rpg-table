"""Effets visuels de combat, lot 2 (EV-3 à EV-6, EV-13) : la table traduit les événements de rpg-rules en effets.

Le plan d'effets est calculé par le serveur après la résolution (EV-6), à partir des événements du moteur (EV-5) et de
l'association du codex (EV-8). Chaque écran reçoit l'événement éphémère `fx.played` déjà filtré (EV-13) ; le navigateur
ne fait que l'afficher. Le double de rpg-rules renvoie les événements que le test lui donne dans l'action.
"""
import json
from uuid import uuid4

import httpx
import pytest

from rpg_table.errors import TableError
from rpg_table.visual_effects import MAX_MS, element_key, elements, plan, public
from tests.test_battlemap import operation, owned
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_rules_engine import Sources, state
from tests.test_state import body

FIREBALL = {'kind': 'spell', 'ref': 'spell/fireball', 'label': None, 'school': 'evocation', 'damage_types': ['fire'],
            'shape': 'sphere', 'delivery': 'save', 'range': 'feet', 'healing': False}
BOW = {'kind': 'action', 'ref': None, 'label': 'Arc long', 'school': None, 'damage_types': ['piercing'], 'shape': None,
       'delivery': 'ranged', 'range': 'feet', 'healing': False}
SWORD = {'kind': 'action', 'ref': None, 'label': 'Épée', 'school': None, 'damage_types': ['slashing'], 'shape': None,
         'delivery': 'melee', 'range': 'reach', 'healing': False}
CURE = {'kind': 'spell', 'ref': 'spell/cure-wounds', 'label': None, 'school': 'abjuration', 'damage_types': [],
        'shape': None, 'delivery': None, 'range': 'touch', 'healing': True}
POISON = {'kind': 'condition', 'ref': 'condition/poisoned', 'label': None, 'school': None, 'damage_types': [],
          'shape': None, 'delivery': None, 'range': None, 'healing': False}
CODEX = {'spell/fireball': {'effect': 'zone_burst', 'params': {'theme': 'fire', 'color': '#ff6a1a', 'size': 'large'}},
         'label:Arc long': {'effect': 'projectile', 'params': {'theme': 'piercing', 'color': '#c9c2b8', 'size': 'medium'}},
         'label:Épée': {'effect': 'impact', 'params': {'theme': 'slashing', 'color': '#c9c2b8', 'size': 'medium'}},
         'spell/cure-wounds': {'effect': 'healing', 'params': {'theme': 'healing', 'color': '#7ee08a', 'size': 'medium'}},
         'condition/poisoned': {'effect': 'condition', 'params': {'theme': 'poison', 'color': '#7bc043', 'size': 'small'}}}
ZONE = {'shape': 'sphere', 'size_feet': 20, 'width_feet': None, 'origin': {'x': 8, 'y': 4}, 'direction': None,
        'feet_per_cell': 5, 'lingering': False}


def fireball(caster, targets, dropped=()):
    return ([{'type': 'spell_cast', 'source': caster, 'targets': targets, 'element': FIREBALL},
             {'type': 'zone_placed', 'source': caster, 'targets': targets, 'element': FIREBALL, **ZONE}]
            + [{'type': 'damage', 'source': caster, 'target': t, 'damage_types': ['fire'], 'total': 21, 'result': 'full',
                'critical': False, 'dropped_to_zero': t in dropped, 'element': FIREBALL} for t in targets])


def arrow(archer, target, *, hit=True, critical=False, dropped=False):
    events = [{'type': 'attack_resolved', 'source': archer, 'target': target, 'hit': hit, 'critical': critical,
               'natural': 'critical_hit' if critical else None, 'element': BOW}]
    if hit:
        events.append({'type': 'damage', 'source': archer, 'target': target, 'damage_types': ['piercing'], 'total': 7,
                       'result': 'full', 'critical': critical, 'dropped_to_zero': dropped, 'element': BOW})
    return events


def families(cues):
    return [c['family'] for c in cues]


def test_each_family_follows_its_rules_event():
    """§13 : chaque famille d'effets se déclenche sur l'événement du moteur correspondant (EV-3, EV-5)."""
    fire = plan(fireball('token/a', ['token/b', 'token/c'], dropped=['token/c']), CODEX)
    # Parcours §5 : le projectile part du lanceur, puis l'explosion sur la zone, puis les jetons touchés réagissent.
    assert families(fire) == ['projectile', 'zone_burst', 'impact', 'impact', 'death']
    travel, burst = fire[0], fire[1]
    assert travel['source'] == 'token/a' and travel['at'] == {'x': 8, 'y': 4} and travel['theme'] == 'fire'
    assert burst['zone'] == {k: ZONE[k] for k in ('shape', 'size_feet', 'width_feet', 'origin', 'direction', 'feet_per_cell')}
    assert burst['color'] == '#ff6a1a' and burst['size'] == 'large' and burst['quake'] is True
    assert [c['target'] for c in fire[2:]] == ['token/b', 'token/c', 'token/c'] and all(c['shake'] for c in fire[2:4])
    shot = plan(arrow('token/a', 'token/b', critical=True), CODEX)
    assert families(shot) == ['projectile', 'impact', 'critical']
    assert shot[2]['slow'] is True and shot[2]['quake'] is True
    missed = plan(arrow('token/a', 'token/b', hit=False), CODEX)
    assert families(missed) == ['projectile', 'miss']
    melee = [{'type': 'attack_resolved', 'source': 'token/a', 'target': 'token/b', 'hit': True, 'critical': False,
              'natural': None, 'element': SWORD},
             {'type': 'damage', 'source': 'token/a', 'target': 'token/b', 'damage_types': ['slashing'], 'total': 6,
              'result': 'full', 'critical': False, 'dropped_to_zero': None, 'element': SWORD}]
    assert families(plan(melee, CODEX)) == ['impact']
    heal = plan([{'type': 'spell_cast', 'source': 'token/a', 'targets': ['token/b'], 'element': CURE},
                 {'type': 'healing', 'source': 'token/a', 'target': 'token/b', 'total': 9, 'element': CURE}], CODEX)
    assert families(heal) == ['healing'] and heal[0]['target'] == 'token/b'
    poisoned = plan([{'type': 'condition_applied', 'source': None, 'target': 'token/b', 'condition': 'condition/poisoned',
                      'element': POISON},
                     {'type': 'condition_removed', 'target': 'token/b', 'condition': 'condition/prone', 'reason': 'ended',
                      'element': {**POISON, 'ref': 'condition/prone'}}], CODEX)
    assert families(poisoned) == ['condition', 'condition']
    assert poisoned[0]['condition'] == 'condition/poisoned' and poisoned[0]['theme'] == 'poison' and not poisoned[0]['removed']
    assert poisoned[1]['removed'] is True
    ray = {**FIREBALL, 'ref': 'spell/lightning-bolt', 'shape': 'line', 'damage_types': ['lightning']}
    bolt = plan([{'type': 'zone_placed', 'source': 'token/a', 'targets': [], 'element': ray,
                  **ZONE, 'shape': 'line', 'size_feet': 100, 'width_feet': 5, 'direction': {'x': 1, 'y': 0}}],
                {'spell/lightning-bolt': {'effect': 'ray', 'params': {'theme': 'lightning', 'color': '#8fd0ff', 'size': 'large'}}})
    assert families(bolt) == ['ray'] and bolt[0]['source'] == 'token/a' and bolt[0]['zone']['shape'] == 'line'
    aura = plan([{'type': 'spell_cast', 'source': 'token/a', 'targets': [], 'element': {**FIREBALL, 'ref': 'spell/aura',
                  'shape': 'emanation'}}], {'spell/aura': {'effect': 'aura', 'params': {'theme': 'radiant', 'color': '#ffe08a',
                                                                                         'size': 'large'}}})
    assert families(aura) == ['aura'] and aura[0]['target'] == 'token/a'


def test_the_timeline_follows_the_resolution_and_lasts_two_seconds_at_most():
    """EV-6 : l'effet suit la résolution ; §7 : un effet dure 2 s au plus, la séquence entière aussi."""
    for events in (fireball('token/a', ['token/b', 'token/c'], dropped=['token/c']), arrow('token/a', 'token/b', critical=True),
                   arrow('token/a', 'token/b', hit=False)):
        cues = plan(events, CODEX)
        assert all(0 <= c['start_ms'] and c['start_ms'] + c['duration_ms'] <= MAX_MS == 2000 for c in cues)
        starts = {c['family']: c['start_ms'] for c in cues}
        assert starts['projectile'] == 0
        assert all(starts[f] > 0 for f in starts if f != 'projectile')
        for late in ('death', 'critical'):
            if late in starts:
                assert starts[late] > starts.get('impact', starts.get('zone_burst'))
    # Many targets stay bounded: the plan is never heavier than the screen can play.
    crowd = plan(fireball('token/a', [f'token/{i}' for i in range(60)]), CODEX)
    assert len(crowd) <= 40


def test_without_association_the_event_still_has_its_effect():
    """§7 : codex injoignable ou élément inconnu : l'effet générique de l'événement, jamais de blocage."""
    cues = plan(fireball('token/a', ['token/b']) + arrow('token/a', 'token/b', hit=False), {})
    # The fireball still travels (its range is in the event), the arrow without its family just misses.
    assert families(cues) == ['projectile', 'zone_burst', 'impact', 'miss']
    assert all(c['theme'] is None and c['color'] is None for c in cues)
    assert plan([{'type': 'unknown_event'}, 'garbage', {'type': 'damage'}], CODEX) == []


def test_elements_are_sent_once_with_the_codex_key():
    events = fireball('token/a', ['token/b']) + arrow('token/a', 'token/b') + [{'type': 'damage', 'target': 'token/b'}]
    assert [element_key(e) for e in elements(events)] == ['spell/fireball', 'label:Arc long']


def test_players_never_receive_what_they_must_not_see():
    """EV-13 : le serveur filtre ; un jeton du MJ n'est jamais nommé, sa présence n'est jamais trahie."""
    cues = plan(arrow('token/hidden', 'token/b') + arrow('token/a', 'token/hidden', dropped=True), CODEX)
    shown = public(cues, {'token/a', 'token/b'})
    # The unseen archer's arrow: the hero is hit, the arrow comes from nowhere; the unseen target gets nothing.
    assert families(shown) == ['impact'] and shown[0]['target'] == 'token/b'
    assert 'token/hidden' not in json.dumps(shown)
    # A hidden roll (EV-12): no critical nor miss that would tell its result.
    secret = public(plan(arrow('token/a', 'token/b', critical=True) + arrow('token/a', 'token/b', hit=False), CODEX),
                    {'token/a', 'token/b'}, hidden_rolls=True)
    assert 'critical' not in families(secret) and 'miss' not in families(secret)
    # A condition the players do not know about (redacted to `hidden`) is not shown either.
    hidden = plan([{'type': 'condition_applied', 'source': None, 'target': 'token/b', 'condition': 'hidden', 'element': POISON}], CODEX)
    assert public(hidden, {'token/b'}) == []
    # Events name a condition by id: a secret instance on this creature stays secret even if the id is known elsewhere.
    ended = plan([{'type': 'condition_removed', 'target': 'token/b', 'condition': 'condition/charmed', 'reason': 'ended',
                   'element': POISON}], CODEX)
    assert public(ended, {'token/b'}, hidden={('token/b', 'condition/charmed')}) == []
    assert families(public(ended, {'token/b'}, hidden={('token/a', 'condition/charmed')})) == ['condition']


class FxRules:
    """rpg-rules double: the test chooses the events of the action (`action.events`)."""

    def __init__(self):
        self.down = False

    def __call__(self, request):
        if self.down:
            raise httpx.ConnectError('down')
        action = json.loads(request.content)['action']
        data = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                'action': {'kind': action['kind'], 'label': None}, 'outcome': 'effects', 'effects': [],
                'events': action.get('events', [])}
        return httpx.Response(200, json={'data': data})


class FxSources(Sources):
    """The codex association (lot 1) as a double: it records each call and may be down."""

    def __init__(self, rules):
        super().__init__(rules)
        self.calls, self.codex_down, self.codex = [], False, dict(CODEX)

    async def visual_effects(self, context, items, rid):
        self.calls.append((context['universe_ref'], context['campaign_ref'], items))
        if self.codex_down:
            raise TableError(503)
        return [{'element': element_key(e), 'origin': 'generated',
                 **self.codex.get(element_key(e), {'effect': 'impact', 'params': {}})} for e in items]


@pytest.fixture
def table(live):
    rules = FxRules()
    sources = FxSources(rules)
    live.app.state.rooms.sources = sources
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    command['state']['tokens'].append({'id': 'token/' + str(uuid4()), 'source_ref': 'codex:monster/goblin',
                                       'name': {'en': 'Goblin'}, 'x': 9, 'y': 4, 'visibility': 'public'})
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return live, rules, sources, [t['id'] for t in command['state']['tokens']]


def play(live, events, who='gm', **extra):
    response = live.client.post(path(live, 'resolve'), headers=auth(live, who), json=operation(state(live)['version'])
                                | {'action': {'kind': 'fx_test', 'events': events}} | extra)
    assert response.status_code == 200, response.text
    return response.json()


def after(socket, first, kind):
    """Messages up to `kind`; `first` must come before it (EV-6)."""
    seen = []
    for _ in range(30):
        event = socket.receive_json()
        seen.append(event['type'])
        if event['type'] == kind:
            assert first in seen[:-1], seen
            return event
    raise AssertionError('Expected ' + kind)


def test_fx_reach_each_screen_after_the_resolution_filtered_by_the_server(table):
    live, _, sources, (hero, dragon, goblin) = table
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(alice); resume(gm)
        play(live, fireball(dragon, [hero, goblin], dropped=[goblin]))
        mine, full = after(alice, 'rules.resolved', 'fx.played'), after(gm, 'rules.resolved', 'fx.played')
    assert families(full['payload']['cues']) == ['projectile', 'zone_burst', 'impact', 'impact', 'death']
    assert mine['event_id'] and mine['event_id'] == full['event_id']  # one broadcast; each screen plays it once
    # Alice sees the blast and its victims, never the hidden dragon that cast it (EV-11, EV-13).
    assert families(mine['payload']['cues']) == ['zone_burst', 'impact', 'impact', 'death']
    assert dragon not in json.dumps(mine) and 'GM_SECRET' not in json.dumps(mine)
    assert mine['payload']['cues'][0]['theme'] == 'fire'
    # One codex call with each element once, with the campaign's universe and the rights of the campaign.
    universe, campaign, items = sources.calls[-1]
    assert universe.startswith('codex:universe/') and campaign.endswith(str(live.campaign.id))
    assert items == [FIREBALL]


def test_codex_down_or_gm_secret_resolution_never_blocks_the_turn(table):
    live, rules, sources, (hero, dragon, goblin) = table
    sources.codex_down = True
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        result = play(live, arrow(hero, goblin, hit=False))
        assert result['outcome'] == 'effects'
        cues = after(alice, 'rules.resolved', 'fx.played')['payload']['cues']
        assert families(cues) == ['miss'] and cues[0]['theme'] is None
        sources.codex_down = False
        # Resolved by the GM in secret: only the GM screens hear of it.
        play(live, arrow(hero, goblin, critical=True), visibility='gm')
        play(live, arrow(goblin, hero))
        assert families(after(alice, 'rules.resolved', 'fx.played')['payload']['cues']) == ['projectile', 'impact']
    # A dry run (`apply: false`) and a referral show nothing.
    count = len(sources.calls)
    play(live, arrow(hero, goblin), apply=False)
    rules.down = True
    play(live, arrow(hero, goblin))
    assert len(sources.calls) == count


def test_the_codex_association_is_a_read_only_call_with_the_campaign_rights():
    """Lot 1 : `POST /universes/{slug}/visual-effects/resolve`, jeton de service en lecture et `campaign_ref`."""
    import asyncio
    from types import SimpleNamespace
    from rpg_table.sources import Sources as Real
    seen = []

    def codex(request):
        seen.append(request)
        items = json.loads(request.content)['elements'][:1]  # one association whatever is asked
        return httpx.Response(200, json={'universe_id': 'universe/coast', 'associations': [
            {'element': element_key(e), 'effect': 'zone_burst', 'params': {'theme': 'fire'}, 'origin': 'generated'} for e in items]})
    sources = Real(SimpleNamespace(development=False), hub=SimpleNamespace(), transport=httpx.MockTransport(codex))

    async def token(service, rid, **kwargs):
        assert service == 'codex' and 'scopes' not in kwargs  # the default `codex:read`
        return 'codex-token'
    sources._token = token
    context = {'universe_ref': 'codex:universe/coast', 'campaign_ref': 'hub:campaign/c1'}
    found = asyncio.run(sources.visual_effects(context, [FIREBALL], 'rid-1'))
    assert found == [{'element': 'spell/fireball', 'effect': 'zone_burst', 'params': {'theme': 'fire'}, 'origin': 'generated'}]
    request = seen[0]
    assert request.method == 'POST' and request.url.path == '/api/v1/universes/coast/visual-effects/resolve'
    assert request.url.params['campaign_ref'] == 'hub:campaign/c1' and request.headers['authorization'] == 'Bearer codex-token'
    # A short or invalid answer is an unavailable codex: the table falls back to the generic effects.
    seen.clear()
    with pytest.raises(TableError):
        asyncio.run(sources.visual_effects(context, [FIREBALL, BOW], 'rid-2'))
    with pytest.raises(TableError):
        asyncio.run(sources.visual_effects({**context, 'universe_ref': 'codex:universe/../x'}, [FIREBALL], 'rid-3'))


def test_a_secret_condition_is_never_shown_even_when_known_on_another_token(table):
    """EV-13 et ET-11 : le charme posé en secret sur le gobelin finit ; Alice, charmée au vu de tous, n'en voit rien."""
    live, _, _, (hero, dragon, goblin) = table
    current = state(live)
    current['tokens'] = [{k: ({n: v for n, v in t[k].items() if v} if k == 'name' else t[k])
                          for k in ('id', 'source_ref', 'name', 'x', 'y', 'size', 'visibility')} for t in current['tokens']]
    for token in current['tokens']:
        if token['id'] in (hero, goblin):
            key = 'charmed#' + token['id']
            token['rules'] = {'conditions': [{'id': 'condition/charmed', 'instance': key}],
                              'condition_meta': {key: {'condition': 'condition/charmed',
                                                       'visibility': 'hidden' if token['id'] == goblin else 'known'}}}
    command = {'operation_id': str(uuid4()), 'expected_version': current['version'],
               'state': {'map': body()['state']['map'], 'tokens': current['tokens'], 'phase': 'narrative'}}
    response = live.client.put(path(live, "state"), headers=auth(live), json=command)
    assert response.status_code == 200, response.text
    charm = {**POISON, 'ref': 'condition/charmed'}
    events = [{'type': 'condition_removed', 'target': goblin, 'condition': 'condition/charmed', 'reason': 'ended', 'element': charm},
              {'type': 'condition_removed', 'target': hero, 'condition': 'condition/charmed', 'reason': 'ended', 'element': charm}]
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(alice); resume(gm)
        play(live, events)
        mine, full = after(alice, 'rules.resolved', 'fx.played'), after(gm, 'rules.resolved', 'fx.played')
    assert [c['target'] for c in full['payload']['cues']] == [goblin, hero]
    assert [c['target'] for c in mine['payload']['cues']] == [hero]


# ---------- Lot 4 : association modifiée dans le Studio (EV-9) et style de l'univers (EV-10) ----------
def test_the_universe_style_reaches_each_cue():
    """EV-10 : le rendu du style de l'univers (`params.style` du codex) suit chaque effet ; une valeur inconnue est ignorée."""
    icy = {key: {**value, 'params': {**value['params'], 'style': 'crystalline'}} for key, value in CODEX.items()}
    cues = plan(fireball('token/a', ['token/b']) + arrow('token/a', 'token/b', critical=True), icy)
    assert {c['style'] for c in cues} == {'crystalline'}
    assert {c['style'] for c in plan(fireball('token/a', ['token/b']), CODEX)} == {None}
    odd = {'spell/fireball': {'effect': 'zone_burst', 'params': {'theme': 'fire', 'style': '<script>'}}}
    assert {c['style'] for c in plan(fireball('token/a', ['token/b']), odd)} == {None}


def test_a_studio_change_is_shown_at_the_next_action(table):
    """§13 : la modification faite dans le Studio est prise en compte à l'affichage, dès l'action suivante."""
    live, _, sources, (hero, dragon, goblin) = table
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(gm)
        play(live, fireball(hero, [goblin]))
        before = after(gm, 'rules.resolved', 'fx.played')['payload']['cues']
        assert families(before) == ['projectile', 'zone_burst', 'impact']
        # Le créateur remplace l'explosion par une aura sombre et fumeuse, de sa couleur.
        sources.codex['spell/fireball'] = {'effect': 'aura', 'params': {'theme': 'necrotic', 'color': '#123456',
                                                                       'size': 'large', 'style': 'smoky'},
                                           'origin': 'modified'}
        play(live, fireball(hero, [goblin]))
        changed = after(gm, 'rules.resolved', 'fx.played')['payload']['cues']
    assert families(changed) == ['aura', 'aura', 'impact']  # sur le lanceur, puis sur la zone
    assert {(c['theme'], c['color'], c['style']) for c in changed} == {('necrotic', '#123456', 'smoky')}
