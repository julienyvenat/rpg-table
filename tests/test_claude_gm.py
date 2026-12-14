"""Claude comme MJ IA côté table (CDC Claude comme MJ IA, lots 3–4) avec le vrai hub et de vrais JWT.

Le « client MCP de test » est la passerelle de gm-agents vue de la table : son jeton de service et le sujet du membre dont
le Claude mène la partie. Acceptation (§13) : trois tours enchaînés action → jet → narration par l'outil d'attente ;
l'hôte voit chaque action, suspend et reprend la main ; coupure en plein tour → alerte, aucune action appliquée deux fois.
"""
import asyncio
import time
from uuid import uuid4

import pytest
from sqlalchemy import inspect, text
from sqlmodel import Session, select

from rpg_table import claude_gm
from rpg_table.actions import AgentAction
from rpg_table.migrations import LATEST
from tests.test_console import ai_campaign, call, journal, own, state
from tests.test_gm_views_v12 import tool
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import ws
from tests.test_voice_private import gm_agents_token, voice_enabled


@pytest.fixture
def table(live, monkeypatch):
    ai_campaign(live)
    voice_enabled(live)
    live.tokens['ai'] = gm_agents_token(live)

    async def sheet(ref, context, rid, owners=None):
        return {'name': 'Alice la brave' if ref == own(live, live.alice) else 'Bob le sage'}
    monkeypatch.setattr(live.app.state.sources, 'character', sheet, raising=False)
    return live


def designate(live, operator=None, status=200, who='gm'):
    return call(live, 'POST', '/ai/driver', who, status, driver='claude', operator=operator or live.gm.id)


def claude(live, name, who='ai', **arguments):
    """Un appel MCP de la passerelle : session et membre opérateur injectés comme le fait gm-agents."""
    result = tool(live, who, name, {'session_id': live.session_id, 'operator_sub': live.gm.id} | arguments)
    return result.get('isError', False), result['structuredContent']


def act(live, who='alice', text='Je fouille la crypte'):
    response = live.client.post(path(live, 'actions'), headers=auth(live, who), json={
        'operation_id': str(uuid4()), 'text': text, 'character_ref': own(live, getattr(live, who))})
    assert response.status_code == 202, response.text
    return response.json()['action_id']


def wait(live, timeout_s=2, **extra):
    failed, body = claude(live, 'claude_wait_for_event', timeout_s=timeout_s, **extra)
    assert not failed, body
    return body


def narrate(live, text_, status_ok=True, **extra):
    failed, body = claude(live, 'claude_narrate', operation_id=extra.pop('operation_id', str(uuid4())), text=text_, **extra)
    assert failed is not status_ok, body
    return body


def request_roll(live, who='alice', difficulty=14, label='Perception'):
    response = live.client.post(path(live, 'hidden-rolls'), headers=auth(live, 'ai'), json={
        'operation_id': str(uuid4()), 'kind': 'requested', 'expression': '1d20+3', 'difficulty': difficulty,
        'label': label, 'reason': 'Repérer le piège', 'target': own(live, getattr(live, who)), 'lang': 'fr'})
    assert response.status_code == 200, response.text
    return response.json()['hidden_roll_id']


def player_roll(live, ident, who='alice'):
    response = live.client.post(path(live, f'hidden-rolls/{ident.removeprefix("hidden-roll/")}/roll'),
                                headers=auth(live, who), json={'operation_id': str(uuid4())})
    assert response.status_code == 200, response.text
    return response.json()


def until_status(socket, **expected):
    for _ in range(40):
        event = socket.receive_json()
        if event['type'] == 'ai.status' and event['payload'] == event['payload'] | expected:
            return event['payload']
    raise AssertionError(f'Expected ai.status {expected}')


def action_row(live, ident):
    with Session(live.app.state.store.engine) as db:
        return db.get(AgentAction, ident.removeprefix('action/'))


