"""Effets visuels de combat, lot 3 (EV-11 à EV-13, §13 tests par rôle, critère 2 du §14 : aucun secret trahi).

Le serveur filtre les effets selon la vision de chaque écran : un effet sur une créature non vue n'est pas montré, une
explosion n'est montrée que sur la partie que l'écran perçoit, et un écran à qui il ne reste rien ne reçoit pas
`fx.played`. Un jet caché ne produit aucun effet qui en trahirait le résultat. Le MJ humain voit tout.

Carte de `test_vision_roles` : 20 × 12 cases coupées en deux par un mur en x = 10 ; Alice à gauche, Bob à droite.
"""
import json
from uuid import uuid4

import pytest

from rpg_table.visual_effects import footprint, perceived, plan
from tests.test_battlemap import operation
from tests.test_hidden_rolls import requested, step
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_rules_engine import state
from tests.test_vision_roles import scene
from tests.test_visual_effects import BOW, CODEX, FIREBALL, POISON, ZONE, FxRules, FxSources, arrow, families, fireball

WIDTH, HEIGHT = 20, 12


def projected(tokens, visible=lambda x, y: True, fog=None):
    """A screen's projected state: its tokens and the cells it sees (`vision.cells`, 2 = visible)."""
    cells = ''.join('2' if visible(x, y) else '1' for y in range(HEIGHT) for x in range(WIDTH))
    return {'map': {'width': WIDTH, 'height': HEIGHT}, 'tokens': tokens,
            'fog': fog or {'enabled': False, 'revealed': [], 'hidden': []}, 'vision': {'cells': cells}}


def at(ident, x, y, **extra):
    return {'id': ident, 'x': x, 'y': y, 'size': 1} | extra


def covered(clip):
    return {(x + i, y) for x, y, w in clip for i in range(w)}


def test_a_blast_is_shown_only_on_the_part_the_screen_sees():
    """EV-11 : l'explosion n'est dessinée que sur les cases vues ; l'ennemi caché dans l'explosion n'a rien."""
    cues = plan(fireball('token/orc', ['token/goblin', 'token/lurker'], dropped=['token/lurker']), CODEX)
    left = projected([at('token/alice', 2, 3), at('token/goblin', 6, 8, perception='seen')], lambda x, y: x < 10)
    shown = perceived(cues, left)
    # No arrow out of the dark (the caster is unseen), the blast clipped to the left half, the hidden lurker untouched.
    assert families(shown) == ['zone_burst', 'impact']
    blast = shown[0]
    area = {(x, y) for y in range(HEIGHT) for x in range(WIDTH) if footprint(ZONE, WIDTH, HEIGHT)[y][x]}
    assert covered(blast['clip']) == {(x, y) for x, y in area if x < 10} and blast['quake'] is True
    assert 'token/orc' not in json.dumps(shown) and 'token/lurker' not in json.dumps(shown)
    # Seen whole: no clip; seen nowhere: no blast at all (nor the screen shake that would tell it).
    whole = perceived(cues, projected([at('token/orc', 17, 8, perception='seen')]))
    assert families(whole)[:2] == ['projectile', 'zone_burst'] and 'clip' not in whole[1]
    assert perceived(cues, projected([at('token/alice', 2, 3)], lambda x, y: x < 3)) == []


