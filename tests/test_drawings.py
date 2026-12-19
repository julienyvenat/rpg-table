"""Dessin et pointeur partagé, lot 0 : pointeur animé, tracé en direct, couleur par joueur, éphémères et épinglés.

Vrai hub. Le pointage et le tracé en cours passent par le même chemin que les gabarits de zone (`zone.preview`) : relayés
tels quels, jamais acquittés ni enregistrés. Un dessin terminé est éphémère (8 s chez chacun) ou épinglé (gardé par la
table jusqu'à la fin de la séance, relu à la reconnexion).
"""
import json
from time import perf_counter
from uuid import uuid4

import pytest

from rpg_table import drawings as module
from tests.test_rooms import auth, live, path, until  # noqa: F401 (fixture)
from tests.test_state import body
from tests.test_zones import socket, wait


@pytest.fixture
def table(live):
    assert live.client.put(path(live, 'state'), headers=auth(live), json=body()).status_code == 200
    return live


def command(kind, **payload):
    return {'v': 1, 'type': kind, 'request_id': str(uuid4()), 'payload': payload}


def points(*xy):
    return [{'x': x, 'y': y} for x, y in xy]


def draw(ws, shape='arrow', *xy, ident=None, **extra):
    """A finished drawing sent by one screen; the table's answer (ack or error)."""
    sent = command('drawing.create', drawing_id=ident or str(uuid4()), shape=shape, points=points(*(xy or ((2, 3), (6, 3)))), **extra)
    ws.send_json(sent)
    for _ in range(50):
        event = ws.receive_json()
        if event.get('request_id') == sent['request_id']:
            return event
    raise AssertionError('No answer')


def ask(ws, kind, **payload):
    sent = command(kind, **payload)
    ws.send_json(sent)
    for _ in range(50):
        event = ws.receive_json()
        if event.get('request_id') == sent['request_id']:
            return event
    raise AssertionError('No answer')


def drain(ws):
    """Every drawing or pointer event up to the pong of a ping: what this screen received meanwhile."""
    ws.send_json(command('ping'))
    seen = []
    while (event := ws.receive_json())['type'] != 'pong':
        seen.append(event)
    return [e for e in seen if e['type'].startswith(('drawing', 'pointer'))]


def colour(live, who):
    """DP-3: the colour the table gave this participant on arrival."""
    return live.app.state.drawings.color(live.session_id, who.id)


def listed(live, who='gm', view=''):
    response = live.client.get(path(live, 'drawings') + view, headers=auth(live, who))
    assert response.status_code == 200, response.text
    return response.json()['items']


def snapshot(live, who, view='default'):
    """What a screen reads when it (re)connects."""
    with live.client.websocket_connect(path(live), headers=auth(live, who), subprotocols=['rpg-table.v1']) as ws:
        ws.send_json(command('resume', after_seq=0, view=view))
        return until(ws, 'state.snapshot')['payload']


def test_pointer_reaches_every_screen_in_under_150_ms_and_is_never_kept(table):
    """DP-1 : on touche la carte, un signal apparaît chez tout le monde (télé et téléphones), en moins de 150 ms."""
    live = table
    before = live.client.get(path(live, 'events'), headers=auth(live)).json()
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        # A first touch opens the fast path (membership checked, then reused 2 s, as for the zone templates).
        alice.send_json(command('pointer.show', x=1, y=1))
        for screen in (gm, tv, bob, alice):
            wait(screen, 'pointer.shown')
        delays = []
        for step in range(5):
            started = perf_counter()
            alice.send_json(command('pointer.show', x=4.5, y=step + .5))
            event = wait(bob, 'pointer.shown')
            delays.append(perf_counter() - started)
            assert event['payload']['y'] == step + .5
        assert max(delays) < .15, delays
        for screen in (gm, tv):
            event = wait(screen, 'pointer.shown')
            assert event['payload'] == {'author_sub': live.alice.id, 'color': colour(live, live.alice), 'x': 4.5, 'y': .5}
            assert 'seq' not in event and 'transient' not in event
        assert [e['type'] for e in drain(alice)].count('pointer.shown') == 5  # the author sees it too, never an ack
    assert live.client.get(path(live, 'events'), headers=auth(live)).json() == before


