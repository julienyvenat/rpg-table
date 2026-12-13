"""Console de l'hôte v1.2 (H-4 à H-7) avec le vrai hub : journal du MJ IA, commandes, relève et réglages.

Tests par rôle : la console est réservée à l'hôte (MJ humain de la campagne). Le MJ IA (jeton de service de gm-agents),
les joueurs et la TV n'y ont pas accès ; la suspension refuse toute écriture du MJ IA en REST, en MCP et en WebSocket ;
les joueurs ne reçoivent que l'indicateur public « MJ IA en pause / l'hôte a la main ».
"""
import asyncio
import json
import time
from uuid import uuid4

import pytest
from sqlmodel import Session

from rpg_table.migrations import LATEST
from rpg_table.console import Console
from rpg_table.errors import TableError
from tests.test_battlemap import operation
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import command, ws
from tests.test_voice_private import gm_agents_token
from tests.test_gm_views_v12 import tool

WHISPER = 'AI_WHISPER_SECRET_DOOR'


def ai_campaign(live, gm_type='ai'):
    from rpg_hub.core.campaigns import Campaign
    with Session(live.accounts.engine) as db:
        campaign = db.get(Campaign, live.campaign.id)
        campaign.gm_type = gm_type
        db.add(campaign); db.commit()


@pytest.fixture
def console(live):
    ai_campaign(live)
    live.tokens['ai'] = gm_agents_token(live)
    return live


def state(live, who='gm'):
    return live.client.get(path(live, 'state'), headers=auth(live, who)).json()


def call(live, method, suffix, who='gm', status=200, **body):
    response = live.client.request(method, path(live, 'console' + suffix), headers=auth(live, who),
                                   json={'operation_id': str(uuid4())} | body if method != 'GET' else None)
    assert response.status_code == status, response.text
    return response.json()


def ai_mode(live, mode, status=200):
    response = live.client.post(path(live, 'mode'), headers=auth(live, 'ai'), json=operation(state(live)['version']) | {'mode': mode})
    assert response.status_code == status, response.text
    return response.json()


def until_pong(socket):
    socket.send_json(command('ping', {}))
    types = []
    for _ in range(30):
        event = socket.receive_json()
        if event['type'] == 'pong':
            return types
        types.append(event['type'])
    raise AssertionError('Expected pong')


def journal(live, who='gm', status=200):
    return call(live, 'GET', '/journal', who, status)


def test_console_is_reserved_to_the_host(console):
    live = console
    assert call(live, 'GET', '')['ai'] == {'suspended': False, 'controller': 'ai', 'updated_by': None, 'updated_at': None, 'reason': None,
                                           'driver': 'internal', 'claude': None, 'assistants': []}
    assert journal(live)['items'] == []
    for who, status in (('alice', 403), ('bob', 403), ('ai', 403), ('outsider', 404)):
        call(live, 'GET', '', who, status)
        journal(live, who, status)
        call(live, 'POST', '/ai/suspend', who, status)
        call(live, 'POST', '/ai/take-over', who, status)
        call(live, 'PUT', '/relief', who, status, order=[{'kind': 'ai'}])
        call(live, 'PATCH', '/settings', who, status, return_delay_minutes=20)
        # Délai avant de passer le tour d'un joueur déconnecté (messages guidés, lot 2) : l'hôte seul le règle.
        call(live, 'PATCH', '/settings', who, status, turn_pause_seconds=30)
    call(live, 'GET', '/settings', 'alice', 403)
    assert call(live, 'GET', '')['revision'] == 0


def test_the_tv_never_reaches_the_console(console):
    live = console
    tv = {'sub': 'tv/x', 'token_use': 'tv', 'scope': ['table:read'], 'exp': 9e9, 'campaigns': {}, '_tv_session': live.session_id}
    with pytest.raises(TableError) as error:
        asyncio.run(Console(live.app.state.rooms).host(tv, live.session_id, str(uuid4())))
    assert error.value.status == 403


