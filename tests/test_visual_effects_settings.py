"""Effets visuels de combat, lot 5 (EV-7, §7, §9) : réglages du MJ pour la séance.

Le MJ coupe les effets pour la séance (le serveur n'envoie plus `fx.played`), rejoue le dernier effet, et peut
réduire les animations de toute la table (télé comprise). Le MJ IA ne commande rien (EV-5). Le tour n'est jamais
bloqué : la résolution répond comme avant, avec ou sans effet.
"""
import asyncio

import pytest

from rpg_table.errors import TableError
from tests.test_battlemap import operation
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_rules_engine import state
from tests.test_visual_effects import after, arrow, families, fireball, play, table  # noqa: F401 (fixture)


def settings(live, who='gm', **values):
    return live.client.patch(path(live, 'effects'), headers=auth(live, who),
                             json=operation(state(live)['version']) | values)


def replay(live, who='gm'):
    return live.client.post(path(live, 'effects/replay'), headers=auth(live, who), json={})


def test_effects_are_on_by_default_and_the_gm_settings_reach_every_screen(table):
    live, *_ = table
    assert state(live)['effects'] == {'enabled': True, 'reduced': False}
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        response = settings(live, reduced=True)
        assert response.status_code == 200, response.text
        event = until(alice, 'state.updated')
        while (event['payload'].get('change') or {}).get('type') != 'effects.set':  # a vision refresh may come first
            event = until(alice, 'state.updated')
        assert event['payload']['state']['effects'] == {'enabled': True, 'reduced': True}
    assert state(live, 'alice')['effects'] == {'enabled': True, 'reduced': True}
    # Only the fields sent change; an empty or invalid change is refused.
    assert settings(live, enabled=False).status_code == 200
    assert state(live)['effects'] == {'enabled': False, 'reduced': True}
    assert settings(live).status_code == 422
    assert settings(live, enabled='no').status_code == 422


def test_a_player_can_neither_change_the_settings_nor_replay(table):
    live, *_ = table
    assert settings(live, 'alice', enabled=False).status_code == 403
    assert replay(live, 'alice').status_code == 403
    assert state(live)['effects']['enabled'] is True


def test_the_ai_gm_commands_no_effect(table):
    """EV-5 : un jeton de service (gm-agents, Claude MJ) ne coupe ni ne rejoue rien."""
    live, *_ = table
    from rpg_table.table_modes import EffectsSet
    service = {'sub': 'service/gm-agents', 'token_use': 'service', 'scope': ['table:read', 'table:write'], 'exp': 9e9}
    rooms = live.app.state.rooms
    with pytest.raises(TableError) as refused:
        asyncio.run(rooms.display(service, live.session_id, EffectsSet.model_validate(
            operation(state(live)['version']) | {'enabled': False}), 'rid', action='effects.set'))
    assert refused.value.status == 403
    with pytest.raises(TableError) as refused:
        asyncio.run(rooms.resolver.replay(service, live.session_id, 'rid'))
    assert refused.value.status == 403


def test_cut_effects_are_not_sent_and_the_turn_goes_on(table):
    live, _, sources, (hero, dragon, goblin) = table
    assert settings(live, enabled=False).status_code == 200
    calls = len(sources.calls)
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(alice); resume(gm)
        assert play(live, fireball(dragon, [hero, goblin]))['outcome'] == 'effects'  # the turn is resolved as before
        assert len(sources.calls) == calls  # nothing planned, not even the codex association
        # Back on: the next effect is the arrow's, the fireball was never sent to anyone.
        assert settings(live, enabled=True).status_code == 200
        play(live, arrow(hero, goblin))
        assert families(after(alice, 'rules.resolved', 'fx.played')['payload']['cues']) == ['projectile', 'impact']
        assert families(after(gm, 'rules.resolved', 'fx.played')['payload']['cues']) == ['projectile', 'impact']


def test_the_gm_replays_the_last_effect_filtered_like_the_first_time(table):
    live, *_, (hero, dragon, goblin) = table
    assert replay(live).status_code == 404  # nothing played yet
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(alice); resume(gm)
        play(live, fireball(dragon, [hero, goblin]))
        first, full = after(alice, 'rules.resolved', 'fx.played'), after(gm, 'rules.resolved', 'fx.played')
        response = replay(live)
        assert response.status_code == 200, response.text
        again, again_full = until(alice, 'fx.played'), until(gm, 'fx.played')
    # A new event id, so that every screen plays it again; the same filtered plan (the hidden dragon stays hidden).
    assert again['event_id'] == again_full['event_id'] == response.json()['event_id'] != first['event_id']
    assert again['payload']['cues'] == first['payload']['cues'] and again['payload']['replay'] is True
    assert again_full['payload']['cues'] == full['payload']['cues']
    assert dragon not in str(again)
    # Cut for the session: no replay either.
    assert settings(live, enabled=False).status_code == 200
    assert replay(live).status_code == 409


