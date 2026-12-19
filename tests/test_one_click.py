"""Jets en un clic, lot 1 : jets de la fiche relayés, mode de dés mémorisé, défense de la cible cachée (JU-1, JU-6, JU-9).

Vrai hub ; doubles HTTP de rpg-rules (attaque contre une CA, avec avantage proposé) et de rpg-characters (`roll-options`).
"""
import asyncio
import json

import httpx
import pytest

from rpg_table.errors import TableError
from tests.test_battlemap import operation
from tests.test_ranges import Sources, table as ranges_table, version  # noqa: F401 (fixture)
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)

OPTIONS = {'character_id': 'character/x', 'character_version': 4,
           'checks': [{'check': 'skill/perception', 'bonus': 5, 'unavailable': None}],
           'attacks': [{'id': 'weapon:equipment/longsword', 'kind': 'weapon', 'ref': 'equipment/longsword', 'name': 'Épée longue',
                        'attack_bonus': 5, 'damage': [{'dice': '1d8', 'bonus': 3, 'damage_type': 'slashing'}]}]}
AC = 15


class Rules:
    """rpg-rules double: an attack against the target's AC, advantage proposed because the target is prone."""

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        if request.method == 'GET':
            return httpx.Response(503)
        payload = json.loads(request.content)
        self.requests.append(payload)
        action = payload['action']
        envelope = {'contract_version': '1', 'catalog': {'version': '1.11.0', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': action.get('label')}}
        roller = action['rollers'][0]
        mode = roller.get('roll_mode') or 'advantage'
        target = {'kind': 'ac', 'value': AC}
        spec = {'id': 'attack_roll:' + action['user'], 'creature': action['user'], 'test': 'attack_roll', 'target': target,
                'mode': mode, 'advantage_sources': ['condition/prone'], 'disadvantage_sources': [], 'modifier': roller['modifier'],
                'dice': {'count': 1 if mode == 'normal' else 2, 'faces': 20, 'keep': {'advantage': 'highest', 'disadvantage': 'lowest'}.get(mode, 'single')}}
        if not payload['rolls']:
            data = {'outcome': 'roll_required', 'rolls': [spec]}
        else:
            dice = payload['rolls'][0]['dice']
            kept = max(dice) if mode == 'advantage' else min(dice) if mode == 'disadvantage' else dice[0]
            data = {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'roll_id': spec['id'], 'creature': action['user'],
                    'test': 'attack_roll', 'target': target, 'mode': mode, 'dice': dice, 'kept': kept, 'modifier': roller['modifier'],
                    'total': kept + roller['modifier'], 'success': kept + roller['modifier'] >= AC, 'critical': False}]}
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'fr', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


class Characters(Sources):
    def __init__(self, rules):
        super().__init__(rules)
        self.reads, self.down = [], False

    async def read(self, service, path, rid, *, params=None):
        self.reads.append((service, path, params))
        if self.down or service != 'characters' or not path.endswith('/roll-options'):
            raise TableError(503)
        return OPTIONS


@pytest.fixture
def table(ranges_table):
    live, _, t = ranges_table
    rules = Rules()
    live.app.state.rooms.sources = Characters(rules)
    return live, rules, t


def dice_mode(live, who, status=200, **body):
    call = live.client.put if body else live.client.get
    response = call(path(live, 'dice-mode'), headers=auth(live, who), **({'json': body} if body else {}))
    assert response.status_code == status, response.text
    return response.json()


