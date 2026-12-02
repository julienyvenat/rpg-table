"""CDC Direction artistique, lot 2: exploration map level and breadcrumb (EX-DA-1, EX-DA-2, EX-DA-4).

The map carries its level (world, region or place) and the breadcrumb world › region › place set by the GM.
Both are public; places stay elements, so a hidden place never reaches a player or the TV (§13, tests par rôle).
"""
import pytest
from pydantic import ValidationError

from rpg_table.state import Map
from tests.test_battlemap import operation
from tests.test_combat import snapshot
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import tv_resume, ws

REGION = {'width': 20, 'height': 12, 'cell_size': 48, 'kind': 'region', 'path': ['Ombreterre', 'Val de Brume', 'Auberge du Gué']}


def test_map_level_and_breadcrumb_are_optional_and_bounded():
    # Maps written before lot 2 keep their exact shape.
    assert 'kind' not in Map().model_dump() and 'path' not in Map().model_dump()
    region = Map.model_validate(REGION).model_dump()
    assert region['kind'] == 'region' and region['path'] == REGION['path']
    assert Map.model_validate({'path': ['  Ombreterre  ']}).path == ['Ombreterre']
    for wrong in ({'kind': 'dungeon'}, {'path': ['a', 'b', 'c', 'd']}, {'path': ['']}, {'path': ['   ']}, {'path': ['x' * 81]}, {'path': 'Monde'}):
        with pytest.raises(ValidationError):
            Map.model_validate(wrong)


def test_gm_sets_region_map_and_players_see_breadcrumb_but_never_hidden_places(live):
    with ws(live, 'alice') as alice:
        resume(alice); until(alice, 'presence.updated')
        response = live.client.patch(path(live, 'map'), headers=auth(live), json=operation(1) | {'map': REGION})
        assert response.status_code == 200, response.text
        shown = until(alice, 'state.updated')['payload']['state']['map']
        assert shown['kind'] == 'region' and shown['path'] == REGION['path']
        for label, visibility in (('HIDDEN_RUINS', 'gm'), ('Le moulin', 'public')):
            created = live.client.post(path(live, 'elements'), headers=auth(live), json=operation(snapshot(live)['version'])
                | {'kind': 'place', 'label': {'fr': label}, 'x': 4, 'y': 5, 'visibility': visibility})
            assert created.status_code == 200, created.text
            assert 'HIDDEN_RUINS' not in str(until(alice, 'state.updated'))
    for who in ('alice', 'bob'):
        state = snapshot(live, who)
        assert state['map']['path'] == REGION['path']
        assert [e['label']['fr'] for e in state['elements']] == ['Le moulin'] and 'visited' not in state['elements'][0]
        assert 'HIDDEN_RUINS' not in live.client.get(path(live, 'events'), headers=auth(live, who)).text
    with ws(live) as tv:
        state = tv_resume(tv)['payload']
        assert state['map']['kind'] == 'region' and 'HIDDEN_RUINS' not in str(state)
    # The GM still sees every place.
    assert {e['label']['fr'] for e in snapshot(live)['elements']} == {'HIDDEN_RUINS', 'Le moulin'}


def test_places_under_the_fog_never_reach_players_or_tv(live):
    """§7 : une zone non découverte n'arrive jamais sur un écran joueur, ni ce qui s'y trouve (lieux compris)."""
    assert live.client.patch(path(live, 'map'), headers=auth(live), json=operation(1) | {'map': REGION}).status_code == 200
    fog = live.client.patch(path(live, 'fog'), headers=auth(live), json=operation(2) | {'enabled': True, 'revealed': [{'x': 0, 'y': 0, 'w': 6, 'h': 6}]})
    assert fog.status_code == 200, fog.text
    painted = live.client.put(path(live, 'fog'), headers=auth(live), json=operation(3) | {'fog': [{'x': 2, 'y': 2, 'w': 2, 'h': 2}]})
    assert painted.status_code == 200, painted.text
    with ws(live, 'alice') as alice:
        resume(alice); until(alice, 'presence.updated')
        for label, x, y in (('Le moulin', 1, 1), ('FOGGED_TOWER', 15, 10), ('PAINTED_SHRINE', 3, 3)):
            created = live.client.post(path(live, 'elements'), headers=auth(live), json=operation(snapshot(live)['version'])
                | {'kind': 'place', 'label': {'fr': label}, 'x': x, 'y': y, 'visibility': 'public'})
            assert created.status_code == 200, created.text
            event = str(until(alice, 'state.updated'))
            assert 'FOGGED_TOWER' not in event and 'PAINTED_SHRINE' not in event
    for who in ('alice', 'bob'):
        assert [e['label']['fr'] for e in snapshot(live, who)['elements']] == ['Le moulin']
        events = live.client.get(path(live, 'events'), headers=auth(live, who)).text
        assert 'FOGGED_TOWER' not in events and 'PAINTED_SHRINE' not in events
    with ws(live) as tv:
        state = str(tv_resume(tv)['payload'])
        assert 'FOGGED_TOWER' not in state and 'PAINTED_SHRINE' not in state
    assert len(snapshot(live)['elements']) == 3