def test_suspended_ai_gm_cannot_write_through_rest_mcp_or_websocket(console):
    live = console
    ai_mode(live, 'exploration')
    with ws(live, 'alice') as alice:
        resume(alice, state(live)['last_seq'])
        suspended = call(live, 'POST', '/ai/suspend', reason='Le MJ IA tourne en rond')
        assert suspended['ai']['suspended'] is True and suspended['ai']['controller'] == 'ai'
        # Players only learn that the AI GM is paused: no reason, no host detail.
        event = until(alice, 'console.suspended')
        assert event['payload'] == {'suspended': True, 'controller': 'ai'} and 'tourne' not in json.dumps(event)
    refused = ai_mode(live, 'combat', 409)
    assert refused['error']['code'] == 'ai_gm_suspended'
    mcp = tool(live, 'ai', 'set_mode', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                                        'expected_version': state(live)['version'], 'mode': 'combat'})
    assert mcp['isError'] and mcp['structuredContent']['error']['code'] == 'ai_gm_suspended'
    whisper = tool(live, 'ai', 'send_private_message', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                                                        'to': live.alice.id, 'text': WHISPER})
    assert whisper['isError']
    roll = live.client.post(path(live, 'rolls'), headers=auth(live, 'ai'),
                            json={'operation_id': str(uuid4()), 'expression': '1d20', 'visibility': 'gm', 'reason': 'Perception'})
    assert roll.status_code == 409
    with live.client.websocket_connect(path(live), headers=auth(live, 'ai'), subprotocols=['rpg-table.v1']) as ai:
        resume(ai, state(live)['last_seq'])
        ai.send_json(command('mode.set', operation(state(live)['version']) | {'mode': 'combat'}))
        assert until(ai, 'error')['payload']['error']['code'] == 'ai_gm_suspended'
    # The suspended AI GM still reads the table, and the host still forces the mode.
    assert not tool(live, 'ai', 'get_table_state', {'session_id': live.session_id}).get('isError')
    assert live.client.post(path(live, 'mode'), headers=auth(live), json=operation(state(live)['version']) | {'mode': 'combat'}).status_code == 200
    assert state(live, 'alice')['mode'] == 'combat'
    resumed = call(live, 'POST', '/ai/resume')
    assert resumed['ai']['suspended'] is False and resumed['ai']['controller'] == 'ai'
    ai_mode(live, 'narration')
    assert state(live, 'alice')['mode'] == 'narration'
    types = [item['type'] for item in journal(live)['items']]
    assert {'console.suspended', 'console.resumed'} <= set(types)


def test_suspend_is_idempotent_and_an_operation_id_is_never_reused(console):
    live = console
    body = {'operation_id': str(uuid4()), 'reason': 'pause'}
    first = live.client.post(path(live, 'console/ai/suspend'), headers=auth(live), json=body).json()
    assert live.client.post(path(live, 'console/ai/suspend'), headers=auth(live), json=body).json() == first
    changed = live.client.post(path(live, 'console/ai/suspend'), headers=auth(live), json=body | {'reason': 'autre'})
    assert changed.status_code == 409
    reused = live.client.post(path(live, 'mode'), headers=auth(live), json={'operation_id': body['operation_id'],
                                                                             'expected_version': state(live)['version'], 'mode': 'combat'})
    assert reused.status_code == 409
    assert call(live, 'GET', '')['revision'] == 1


def test_human_gm_session_has_no_ai_gm_to_suspend(live):
    live.tokens['ai'] = gm_agents_token(live)
    assert call(live, 'POST', '/ai/suspend', status=409)['error']['code'] == 'human_gm_session'
    # Settings and relief order remain available to the human GM (PS-17: "réglable par le MJ ou l'hôte").
    assert call(live, 'PATCH', '/settings', return_delay_minutes=25)['settings']['return_delay_minutes'] == 25