def test_dice_mode_set_for_the_campaign_then_changed_by_one_player(table):
    """JU-6 : le MJ règle le mode de la campagne ; un joueur le change pour lui, retrouvé sur un autre appareil (serveur)."""
    live, _, _ = table
    assert dice_mode(live, 'alice') == {'campaign': 'server', 'mine': None, 'effective': 'server'}
    assert dice_mode(live, 'gm', scope='campaign', mode='manual')['campaign'] == 'manual'
    dice_mode(live, 'alice', status=403, scope='campaign', mode='server')
    assert dice_mode(live, 'alice')['effective'] == 'manual'
    assert dice_mode(live, 'alice', scope='me', mode='server') == {'campaign': 'manual', 'mine': 'server', 'effective': 'server'}
    # Another device of Alice reads the same choice; Bob keeps the campaign's mode.
    assert dice_mode(live, 'alice')['effective'] == 'server'
    assert dice_mode(live, 'bob')['effective'] == 'manual'
    assert dice_mode(live, 'alice', scope='me', mode=None)['effective'] == 'manual'
    dice_mode(live, 'alice', status=422, scope='me', mode='dice')
    # The TV reads the public table only: no dice mode, no sheet.
    tv, one_click = {'sub': 'tv', 'token_use': 'tv', 'scope': 'table:read', 'campaigns': {}}, live.app.state.rooms.one_click
    for call in (one_click.dice_mode(tv, live.session_id, 'rid'), one_click.roll_options(tv, live.session_id, 'token/x', 'fr', 'rid')):
        with pytest.raises(TableError) as refused:
            asyncio.run(call)
        assert refused.value.status == 403


def test_roll_options_of_my_character_only(table):
    """JU-1 : la table relaie les jets de la fiche de son personnage ; personne d'autre ne les lit ; fiche injoignable, rien ne bloque."""
    live, _, t = table
    response = live.client.get(path(live, 'roll-options'), headers=auth(live, 'alice'), params={'token': t['hero'], 'lang': 'fr'})
    assert response.status_code == 200, response.text
    assert response.json() == {'available': True, 'token': t['hero'], **OPTIONS}
    service, read, params = live.app.state.rooms.sources.reads[-1]
    assert service == 'characters' and read.startswith('/api/v1/characters/') and params == {'lang': 'fr'}
    assert live.client.get(path(live, 'roll-options'), headers=auth(live, 'bob'), params={'token': t['hero']}).status_code == 403
    assert live.client.get(path(live, 'roll-options'), headers=auth(live, 'gm'), params={'token': t['hero']}).status_code == 200
    assert live.client.get(path(live, 'roll-options'), headers=auth(live, 'gm'), params={'token': t['rat']}).status_code == 422
    live.app.state.rooms.sources.down = True
    down = live.client.get(path(live, 'roll-options'), headers=auth(live, 'alice'), params={'token': t['hero']}).json()
    assert down == {'available': False, 'token': t['hero'], 'checks': [], 'attacks': []}


def test_proposed_advantage_kept_and_target_defense_never_sent_to_the_player(table):
    """JU-11 : le mode proposé et sa raison arrivent avant le dé ; JU-9 : le joueur ne reçoit jamais la CA, le MJ si."""
    live, rules, t = table
    action = {'kind': 'attack_roll', 'user': t['hero'], 'rollers': [{'creature': t['hero'], 'modifier': 5}], 'target': t['rat']}

    def resolve(who, **extra):
        response = live.client.post(path(live, 'resolve'), headers=auth(live, who),
                                    json=operation(version(live)) | {'lang': 'fr'} | extra)
        assert response.status_code == 200, response.text
        return response.json()

    preview = resolve('alice', action=action, dice='manual')
    [roll] = preview['rules']['rolls']
    assert roll['mode'] == 'advantage' and roll['advantage_sources'] == ['condition/prone'] and roll['dice']['count'] == 2
    assert roll['target'] == {'kind': 'ac'} and str(AC) not in json.dumps(roll['target'])
    # Real dice typed (14 and 7): the 14 is kept, hit or miss only.
    typed = resolve('alice', action=action, dice='manual', rolls=[{'id': roll['id'], 'dice': [14, 7]}])
    [test] = [e for e in typed['rules']['effects'] if e['brick'] == 'outcome.d20_test']
    assert test['kept'] == 14 and test['success'] is True and test['target'] == {'kind': 'ac'}
    # Corrected in one gesture: normal roll, virtual die drawn by the table.
    chosen = {**action, 'rollers': [{'creature': t['hero'], 'modifier': 5, 'roll_mode': 'normal'}]}
    drawn = resolve('alice', action=chosen)
    assert drawn['server_rolls'] and rules.requests[-1]['action']['rollers'][0]['roll_mode'] == 'normal'
    assert all(e.get('target') in (None, {'kind': 'ac'}) for e in drawn['rules']['effects'])
    gm = resolve('gm', action=action, dice='manual')
    assert gm['rules']['rolls'][0]['target'] == {'kind': 'ac', 'value': AC}