def test_live_stroke_is_relayed_in_the_author_colour_and_finished_arrow_too(table):
    """DP-2, DP-3, DP-6 : le tracé en cours et la flèche finie apparaissent chez tous, dans la couleur du joueur."""
    live = table
    ident = str(uuid4())
    with socket(live, 'gm', view='tv') as tv, socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        for step in range(20):  # a 20-frame stroke: its own rate bucket, frames merged, the last one always arrives
            alice.send_json(command('drawing.stroke', drawing_id=ident, shape='freehand',
                                    points=points(*[(1 + i / 10, 2) for i in range(step + 1)])))
        frames = [wait(tv, 'drawing.stroke')]
        while len(frames[-1]['payload']['points']) != 20:
            frames.append(wait(tv, 'drawing.stroke'))
        assert all(f['payload']['author_sub'] == live.alice.id and f['payload']['color'] == colour(live, live.alice) for f in frames)
        answer = draw(alice, 'arrow', (2, 3), (6, 3), ident=ident)
        assert answer['type'] == 'ack', answer
        drawing = answer['payload']
        assert drawing | {'created_at': None} == {
            'drawing_id': ident, 'session_id': live.session_id, 'author_sub': live.alice.id, 'color': colour(live, live.alice),
            'shape': 'arrow', 'points': points((2, 3), (6, 3)), 'pinned': False, 'visibility': 'shared',
            'expires_in_ms': 8000, 'created_at': None}
        for screen in (tv, bob):
            assert [e['payload'] for e in drain(screen) if e['type'] == 'drawing.created'] == [drawing]
        # DP-3: another player gets another colour, and each keeps theirs for the whole game.
        assert len({colour(live, live.alice), colour(live, live.bob), colour(live, live.gm)}) == 3
        assert {colour(live, live.alice), colour(live, live.bob)} <= set(module.PALETTE)
        assert draw(bob, 'circle', (5, 5), (6, 6))['payload']['color'] == colour(live, live.bob)
        assert draw(alice, 'line', (1, 1), (2, 2))['payload']['color'] == colour(live, live.alice)
    # Ephemeral: nothing kept for a screen that connects later.
    assert listed(live) == [] and snapshot(live, 'bob')['drawings'] == []


def test_pinned_drawing_is_kept_until_the_end_of_the_game_and_read_again_on_reconnection(table, monkeypatch):
    """DP-4 : éphémère par défaut ; épinglé (par son auteur ou par le groupe), il reste et revient à la reconnexion."""
    live = table
    ident = str(uuid4())
    with socket(live, 'gm', view='tv') as tv, socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        drawing = draw(alice, 'arrow', (2, 3), (6, 3), ident=ident)['payload']
        drain(tv)
        pinned = ask(bob, 'drawing.pin', drawing_id=ident)  # the group validates the plan: bob pins alice's arrow
        assert pinned['type'] == 'ack', pinned
        expected = {k: v for k, v in drawing.items() if k != 'expires_in_ms'} | {'pinned': True}
        assert pinned['payload'] == expected
        assert [e['payload'] for e in drain(tv) if e['type'] == 'drawing.pinned'] == [expected]
        direct = draw(alice, 'circle', (8, 8), (9, 8), pinned=True)['payload']
        assert direct['pinned'] is True and 'expires_in_ms' not in direct
        # An ephemeral drawing can no longer be pinned once it left the screens.
        monkeypatch.setattr(module, 'EPHEMERAL_SECONDS', 0)
        late = draw(alice, 'line', (1, 1), (3, 1))['payload']
        assert ask(bob, 'drawing.pin', drawing_id=late['drawing_id'])['payload']['error']['code'] == 'drawing_not_found'
    for who in ('alice', 'bob', 'gm'):
        assert snapshot(live, who)['drawings'] == [expected, direct]
        assert listed(live, who) == [expected, direct]
    assert snapshot(live, 'gm', view='tv')['drawings'] == [expected, direct]


