"""Dessin et pointeur partagé, lot 1 : contrôle du MJ (DP-7, DP-9).

Vrai hub. Le MJ dessine en privé (rien ne quitte son écran) puis montre son dessin au groupe ; il efface tous les dessins
d'un geste ; il coupe et rouvre le dessin des joueurs pour la séance.
"""
import json
from uuid import uuid4

from tests.test_drawings import ask, command, draw, drain, listed, points, snapshot, table  # noqa: F401 (fixture)
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_zones import socket, wait


def setting(live, enabled, who='gm'):
    version = live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
    return live.client.patch(path(live, 'player-drawing'), headers=auth(live, who),
                             json={'operation_id': str(uuid4()), 'expected_version': version, 'enabled': enabled})


def changed(ws):
    """The state a screen receives after the setting changed (the resume replays the earlier ones first)."""
    for _ in range(50):
        event = wait(ws, 'state.updated')
        if (event['payload'].get('change') or {}).get('type') == 'player_drawing.set':
            return event['payload']['state']
    raise AssertionError('No change')


def test_private_drawing_reaches_nobody_else_until_the_gm_shows_it(table):
    """DP-7 : ni un joueur ni la télé ne reçoivent un dessin privé (tracé, dessin fini, épinglé, état initial, REST) ;
    « montrer » le donne à tous, éphémère pour 8 s de plus ou épinglé."""
    live = table
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'bob') as bob:
        gm.send_json(command('drawing.stroke', drawing_id=str(uuid4()), shape='freehand', points=points((1, 1), (2, 2)), visibility='private'))
        sketch = draw(gm, 'arrow', (2, 3), (6, 3), visibility='private')['payload']
        plan = draw(gm, 'circle', (4, 4), (6, 4), visibility='private', pinned=True)['payload']
        assert drain(bob) == drain(tv) == []
        assert listed(live, 'bob') == listed(live, 'gm', '?view=tv') == []
        assert snapshot(live, 'bob')['drawings'] == snapshot(live, 'gm', 'tv')['drawings'] == []
        assert live.gm.id not in json.dumps(snapshot(live, 'bob')['drawings'])
        drain(gm)

        shown = ask(gm, 'drawing.show', drawing_id=sketch['drawing_id'])
        assert shown['type'] == 'ack', shown
        assert shown['payload'] == sketch | {'visibility': 'shared', 'expires_in_ms': 8000}
        for screen in (bob, tv):  # the GM's own screen read it on the way to the ack
            assert [(e['type'], e['payload']) for e in drain(screen)] == [('drawing.created', shown['payload'])]
        # Once shown, the group may pin it.
        assert ask(bob, 'drawing.pin', drawing_id=sketch['drawing_id'])['type'] == 'ack'

        shown = ask(gm, 'drawing.show', drawing_id=plan['drawing_id'])['payload']
        assert shown == plan | {'visibility': 'shared'}
        assert [(e['type'], e['payload']) for e in drain(tv) if e['type'] == 'drawing.pinned'][-1] == ('drawing.pinned', shown)
    assert [d['drawing_id'] for d in listed(live, 'bob')] == [plan['drawing_id'], sketch['drawing_id']]
    assert snapshot(live, 'gm', 'tv')['drawings'][0] == shown


def test_only_the_gm_shows_their_own_private_drawing(table):
    live = table
    with socket(live, 'gm') as gm, socket(live, 'alice') as alice:
        mine = draw(alice, 'arrow')['payload']['drawing_id']
        secret = draw(gm, 'line', visibility='private')['payload']['drawing_id']
        assert ask(alice, 'drawing.show', drawing_id=secret)['payload']['error']['code'] == 'forbidden'
        assert ask(alice, 'drawing.show', drawing_id=mine)['payload']['error']['code'] == 'forbidden'
        # Already shared, or unknown: nothing to show.
        assert ask(gm, 'drawing.show', drawing_id=mine)['payload']['error']['code'] == 'drawing_not_found'
        assert ask(gm, 'drawing.show', drawing_id=str(uuid4()))['payload']['error']['code'] == 'drawing_not_found'


def test_gm_clears_every_drawing_in_one_gesture(table):
    """DP-9 : « tout effacer » retire tous les dessins (éphémères, épinglés, privés, de tous les auteurs) de chaque écran."""
    live = table
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'alice') as alice:
        draw(alice, 'arrow', pinned=True)
        ephemeral = draw(alice, 'line')['payload']['drawing_id']
        draw(gm, 'circle', (4, 4), (6, 4), visibility='private', pinned=True)
        assert ask(alice, 'drawing.clear')['payload']['error']['code'] == 'forbidden'
        assert ask(tv, 'drawing.clear')['payload']['error']['code'] == 'forbidden'
        for screen in (gm, tv, alice):
            drain(screen)
        assert ask(gm, 'drawing.clear')['type'] == 'ack'
        for screen in (tv, alice):
            assert [e['type'] for e in drain(screen)] == ['drawings.cleared']
        assert ask(alice, 'drawing.pin', drawing_id=ephemeral)['payload']['error']['code'] == 'drawing_not_found'
    assert listed(live, 'gm') == listed(live, 'alice') == snapshot(live, 'gm')['drawings'] == []


def test_gm_switches_player_drawing_off_and_on_for_the_session(table):
    """DP-9 : coupé, le serveur refuse pointage et dessin d'un joueur, le MJ dessine toujours ; rouvert, les joueurs
    dessinent de nouveau. Le réglage est dans l'état que reçoit chaque écran (l'outil y est grisé)."""
    live = table
    assert setting(live, False, 'alice').status_code == 403
    with socket(live, 'gm') as gm, socket(live, 'alice') as alice:
        response = setting(live, False)
        assert response.status_code == 200, response.text
        assert changed(alice)['player_drawing'] is False
        assert snapshot(live, 'alice')['player_drawing'] is False
        assert draw(alice, 'arrow')['payload']['error']['code'] == 'drawing_disabled'
        alice.send_json(command('drawing.stroke', drawing_id=str(uuid4()), shape='line', points=points((1, 1), (2, 2))))
        assert wait(alice, 'error')['payload']['error']['code'] == 'drawing_disabled'
        alice.send_json(command('pointer.show', x=1, y=1))
        assert wait(alice, 'error')['payload']['error']['code'] == 'drawing_disabled'
        assert draw(gm, 'arrow')['type'] == 'ack'
        gm.send_json(command('pointer.show', x=1, y=1))
        assert wait(alice, 'pointer.shown')['payload']['author_sub'] == live.gm.id

        assert setting(live, True).status_code == 200
        assert changed(alice)['player_drawing'] is True
        assert draw(alice, 'arrow')['type'] == 'ack'
