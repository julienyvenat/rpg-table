"""Écran salle, lot 3 : la télé ne montre que ce que le groupe voit (ES-9, MV-8) ; vrai hub, vraie télé par cookie.

Tests par rôle sur une télé appairée, à l'état initial puis pendant le jeu : ni le brouillard que le MJ voit à travers,
ni un jeton caché, ni un jet caché, ni un document non montré, ni les notes, messages et dessins privés du MJ, en
WebSocket comme en REST ; un zoom du MJ sur une zone que le groupe ne voit pas n'y fait rien apparaître ; deux écrans
reçoivent le même contenu.
"""
import json
from uuid import uuid4

import pytest

from tests.test_battlemap import operation
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import command
from tests.test_tv_pairing import Tv, attach
from tests.test_tv_screen import connected, pilot, screen, shown, version  # noqa: F401 (fixture)
from tests.test_vision_roles import character, token

SECRETS = ('GM_DRAGON', 'FOGGED_GOBLIN', 'VAULT_OGRE', 'GM_SECRET')


def leaks(value, *extra):
    """Every secret marker (or hidden id) found in what a screen received."""
    text = json.dumps(value)
    return [secret for secret in SECRETS + extra if secret in text]


def received(socket, marker):
    """Everything this socket received up to the public chat line `marker`, which closes the sequence."""
    seen = []
    for _ in range(200):
        event = socket.receive_json()
        seen.append(event)
        if event['type'] == 'chat.message' and event['payload'].get('text') == marker:
            return seen
    raise AssertionError('No ' + marker)


def say(live, text, who='gm', to=None):
    body = {'operation_id': str(uuid4()), 'text': text} | ({'to': to} if to else {})
    response = live.client.post(path(live, 'chat'), headers=auth(live, who), json=body)
    assert response.status_code == 200, response.text


def fogged_scene(live):
    """Carte sans murs : Alice à gauche, un gobelin public sous le brouillard du MJ à droite, un dragon caché, un indice
    caché, des notes du MJ."""
    tokens = {
        'alice': token(character(live, 'alice'), 'ALICE_HERO', 2, 3),
        'goblin': token('codex:npc/goblin', 'FOGGED_GOBLIN', 15, 8, identified=True),
        'dragon': token('codex:monster/dragon', 'GM_DRAGON', 6, 6, visibility='gm'),
    }
    clue = {'id': 'element/' + str(uuid4()), 'kind': 'clue', 'label': {'en': 'GM_SECRET_CLUE'}, 'x': 4, 'y': 4, 'visibility': 'gm'}
    # Brouillard posé avec la carte : l'historique relu par la télé ne garde aucun état où le gobelin était à découvert.
    state = {'map': {'width': 20, 'height': 12}, 'tokens': list(tokens.values()), 'phase': 'narrative', 'elements': [clue],
             'fog': [{'x': 10, 'y': 0, 'w': 10, 'h': 12}]}
    response = live.client.put(path(live, 'state'), headers=auth(live), json=operation(version(live)) | {'state': state})
    assert response.status_code == 200, response.text
    notes = live.client.patch(path(live, 'notes'), headers=auth(live), json=operation(version(live)) | {
        'notes': {'scenario': 'GM_SECRET_NOTES', 'next_step': 'GM_SECRET_STEP', 'goal': 'GM_SECRET_GOAL'}})
    assert notes.status_code == 200, notes.text
    return {key: value['id'] for key, value in tokens.items()}


def move(live, ident, x, y):
    response = live.client.post(path(live, 'tokens/' + ident[6:] + '/move'), headers=auth(live),
                                json=operation(version(live)) | {'x': x, 'y': y})
    assert response.status_code == 200, response.text