def test_a_creature_or_a_spot_out_of_sight_gets_no_effect():
    """EV-11 : jeton hors des cases vues (même un PJ envoyé partout), point d'arrivée caché, silhouette sans état."""
    left = lambda x, y: x < 10  # noqa: E731
    tokens = [at('token/alice', 2, 3), at('token/bob', 15, 3), at('token/goblin', 6, 8, perception='spotted'),
              at('token/heard', 16, 9, perception='spotted')]
    # Bob's character is always on the map, but Alice does not see what happens to him behind the wall.
    assert perceived(plan(arrow('token/goblin', 'token/bob'), CODEX), projected(tokens, left)) == []
    # A silhouette in the dim light: the hit is seen, never the condition (no state of a silhouette is sent).
    poison = [{'type': 'condition_applied', 'source': None, 'target': 'token/goblin', 'condition': 'condition/poisoned',
               'element': POISON}]
    hits = perceived(plan(arrow('token/alice', 'token/goblin') + poison, CODEX), projected(tokens, left))
    assert families(hits) == ['projectile', 'impact']
    # Spotted by a noise behind the wall, not seen: nothing.
    assert perceived(plan(arrow('token/bob', 'token/heard'), CODEX), projected(tokens, left)) == []
    # A fireball thrown by Alice into the dark: the fireball does not fly to the unseen spot.
    far = dict(ZONE, origin={'x': 16, 'y': 9})
    events = [{'type': 'zone_placed', 'source': 'token/alice', 'targets': [], 'element': FIREBALL, **far}]
    assert perceived(plan(events, CODEX), projected(tokens, lambda x, y: x < 10)) == []
    # Fog of the GM on a map without walls: same rule on the fogged cells.
    fogged = projected([at('token/alice', 2, 3)], fog={'enabled': False, 'revealed': [], 'hidden': [{'x': 10, 'y': 0, 'w': 10, 'h': 12}]})
    del fogged['vision']
    blast = perceived(plan(fireball('token/alice', []), CODEX), fogged)
    assert families(blast) == ['projectile', 'zone_burst'] and max(x for x, _ in covered(blast[1]['clip'])) == 9
    # Vision computation failed: nothing is seen, so nothing is shown (fail closed).
    assert perceived(plan(fireball('token/alice', ['token/alice']), CODEX), projected(tokens, lambda x, y: False)) == []


def points(cue):
    """Every position a cue gives the browser, in cells: its zone's origin and far end."""
    zone = cue['zone']
    size = (zone['size_feet'] or 0) / zone['feet_per_cell']
    d = zone['direction'] or {'x': 1, 'y': 0}
    norm = (d['x'] ** 2 + d['y'] ** 2) ** .5
    end = {'x': zone['origin']['x'] + d['x'] / norm * size, 'y': zone['origin']['y'] + d['y'] / norm * size}
    return [zone['origin']] + ([end] if zone['shape'] == 'line' else [])


def test_a_zone_seen_in_part_never_tells_where_its_unseen_part_lies():
    """Revue du lot 3 : la géométrie envoyée (origine, portée) ne sort jamais des cases vues ; une zone ancrée sur un
    lanceur non vu (ligne, cône, émanation) n'est pas montrée, comme la flèche d'un tireur caché."""
    left = lambda x, y: x < 10  # noqa: E731
    tokens = [at('token/alice', 2, 5)]
    bolt = {'kind': 'spell', 'ref': 'spell/lightning-bolt', 'shape': 'line', 'range': 'self', 'damage_types': ['lightning']}
    line = {'shape': 'line', 'size_feet': 100, 'width_feet': 5, 'direction': {'x': -1, 'y': 0}, 'feet_per_cell': 5}
    # The hidden orc's bolt, its cone, the hidden dragon's aura: nothing (their origin is where the caster stands).
    hidden = [{'type': 'zone_placed', 'source': 'token/orc', 'targets': [], 'element': bolt, **line, 'origin': {'x': 17.5, 'y': 5.5}},
              {'type': 'zone_placed', 'source': 'token/orc', 'targets': [], 'element': FIREBALL, **dict(line, shape='cone', size_feet=30),
               'origin': {'x': 12, 'y': 5}},
              {'type': 'zone_placed', 'source': 'token/dragon', 'targets': [], 'element': FIREBALL,
               **dict(line, shape='emanation', size_feet=10), 'origin': {'x': 4, 'y': 5}}]
    assert perceived(plan(hidden, CODEX), projected(tokens, lambda x, y: True)) == []
    # Alice's own bolt towards the wall, and her fireball centred behind it: drawn from the seen cells only.
    mine = [{'type': 'zone_placed', 'source': 'token/alice', 'targets': [], 'element': bolt, **line,
             'direction': {'x': 1, 'y': 0}, 'origin': {'x': 2.5, 'y': 5.5}},
            {'type': 'zone_placed', 'source': 'token/alice', 'targets': [], 'element': FIREBALL, **dict(ZONE, origin={'x': 12, 'y': 5})}]
    shown = perceived(plan(mine, CODEX), projected(tokens, left))
    assert families(shown) == ['ray', 'zone_burst'], shown
    for cue in shown:
        assert all(p['x'] <= 10 for p in points(cue)), cue['zone']
        assert max(x for x, _ in covered(cue['clip'])) == 9