def test_journal_lists_ai_actions_hidden_rolls_whispers_and_forced_modes(console):
    live = console
    ai_mode(live, 'exploration')
    hidden = live.client.post(path(live, 'rolls'), headers=auth(live, 'ai'),
                              json={'operation_id': str(uuid4()), 'expression': '1d20+3', 'visibility': 'gm', 'reason': 'Perception passive'})
    assert hidden.status_code == 200, hidden.text
    whisper = tool(live, 'ai', 'send_private_message', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                                                        'to': live.alice.id, 'text': WHISPER})
    assert not whisper.get('isError'), whisper
    assert live.client.post(path(live, 'mode'), headers=auth(live), json=operation(state(live)['version']) | {'mode': 'combat'}).status_code == 200
    items = journal(live)['items']
    summaries = [item['summary'] for item in items]
    assert summaries[0] == 'Mode : Combat (forcé par l’hôte)' and items[0]['actor'] == 'host'
    assert 'Mode : Exploration' in summaries
    roll = next(item for item in items if item['kind'] == 'roll')
    assert roll['hidden'] is True and roll['summary'].startswith('Jet caché 1d20+3 = ') and roll['actor'] == 'ai'
    message = next(item for item in items if item['kind'] == 'message')
    assert message['hidden'] and WHISPER in message['summary'] and message['detail']['to'] == live.alice.id
    # Newest first; the journal itself stays with the host: Bob sees neither the whisper nor the hidden roll.
    assert [item['at'] for item in items] == sorted((item['at'] for item in items), reverse=True)
    bob = live.client.get(path(live, 'events'), headers=auth(live, 'bob')).text
    assert WHISPER not in bob and 'Perception passive' not in bob


def test_host_undoes_the_ai_gm_last_change_but_never_over_a_newer_one(console):
    live = console
    ai_mode(live, 'exploration')
    ai_mode(live, 'combat')
    items = journal(live)['items']
    last, older = [item for item in items if item['kind'] == 'state'][:2]
    assert last['undoable'] and last['undo_target'] == last['id'] and not older['undoable']
    with ws(live, 'alice') as alice:
        resume(alice, state(live)['last_seq'])
        undone = call(live, 'POST', '/undo', entry_id=last['id'], expected_version=state(live)['version'])
        assert until(alice, 'state.updated')['payload']['state']['mode'] == 'exploration'
    assert state(live)['mode'] == 'exploration' and undone['version'] == state(live)['version']
    items = journal(live)['items']
    assert items[0]['type'] == 'console.undo' and items[0]['actor'] == 'host'
    assert next(item for item in items if item['id'] == last['id'])['undone'] is True
    again = call(live, 'POST', '/undo', status=409, entry_id=last['id'], expected_version=state(live)['version'])
    assert again['error']['code'] == 'undo_superseded'
    older_undo = call(live, 'POST', '/undo', status=409, entry_id=older['id'], expected_version=state(live)['version'])
    assert older_undo['error']['code'] == 'undo_superseded'
    # A host change is never "undone" as if it were the AI GM's, and players never undo anything.
    assert live.client.post(path(live, 'mode'), headers=auth(live), json=operation(state(live)['version']) | {'mode': 'narration'}).status_code == 200
    host_change = journal(live)['items'][0]
    assert call(live, 'POST', '/undo', status=409, entry_id=host_change['id'],
                expected_version=state(live)['version'])['error']['code'] == 'undo_unavailable'
    call(live, 'POST', '/undo', 'alice', 403, entry_id=host_change['id'], expected_version=state(live)['version'])


def link(live):
    store = live.app.state.store
    store.reserve_link(live.session_id, live.gm.id, str(uuid4()), {'table_session_id': live.session_id})
    store.complete_link(live.session_id, str(uuid4()))


def own(live, user):
    from rpg_hub.core.campaigns import Membership
    with Session(live.accounts.engine) as db:
        return db.get(Membership, (live.campaign.id, user.id)).character_ref


