"""Mesure des distances, lot 3 : trajet qui contourne les murs, mesure limitée à ce qu'on voit (MD-5, MD-10, MD-16).

Tests par rôle, sur la carte des portes (20 x 12, un mur en x = 10 percé de la porte `gate` en lignes 5 et 6 et d'une
porte secrète en ligne 9) : Alice se tient à gauche de la porte fermée, un orc attend à droite, hors de sa vue. Un
joueur ne pose la règle que sur les cases que connaissent ses personnages (vues ou explorées, hors du brouillard du
MJ) ; le refus est le même devant un ennemi caché, une porte secrète ou une case vide, et le moteur ne reçoit jamais
rien d'autre que les points. Le MJ mesure tout. Le trajet proposé à un joueur contourne les murs par les seules cases
qu'il connaît, brouillard du MJ compris.
"""
import json
from uuid import uuid4

import pytest

from tests.test_battlemap import operation
from tests.test_door_roles import scene, update, version
from tests.test_measures import Rules, points
from tests.test_move_walls import blocked, move, plan
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_state import body
from tests.test_vision_roles import names, state
from tests.test_zones import Sources


@pytest.fixture
def rules(live):
    double = Rules()
    live.app.state.rooms.sources = Sources(double)
    return double


def measure(live, who, *xy):
    return live.client.post(path(live, 'measures'), headers=auth(live, who),
                            json={'measure_id': str(uuid4()), 'points': points(*xy), 'lang': 'fr'})


def unseen(response):
    return response.status_code == 422 and response.json()['error']['code'] == 'measure_out_of_sight'


def fog(live, **fields):
    response = live.client.patch(path(live, 'fog'), headers=auth(live), json=operation(version(live)) | fields)
    assert response.status_code == 200, response.text


def test_a_player_measures_only_what_their_characters_know_the_gm_everything(live, rules):
    """MD-10, MD-11 : la règle d'un joueur reste sur les cases connues de ses personnages ; le MJ mesure tout."""
    ids = scene(live)
    seen = measure(live, 'alice', (8, 5), (2, 5), (2, 1))
    assert seen.status_code == 200, seen.text
    assert seen.json()['distance']['cells'] == 10
    calls = len(rules.requests)
    assert unseen(measure(live, 'alice', (8, 5), (15, 5)))  # beyond the closed door: unexplored
    assert unseen(measure(live, 'alice', (8, 5), (15, 5), (8, 6)))  # a waypoint counts as much as the end
    assert unseen(measure(live, 'bob', (2, 1), (17, 1)))
    assert len(rules.requests) == calls  # refused before the engine
    gm = measure(live, 'gm', (8, 5), (15, 5))
    assert gm.status_code == 200 and gm.json()['distance']['cells'] == 7
    # Once the door is open, the orc's side is in view: Alice measures to it.
    assert update(live, door='open').status_code == 200
    assert 'RIGHT_ORC' in names(state(live, 'alice'))
    assert measure(live, 'alice', (8, 5), (15, 5)).status_code == 200
    assert move(live, 'gm', ids['orc'], 15, 5).status_code == 200


def test_a_hidden_enemy_or_a_secret_door_answers_like_an_empty_unknown_cell(live, rules):
    """MD-10 : impossible de mesurer jusqu'à l'orc caché ; le refus est mot pour mot celui d'une case vide inexplorée,
    et rien de ce qui est mesuré n'emmène vers le moteur un mur, une porte ou une créature."""
    scene(live)
    orc, empty, behind_secret = measure(live, 'alice', (8, 5), (15, 5)), measure(live, 'alice', (8, 5), (15, 2)), \
        measure(live, 'alice', (8, 9), (12, 9))
    assert unseen(orc) and unseen(empty) and unseen(behind_secret)
    assert orc.json()['error'] | {'request_id': None} == empty.json()['error'] | {'request_id': None} == \
        behind_secret.json()['error'] | {'request_id': None}
    assert 'RIGHT_ORC' not in orc.text + empty.text + behind_secret.text
    # Up to the secret door, on Alice's side: a distance like any other, the engine gets the points only.
    near = measure(live, 'alice', (8, 5), (9, 9))
    assert near.status_code == 200 and near.json()['distance']['cells'] == 4
    sent = json.dumps(rules.requests)
    assert 'hidden-passage' not in sent and 'secret' not in sent and 'RIGHT_ORC' not in sent
    assert rules.requests[-1]['context']['creatures'] == [{'id': 'measure'}]


