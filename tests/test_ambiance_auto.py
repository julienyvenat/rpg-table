"""Pupitre d'ambiance, lot 2 : ambiances automatiques et préparées (CDC « Pupitre d'ambiance » v1.0, PA-1, PA-2, PA-9 ;
§13 et tests par rôle).

- Le son suit la partie : mode, phase de combat (retour à l'exploration à la fin du combat) et ton préparé de la scène
  lancée (`data.ambiance` de sa musique, rpg-codex) ; jamais une ambiance verrouillée.
- Le MJ IA déclenche une ambiance par outil MCP ; devant un MJ humain, il ne fait que suggérer : la table refuse
  (`human_gm_present` dans une campagne à MJ humain, `ai_gm_suspended` quand l'hôte a repris la main).
Vrai hub, codex simulé ; les fondus sont prouvés dans le navigateur (test_ambiance_browser.py).
"""
import json
from uuid import uuid4

from sqlmodel import Session

from rpg_table.ambiance import follow_mode
from tests.test_ambiance import ambiance
from tests.test_battlemap import operation
from tests.test_combat import configured, snapshot, start
from tests.test_console import ai_campaign
from tests.test_dice import MCP_HEADERS
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_scenes import post, table as scenes  # noqa: F401 (fixture)
from tests.test_table_modes import set_mode
from tests.test_voice_private import gm_agents_token


def state(mode='narration', phase='narrative', **ambiance):
    return {'mode': mode, 'phase': phase, 'ambiance': {'ambiance': 'narration', 'track': None, 'manual': False,
            'music': 'playing', 'locked': False, 'scene_id': None, 'tv': {'music': 70, 'sfx': 80, 'voice': 100}} | ambiance}


def test_the_ambiance_follows_the_combat_phase_and_returns_to_exploration_after_a_fight():
    """§13 : narration → combat → exploration ; la fin d'un combat ramène l'ambiance d'exploration, même si le MJ n'a pas
    encore changé de mode. Verrouillée, rien ne bouge (PA-9)."""
    fight = follow_mode(state(), state(phase='combat'))
    assert fight['ambiance']['ambiance'] == 'combat'
    after = follow_mode(fight, dict(fight, phase='narrative'))
    assert after['ambiance'] | {'tv': None} == state(tv=None)['ambiance'] | {'ambiance': 'exploration'}
    # Un mode choisi en même temps que la fin du combat l'emporte.
    shown = follow_mode(state(), state(mode='combat', phase='combat'))
    assert follow_mode(shown, dict(shown, phase='narrative', mode='narration'))['ambiance']['ambiance'] == 'narration'
    # Une ambiance venue de la scène ou du pupitre cède au combat, puis l'exploration revient sans piste ni scène.
    scene = state(ambiance='mystere', scene_id='scene/dock', track='track/x', manual=True)
    assert follow_mode(scene, dict(scene, phase='combat'))['ambiance'] | {'tv': None} == state(tv=None)['ambiance'] | {
        'ambiance': 'combat'}
    locked = state(ambiance='taverne', locked=True)
    assert follow_mode(locked, dict(locked, phase='combat'))['ambiance']['ambiance'] == 'taverne'
    assert follow_mode(dict(locked, phase='combat'), locked)['ambiance']['ambiance'] == 'taverne'


def test_a_real_fight_plays_combat_then_exploration(live, monkeypatch):
    ids, _ = configured(live, monkeypatch)
    start(live, ids)
    assert snapshot(live)['ambiance']['ambiance'] == 'combat'
    ended = live.client.post(path(live, 'combat/end'), headers=auth(live), json=operation(snapshot(live)['version']))
    assert ended.status_code == 200, ended.text
    assert snapshot(live)['ambiance']['ambiance'] == 'exploration'


def test_launching_a_scene_plays_its_prepared_ambiance_unless_it_is_locked(scenes):
    """PA-2 : la scène lancée met son ton préparé, et sa musique préparée joue ; une ambiance verrouillée ne bouge pas."""
    live, codex = scenes.live, scenes.codex
    music = next(e for e in codex.elements if e['kind'] == 'music')
    music['data'] = {'mood': 'brume', 'ambiance': 'mystere'}
    assert post(live, '/dock/launch').status_code == 200
    current = snapshot(live)['ambiance']
    assert (current['ambiance'], current['scene_id'], current['manual'], current['track']) == ('mystere', 'scene/dock', False, None)
    # Le MJ humain choisit au pupitre : la musique de la scène cède la place à son choix.
    assert ambiance(live, {'ambiance': 'taverne'}).status_code == 200
    assert snapshot(live)['ambiance']['scene_id'] is None
    # Relancée, la scène remet son ambiance ; un changement de mode reprend ensuite l'ambiance du mode.
    assert post(live, '/dock/launch').status_code == 200 and snapshot(live)['ambiance']['scene_id'] == 'scene/dock'
    assert set_mode(live, 'exploration').status_code == 200
    moved = snapshot(live)['ambiance']
    assert (moved['ambiance'], moved['scene_id']) == ('exploration', None)
    # Verrouillée, une scène lancée ne la change pas.
    assert ambiance(live, {'locked': True}).status_code == 200
    music['data'] = {'mood': 'brume', 'ambiance': 'repos'}
    assert post(live, '/dock/launch').status_code == 200
    kept = snapshot(live)['ambiance']
    assert (kept['ambiance'], kept['scene_id'], kept['locked']) == ('exploration', None, True)