def test_a_drawing_stays_with_the_participant_who_started_it(table):
    """Comme un gabarit de zone : un autre ne reprend pas un tracé en cours, ni n'en vole l'identifiant."""
    live = table
    ident = str(uuid4())
    with socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        alice.send_json(command('drawing.stroke', drawing_id=ident, shape='arrow', points=points((2, 3), (4, 3))))
        assert wait(bob, 'drawing.stroke')['payload']['author_sub'] == live.alice.id
        bob.send_json(command('drawing.stroke', drawing_id=ident, shape='arrow', points=points((9, 9), (1, 1))))
        assert wait(bob, 'error')['payload']['error']['code'] == 'forbidden'
        assert draw(bob, 'arrow', ident=ident)['payload']['error']['code'] == 'forbidden'
        assert draw(alice, 'arrow', (2, 3), (6, 3), ident=ident)['payload']['author_sub'] == live.alice.id


def test_only_its_author_or_the_gm_removes_a_pinned_drawing(table):
    live = table
    with socket(live, 'gm') as gm, socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        first = draw(alice, 'arrow', pinned=True)['payload']['drawing_id']
        second = draw(alice, 'line', pinned=True)['payload']['drawing_id']
        assert ask(bob, 'drawing.delete', drawing_id=first)['payload']['error']['code'] == 'forbidden'
        assert ask(alice, 'drawing.delete', drawing_id=first)['type'] == 'ack'
        assert ask(gm, 'drawing.delete', drawing_id=second)['type'] == 'ack'
        assert [e['payload'] for e in drain(bob) if e['type'] == 'drawing.deleted'] == [{'drawing_id': first}, {'drawing_id': second}]
    assert listed(live) == []


def test_bounds_shapes_and_tv_are_refused(table):
    """Bornes du contrat : points sur la carte, nombre de points par forme ; la télé et les étrangers ne dessinent pas."""
    live = table
    with socket(live, 'alice') as alice, socket(live, 'gm', view='tv') as tv:
        for shape, xy in (('arrow', ((2, 3), (25, 3))), ('arrow', ((2, 3),)), ('line', ((1, 1), (2, 2), (3, 3))),
                          ('circle', ((1, 1),)), ('freehand', tuple((i % 20, 1) for i in range(module.MAX_POINTS + 1))),
                          ('text', ((1, 1), (2, 2)))):
            answer = draw(alice, shape, *xy)
            assert answer['type'] == 'error' and answer['payload']['error']['code'] in ('validation_error', 'bad_request'), (shape, answer)
        alice.send_json(command('pointer.show', x=-1, y=2))
        assert wait(alice, 'error')['payload']['error']['code'] == 'validation_error'
        assert draw(tv, 'arrow')['payload']['error']['code'] == 'forbidden'
        tv.send_json(command('pointer.show', x=1, y=1))
        assert wait(tv, 'error')['payload']['error']['code'] == 'forbidden'
    assert live.client.get(path(live, 'drawings'), headers=auth(live, 'outsider')).status_code in (403, 404)


def test_a_private_drawing_never_leaves_the_gm_screen(table):
    """Champ privé/partagé (contrat du lot 0, DP-7) : un dessin privé du MJ ne va ni aux joueurs, ni à la télé, ni à un
    autre écran que le sien ; un joueur ne dessine pas en privé. Tests par rôle, REST et WebSocket."""
    live = table
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'bob') as bob:
        assert draw(bob, 'arrow', visibility='private')['payload']['error']['code'] == 'forbidden'
        secret = draw(gm, 'circle', (4, 4), (6, 4), visibility='private', pinned=True)['payload']
        gm.send_json(command('drawing.stroke', drawing_id=str(uuid4()), shape='line', points=points((1, 1), (2, 2)), visibility='private'))
        gm.send_json(command('pointer.show', x=1, y=1))
        assert secret['visibility'] == 'private' and secret['author_sub'] == live.gm.id
        assert [e['type'] for e in drain(bob)] == [e['type'] for e in drain(tv)] == ['pointer.shown']
        assert {e['type'] for e in drain(gm)} >= {'drawing.stroke', 'pointer.shown'}
        assert ask(bob, 'drawing.pin', drawing_id=secret['drawing_id'])['payload']['error']['code'] == 'drawing_not_found'
        assert ask(bob, 'drawing.delete', drawing_id=secret['drawing_id'])['payload']['error']['code'] == 'drawing_not_found'
    assert listed(live, 'bob') == listed(live, 'gm', '?view=tv') == [] and snapshot(live, 'bob')['drawings'] == []
    assert listed(live, 'gm') == [secret] and snapshot(live, 'gm')['drawings'] == [secret]
    assert 'GM_SECRET' not in json.dumps(listed(live, 'gm'))