def test_the_gm_fog_bounds_a_ruler_on_a_map_without_walls(live, rules):
    """MD-10 sans murs : une zone que le brouillard du MJ cache n'est pas mesurable pour un joueur ; le MJ y mesure."""
    command = body()
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    fog(live, enabled=True, revealed=[{'x': 0, 'y': 0, 'w': 10, 'h': 12}])
    assert measure(live, 'alice', (2, 3), (9, 3)).status_code == 200
    assert unseen(measure(live, 'alice', (2, 3), (12, 3)))
    assert measure(live, 'gm', (2, 3), (12, 3)).status_code == 200
    hidden = live.client.put(path(live, 'fog'), headers=auth(live),
                             json=operation(version(live)) | {'fog': [{'x': 4, 'y': 5, 'w': 2, 'h': 2}]})
    assert hidden.status_code == 200, hidden.text
    assert unseen(measure(live, 'alice', (2, 3), (4, 5)))  # where the dragon hides
    assert measure(live, 'alice', (2, 3), (4, 4)).status_code == 200


def test_the_path_proposed_to_a_player_goes_around_the_wall(live):
    """MD-5 (test par rôle) : le trajet proposé au joueur contourne le mur par la porte ouverte, aussi long que celui
    du MJ ; le déplacement coûte ce trajet."""
    ids = scene(live)
    assert update(live, door='open').status_code == 200  # Alice sees the other side through the door
    assert move(live, 'gm', ids['alice'], 8, 2).status_code == 200
    planned = plan(live, 'alice', ids['alice'], 12, 6)
    assert planned.status_code == 200, planned.text
    route = planned.json()['path']
    assert route[0] == [8, 2] and route[-1] == [12, 6]
    crossing = [(a, b) for a, b in zip(route, route[1:]) if (a[0] < 10) != (b[0] < 10)]
    assert crossing and all(a[1] in (5, 6) and b[1] in (5, 6) for a, b in crossing)  # through the door
    assert planned.json()['cells'] == planned.json()['movement_cells'] > 4  # longer than straight through the wall
    assert plan(live, 'gm', ids['alice'], 12, 6).json()['cells'] == planned.json()['cells']


def test_a_player_path_does_not_cross_what_the_gm_fog_hides(live):
    """MD-10 : sur une carte avec murs, une zone explorée que le MJ cache de nouveau ne sert plus au trajet du joueur
    (ni le tracé ni le refus ne disent ce qu'elle contient) ; le MJ planifie toujours à travers."""
    ids = scene(live)
    assert plan(live, 'alice', ids['alice'], 2, 5).json()['cells'] == 6
    hidden = live.client.put(path(live, 'fog'), headers=auth(live),
                             json=operation(version(live)) | {'fog': [{'x': 4, 'y': 0, 'w': 2, 'h': 12}]})
    assert hidden.status_code == 200, hidden.text
    assert blocked(plan(live, 'alice', ids['alice'], 2, 5))
    assert blocked(move(live, 'alice', ids['alice'], 2, 5))
    assert plan(live, 'gm', ids['alice'], 2, 5).json()['cells'] == 6
    # One step into the hidden band stays possible, as into the dark.
    assert plan(live, 'alice', ids['alice'], 5, 5).status_code == 200


def test_a_creature_the_player_perceives_can_be_measured_to_even_out_of_sight(live, rules):
    """MD-10 : une créature repérée (silhouette sur une case jamais vue) n'est pas cachée : sa position est déjà à
    l'écran, le joueur mesure jusqu'à elle ; la case voisine reste inconnue."""
    ids = scene(live)
    alice = next(t for t in state(live, 'gm')['tokens'] if t['id'] == ids['alice'])['source_ref']
    spotted = live.client.patch(path(live, 'tokens/' + ids['orc'][6:]), headers=auth(live),
                                json=operation(version(live)) | {'spotted_by': [alice]})
    assert spotted.status_code == 200, spotted.text
    silhouette = next(t for t in state(live, 'alice')['tokens'] if t['id'] == ids['orc'])
    assert silhouette['perception'] == 'spotted' and state(live, 'alice')['vision']['cells'][5 * 20 + 15] == '0'
    assert measure(live, 'alice', (8, 5), (15, 5)).status_code == 200
    assert unseen(measure(live, 'alice', (8, 5), (16, 5)))
    assert unseen(measure(live, 'bob', (2, 1), (15, 5)))  # Bob's character has not spotted it