def test_only_the_host_hands_the_game_to_the_claude_of_a_gm_of_the_campaign(table):
    live = table
    for who, status in (('alice', 403), ('ai', 403), ('outsider', 404)):
        designate(live, status=status, who=who)
    # CM-18 avec le profil MJ de la passerelle : le Claude d'un joueur ne mène jamais la partie.
    assert designate(live, live.alice.id, 422)['error']['code'] == 'claude_operator_not_gm'
    with ws(live, 'bob') as bob:
        resume(bob, state(live)['last_seq'])
        chosen = designate(live)
        assert chosen['ai']['driver'] == 'claude' and chosen['ai']['claude']['operator_sub'] == live.gm.id
        # Les joueurs sont informés que Claude d'un membre mène la partie (§15, 25/11), rien d'autre.
        event = until(bob, 'console.driver')
        assert event['payload'] == {'suspended': False, 'controller': 'ai', 'driver': 'claude', 'operator': live.gm.id}
    context = live.client.get(path(live, 'browser-context'), headers=auth(live, 'bob'))
    if context.status_code == 200:
        assert context.json()['ai_control']['driver'] == 'claude'
    # La passerelle seule, pour le membre désigné seulement.
    assert claude(live, 'claude_current_state', 'alice')[1]['error']['code'] == 'forbidden'
    failed, body = claude(live, 'claude_current_state', operator_sub=live.alice.id)
    assert failed and body['error']['code'] == 'claude_not_designated'
    found = tool(live, 'ai', 'claude_find_sessions', {'campaign_ref': live.campaign.id, 'operator_sub': live.gm.id})['structuredContent']
    assert found['items'] == [{'session_id': live.session_id, 'status': 'active', 'role': 'principal',
                              'idle_s': found['items'][0]['idle_s'], 'connected': False}]
    other = tool(live, 'ai', 'claude_find_sessions', {'campaign_ref': live.other_campaign.id, 'operator_sub': live.gm.id})
    assert other['structuredContent']['items'] == []
    call(live, 'POST', '/ai/driver', driver='internal')
    assert claude(live, 'claude_current_state')[1]['error']['code'] == 'claude_not_designated'


def test_three_turns_action_roll_narration_through_the_wait_tool(table):
    """§13 « Boucle » : trois tours enchaînés (action joueur → jet → narration) via l'outil d'attente."""
    live = table
    designate(live)
    assert wait(live, timeout_s=1)['timed_out'] is True
    with ws(live, 'bob') as bob:
        resume(bob, state(live)['last_seq'])
        for turn in range(3):
            action = act(live, 'alice', f'Tour {turn} : je fouille la crypte')
            got = wait(live)
            assert [e['type'] for e in got['events']] == ['player_action']
            event = got['events'][0]
            assert event['action_id'] == action and event['character'] in (None, own(live, live.alice)) or event['text'].startswith('Tour')
            assert action_row(live, action).status == 'running'  # « Votre action est en cours… » chez le joueur
            assert until_status(bob, thinking=True) == {'thinking': True, 'unresponsive': False}
            # Claude ne lance jamais de dés (CM-7) : il demande le jet ; le joueur le lance sur la table.
            roll = request_roll(live)
            assert wait(live, timeout_s=1)['events'] == []  # le jet attend le joueur
            player_roll(live, roll)
            got = wait(live)
            completed = [e for e in got['events'] if e['type'] == 'roll_completed']
            assert [e['hidden_roll_id'] for e in completed] == [roll]
            assert completed[0]['difficulty'] == 14 and completed[0]['outcome'] in ('success', 'failure')
            assert got['pending']['actions'][0]['action_id'] == action
            receipt = narrate(live, f'Tour {turn} : la dalle cède sous vos doigts.', in_reply_to=[action], resolves=[roll])
            assert receipt['answered'] == [action] and receipt['resolved'] == [roll]
            assert action_row(live, action).status == 'completed'
            assert until(bob, 'narration.published')['payload']['by'] == 'claude'
            got = wait(live, timeout_s=1)
            assert got['pending'] == {'actions': [], 'rolls_to_narrate': [], 'rolls_awaited': []}
    hidden = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
    assert [item['status'] for item in hidden] == ['resolved'] * 3
    # CM-11 : chaque narration de Claude est lue à voix haute par la TV, comme celle d'un MJ.
    narrations = [e for e in live.client.get(path(live, 'events'), headers=auth(live)).json()['items']
                  if e['type'] == 'narration.published']
    assert len(narrations) == 3
    plan = live.client.get(path(live, f"voice/{narrations[0]['event_id']}"), headers=auth(live), params={'view': 'tv'})
    assert plan.status_code == 200 and plan.json()['audience'] == 'public' and plan.json()['sentences']
    # L'hôte voit chaque action de Claude dans le journal de sa console (CM-12).
    entries = journal(live)['items']
    assert sum(e['type'] == 'narration.published' and e['summary'].startswith('Narration de Claude') for e in entries) == 3
    assert sum(e['type'] == 'action.completed' for e in entries) == 3