@pytest.fixture
def board(live):
    live.app.state.rooms.sources = FxSources(FxRules())
    return live, scene(live)


def play(live, events, **extra):
    response = live.client.post(path(live, 'resolve'), headers=auth(live), json=operation(state(live)['version'])
                                | {'action': {'kind': 'fx_test', 'events': events}} | extra)
    assert response.status_code == 200, response.text
    return response.json()['resolution_id']


def next_fx(socket):
    """The next `fx.played` this screen receives."""
    return until(socket, 'fx.played')


SCREENS = (('alice', None), ('bob', None), ('gm', 'tv'), ('gm', None), ('bob', 'tv'))


def screens(live):
    """Alice, Bob, the TV (remote screen, GM account in TV view), the GM, and Bob's « Voir la carte » (TV view)."""
    return [live.client.websocket_connect(path(live), headers=auth(live, who), subprotocols=['rpg-table.v1'])
            for who, _ in SCREENS]


def connect(sockets):
    opened = [socket.__enter__() for socket in sockets]
    for socket, (_, view) in zip(opened, SCREENS):
        payload = {'after_seq': 0} | ({'view': view} if view else {})
        socket.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': payload})
        until(socket, 'state.snapshot')
    return opened


def close(sockets):
    for socket in sockets:
        socket.__exit__(None, None, None)


def test_each_screen_gets_only_what_its_characters_see(board):
    """§13 par rôle : joueur, écran à distance, MJ humain ; le filtrage est fait par le serveur."""
    live, ids = board
    raw = screens(live)
    alice, bob, tv, gm, bob_tv = connect(raw)
    try:
        blast = fireball(ids['orc'], [ids['goblin'], ids['lurker']], dropped=[ids['lurker']])
        for event in blast:
            if event['type'] == 'zone_placed':
                event['origin'] = {'x': 10, 'y': 8}
        play(live, blast)
        mine, his, wall, full, map_view = (next_fx(s) for s in (alice, bob, tv, gm, bob_tv))
    finally:
        close(raw)
    # The GM sees everything, unclipped.
    assert families(full['payload']['cues']) == ['projectile', 'zone_burst', 'impact', 'impact', 'death']
    assert 'clip' not in json.dumps(full)
    # Alice: no orc, no lurker; the blast on her side of the wall only.
    assert families(mine['payload']['cues']) == ['zone_burst', 'impact']
    assert ids['orc'] not in json.dumps(mine) and ids['lurker'] not in json.dumps(mine)
    assert {x for x, _ in covered(mine['payload']['cues'][0]['clip'])} == set(range(5, 10))
    # Bob: the orc throws, the lurker burns and dies; the goblin on the other side is never named.
    assert families(his['payload']['cues']) == ['projectile', 'zone_burst', 'impact', 'death']
    assert ids['goblin'] not in json.dumps(his)
    # Bob's public map view keeps his own character's eyes (MV-5): the TV view never adds what he does not see.
    assert map_view['payload'] == his['payload']
    assert {x for x, _ in covered(his['payload']['cues'][1]['clip'])} == set(range(10, 15))
    # The TV sees through the whole party: the whole blast and both victims, never the GM's dragon.
    assert families(wall['payload']['cues']) == ['projectile', 'zone_burst', 'impact', 'impact', 'death']
    assert 'clip' not in json.dumps(wall) and ids['dragon'] not in json.dumps(wall)