def queue(live, who, status=202):
    return live.client.post(path(live, 'actions'), headers=auth(live, who), json={
        'operation_id': str(uuid4()), 'text': 'Je fouille la crypte', 'character_ref': own(live, getattr(live, who))})


def test_queued_actions_wait_while_suspended_and_take_over_sends_players_to_the_host(console, monkeypatch):
    live = console
    link(live)

    async def sheet(ref, context, rid, owners=None):
        return {'name': 'Alice la brave'}
    monkeypatch.setattr(live.app.state.sources, 'character', sheet, raising=False)
    calls = []

    async def request(method, url, rid, *, body=None, subject=None, timeout=None):
        calls.append((method, url.rsplit('/', 1)[-1], body['subject_sub']))
        return {}
    monkeypatch.setattr(live.app.state.agents.client, 'request', request)
    store = live.app.state.store
    async def stop():
        live.app.state.agents.dispatcher.cancel()  # the test drives the queue itself
    live.client.portal.call(stop)
    suspend = {'operation_id': str(uuid4())}
    first = live.client.post(path(live, 'console/ai/suspend'), headers=auth(live), json=suspend).json()
    assert first['agents_synced'] is True
    queued = queue(live, 'alice')
    assert queued.status_code == 202, queued.text
    assert store.pending_action_sessions() == [] and store.claim_action(live.session_id) is None
    # The host cancels the queued action from the journal ("annuler une action").
    entry = next(item for item in journal(live)['items'] if item['type'] == 'action.queued')
    assert entry['undoable'] and entry['undo_target'] == queued.json()['action_id']
    cancelled = call(live, 'POST', '/undo', entry_id=entry['undo_target'], expected_version=state(live)['version'])
    assert cancelled['status'] == 'cancelled'
    second = queue(live, 'bob')
    assert second.status_code == 202, second.text
    call(live, 'POST', '/ai/resume')
    assert store.pending_action_sessions() == [live.session_id]
    # gm-agents is told as well: it refuses turns while suspended (defence in depth), resumes before the table does.
    assert calls == [('POST', 'suspend', live.gm.id), ('POST', 'resume', live.gm.id)]
    assert abs(store.ai_resumed_at(live.session_id) - time.time()) < 60  # queued actions wait from the resumption on
    # A late retry of the first suspension returns its receipt and changes nothing (no gm-agents call either).
    assert live.client.post(path(live, 'console/ai/suspend'), headers=auth(live), json=suspend).json() == first
    assert call(live, 'GET', '')['ai']['suspended'] is False and len(calls) == 2
    claimed = store.claim_action(live.session_id)
    assert claimed.id == second.json()['action_id'].removeprefix('action/')
    store.update_action(claimed.id, status='completed')
    # The host takes over as human GM: the AI GM stays suspended and player actions go to the host.
    taken = call(live, 'POST', '/ai/take-over')
    assert taken['ai'] == taken['ai'] | {'suspended': True, 'controller': 'human'}
    refused = queue(live, 'alice')
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'human_gm_control'
    assert store.ai_control(live.session_id) == {'suspended': True, 'controller': 'human'}
    call(live, 'POST', '/ai/resume')
    assert queue(live, 'alice').status_code == 202