def test_a_gm_secret_resolution_is_replayed_to_the_gm_only(table):
    live, *_, (hero, dragon, goblin) = table
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(alice); resume(gm)
        play(live, arrow(dragon, hero, critical=True), visibility='gm')
        after(gm, 'rules.resolved', 'fx.played')
        assert replay(live).status_code == 200
        assert 'critical' in families(until(gm, 'fx.played')['payload']['cues'])
        # Alice hears of neither: the next thing she gets is the public arrow's effect.
        play(live, arrow(hero, goblin))
        assert families(after(alice, 'rules.resolved', 'fx.played')['payload']['cues']) == ['projectile', 'impact']


def test_a_full_state_replacement_keeps_the_gm_settings(table):
    """Comme le mode et le brouillard : un `PUT /state` qui ne les redit pas (MJ IA) ne les remet pas à zéro."""
    live, *_ = table
    assert settings(live, enabled=False, reduced=True).status_code == 200
    current = state(live)
    command = operation(current['version']) | {'state': {'map': current['map'], 'tokens': [
        {k: v for k, v in t.items() if k in ('id', 'source_ref', 'name', 'x', 'y', 'visibility')} for t in current['tokens']]}}
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    assert state(live)['effects'] == {'enabled': False, 'reduced': True}


def test_no_replay_once_the_session_is_paused_or_ended(table):
    live, *_, (hero, dragon, goblin) = table
    play(live, arrow(hero, goblin))
    assert live.client.post(path(live, 'pause'), headers=auth(live), json=operation(state(live)['version'])).status_code == 200
    assert replay(live).status_code == 409
    assert live.client.post(path(live, 'resume'), headers=auth(live), json=operation(state(live)['version'])).status_code == 200
    assert replay(live).status_code == 200
    assert live.client.post(path(live, 'end'), headers=auth(live), json=operation(state(live)['version'])).status_code == 200
    assert replay(live).status_code == 409


def test_a_replay_no_longer_names_a_creature_hidden_since(table):
    """Le plan des joueurs est refiltré au rejeu, sur ce qu'ils voient maintenant (EV-13) : plus rien à montrer, donc
    aucun `fx.played` (lot 3, pas même un plan vide)."""
    live, *_, (hero, dragon, goblin) = table
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        play(live, arrow(hero, goblin))
        assert goblin in str(after(alice, 'rules.resolved', 'fx.played'))
        response = live.client.patch(path(live, 'tokens/' + goblin.removeprefix('token/')), headers=auth(live),
                                     json=operation(state(live)['version']) | {'visibility': 'gm'})
        assert response.status_code == 200, response.text
        assert replay(live).status_code == 200
        # The next effect Alice gets is the goblin's arrow on her hero, not the replay.
        play(live, arrow(goblin, hero))
        nxt = after(alice, 'rules.resolved', 'fx.played')
    assert 'replay' not in nxt['payload'] and goblin not in str(nxt)
    assert families(nxt['payload']['cues']) == ['impact']


def test_the_ai_gm_cannot_change_the_settings_through_a_state_replacement(table):
    """EV-5 : un `PUT /state` du MJ IA (jeton de service) qui redit `effects` ne les change pas."""
    live, *_ = table
    from rpg_table.state import Update
    rooms = live.app.state.rooms
    gm = live.client.portal.call(live.app.state.identity.verify, live.tokens['gm'])
    service = gm | {'sub': 'service/gm-agents', 'token_use': 'service'}
    real = rooms.hub.authorize

    async def as_campaign_gm(actor, *args, **kwargs):  # the hub knows gm-agents as the campaign's GM
        return await real(gm, *args, **kwargs)
    rooms.hub.authorize = as_campaign_gm
    current = state(live)
    command = Update.model_validate(operation(current['version']) | {'state': {'map': current['map'], 'tokens': [
        {k: v for k, v in t.items() if k in ('id', 'source_ref', 'name', 'x', 'y', 'visibility')} for t in current['tokens']],
        'effects': {'enabled': False, 'reduced': True}}})
    live.client.portal.call(rooms.replace_state, service, live.session_id, command, 'rid')
    rooms.hub.authorize = real
    assert state(live)['effects'] == {'enabled': True, 'reduced': False}