def test_the_screen_never_gets_what_the_gm_alone_sees(screen):
    """ES-9 : état initial puis événements. Le MJ voit à travers son brouillard, ses jetons et indices cachés, ses notes ;
    il lance des jets cachés, chuchote, dessine en privé, garde une lettre sans la montrer : rien de tout cela n'atteint
    la télé, seulement l'indicateur « le MJ lance les dés »."""
    live, tv, public, letter = screen
    ids = fogged_scene(live)
    sketch = str(uuid4())  # dessin privé du MJ
    hidden = (ids['goblin'], ids['dragon'], letter, sketch)
    gm_view = live.client.get(path(live, 'state'), headers=auth(live)).json()
    assert {'GM_DRAGON', 'FOGGED_GOBLIN', 'GM_SECRET_CLUE', 'GM_SECRET_NOTES'} <= set(leaks(gm_view, 'GM_SECRET_CLUE', 'GM_SECRET_NOTES'))
    socket, first = connected(tv)
    try:
        assert leaks(first, *hidden) == []
        assert {t['name']['en'] for t in first['tokens']} == {'ALICE_HERO'}
        assert 'notes' not in first and first['fog']['hidden'] == [{'x': 10, 'y': 0, 'w': 10, 'h': 12}]
        with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
            resume(gm)
            gm.send_json(command('drawing.create', {'drawing_id': sketch, 'shape': 'circle', 'visibility': 'private',
                                 'pinned': True, 'points': [{'x': 15, 'y': 8}, {'x': 17, 'y': 8}]}))
            assert until(gm, 'ack')
        secret_roll = {'operation_id': str(uuid4()), 'expression': '1d20+5', 'reason': 'GM_SECRET_ROLL', 'visibility': 'gm'}
        assert live.client.post(path(live, 'rolls'), headers=auth(live), json=secret_roll).status_code == 200
        hidden_roll = {'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20+3', 'difficulty': 14,
                       'label': 'Discrétion', 'reason': 'GM_SECRET_AMBUSH', 'lang': 'fr'}
        response = live.client.post(path(live, 'hidden-rolls'), headers=auth(live), json=hidden_roll)
        assert response.status_code == 200, response.text
        say(live, 'GM_SECRET_WHISPER', to='gm')
        move(live, ids['dragon'], 7, 7)
        move(live, ids['goblin'], 16, 9)
        notes = live.client.patch(path(live, 'notes'), headers=auth(live),
                                  json=operation(version(live)) | {'notes': {'scenario': 'GM_SECRET_TWIST'}})
        assert notes.status_code == 200, notes.text
        assert pilot(live, mode='follow', zoom={'x': .8, 'y': .7, 'scale': 3}).status_code == 200  # sur le gobelin caché
        say(live, 'PUBLIC_END')
        seen = received(socket, 'PUBLIC_END')
    finally:
        socket.__exit__(None, None, None)
    assert leaks(seen, *hidden) == []
    assert 'gm.rolling' in {event['type'] for event in seen}
    last = [event for event in seen if event['type'] == 'state.updated'][-1]['payload']['state']
    assert last['screen']['zoom'] == {'x': .8, 'y': .7, 'scale': 3}
    assert {t['name']['en'] for t in last['tokens']} == {'ALICE_HERO'}
    # Une télé qui se reconnecte relit l'historique : il ne contient rien de plus.
    socket, again = connected(tv)
    try:
        say(live, 'PUBLIC_AGAIN')
        replayed = received(socket, 'PUBLIC_AGAIN')
    finally:
        socket.__exit__(None, None, None)
    assert leaks([again, replayed], *hidden) == []
    # Les lectures REST de la télé, une à une : aucune n'en dit plus que le WebSocket (`party` lit les fiches, absentes
    # du faux service de ce test).
    reads = {'state': 200, 'events': 200, 'chat': 200, 'rolls': 200, 'hidden-rolls?view=tv': 200, 'drawings?view=tv': 200,
             'media?view=tv': 200, 'measures?view=tv': 200, 'zones': 200, 'walls': 403, 'vision/party': 403,
             'private-messages': 403, 'notebook': 403, 'presentation': 403, 'recap': 404, f'media/{letter}/file?view=tv': 404}
    for suffix, status in reads.items():
        response = tv.get(suffix)
        assert response.status_code == status, (suffix, response.status_code)
        assert leaks(response.text, *hidden) == [], suffix
    # Le MJ, lui, retrouve tout : les marqueurs cherchés existent bien.
    gm_reads = ''.join(live.client.get(path(live, suffix), headers=auth(live)).text for suffix in ('events', 'drawings', 'hidden-rolls'))
    assert {'GM_SECRET_ROLL', 'GM_SECRET_AMBUSH', 'GM_SECRET_WHISPER', 'GM_SECRET_TWIST'} <= set(
        leaks(gm_reads, 'GM_SECRET_ROLL', 'GM_SECRET_AMBUSH', 'GM_SECRET_WHISPER', 'GM_SECRET_TWIST')) and sketch in gm_reads


