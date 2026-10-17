"""Human GM publishes; AI advice stays private and applies no mechanics.

All identities, source reads, mutations, receipts and dice use actual services.
Only the LLM output is scripted, through the shared integration launcher.
"""
import json
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pytest
from websockets.sync.client import connect

from tests.support.battlemap_stack import ROOT, missing_reason
from tests.support.human_stack import human_world


def test_human_gm_real_narration_private_consultations_and_no_effects(tmp_path):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    if not (ROOT / 'rpg-gm-agents' / '.venv' / 'bin' / 'python').exists():
        pytest.skip('rpg-gm-agents runtime absent')
    with human_world(tmp_path) as world:
        client, base = world.client, world.base
        assert client.post(base + '/table', headers=world.gm).status_code == 201
        setup = client.post(base + '/agent-session', headers=world.gm, json={'operation_id': str(uuid4())})
        assert setup.status_code in (200, 201), setup.text
        gm_session = setup.json()['gm_session_id']
        initial_calls = world.llm(op='calls')['calls']
        player_action = {'operation_id': str(uuid4()), 'text': 'I open the door.', 'character_ref': world.ref}
        denied = client.post(base + '/actions', headers=world.player, json=player_action)
        assert denied.status_code == 409, denied.text
        assert world.llm(op='calls')['calls'] == initial_calls
        narration = {'operation_id': str(uuid4()), 'text': 'OFFICIAL_PUBLIC: The innkeeper opens the door.',
                     'visibility': 'public', 'lang': 'en'}
        assert client.post(base + '/narrations', headers=world.player, json=narration).status_code == 403
        ws_url = world.table_url.replace('http:', 'ws:') + base + '/ws'

        def receive_until(ws, predicate):
            events = []
            for _ in range(100):
                event = json.loads(ws.recv(timeout=20))
                assert 'GM_SECRET' not in str(event), event
                events.append(event)
                if predicate(event):
                    return events
            pytest.fail('Expected public event did not arrive')

        def view(action_id):
            response = client.get(base + '/actions/' + action_id.removeprefix('action/'), headers=world.gm)
            assert response.status_code == 200, response.text
            return response.json()

        def complete(action_id):
            deadline = monotonic() + 40
            while monotonic() < deadline:
                action = view(action_id)
                if action['status'] in ('completed', 'failed', 'cancelled', 'uncertain'):
                    assert action['status'] == 'completed', action
                    return action
                sleep(.05)
            pytest.fail('Private consultation did not finish: ' + str(action))

        character_token = world.stack.user_token('alice', 'characters')
        character_path = '/api/v1/characters/' + world.stack.seed['character_id']
        before_sheet = world.stack.api('characters', 'GET', character_path, character_token).json()
        with connect(ws_url, additional_headers=world.player, subprotocols=['rpg-table.v1']) as ws:
            ws.send(json.dumps({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}}))
            official = client.post(base + '/narrations', headers=world.gm, json=narration)
            assert official.status_code == 200, official.text
            official_id = official.json()['event_id']
            public_events = receive_until(ws, lambda event: event.get('event_id') == official_id)
            assert public_events[-1]['type'] == 'narration.published'
            assert public_events[-1]['payload']['text'] == narration['text']
            repeated = client.post(base + '/narrations', headers=world.gm, json=narration)
            assert repeated.status_code == 200 and repeated.json() == official.json()
            changed = client.post(base + '/narrations', headers=world.gm, json=dict(narration, text='Changed text'))
            assert changed.status_code == 409
            private_narration = dict(narration, operation_id=str(uuid4()), visibility='gm', text='GM_SECRET_OFFICIAL')
            private = client.post(base + '/narrations', headers=world.gm, json=private_narration)
            assert private.status_code == 200, private.text
            chat = client.post(base + '/chat', headers=world.player,
                json={'operation_id': str(uuid4()), 'text': 'A chat message is not an AI action.'})
            assert chat.status_code == 200, chat.text
            receive_until(ws, lambda event: event['type'] == 'chat.message')
            assert world.llm(op='calls')['calls'] == initial_calls
            baseline_events = client.get(base + '/events', headers=world.player).json()
            assert 'GM_SECRET' not in str(baseline_events)
            baseline_actions = client.get(base + '/actions', headers=world.player).json()
            assert baseline_actions['total'] == 0
            results = {}
            for kind in ('narrator', 'scene', 'arbiter'):
                assert world.llm(op='consult_script', kind=kind) == {'ok': True}
                body = {'operation_id': str(uuid4()), 'text': 'GM_SECRET_REQUEST_' + kind, 'lang': 'en'}
                if kind == 'arbiter':
                    body['character_ref'] = world.ref
                if kind == 'narrator':
                    body['scene_context'] = 'GM_SECRET_SCENE_CONTEXT'
                denied = client.post(base + '/consult/' + kind, headers=world.player, json=body)
                assert denied.status_code == 403, denied.text
                response = client.post(base + '/consult/' + kind, headers=world.gm, json=body)
                assert response.status_code == 202, response.text
                action_id = response.json()['action_id']
                action = complete(action_id)
                result = action['result']
                assert result['kind'] == kind and result['visibility'] == 'gm' and result['applied'] is False
                assert 'GM_SECRET' in str(result), result
                calls = world.llm(op='calls')['calls']
                retry = client.post(base + '/consult/' + kind, headers=world.gm, json=body)
                assert retry.status_code == 202 and retry.json()['action_id'] == action_id
                assert complete(action_id) == action
                assert world.llm(op='calls')['calls'] == calls
                assert client.get(base + '/actions/' + action_id.removeprefix('action/'), headers=world.player).status_code == 404
                listing = client.get(base + '/actions?limit=1&offset=0', headers=world.player).json()
                assert listing['total'] == 0 and listing['items'] == []
                results[kind] = (body, action_id, result)
            # A public marker flushes the live WS queue: no private queued,
            # running, result, terminal or roll event may have crossed it.
            marker = dict(narration, operation_id=str(uuid4()), text='OFFICIAL_PUBLIC: End of private advice.')
            marker_response = client.post(base + '/narrations', headers=world.gm, json=marker)
            assert marker_response.status_code == 200, marker_response.text
            receive_until(ws, lambda event: event.get('event_id') == marker_response.json()['event_id'])
        after_sheet = world.stack.api('characters', 'GET', character_path, character_token).json()
        assert after_sheet['version'] == before_sheet['version']
        assert after_sheet['state'] == before_sheet['state']
        # The actual GM service's persistent turn history remains empty.
        gm_user = world.stack.user_token('admin', 'gm-agents')
        turns = httpx.get(world.gm_url + '/api/v1/sessions/' + gm_session + '/turns',
            headers={'Authorization': 'Bearer ' + gm_user}, timeout=10, trust_env=False)
        assert turns.status_code == 200 and turns.json()['total'] == 0, turns.text
        assert world.llm(op='calls')['turn_posts'] == 0
        gm_rolls = client.get(base + '/rolls', headers=world.gm)
        assert gm_rolls.status_code == 200 and gm_rolls.json()['total'] == 1, gm_rolls.text
        assert gm_rolls.json()['items'][0]['payload']['visibility'] == 'gm'
        assert client.get(base + '/rolls', headers=world.player).json()['total'] == 0
        public = client.get(base + '/events?limit=1', headers=world.player)
        assert public.status_code == 200 and public.json()['total'] == baseline_events['total'] + 1
        gm_events = client.get(base + '/events', headers=world.gm)
        assert 'GM_SECRET_ADVICE' in gm_events.text and 'GM_SECRET_SCENE' in gm_events.text
        # Call the actual upstream cached receipt with its original machine
        # delegation and stable operation: it must return without another LLM.
        issued = httpx.post(world.stack.urls['hub'] + '/api/v1/auth/service-token', json={
            'service': 'table', 'secret': world.settings.hub_secret_file.read_text(),
            'audience': 'rpg-gm-agents', 'scopes': ['gm-agents:run']}, timeout=10, trust_env=False)
        assert issued.status_code == 200, issued.text
        machine = {'Authorization': 'Bearer ' + issued.json()['access_token']}
        for kind, (body, action_id, result) in results.items():
            stored = world.app.state.store.get_action(world.stack.seed['session_id'], action_id.removeprefix('action/'))
            upstream = {'session_id': gm_session, 'subject_sub': world.stack.hub['admin'], 'text': body['text'],
                'lang': body['lang'], 'operation_id': world.app.state.agents.upstream_operation(stored)}
            if kind == 'arbiter':
                upstream['actor_ref'] = world.ref
            if kind == 'narrator':
                upstream['scene_context'] = body['scene_context']
            calls = world.llm(op='calls')['calls']
            cached = httpx.post(world.gm_url + '/api/v1/consult/' + kind, headers=machine,
                json=upstream, timeout=15, trust_env=False)
            assert cached.status_code == 200 and cached.json() == result, cached.text
            assert world.llm(op='calls')['calls'] == calls
        # Reconnection replays official narration, without private advice.
        with connect(ws_url, additional_headers=world.player, subprotocols=['rpg-table.v1']) as ws:
            ws.send(json.dumps({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}}))
            replay = receive_until(ws, lambda event: event.get('event_id') == marker_response.json()['event_id'])
            assert sum(event.get('event_id') == official_id for event in replay) == 1
        deadline = monotonic() + 10
        while monotonic() < deadline:
            gm_journal = world.stack.api('hub', 'GET', base + '/journal', world.hub_token).json()
            if gm_journal['total'] >= 5:
                break
            sleep(.05)
        gm_text = str(gm_journal)
        assert 'GM_SECRET_ADVICE' not in gm_text and 'GM_SECRET_SCENE_CONTEXT' not in gm_text
        assert 'GM_SECRET_OFFICIAL' in gm_text
        player_hub = world.stack.user_token('alice', 'hub')
        player_journal = world.stack.api('hub', 'GET', base + '/journal', player_hub).json()
        assert 'GM_SECRET' not in str(player_journal)
        ids = [row['event_id'] for row in gm_journal['items']]
        assert len(ids) == len(set(ids))
        assert sum(ident == official_id for ident in ids) == 1