def test_relief_order_is_set_by_the_host_and_a_pending_relief_can_be_cancelled_or_redirected(console):
    live = console
    order = [{'kind': 'claude', 'subject': live.alice.id}, {'kind': 'ai'}, {'kind': 'human', 'subject': live.gm.id}]
    saved = call(live, 'PUT', '/relief', order=order)
    assert saved['relief'] == {'order': [order[0], {'kind': 'ai', 'subject': None}, order[2]], 'pending': None}
    call(live, 'PUT', '/relief', status=422, order=[{'kind': 'ai'}, {'kind': 'ai'}])
    call(live, 'PUT', '/relief', status=422, order=[{'kind': 'human', 'subject': live.outsider.id}])
    call(live, 'PUT', '/relief', status=422, order=[{'kind': 'claude'}])
    call(live, 'PUT', '/relief', status=422, order=[{'kind': 'ai', 'subject': live.gm.id}])
    assert call(live, 'POST', '/relief/decision', status=409, decision='cancel')['error']['code'] == 'relief_not_pending'
    # The automatic relief (YVE-72) announces the next GM; players never see the console's relief events.
    with ws(live, 'bob') as bob, ws(live) as gm:
        last = state(live)['last_seq']
        resume(bob, last); resume(gm, last)
        announced = call(live, 'POST', '/relief/announce', 'ai')
        assert announced['relief']['pending']['to'] == order[0]
        assert until(gm, 'console.relief_announced')['payload']['pending']['to'] == order[0]
        chosen = call(live, 'POST', '/relief/decision', decision='choose', to={'kind': 'ai'})
        assert chosen['relief']['pending']['to'] == {'kind': 'ai', 'subject': None} and chosen['relief']['pending']['chosen']
        call(live, 'POST', '/relief/decision', decision='cancel')
        assert not [t for t in until_pong(bob) if t.startswith('console.')]
    assert call(live, 'GET', '')['relief']['pending'] is None
    call(live, 'POST', '/relief/decision', 'alice', 403, decision='cancel')
    call(live, 'POST', '/relief/announce', 'alice', 403)
    # A pending relief, maybe redirected by the host, is never overwritten by a new announcement.
    call(live, 'POST', '/relief/announce', 'ai')
    call(live, 'POST', '/relief/decision', decision='choose', to={'kind': 'human', 'subject': live.gm.id})
    assert call(live, 'POST', '/relief/announce', 'ai', 409)['error']['code'] == 'relief_pending'
    assert call(live, 'GET', '')['relief']['pending']['to'] == {'kind': 'human', 'subject': live.gm.id}
    call(live, 'POST', '/relief/decision', decision='cancel')
    # A suspended AI GM announces nothing.
    call(live, 'POST', '/ai/suspend')
    assert call(live, 'POST', '/relief/announce', 'ai', 409)['error']['code'] == 'ai_gm_suspended'
    call(live, 'POST', '/ai/resume')
    types = [item['type'] for item in journal(live)['items'] if item['kind'] == 'command']
    assert types[-4:] == ['console.relief_cancelled', 'console.relief_chosen', 'console.relief_announced', 'console.relief']


def test_settings_from_the_hub_seed_once_then_the_host_and_the_ai_gm_read_them(console):
    live = console
    console_service = live.app.state.console
    from rpg_table.console import SeedSettings
    assert console_service.seed(live.session_id, SeedSettings(return_delay_minutes=30, assistance_all=False))
    assert not console_service.seed(live.session_id, SeedSettings(return_delay_minutes=10))
    settings = call(live, 'GET', '/settings')
    assert settings['return_delay_minutes'] == 30 and settings['assistance'] == {'all': False, 'players': {}}
    assert settings['effective'] == {live.alice.id: False, live.bob.id: False}
    updated = call(live, 'PATCH', '/settings', assistance_all=True, assistance_players={live.bob.id: False})
    assert updated['settings'] == {'return_delay_minutes': 30, 'assistance': {'all': True, 'players': {live.bob.id: False}},
                                   'turn_pause_seconds': 60}
    ai = tool(live, 'ai', 'get_game_settings', {'session_id': live.session_id})
    assert not ai.get('isError'), ai
    assert ai['structuredContent']['effective'] == {live.alice.id: True, live.bob.id: False}
    assert tool(live, 'alice', 'get_game_settings', {'session_id': live.session_id})['isError']
    call(live, 'PATCH', '/settings', status=422, assistance_players={live.gm.id: False})
    call(live, 'PATCH', '/settings', status=422, return_delay_minutes=2)
    for seconds in (9, 601, 30.5, True):
        call(live, 'PATCH', '/settings', status=422, turn_pause_seconds=seconds)
    assert call(live, 'PATCH', '/settings', turn_pause_seconds=90)['settings']['turn_pause_seconds'] == 90
    assert console_service.turn_pause_seconds(live.session_id) == 90
    call(live, 'PATCH', '/settings', status=422)
    cleared = call(live, 'PATCH', '/settings', assistance_players={live.bob.id: None}, return_delay_minutes=20)
    assert cleared['settings'] == {'return_delay_minutes': 20, 'assistance': {'all': True, 'players': {}},
                                   'turn_pause_seconds': 90}
    # A settings change is the host's alone, and stays out of the players' feed.
    with ws(live, 'alice') as alice:
        resume(alice, state(live)['last_seq'])
        call(live, 'PATCH', '/settings', return_delay_minutes=45)
        assert not [t for t in until_pong(alice) if t.startswith('console.')]
    assert 'console.settings' not in live.client.get(path(live, 'events'), headers=auth(live, 'alice')).text
    assert 'console.settings' in live.client.get(path(live, 'events'), headers=auth(live)).text