def vault_scene(live):
    """Carte murée : Alice et Bob à gauche ; une salle fermée à droite (mur plein et porte secrète) où un ogre public
    attend ; personne du groupe ne la voit."""
    tokens = {
        'alice': token(character(live, 'alice'), 'ALICE_HERO', 2, 3),
        'bob': token(character(live, 'bob'), 'BOB_HERO', 4, 8),
        'ogre': token('codex:npc/ogre', 'VAULT_OGRE', 18, 6, identified=True),
    }
    state = {'map': {'width': 20, 'height': 12}, 'tokens': list(tokens.values()), 'phase': 'narrative'}
    response = live.client.put(path(live, 'state'), headers=auth(live), json=operation(version(live)) | {'state': state})
    assert response.status_code == 200, response.text
    walls = [{'id': 'vault-north', 'kind': 'wall', 'c': [.75, 0, .75, 5 / 12]},
             {'id': 'gm-secret-door', 'kind': 'door', 'c': [.75, 5 / 12, .75, 7 / 12], 'door': 'closed', 'secret': True, 'dc': 18},
             {'id': 'vault-south', 'kind': 'wall', 'c': [.75, 7 / 12, .75, 1]}]
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version(live)) | {'walls': walls})
    assert response.status_code == 200, response.text
    return {key: value['id'] for key, value in tokens.items()}


def cells(snapshot, x, y):
    return snapshot['vision']['cells'][y * snapshot['map']['width'] + x]


@pytest.mark.parametrize('mode', ['follow', 'show'])
def test_a_gm_zoom_on_what_the_party_does_not_see_reveals_nothing(screen, mode):
    """MV-8 : la télé suit la vision combinée du groupe ; le MJ zoome sur la salle que personne ne voit (suivi ou image
    imposée) puis y déplace l'ogre : l'écran grossit le noir, jamais l'ogre ni la porte secrète."""
    live, tv, public, _ = screen
    ids = vault_scene(live)
    socket, first = connected(tv)
    try:
        assert {t['name']['en'] for t in first['tokens']} == {'ALICE_HERO', 'BOB_HERO'}
        assert cells(first, 2, 3) == '2' and cells(first, 18, 6) == '0'
        assert leaks(first, ids['ogre'], 'gm-secret-door') == []
        content = shown(public, kind='map') if mode == 'show' else None
        assert pilot(live, mode=mode, content=content, zoom={'x': .9, 'y': .5, 'scale': 3}).status_code == 200
        move(live, ids['ogre'], 17, 5)
        say(live, 'PUBLIC_END')
        seen = received(socket, 'PUBLIC_END')
    finally:
        socket.__exit__(None, None, None)
    assert leaks(seen, ids['ogre'], 'gm-secret-door') == []
    states = [event['payload']['state'] for event in seen if event['type'] == 'state.updated']
    assert states[-1]['screen']['zoom'] == {'x': .9, 'y': .5, 'scale': 3}
    assert all(cells(state, 18, 6) == '0' and cells(state, 17, 5) == '0' for state in states)
    assert leaks(tv.get('state').text, ids['ogre'], 'gm-secret-door') == [] and tv.get('walls').status_code == 403
    # Le MJ, lui, voit l'ogre et la porte : le test porte bien sur ce qui est caché.
    assert set(leaks(live.client.get(path(live, 'state'), headers=auth(live)).json())) >= {'VAULT_OGRE'}
    assert 'gm-secret-door' in live.client.get(path(live, 'walls'), headers=auth(live)).text


def test_two_screens_receive_the_same_content(screen):
    """Deux télés de la même salle : même état initial, mêmes événements, même vision du groupe, même pilotage."""
    live, first, public, letter = screen
    second = Tv(live)
    assert attach(live, second.code).status_code == 201
    vault_scene(live)
    one, initial_one = connected(first)
    two, initial_two = connected(second)
    try:
        assert initial_one == initial_two
        assert pilot(live, mode='show', content=shown(letter, title='La lettre'), zoom={'x': .3, 'y': .3, 'scale': 2}).status_code == 200
        say(live, 'GM_SECRET_WHISPER', to='gm')
        say(live, 'PUBLIC_END')
        seen_one, seen_two = received(one, 'PUBLIC_END'), received(two, 'PUBLIC_END')
    finally:
        one.__exit__(None, None, None)
        two.__exit__(None, None, None)

    def screens(seen):
        return [(event['type'], event.get('payload')) for event in seen if event['type'] in ('state.updated', 'chat.message')]
    assert screens(seen_one) == screens(seen_two) and screens(seen_one)
    assert leaks(seen_one) == []
    assert first.get('state').json()['screen'] == second.get('state').json()['screen']
    assert first.get(f'media/{letter}/file?view=tv').content == second.get(f'media/{letter}/file?view=tv').content == b'data'