def test_a_narration_never_cites_a_difficulty(table):
    """§13 « Jets cachés » : la difficulté n'apparaît jamais dans la narration (CM-8)."""
    live = table
    designate(live)
    for line in ('Vous réussissez votre jet (DD 14).', 'Il fallait battre un DC 12.', 'La difficulté était de 15.',
                 'Seuil : 10, raté.', 'Difficulty 13, you fail.'):
        assert narrate(live, line, status_ok=False)['error']['code'] == 'hidden_difficulty_cited', line
    narrate(live, 'Vous repérez de justesse la plaque de pression, au DDT près.')
    assert claude_gm.cites_difficulty('Le DD est caché') is False
    # Ni dans le nom de l'orateur, ni dans le libellé d'un jet demandé (affiché aux joueurs).
    assert narrate(live, 'Vous passez.', status_ok=False, speaker='Garde (DD 12)')['error']['code'] == 'hidden_difficulty_cited'
    response = live.client.post(path(live, 'hidden-rolls'), headers=auth(live, 'ai'), json={
        'operation_id': str(uuid4()), 'kind': 'requested', 'expression': '1d20+3', 'difficulty': 15,
        'label': 'Perception (DD 15)', 'target': own(live, live.alice), 'lang': 'fr'})
    assert response.status_code == 422 and response.json()['error']['code'] == 'hidden_difficulty_cited', response.text


def test_replayed_narration_answers_once_and_a_completed_action_is_never_answered_again(table):
    live = table
    designate(live)
    action = act(live)
    wait(live)
    operation = str(uuid4())
    first = narrate(live, 'La porte grince.', operation_id=operation, in_reply_to=[action])
    again = narrate(live, 'La porte grince.', operation_id=operation, in_reply_to=[action])
    assert again == first
    refused = narrate(live, 'La porte grince encore.', status_ok=False, in_reply_to=[action])
    assert refused['error']['code'] == 'action_not_pending'
    events = live.client.get(path(live, 'events'), headers=auth(live)).json()['items']
    assert sum(e['type'] == 'narration.published' for e in events) == 1
    assert sum(e['type'] == 'action.completed' for e in events) == 1


