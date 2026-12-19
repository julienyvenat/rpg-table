"""Dessin et pointeur partagé, lot 3, de bout en bout : le Claude du MJ, par la vraie passerelle de rpg-gm-agents
(`gm_point`, `gm_drawings`), pointe une porte que tous les écrans voient et lit la flèche épinglée d'une joueuse avec son
auteur, sa forme et ses cases ; un dessin éphémère ou privé du MJ humain ne lui est jamais rendu.

Ignoré sans le dépôt frère rpg-gm-agents (comme `test_claude_gm_gateway_real.py`)."""
import pytest

from tests.test_claude_gm import table  # noqa: F401 (fixture)
from tests.test_console import call
from tests.test_door_roles import scene
from tests.test_drawings import draw, drain, socket
from tests.test_rooms import live  # noqa: F401 (fixture)

pytest.importorskip('rpg_gm_agents.claude_gateway', reason='Sibling rpg-gm-agents required')
from tests.test_claude_gm_gateway_real import claude  # noqa: E402,F401 (fixture)


def test_claude_points_at_the_door_and_reads_the_players_plan(claude):
    live, mcp = claude
    campaign = live.campaign.id
    scene(live)
    call(live, 'POST', '/ai/driver', driver='claude', operator=live.gm.id)
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'alice') as alice:
        arrow = draw(alice, 'arrow', (8.5, 5.5), (12.2, 6.7), pinned=True)['payload']
        draw(alice, 'circle', (3, 3), (5, 3))  # ephemeral
        secret = draw(gm, 'line', (1, 1), (4, 1), visibility='private', pinned=True)['payload']
        for screen in (gm, tv, alice):
            drain(screen)
        shown = mcp.ok('gm_point', campaign_ref=campaign, wall_id='gate')
        assert (shown['x'], shown['y']) == (10, 6)
        for screen in (gm, tv, alice):
            assert [e['payload'] for e in drain(screen)] == [{k: v for k, v in shown.items() if k != 'request_id'}]
        failed, body = mcp.call('gm_point', campaign_ref=campaign, wall_id='hidden-passage')
        assert failed and body['error']['code'] == 'not_found'
        assert drain(alice) == []
    plan = mcp.ok('gm_drawings', campaign_ref=campaign)['items']
    assert [(d['drawing_id'], d['shape'], d['cells'], d['author']['name']['en']) for d in plan] == [
        (arrow['drawing_id'], 'arrow', [[8, 5], [12, 6]], 'ALICE_HERO')]
    assert secret['drawing_id'] not in str(plan)