def test_session_setting_switches_player_drawing_off(table):
    """Réglage de séance (contrat du lot 0, DP-9) : dessin des joueurs coupé, ils ne pointent ni ne dessinent ; le MJ si."""
    live = table
    state = live.client.get(path(live, 'state'), headers=auth(live)).json()
    assert state['player_drawing'] is True
    off = body(state['version'])
    off['state']['player_drawing'] = False
    assert live.client.put(path(live, 'state'), headers=auth(live), json=off).status_code == 200
    with socket(live, 'gm') as gm, socket(live, 'alice') as alice:
        assert draw(alice, 'arrow')['payload']['error']['code'] == 'drawing_disabled'
        alice.send_json(command('pointer.show', x=1, y=1))
        assert wait(alice, 'error')['payload']['error']['code'] == 'drawing_disabled'
        assert draw(gm, 'arrow')['type'] == 'ack'


def test_drawings_leave_with_the_map_and_with_the_game(table):
    """Hors v1 : aucun dessin conservé d'une séance à l'autre. La fin de la partie les efface tous (et l'on ne dessine
    plus) ; une autre carte efface ceux de l'ancienne."""
    live = table
    with socket(live, 'gm', view='tv') as tv, socket(live, 'alice') as alice:
        draw(alice, 'arrow', pinned=True)
        ephemeral = draw(alice, 'line')['payload']['drawing_id']
        drain(tv)
        state = live.client.get(path(live, 'state'), headers=auth(live)).json()
        moved = live.client.patch(path(live, 'map'), headers=auth(live), json={
            'operation_id': str(uuid4()), 'expected_version': state['version'], 'map': state['map'] | {'width': 30}})
        assert moved.status_code == 200, moved.text
        assert [e['type'] for e in drain(tv)] == ['drawings.cleared']
        assert listed(live) == []
        assert ask(alice, 'drawing.pin', drawing_id=ephemeral)['payload']['error']['code'] == 'drawing_not_found'
        draw(alice, 'line', pinned=True)
        drain(tv)
        version = live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
        ended = live.client.post(path(live, 'end'), headers=auth(live), json={'operation_id': str(uuid4()), 'expected_version': version})
        assert ended.status_code == 200, ended.text
        assert [e['type'] for e in drain(tv)] == ['drawings.cleared']
        assert draw(alice, 'arrow')['payload']['error']['code'] == 'session_ended'
        alice.send_json(command('pointer.show', x=1, y=1))
        assert wait(alice, 'error')['payload']['error']['code'] == 'session_ended'
    assert listed(live) == []


def test_palette_is_readable_and_distinct_from_the_charte_meaning_colours():
    """Règle commune : couleurs lisibles sur le fond de la carte et distinctes des couleurs de sens de la charte."""
    import itertools
    import math
    from pathlib import Path
    from tests.test_charte import contrast, tokens

    def lab(color):
        def linear(c):
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        r, g, b = (linear(int(color[i:i + 2], 16) / 255) for i in (1, 3, 5))
        xyz = ((r * .4124 + g * .3576 + b * .1805) / .95047, r * .2126 + g * .7152 + b * .0722, (r * .0193 + g * .1192 + b * .9505) / 1.08883)
        f = [v ** (1 / 3) if v > .008856 else 7.787 * v + 16 / 116 for v in xyz]
        return 116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])

    charte = tokens((Path(__file__).resolve().parents[1] / 'frontend' / 'src' / 'charte.css').read_text())
    meaning = [charte[f'--da-{name}'] for name in ('gold', 'danger', 'move', 'bonus', 'reaction', 'private')]
    assert len(set(module.PALETTE)) == len(module.PALETTE) == 8
    for color in module.PALETTE:
        assert contrast(color, charte['--da-bg']) >= 3, color
        assert min(math.dist(lab(color), lab(other)) for other in meaning) >= 20, color
    for a, b in itertools.combinations(module.PALETTE, 2):
        assert math.dist(lab(a), lab(b)) >= 20, (a, b)