def test_the_host_narrates_only_after_taking_over(console):
    live = console

    def narrate(status):
        response = live.client.post(path(live, 'narrations'), headers=auth(live),
                                    json={'operation_id': str(uuid4()), 'text': 'La crypte s’effondre.', 'visibility': 'public', 'lang': 'fr'})
        assert response.status_code == status, response.text
        return response.json()
    assert narrate(409)['error']['code'] == 'human_gm_required'
    call(live, 'POST', '/ai/suspend')
    assert narrate(409)['error']['code'] == 'human_gm_required'  # a pause alone does not hand the story over
    call(live, 'POST', '/ai/take-over')
    narrate(200)
    call(live, 'POST', '/ai/resume')
    narrate(409)


def test_a_version_12_database_gains_the_console_tables(tmp_path):
    from sqlalchemy import inspect, text
    from rpg_table.store import Store
    url = 'sqlite:///' + str(tmp_path / 'legacy.sqlite')
    store = Store(url)
    with store.engine.begin() as connection:
        connection.execute(text('DROP TABLE consolestate'))
        connection.execute(text('DROP TABLE consolereceipt'))
        connection.execute(text('UPDATE table_schema_version SET version=12'))
    store.engine.dispose()
    upgraded = Store(url)
    with upgraded.engine.connect() as connection:
        assert connection.execute(text('SELECT version FROM table_schema_version')).scalar() == LATEST
        assert {'consolestate', 'consolereceipt'} <= set(inspect(connection).get_table_names())
    upgraded.engine.dispose()


def test_prepare_from_the_hub_seeds_the_settings_once(console, monkeypatch):
    live = console

    async def unavailable(*args, **kwargs):
        raise TableError(503)  # gm-agents is not part of this stack: the preparation reports it, settings still land
    monkeypatch.setattr(live.app.state.agents.client, 'request', unavailable)

    def prepare(settings):
        response = live.client.post(path(live, 'prepare'), headers=auth(live), json={'lang': 'fr', 'settings': settings})
        assert response.status_code == 200, response.text
    prepare({'return_delay_minutes': 30, 'assistance_all': False})
    assert call(live, 'GET', '/settings')['return_delay_minutes'] == 30
    call(live, 'PATCH', '/settings', return_delay_minutes=40)
    # « Réessayer » resends the launch settings: the host's console changes win.
    prepare({'return_delay_minutes': 30, 'assistance_all': False})
    settings = call(live, 'GET', '/settings')
    assert settings['return_delay_minutes'] == 40 and settings['assistance']['all'] is False
    bad = live.client.post(path(live, 'prepare'), headers=auth(live), json={'lang': 'fr', 'settings': {'return_delay_minutes': 1}})
    assert bad.status_code == 422
    assert live.client.post(path(live, 'prepare'), headers=auth(live, 'alice'), json={'lang': 'fr'}).status_code == 403
