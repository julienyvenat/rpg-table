"""Dessin et pointeur partagé, lot 2 (DP-8) : ni pointer ni dessiner sur une zone cachée.

Vrai hub. Le refus est côté serveur : une case dans le brouillard du MJ ou hors de la vision de l'auteur (murs) ferme le
pointage, le tracé en cours et le dessin fini, en entier, sans rien envoyer aux autres écrans. Le MJ n'est pas limité, et
le refus est le même qu'une case cachée soit vide ou occupée : il ne trahit rien."""
from uuid import uuid4

from tests.test_drawings import ask, command, draw, drain, points, table  # noqa: F401 (fixture)
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_state import body
from tests.test_vision_roles import scene
from tests.test_zones import socket, wait

FOG = {'enabled': True, 'revealed': [{'x': 0, 'y': 0, 'w': 10, 'h': 12}], 'hidden': [{'x': 3, 'y': 3, 'w': 2, 'h': 2}]}


def put(live, **changes):
    """The table's state (the `table` fixture already wrote version 1) with another fog or other tokens."""
    version = live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
    state = body(version)
    state['state'].update(changes)
    return state


def fogged(live):
    state = put(live, fog=FOG)
    assert live.client.put(path(live, 'state'), headers=auth(live), json=state).status_code == 200


def refused(event):
    assert event['type'] == 'error' and event['payload']['error']['code'] == 'hidden_area', event
    return event['payload']['error']


def test_a_pointer_in_the_fog_is_refused_and_nobody_learns_anything(table):
    live = table
    fogged(live)
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        for x, y in ((15.5, 3.5), (3.5, 3.5), (10, 3)):  # outside the revealed area, in a painted hidden area, on its border
            alice.send_json(command('pointer.show', x=x, y=y))
            refused(wait(alice, 'error'))
        assert [e for e in drain(gm) + drain(tv) + drain(bob)] == []
        alice.send_json(command('pointer.show', x=7.5, y=8.5))  # a revealed, clear cell
        for screen in (gm, tv, bob):
            assert wait(screen, 'pointer.shown')['payload']['x'] == 7.5


def test_a_stroke_or_a_drawing_with_one_hidden_point_is_refused_whole(table):
    live = table
    fogged(live)
    ident = str(uuid4())
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        alice.send_json(command('drawing.stroke', drawing_id=ident, shape='freehand', points=points((1, 1), (2, 1), (12, 1))))
        refused(wait(alice, 'error'))
        for shape, xy in (('freehand', ((1, 1), (2, 1), (12, 1))), ('arrow', ((6, 6), (15, 6))), ('circle', ((3.5, 3.5), (7, 3.5)))):
            refused(draw(alice, shape, *xy))
        assert drain(gm) + drain(tv) + drain(bob) == []
        assert draw(alice, 'arrow', (1, 1), (6, 6))['type'] == 'ack'  # the same kind of drawing, on a visible area
        assert draw(alice, 'line', (1, 2), (2, 2), ident=ident)['type'] == 'ack'
        for screen in (gm, tv, bob):
            assert [e['type'] for e in drain(screen)].count('drawing.created') == 2


def test_the_gm_is_not_limited_by_the_fog(table):
    live = table
    fogged(live)
    with socket(live, 'bob') as bob, socket(live, 'gm') as gm:
        gm.send_json(command('pointer.show', x=15.5, y=3.5))
        assert wait(bob, 'pointer.shown')['payload']['x'] == 15.5
        assert draw(gm, 'arrow', (3.5, 3.5), (15, 6))['type'] == 'ack'
        assert draw(gm, 'arrow', (3.5, 3.5), (15, 6), visibility='private')['type'] == 'ack'


def test_the_refusal_is_the_same_for_an_empty_and_an_occupied_hidden_cell(table):
    """Un jeton du MJ sous le brouillard : rien ne le distingue d'une case vide (même code, même message, même forme)."""
    live = table
    state = put(live, fog=FOG)
    state['state']['tokens'][1]['x'], state['state']['tokens'][1]['y'] = 15, 6  # the GM-only dragon, in the fog
    assert live.client.put(path(live, 'state'), headers=auth(live), json=state).status_code == 200
    with socket(live, 'alice') as alice:
        answers = []
        for x, y in ((15.5, 6.5), (15.5, 9.5)):
            alice.send_json(command('pointer.show', x=x, y=y))
            answers.append(refused(wait(alice, 'error')))
        answers.append(refused(draw(alice, 'line', (15.5, 6.5), (16, 6.5))))
        answers.append(refused(draw(alice, 'line', (15.5, 9.5), (16, 9.5))))
        assert answers[0] == answers[1] == answers[2] == answers[3]
        assert 'dragon' not in str(answers).lower()


def test_a_cell_out_of_the_authors_sight_behind_a_wall_is_refused(live):
    """Murs (MV-5) : Alice voit la moitié gauche, Bob la droite ; chacun ne pointe et ne dessine que dans la sienne.
    Le MJ, qui voit tout, n'est pas limité, et la télé ne dessine pas."""
    scene(live)
    with socket(live, 'gm') as gm, socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        alice.send_json(command('pointer.show', x=15.5, y=3.5))
        refused(wait(alice, 'error'))
        refused(draw(alice, 'arrow', (3, 3), (15, 3)))
        assert drain(gm) + drain(bob) == []
        alice.send_json(command('pointer.show', x=3.5, y=3.5))
        for screen in (gm, bob):
            assert wait(screen, 'pointer.shown')['payload']['x'] == 3.5
        assert draw(alice, 'arrow', (3, 3), (8, 3))['type'] == 'ack'
        bob.send_json(command('pointer.show', x=3.5, y=3.5))
        refused(wait(bob, 'error'))
        assert draw(bob, 'arrow', (14, 3), (18, 3))['type'] == 'ack'
        gm.send_json(command('pointer.show', x=3.5, y=3.5))
        assert wait(alice, 'pointer.shown')['payload']['x'] == 3.5
        assert draw(gm, 'arrow', (3, 3), (18, 3))['type'] == 'ack'