def test_a_paired_tv_shows_the_group_and_never_draws(table):
    """DP-6 avec une vraie télé appairée (`token_use: tv`) : pointeurs et dessins du groupe, jamais un dessin privé du MJ ;
    elle ne pointe ni ne dessine."""
    from tests.test_tv_pairing import Tv, attach
    live = table
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    tv.open()
    with tv.ws() as screen, socket(live, 'gm') as gm, socket(live, 'alice') as alice:
        screen.send_json(command('resume', after_seq=0))
        assert 'drawing_color' not in until(screen, 'session.ready')['payload']
        until(screen, 'state.snapshot')
        draw(gm, 'circle', (4, 4), (6, 4), visibility='private', pinned=True)
        shared = draw(alice, 'arrow', pinned=True)['payload']
        alice.send_json(command('pointer.show', x=2, y=2))
        assert [e['type'] for e in drain(screen)] == ['drawing.pinned', 'pointer.shown']
        screen.send_json(command('pointer.show', x=1, y=1))
        assert wait(screen, 'error')['payload']['error']['code'] == 'forbidden'
    assert tv.get('drawings').json()['items'] == [shared]


def test_private_drawing_events_reach_only_their_author():
    """DP-7 (projection, sans hub) : un événement de dessin privé ne va qu'aux écrans de son auteur ; ni un autre MJ, ni
    un joueur, ni la télé (sans sujet). Le marqueur interne ne quitte jamais la table."""
    from rpg_table.state import project_event
    payload = {'drawing_id': str(uuid4()), 'author_sub': 'user/gm-a', 'visibility': 'private'}
    event = module.Drawings.event('drawing.stroke', payload, transient=True)
    assert event['private_to'] == 'user/gm-a'
    mine = project_event(event, 'gm', 'user/gm-a')
    assert mine == {'v': 1, 'type': 'drawing.stroke', 'payload': payload}
    assert project_event(event, 'gm', 'user/gm-b') is None
    assert project_event(event, 'player', 'user/alice') is None
    assert project_event(event, 'player', None) is None
    shared = module.Drawings.event('drawing.created', payload | {'visibility': 'shared'})
    assert project_event(shared, 'player', None)['payload']['visibility'] == 'shared'
    assert 'private_to' not in shared
    pointer = {'v': 1, 'type': 'pointer.shown', 'transient': True, 'payload': {'author_sub': 'user/alice', 'x': 1.0, 'y': 2.0}}
    assert project_event(pointer, 'player', None) == {'v': 1, 'type': 'pointer.shown', 'payload': pointer['payload']}


def test_shapes_and_bounds_of_the_contract():
    """Bornes du contrat, sans hub : formes, nombre de points, positions."""
    import pytest as _pytest
    from pydantic import ValidationError
    ident = str(uuid4())
    for shape, n in (('arrow', 2), ('line', 2), ('circle', 2), ('freehand', 2), ('freehand', module.MAX_POINTS)):
        module.Create.model_validate({'drawing_id': ident, 'shape': shape, 'points': points(*[(1, 1)] * n)})
    for shape, n in (('arrow', 3), ('arrow', 1), ('circle', 3), ('freehand', 1), ('freehand', module.MAX_POINTS + 1), ('text', 2)):
        with _pytest.raises(ValidationError):
            module.Create.model_validate({'drawing_id': ident, 'shape': shape, 'points': points(*[(1, 1)] * n)})
    module.Stroke.model_validate({'drawing_id': ident, 'shape': 'freehand', 'points': points((1, 1))})
    with _pytest.raises(ValidationError):
        module.Pointer.model_validate({'x': -1, 'y': 1})
    with _pytest.raises(ValidationError):
        module.Create.model_validate({'drawing_id': ident, 'shape': 'line', 'points': points((1, 1), (2, 2)), 'visibility': 'gm'})