def test_host_sees_suspends_takes_over_and_hands_back_to_claude(table):
    """CM-12 à CM-14 : l'hôte voit chaque action, suspend Claude puis reprend la main ; rien n'est bloqué."""
    live = table
    designate(live)
    suspended = call(live, 'POST', '/ai/suspend', reason='Claude s’égare')
    assert suspended['ai']['suspended'] is True
    action = act(live)
    got = wait(live, timeout_s=1)
    # Désigné avant la suspension, Claude l'apprend à son premier appel ; l'action attend la reprise.
    assert got['status'] == 'suspended' and [e.get('event') for e in got['events']] == ['console.suspended']
    assert action_row(live, action).status == 'queued'
    assert narrate(live, 'Je continue malgré tout.', status_ok=False)['error']['code'] == 'ai_gm_suspended'
    call(live, 'POST', '/ai/resume')
    got = wait(live)
    assert got['status'] == 'active'
    # Il apprend la reprise.
    assert [e['event'] for e in got['events'] if e['type'] == 'control'] == ['console.resumed']
    assert [e['action_id'] for e in got['events'] if e['type'] == 'player_action'] == [action]
    # Reprise en MJ humain : l'action que Claude méditait est close, l'hôte narre, Claude n'écrit plus.
    call(live, 'POST', '/ai/take-over')
    assert action_row(live, action).status == 'cancelled'
    got = wait(live, timeout_s=1)
    assert got['status'] == 'human' and 'repris la main' in got['instructions']
    published = live.client.post(path(live, 'narrations'), headers=auth(live),
                                 json={'operation_id': str(uuid4()), 'text': 'L’hôte reprend le récit.', 'lang': 'fr'})
    assert published.status_code == 200, published.text
    call(live, 'POST', '/ai/resume')
    got = wait(live, timeout_s=1)
    assert got['status'] == 'active'
    assert {'control', 'host_narration'} <= {e['type'] for e in got['events']} or \
        any(e['type'] == 'host_narration' for e in wait(live, timeout_s=1, since_seq=0)['events'])
    kinds = {e['type'] for e in journal(live)['items']}
    assert {'console.driver', 'console.suspended', 'console.taken_over', 'console.resumed', 'action.running'} <= kinds


def test_cut_mid_turn_alerts_the_host_and_never_applies_an_action_twice(table):
    """§13 « Coupure » : client MCP arrêté en plein tour → alerte à l'hôte, bascule possible, aucune action appliquée deux fois."""
    live = table
    designate(live)
    action = act(live)
    roll = request_roll(live)
    wait(live)
    player_roll(live, roll)
    got = wait(live)
    assert any(e['type'] == 'roll_completed' for e in got['events'])
    # Claude se tait en plein tour (limite d'usage, conversation fermée…) : la vigie alerte l'hôte et la table.
    vigil = live.app.state.claude
    with ws(live) as gm, ws(live, 'bob') as bob:
        last = state(live)['last_seq']
        resume(gm, last); resume(bob, last)
        alerted = live.client.portal.call(vigil.check, time.time() + claude_gm.SILENCE_S + 1)
        assert alerted == [live.session_id]
        assert until(gm, 'ai.alert')['payload']['alert'] == 'unresponsive'
        assert until_status(bob, unresponsive=True) == {'thinking': True, 'unresponsive': True}
    assert live.client.portal.call(vigil.check, time.time() + claude_gm.SILENCE_S + 1) == []  # une seule alerte
    assert any(e['type'] == 'ai.alert' for e in journal(live)['items'])
    assert live.app.state.store.ai_control(live.session_id)['unresponsive'] is True
    # Claude revient (nouvelle conversation) : l'action et le jet lui sont redonnés, jamais refaits.
    got = wait(live, timeout_s=1)
    assert [a['action_id'] for a in got['pending']['actions']] == [action] and got['pending']['actions'][0]['redelivered']
    assert [r['hidden_roll_id'] for r in got['pending']['rolls_to_narrate']] == [roll]
    assert not [e for e in got['events'] if e['type'] in ('player_action', 'roll_completed')]
    assert live.app.state.store.ai_control(live.session_id)['unresponsive'] is False
    operation = str(uuid4())
    narrate(live, 'Le piège claque dans le vide.', operation_id=operation, in_reply_to=[action], resolves=[roll])
    narrate(live, 'Le piège claque dans le vide.', operation_id=operation, in_reply_to=[action], resolves=[roll])  # retry
    events = live.client.get(path(live, 'events'), headers=auth(live)).json()['items']
    assert sum(e['type'] == 'narration.published' for e in events) == 1
    rolls = [e for e in events if e['type'] == 'roll.result']
    assert len(rolls) == 1  # un seul dé, celui du joueur