def test_a_gm_only_caster_never_shows_where_it_stands(board):
    """Revue du lot 3 : le dragon réservé au MJ lance une ligne et une émanation depuis une case qu'Alice et la télé
    voient ; aucun écran sauf le MJ ne reçoit d'effet qui partirait de sa case."""
    live, ids = board
    raw = screens(live)
    alice, bob, tv, gm, bob_tv = connect(raw)
    try:
        bolt = {'kind': 'spell', 'ref': 'spell/lightning-bolt', 'shape': 'line', 'range': 'self', 'damage_types': ['lightning']}
        zone = {'size_feet': 20, 'width_feet': 5, 'direction': {'x': 1, 'y': 0}, 'feet_per_cell': 5, 'origin': {'x': 6.5, 'y': 6.5}}
        hidden = play(live, [{'type': 'zone_placed', 'source': ids['dragon'], 'targets': [], 'element': bolt, 'shape': 'line', **zone},
                             {'type': 'zone_placed', 'source': ids['dragon'], 'targets': [], 'element': FIREBALL,
                              'shape': 'emanation', **dict(zone, size_feet=10)}])
        seen = play(live, [{'type': 'healing', 'source': hero, 'target': hero, 'total': 4, 'element': BOW}
                           for hero in (ids['alice'], ids['bob'])])
        for screen in (alice, bob, tv, bob_tv):
            assert next_fx(screen)['payload']['resolution_id'] == seen
        full = next_fx(gm)
        assert full['payload']['resolution_id'] == hidden and {'ray', 'zone_burst'} <= set(families(full['payload']['cues']))
    finally:
        close(raw)


def test_a_screen_left_with_nothing_never_receives_the_effect(board):
    """Le client ne reçoit jamais l'événement filtré : pas même un `fx.played` vide."""
    live, ids = board
    raw = screens(live)
    alice, bob, tv, gm, _ = connect(raw)
    try:
        hidden = play(live, arrow(ids['orc'], ids['lurker']))  # behind the wall for Alice
        seen = play(live, arrow(ids['goblin'], ids['alice']))
        assert next_fx(alice)['payload']['resolution_id'] == seen
        assert next_fx(bob)['payload']['resolution_id'] == hidden
        assert next_fx(gm)['payload']['resolution_id'] == hidden
    finally:
        close(raw)


def test_hidden_rolls_never_tell_their_result_on_any_screen(board):
    """EV-12 par rôle : un jet secret, ou une résolution secrète du MJ, ne produit aucun effet hors du MJ."""
    live, ids = board
    raw = screens(live)
    alice, bob, tv, gm, _ = connect(raw)
    try:
        # A secret roll of the GM (hidden-rolls): no effect for anyone, it resolves nothing.
        roll = {'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20+3', 'difficulty': 14,
                'label': 'Sauvegarde du gobelin', 'reason': 'GM_SECRET_SAVE', 'lang': 'fr'}
        assert live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=roll).status_code == 200
        # A save asked of Alice with a hidden difficulty: she rolls, nothing plays its success or failure.
        asked = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=requested(live))
        assert asked.status_code == 200, asked.text
        assert step(live, asked.json()['hidden_roll_id'], 'roll', who='alice').status_code == 200
        # The GM resolves in secret a critical hit and a miss: neither the hit, nor the critical, nor the miss shows.
        secret = play(live, arrow(ids['goblin'], ids['alice'], critical=True) + arrow(ids['goblin'], ids['bob'], hit=False),
                      visibility='gm')
        public = play(live, [{'type': 'healing', 'source': hero, 'target': hero, 'total': 4, 'element': BOW}
                             for hero in (ids['alice'], ids['bob'])])
        for screen, count in ((alice, 1), (bob, 1), (tv, 2)):
            event = next_fx(screen)
            assert event['payload']['resolution_id'] == public and families(event['payload']['cues']) == ['healing'] * count
        full = next_fx(gm)
        assert full['payload']['resolution_id'] == secret and full['visibility'] == 'gm'
        assert {'critical', 'miss'} <= set(families(full['payload']['cues']))
    finally:
        close(raw)