def test_a_scene_without_prepared_tone_keeps_the_ambiance_but_plays_its_music(scenes):
    """Préparation d'avant le lot 2 : pas de ton ; la musique préparée de la scène joue (scene_id), l'ambiance reste."""
    live = scenes.live
    assert post(live, '/dock/launch').status_code == 200
    current = snapshot(live)['ambiance']
    assert (current['ambiance'], current['scene_id']) == ('narration', 'scene/dock')


def test_a_scene_without_music_leaves_the_ambiance_untouched(scenes):
    live, codex = scenes.live, scenes.codex
    codex.elements = [e for e in codex.elements if e['kind'] != 'music']
    version = snapshot(live)['version']
    assert post(live, '/dock/launch').status_code == 200
    assert snapshot(live)['version'] == version and snapshot(live)['ambiance']['scene_id'] is None


def test_the_ai_gm_only_suggests_when_a_human_gm_is_present(live):
    """Tests par rôle : le MJ IA choisit l'ambiance d'une partie qu'il mène ; devant un MJ humain, il ne fait que
    suggérer (la consultation « scène » de rpg-gm-agents), la table refuse tout changement direct."""
    token = gm_agents_token(live)
    refused = ambiance(live, {'ambiance': 'tension'}, token=token)  # campagne à MJ humain
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'human_gm_present'
    ai_campaign(live)
    assert ambiance(live, {'ambiance': 'tension'}, token=token).status_code == 200
    # L'hôte reprend la main en MJ humain : le MJ IA ne change plus rien.
    from rpg_table.console import ConsoleState
    store = live.app.state.rooms.store
    with Session(store.engine) as db:
        db.add(ConsoleState(session_id=live.session_id, data={'ai': {'suspended': True, 'controller': 'human'}}))
        db.commit()
    taken = ambiance(live, {'ambiance': 'combat'}, token=token)
    assert taken.status_code == 409 and taken.json()['error']['code'] == 'ai_gm_suspended'
    assert snapshot(live)['ambiance']['ambiance'] == 'tension'
    # Le MJ humain, lui, garde le pupitre.
    assert ambiance(live, {'ambiance': 'calme'}).status_code == 200


def test_the_ai_gm_sets_the_ambiance_through_the_table_mcp_tool(live):
    """PA-2 : outil MCP `set_music_ambiance` (MJ courant + table:write), mêmes droits que la route REST."""
    token = gm_agents_token(live)

    def call(ambiance):
        response = live.client.post('/mcp', headers=MCP_HEADERS | {'Authorization': 'Bearer ' + token, 'Host': '127.0.0.1'},
            json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'set_music_ambiance', 'arguments': {
                'session_id': live.session_id, 'operation_id': str(uuid4()), 'expected_version': snapshot(live)['version'],
                'ambiance': ambiance}}})
        assert response.status_code == 200, response.text
        return response.json()['result']
    refused = call('victoire')  # campagne à MJ humain : suggestion seulement
    assert refused['isError'] is True and 'human_gm_present' in json.dumps(refused)
    ai_campaign(live)
    played = call('victoire')
    assert not played['isError'], played
    assert played['structuredContent']['ambiance']['ambiance'] == 'victoire'
    assert snapshot(live)['ambiance']['ambiance'] == 'victoire'


def test_a_sound_failure_never_blocks_the_scene(scenes, monkeypatch):
    """Robustesse : l'ambiance qui échoue (base, données inattendues) laisse la scène se lancer ; la partie continue."""
    live, codex = scenes.live, scenes.codex
    music = next(e for e in codex.elements if e['kind'] == 'music')
    music['data'] = ['pas', 'un', 'objet']
    assert post(live, '/dock/launch').status_code == 200
    music['data'] = {'ambiance': 'mystere'}

    async def broken(*args, **kwargs):
        raise RuntimeError('database is locked')
    monkeypatch.setattr(live.app.state.rooms.ambiance, 'follow_scene', broken)
    assert post(live, '/dock/launch').status_code == 200
    assert snapshot(live)['ambiance']['ambiance'] == 'narration'  # le ton n'a pas suivi, la scène est lancée


def test_a_scene_without_prepared_ambiance_stops_following_the_previous_one(scenes):
    """Scène A avec musique, puis scène B sans : la musique de A ne suit plus (sinon les écrans attendraient A)."""
    live, codex = scenes.live, scenes.codex
    assert post(live, '/dock/launch').status_code == 200 and snapshot(live)['ambiance']['scene_id'] == 'scene/dock'
    codex.elements = [e for e in codex.elements if e['kind'] != 'music']
    assert post(live, '/dock/launch').status_code == 200
    assert snapshot(live)['ambiance']['scene_id'] is None