def test_claude_gone_between_turns_or_never_connected_alerts_the_host(table):
    """CM-15 : une action en file que Claude ne vient jamais prendre alerte l'hôte, comme une coupure en plein tour."""
    live = table
    vigil = live.app.state.claude
    later = lambda: time.time() + claude_gm.SILENCE_S + 1  # noqa: E731
    designate(live)
    act(live)  # Claude désigné ne s'est jamais connecté
    assert live.client.portal.call(vigil.check, later()) == [live.session_id]
    wait(live, timeout_s=1)  # il arrive, prend l'action, y répond
    got = wait(live, timeout_s=1)
    narrate(live, 'La crypte est vide.', in_reply_to=[a['action_id'] for a in got['pending']['actions']])
    assert live.client.portal.call(vigil.check, later()) == []  # rien en attente : pas d'alerte
    act(live, text='Je descends l’escalier')  # puis il se tait entre deux tours (limite d'usage)
    store, status = live.app.state.store, live.app.state.store.lifecycle_status
    store.lifecycle_status = lambda db, session: 'paused'  # partie en pause : son silence est normal
    assert live.client.portal.call(vigil.check, later()) == []
    store.lifecycle_status = status
    assert live.client.portal.call(vigil.check, later()) == [live.session_id]


def test_a_long_backlog_is_handed_over_in_batches_without_losing_anything(table):
    """Après une longue absence, le journal arrive par lots : le curseur ne saute jamais un événement non remis."""
    live = table
    designate(live)
    wait(live, timeout_s=1)
    count = claude_gm.LOG_BATCH + 5
    with ws(live, 'alice') as alice:
        resume(alice, state(live)['last_seq'])
        for n in range(count):
            alice.send_json({'v': 1, 'type': 'chat.send', 'request_id': str(uuid4()),
                             'payload': {'operation_id': str(uuid4()), 'text': f'Message {n}'}})
            until(alice, 'chat.message')
    first, second = wait(live, timeout_s=1), wait(live, timeout_s=1)
    texts = [e['text'] for e in first['events'] + second['events'] if e['type'] == 'chat']
    assert len(first['events']) == claude_gm.LOG_BATCH and texts == [f'Message {n}' for n in range(count)]


def test_choosing_a_claude_again_keeps_the_actions_it_had_taken(table):
    """Rechoisir un Claude dans la console ne perd pas les actions en cours : elles reviennent en file pour lui."""
    live = table
    designate(live)
    action = act(live)
    wait(live)
    assert action_row(live, action).status == 'running'
    designate(live)
    assert action_row(live, action).status == 'queued'
    got = wait(live)
    assert [e['action_id'] for e in got['events'] if e['type'] == 'player_action'] == [action]


def test_switching_back_to_the_internal_ai_gm_requeues_unanswered_actions(table):
    """Bascule (CM-15) : rien de ce que Claude avait pris n'est perdu ni bloqué."""
    live = table
    from tests.test_console import link

    async def stop():
        live.app.state.agents.dispatcher.cancel()  # le test pilote la file lui-même
    live.client.portal.call(stop)
    store = live.app.state.store
    designate(live)
    action = act(live)
    wait(live)
    assert action_row(live, action).status == 'running'
    # Sans MJ IA interne relié, l'action est close plutôt que de bloquer la file.
    call(live, 'POST', '/ai/driver', driver='internal')
    assert action_row(live, action).status == 'cancelled'
    # Avec lui, elle revient en file et c'est lui qui la traite.
    link(live)
    designate(live)
    action = act(live)
    wait(live)
    call(live, 'POST', '/ai/driver', driver='internal')
    assert action_row(live, action).status == 'queued'
    assert store.pending_action_sessions() == [live.session_id]
    assert store.claim_action(live.session_id).id == action.removeprefix('action/')
    with Session(store.engine) as db:
        assert db.exec(select(claude_gm.ClaudeClaim)).all() == []


