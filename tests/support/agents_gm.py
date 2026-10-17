"""Real gm HTTP app; stdin controls only the scripted LLM provider."""
import json
import os
import sys
import threading
import time

import uvicorn
from rpg_gm_agents import harness
from rpg_gm_agents.api.app import create_app


config = json.loads(sys.stdin.readline())
env = dict(os.environ)
env.update(config['env'])
os.environ.update(env)
script = {'characters': [{'name': 'Elarion', 'ref': config['character_ref']}], 'llm': []}
svc, ids, _ = harness.real_services(script, env)
provider = svc.llm.provider


def remote_resolution(request, *, heal=False):
    receipts = []
    for message in request.messages:
        if message.role != 'tool':
            continue
        try:
            data = json.loads(message.content)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict):
            data = data.get('data', data)
            if isinstance(data, dict) and data.get('roll_id'):
                receipts.append(data['roll_id'])
    rule = 'rules:magic_item/potions-of-healing' if heal else 'rules:spell/burning-hands'
    effect = {'kind': 'heal' if heal else 'spend_slot', 'target_kind': 'pc', 'target': ids[0],
        'roll_ids': receipts if heal else [], 'fraction': 'full', 'damage_type': None,
        'pool': None if heal else 'spellcasting', 'level': None if heal else 1,
        'condition': None, 'rule_refs': [rule], 'note': ''}
    if heal:
        # The next narrator call blocks long enough to cancel after the real
        # character effect has committed, without replacing the mutation client.
        provider.delay = 3
    return {'action_type': 'heal' if heal else 'cast', 'mechanical': True, 'success': True,
        'summary': 'Resolved by actual table dice', 'roll_ids': receipts, 'rule_refs': [rule],
        'effects': [effect], 'refusal': None}


class CutSSE:
    """Wire fault injection: close one actual HTTP stream after its first frame.

    The real gm service retains its turn/background task and durable receipts.
    Reads and mutations still use the actual services and authenticated HTTP.
    """
    def __init__(self, app):
        self.app = app
        self.cut_next = False
        self.cut_count = 0
        self.turn_posts = 0

    async def __call__(self, scope, receive, send):
        selected = scope['type'] == 'http' and scope['method'] == 'POST' and scope['path'].endswith('/turns')
        if selected:
            self.turn_posts += 1
        cutting = selected and self.cut_next
        if cutting:
            self.cut_next = False
        closed = False

        async def wire(message):
            nonlocal closed
            if closed:
                return
            if cutting and message['type'] == 'http.response.body' and message.get('body'):
                self.cut_count += 1
                closed = True
                await send(dict(message, more_body=False))
            else:
                await send(message)
        await self.app(scope, receive, wire)


app = CutSSE(create_app(svc))
server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=config['port'], log_level='error', access_log=False))
threading.Thread(target=server.run, daemon=True).start()
while not server.started:
    time.sleep(.02)
print(json.dumps({'ready': True}), flush=True)
for line in sys.stdin:
    command = json.loads(line)
    if command['op'] == 'script':
        provider.script.clear()
        provider.delay = 0
        heal = command.get('heal', False)
        app.cut_next = command.get('cut_sse', False)
        rule_kind, rule_slug = ('magic_item', 'potions-of-healing') if heal else ('spell', 'burning-hands')
        rolls = [{'tool': 'roll_dice', 'arguments': {'expression': '2d4+2' if heal else '3d6',
                  'reason': 'Healing potion' if heal else 'Burning hands fire damage'}}]
        provider.push({'intent': 'action', 'summary': 'heal' if heal else 'casts burning hands',
                       'target': None, 'action_type': 'use_item' if heal else 'cast'},
            {'tool_calls': [{'tool': 'get_entity', 'arguments': {'type': rule_kind, 'slug_or_name': rule_slug}}, *rolls]},
            'done', lambda request, healing=heal: remote_resolution(request, heal=healing),
            {'tool_calls': [{'tool': 'get_location', 'arguments': {'location_id': 'location/hidden-vault'}}]},
            'PUBLIC_NARRATION: Elarion completes the action.' if not heal else 'NEVER_NARRATE_CANCELLED')
        result = {'ok': True}
    elif command['op'] == 'consult_script':
        provider.script.clear()
        provider.delay = 0
        app.cut_next = False
        if command['kind'] == 'narrator':
            provider.push('GM_SECRET_ADVICE: Consider the concealed cellar.')
        elif command['kind'] == 'scene':
            provider.push({'ambiance': 'GM_SECRET_SCENE', 'gm_tip': 'Private advice',
                           'image_worthy': False, 'image_prompt': None})
        elif command['kind'] == 'arbiter':
            provider.push({'tool_calls': [
                {'tool': 'get_entity', 'arguments': {'type': 'spell', 'slug_or_name': 'burning-hands'}},
                {'tool': 'roll_dice', 'arguments': {'expression': '1d20+3 adv', 'reason': 'GM_SECRET_ARBITER'}}]},
                'done', remote_resolution)
        else:
            raise ValueError('Unknown consult kind')
        result = {'ok': True}
    elif command['op'] == 'calls':
        result = {'calls': len(provider.requests), 'remaining': len(provider.script),
                  'sse_cuts': app.cut_count, 'turn_posts': app.turn_posts}
    else:
        result = {'error': 'unknown command'}
    print(json.dumps(result), flush=True)