def test_host_retracts_a_claude_narration(table):
    live = table
    designate(live)
    receipt = narrate(live, 'Le gardien vous révèle le nom du coupable.', speaker='Le gardien')
    entry = next(e for e in journal(live)['items'] if e['type'] == 'narration.published')
    assert entry['undoable'] and entry['summary'].startswith('Narration de Claude (Le gardien)')
    with ws(live, 'alice') as alice:
        resume(alice, state(live)['last_seq'])
        undone = call(live, 'POST', '/undo', entry_id=entry['undo_target'], expected_version=state(live)['version'])
        assert undone['retracted'] == receipt['event_id']
        assert until(alice, 'narration.retracted')['payload'] == {'event_id': receipt['event_id']}
    plan = live.client.get(path(live, f"voice/{receipt['event_id']}"), headers=auth(live), params={'view': 'tv'})
    assert plan.status_code == 404  # plus jamais lue à voix haute
    entry = next(e for e in journal(live)['items'] if e['type'] == 'narration.published')
    assert entry['undone'] and not entry['undoable']
    assert any(e['type'] == 'control' for e in wait(live, timeout_s=1, since_seq=0)['events'])


def test_summary_and_current_state_let_a_new_conversation_pick_up_the_thread(table):
    """CM-10 : reprendre le fil sans la mémoire de la conversation."""
    live = table
    designate(live)
    action = act(live)
    wait(live)
    narrate(live, 'Vous entrez dans la crypte des Brumes.', in_reply_to=[action])
    failed, saved = claude(live, 'claude_write_summary', operation_id=str(uuid4()), text='Le groupe a trouvé la crypte.')
    assert not failed
    pending = act(live, 'bob', 'Je garde l’entrée')
    failed, summary = claude(live, 'claude_session_summary')
    assert not failed
    assert summary['saved_summaries'][0]['text'] == 'Le groupe a trouvé la crypte.'
    assert summary['recent_narrations'][-1]['text'] == 'Vous entrez dans la crypte des Brumes.'
    assert [a['status'] for a in summary['recent_actions']] == ['completed', 'queued']
    failed, current = claude(live, 'claude_current_state')
    assert not failed and current['status'] == 'active' and current['mode'] in ('narration', 'exploration', 'combat')
    assert current['session_state'] == 'running' and {p['player_sub'] for p in current['players']} == {live.alice.id, live.bob.id}
    # L'état courant ne prend rien : l'action de Bob attend toujours l'outil d'attente.
    assert action_row(live, pending).status == 'queued'
    assert [e['type'] for e in wait(live)['events']] == ['player_action']
    # Le résumé écrit est réservé au MJ : les joueurs ne le reçoivent jamais.
    player_events = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items']
    assert not [e for e in player_events if e['type'] == 'ai.summary']


def test_an_existing_database_gains_the_claude_tables(tmp_path):
    from rpg_table.store import Store
    url = 'sqlite:///' + str(tmp_path / 'table.sqlite')
    store = Store(url)
    with store.engine.begin() as connection:
        connection.execute(text('DROP TABLE claudelink'))
        connection.execute(text('DROP TABLE claudeclaim'))
        connection.execute(text('UPDATE table_schema_version SET version=13'))
    store.engine.dispose()
    upgraded = Store(url)
    with upgraded.engine.connect() as connection:
        assert connection.execute(text('SELECT version FROM table_schema_version')).scalar() == LATEST
        assert {'claudelink', 'claudeclaim'} <= set(inspect(connection).get_table_names())
    upgraded.engine.dispose()


def test_claude_lookups_are_journaled_for_the_host_only(table):
    """CM-12 : chaque outil appelé par Claude, lectures comprises, avec ses paramètres et son résultat."""
    live = table
    designate(live)
    failed, body = claude(live, 'claude_log_tool', tool='gm_get_scene', arguments='{"scene_id": "scene/crypte"}')
    assert not failed, body
    claude(live, 'claude_log_tool', tool='gm_get_npc', arguments='{"npc_id": "npc/x"}', code='not_found')
    entries = [e for e in journal(live)['items'] if e['type'] == 'ai.tool']
    assert [e['summary'] for e in entries] == ['Claude consulte : get_npc ({"npc_id": "npc/x"}) — refusé (not_found)',
                                               'Claude consulte : get_scene ({"scene_id": "scene/crypte"})']
    assert all(e['hidden'] and e['at'] for e in entries)
    player = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items']
    assert not [e for e in player if e['type'] == 'ai.tool']
    assert claude(live, 'claude_log_tool', 'alice', tool='gm_get_scene')[1]['error']['code'] == 'forbidden'
