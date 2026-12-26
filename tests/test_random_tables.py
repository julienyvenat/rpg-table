"""Tables aléatoires, lot 3 (TA-5, TA-10, TA-11, TA-12) : bouton de tirage du MJ. Le MJ tire une table de base de
rpg-rules ou une table de l'univers d'un clic, en privé ; il relance ou choisit une ligne ; chaque tirage est au journal ;
un tirage non montré n'arrive jamais chez un joueur ni sur la TV (tests par rôle), un tirage montré arrive sur la TV."""
import asyncio
import hashlib
import json
from uuid import uuid4

import httpx
import pytest
from sqlmodel import Session, select

from rpg_table.errors import TableError
from rpg_table.store import JournalDelivery
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 - fixture partagée (vrai hub)
from tests.test_scenes import FakeCodex, table  # noqa: F401 - fixture partagée (codex simulé)

RUMORS = {'id': 'random-table/port-rumors', 'name': {'fr': 'Rumeurs du port', 'en': 'Harbour rumours'}, 'category': 'rumor',
          'origin': 'ai', 'status': 'corrected',
          'rows': [{'id': 'r1', 'label': {'fr': 'Le phare est hanté'}}, {'id': 'r2', 'label': {'fr': 'Un navire a disparu'}}]}
BASE = {
    'random_table/encounters-forest': {'name': 'Rencontres en forêt', 'category': 'encounter', 'status': 'proposed', 'rows': [
        {'id': 'wolves', 'label': '3 loups affamés', 'ref': 'monster/wolf', 'levels': {'min': 1, 'max': 4}},
        {'id': 'owlbear', 'label': 'Un ours-hibou', 'ref': 'monster/owlbear', 'levels': {'min': 3, 'max': 20}},
        {'id': 'troll', 'label': 'Un troll', 'ref': 'monster/troll', 'levels': {'min': 10, 'max': 20}}]},
    'random_table/encounters-underdark': {'name': 'Rencontres dans l’Outreterre', 'category': 'encounter', 'status': 'proposed', 'rows': [
        {'id': 'giant-spider', 'label': 'Une araignée géante', 'themes': ['spiders-insects']},
        {'id': 'drow', 'label': 'Une patrouille drow'}]},
    'random_table/spiders': {'name': 'Araignées', 'category': 'encounter', 'status': 'proposed', 'rows': [
        {'id': 'giant-spider', 'label': 'Une araignée géante', 'themes': ['spiders-insects']}]},
    'random_table/empty': {'name': 'Table vide', 'category': 'other', 'status': 'proposed', 'rows': []},
    'random_table/high': {'name': 'Rencontres mortelles', 'category': 'encounter', 'status': 'proposed', 'rows': [
        {'id': 'dragon', 'label': 'Un dragon', 'levels': {'min': 15, 'max': 20}}]},
}


class FakeRules:
    """Tables de base et action `roll_table` de rpg-rules (docs/resolution-contract.md), réduites à ce que lit la table."""

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        url = request.url.path.removeprefix('/api/v1/editions/dnd5e-srd-5.2.1')
        lang = request.url.params.get('lang', 'en')
        if url == '/resolution/random-tables':
            return httpx.Response(200, json={'data': {'tables': [
                {'id': k, 'name': v['name'], 'category': v['category'], 'origin': 'rules', 'status': v['status'],
                 'rows': len(v['rows'])} for k, v in BASE.items()]}, 'lang': lang})
        if url.startswith('/resolution/random-tables/'):
            found = BASE[url.removeprefix('/resolution/random-tables/')]
            return httpx.Response(200, json={'data': {'id': url.split('/', 2)[-1], **found}})
        assert url == '/resolve', url
        body = json.loads(request.content)
        self.requests.append(body)
        # Contrat de `/resolve` (ResolveRequest) : un contexte avec au moins une créature, un groupe de 12 au plus.
        context, party = body.get('context') or {}, body['action'].get('party') or {}
        if context.get('phase') not in ('combat', 'out_of_combat') or not context.get('creatures') or party.get('size', 1) > 12 \
                or len(body['action'].get('choose') or '') > 60:
            return httpx.Response(422, json={'detail': 'invalid request'})
        data = self.resolve(body, lang)
        return httpx.Response(200, json={'data': data}) if data else httpx.Response(422, json={'detail': 'invalid request'})

    @staticmethod
    def resolve(body, lang):
        action, rolls = body['action'], {r['id']: r['dice'] for r in body.get('rolls') or []}
        table = action['table'] if isinstance(action['table'], dict) else dict(BASE[action['table']], id=action['table'])
        party = action.get('party')
        if any('levels' in row for row in table['rows']) and party is None:
            return {'outcome': 'gm_referral', 'referral': {'reason': 'insufficient_context', 'missing': ['action.party']}}
        if not table['rows']:
            return {'outcome': 'gm_referral', 'referral': {'reason': 'table_empty', 'table': table['id']}}
        rows = [r for r in table['rows'] if not party or 'levels' not in r or r['levels']['min'] <= party['level'] <= r['levels']['max']]
        rows = [r for r in rows if not set(r.get('themes') or ()) & set(action.get('lines') or ())]  # lignes des joueurs (TA-9)
        if not rows:
            return {'outcome': 'gm_referral', 'referral': {'reason': 'table_filtered', 'table': table['id']}}
        die = None
        if action.get('choose'):
            row = next((r for r in rows if r['id'] == action['choose']), None)
            if row is None:  # rpg-rules : 422, une ligne écartée ne se choisit pas
                return None
        elif 'table_roll:0' in rolls:
            value = rolls['table_roll:0'][0]
            assert 1 <= value <= len(rows)
            row, die = rows[value - 1], {'faces': len(rows), 'value': value}
        else:
            return {'outcome': 'roll_required', 'rolls': [{'id': 'table_roll:0', 'table': table['id'],
                                                           'dice': {'count': 1, 'faces': len(rows), 'keep': 'single'}}]}
        label = row['label'] if isinstance(row['label'], str) else row['label'].get(lang) or next(iter(row['label'].values()))
        result = {'table': table['id'], 'row': row['id'], 'label': label, **({'ref': row['ref']} if 'ref' in row else {})}
        name = table['name'] if isinstance(table['name'], str) else table['name'].get(lang)
        outcome = {'brick': 'outcome.table_roll', 'table': table['id'], 'name': name, 'category': table['category'],
                   'mode': 'choice' if action.get('choose') else 'reroll' if action.get('reroll_of') else 'roll',
                   'reroll_of': action.get('reroll_of'),
                   'steps': [{'table': table['id'], 'name': name, 'die': die, 'chosen': die is None, 'eligible': len(rows),
                              'filtered': [], 'row': result}],
                   'result': result, 'context': {'party': party}, 'used': False, 'shown': False}
        digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        return {'outcome': 'effects', 'effects': [outcome], 'request_digest': digest,
                **({'notes': [{'code': 'rule_not_validated'}]} if table.get('status') == 'proposed' else {})}


@pytest.fixture
def tables(table):
    live, codex, scenes = table.live, table.codex, table.scenes
    rules = FakeRules()
    codex.tables = [RUMORS]
    codex.themes = []
    handle = FakeCodex.__call__

    def route(request):
        if request.url.path.startswith('/api/v1/editions/'):
            return rules(request)
        url = request.url.path.removeprefix(codex.base)
        if url == '/random-tables':
            codex.calls.append(('GET', url, dict(request.url.params), None))
            return httpx.Response(200, json={'items': codex.tables, 'total': len(codex.tables)})
        if url == '/random-tables/port-rumors':
            return httpx.Response(200, json=RUMORS)
        if url == '/entities/scenario/light':  # thèmes sensibles déclarés par le créateur (garde-fous, GF-5)
            return httpx.Response(200, json={'id': 'scenario/light', 'type': 'scenario', 'data': {'sensitive_themes': codex.themes}})
        if url == '/random-tables/port-rumors/rules-context':
            return httpx.Response(200, json={'universe_id': 'aria', 'table': dict(RUMORS, id='codex:' + RUMORS['id']), 'tables': []})
        return handle(codex, request)
    scenes.sources.transport = httpx.MockTransport(route)
    # Fiches des deux joueurs : niveau 3 (rpg-characters simulé ; ses contrôles sont ceux de `Sources.character`).
    levels = {}

    async def character(ref, context, rid, *, owners=None):
        # Forme d'une fiche de rpg-characters : le niveau est `derived.total_level` (aucun `level` à la racine).
        return {'id': ref.removeprefix('characters:'), 'name': ref[-6:], 'owner_sub': owners[ref],
                'derived': {'total_level': levels.get(ref, 3)}}
    scenes.sources.character = character
    return type('Tables', (), {'live': live, 'rules': rules, 'codex': codex, 'levels': levels, 'scenes': scenes})


def listing(live, who='gm'):
    return live.client.get(path(live, 'random-tables'), headers=auth(live, who))


def draw(live, body, who='gm'):
    return live.client.post(path(live, 'random-tables/draws'), headers=auth(live, who), json={'operation_id': str(uuid4())} | body)


def mark(live, action, draw_id, who='gm'):
    return live.client.post(path(live, 'random-tables/' + action), headers=auth(live, who),
                            json={'operation_id': str(uuid4()), 'draw_id': draw_id})


def journal(live):
    with Session(live.app.state.rooms.store.engine) as db:
        entries = [row.entry for row in db.exec(select(JournalDelivery)).all() if row.entry['data'].get('kind') == 'random_table']
    assert all(e['type'] == 'effect' for e in entries)  # types acceptés par le journal du hub : message, narration, roll, effect
    return entries


def test_the_gm_lists_base_and_universe_tables_and_the_party_level(tables):
    body = listing(tables.live).json()
    ids = {t['id']: t for t in body['tables']}
    assert ids['rules:random_table/encounters-forest']['name'] == 'Rencontres en forêt'
    assert ids['codex:random-table/port-rumors'] == {'id': 'codex:random-table/port-rumors', 'name': 'Rumeurs du port',
        'category': 'rumor', 'origin': 'ai', 'status': 'corrected', 'rows': 2}
    assert body['party'] == {'level': 3, 'size': 2} and body['unavailable'] == [] and body['draws'] == []
    rows = tables.live.client.get(path(tables.live, 'random-tables/rows') + '?table=codex:random-table/port-rumors',
                                  headers=auth(tables.live)).json()
    assert rows['rows'] == [{'id': 'r1', 'label': 'Le phare est hanté'}, {'id': 'r2', 'label': 'Un navire a disparu'}]


def test_one_click_draw_goes_through_the_rules_engine_with_a_secret_die_and_the_party_level(tables):
    live = tables.live
    done = draw(live, {'table': 'rules:random_table/encounters-forest'})
    assert done.status_code == 200, done.text
    result = done.json()['draw']
    # Niveau 3 : le troll est écarté par rpg-rules, le dé est un d2 lancé par la table.
    first, second = tables.rules.requests
    assert first['action'] == {'kind': 'roll_table', 'table': 'random_table/encounters-forest', 'party': {'level': 3, 'size': 2}}
    assert second['rolls'][0]['id'] == 'table_roll:0' and 1 <= second['rolls'][0]['dice'][0] <= 2
    assert result['result']['label'] in ('3 loups affamés', 'Un ours-hibou') and result['steps'][0]['die']['faces'] == 2
    assert result['proposed'] and not result['used'] and not result['shown'] and result['mode'] == 'roll'
    # Le dé est un jet secret du MJ ; le tirage est au journal, MJ seul (TA-8).
    rolls = live.client.get(path(live, 'rolls'), headers=auth(live)).json()['items']
    assert rolls[-1]['payload']['visibility'] == 'gm' and rolls[-1]['payload']['expression'] == '1d2'
    entry = journal(live)[-1]
    assert entry['visibility'] == 'gm' and entry['text'].startswith('Table « Rencontres en forêt » : ')
    assert listing(live).json()['draws'][0]['id'] == result['id']


def test_a_universe_table_is_drawn_from_its_codex_rules_context_and_a_replay_keeps_the_same_draw(tables):
    live = tables.live
    operation = str(uuid4())
    body = {'operation_id': operation, 'table': 'codex:random-table/port-rumors'}
    once = live.client.post(path(live, 'random-tables/draws'), headers=auth(live), json=body).json()['draw']
    again = live.client.post(path(live, 'random-tables/draws'), headers=auth(live), json=body).json()['draw']
    assert once == again and len(tables.rules.requests) == 2
    assert tables.rules.requests[0]['action']['table']['id'] == 'codex:random-table/port-rumors'
    assert once['result']['label'] in ('Le phare est hanté', 'Un navire a disparu') and not once['proposed']


def test_the_gm_rolls_again_or_chooses_a_row_and_both_are_in_the_journal(tables):
    live = tables.live
    first = draw(live, {'table': 'codex:random-table/port-rumors'}).json()['draw']
    again = draw(live, {'reroll_of': first['id']}).json()['draw']
    assert again['mode'] == 'reroll' and again['reroll_of'] == first['id'] and again['table'] == first['table']
    assert tables.rules.requests[-1]['action']['reroll_of'] == first['request_digest']
    chosen = draw(live, {'table': 'codex:random-table/port-rumors', 'choose': 'r2'}).json()['draw']
    assert chosen['mode'] == 'choice' and chosen['result']['label'] == 'Un navire a disparu' and chosen['steps'][0]['die'] is None
    assert [e['data']['mode'] for e in journal(live)] == ['roll', 'reroll', 'choice']
    assert draw(live, {'reroll_of': 'draw/' + str(uuid4())}).status_code == 404
    assert draw(live, {'choose': 'r2'}).status_code == 422  # choisir une ligne demande sa table


@pytest.mark.parametrize('ref, reason', [('rules:random_table/empty', 'table_empty'), ('rules:random_table/high', 'table_filtered')])
def test_an_empty_or_fully_filtered_table_warns_the_gm_and_draws_nothing(tables, ref, reason):
    live = tables.live
    done = draw(live, {'table': ref})
    assert done.status_code == 200 and done.json() == {'draw': None, 'referral': {'reason': reason, 'table': ref, 'missing': None}}
    assert listing(live).json()['draws'] == [] and journal(live) == []


async def no_level(ref, context, rid, *, owners=None):
    return {'id': ref.removeprefix('characters:'), 'owner_sub': owners[ref], 'derived': {}}


def test_without_any_known_level_the_rules_engine_asks_the_gm_for_the_party(tables):
    tables.scenes.sources.character = no_level
    done = draw(tables.live, {'table': 'rules:random_table/encounters-forest'}).json()
    assert done['draw'] is None and done['referral']['reason'] == 'insufficient_context'


def test_players_and_the_tv_never_reach_the_tables_nor_an_unshown_draw(tables):
    live = tables.live
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as tv, \
            live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as player, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        tv.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0, 'view': 'tv'}})
        assert until(tv, 'session.ready')['payload']['view'] == 'tv'
        for socket in (player, gm):
            resume(socket)
        assert listing(live, 'alice').status_code == 403
        rows = live.client.get(path(live, 'random-tables/rows') + '?table=codex:random-table/port-rumors', headers=auth(live, 'alice'))
        assert rows.status_code == 403
        assert draw(live, {'table': 'codex:random-table/port-rumors'}, who='alice').status_code == 403
        secret = draw(live, {'table': 'codex:random-table/port-rumors'}).json()['draw']
        assert mark(live, 'show', secret['id'], who='alice').status_code == 403
        assert mark(live, 'use', secret['id']).json()['draw']['used']
        assert until(gm, 'random_table.drawn')['payload']['id'] == secret['id']
        # Un tirage montré ensuite : c'est le premier événement de tirage que reçoivent la TV et le joueur.
        shown = draw(live, {'table': 'rules:random_table/encounters-forest'}).json()['draw']
        assert mark(live, 'show', shown['id']).json()['draw']['shown']
        for socket in (tv, player):
            received = [socket.receive_json()]
            while received[-1]['type'] != 'random_table.shown' and len(received) < 30:
                received.append(socket.receive_json())
            seen = json.dumps(received, ensure_ascii=False)
            assert 'random_table.drawn' not in seen and secret['result']['label'] not in seen and secret['id'] not in seen
            event = next(e for e in received if e['type'] == 'random_table.shown')
            assert event['payload'] == {'draw_id': shown['id'], 'name': 'Rencontres en forêt', 'category': 'encounter',
                'label': shown['result']['label'], 'count': None, 'die': shown['steps'][0]['die'], 'lang': 'fr'}
        assert until(gm, 'random_table.shown')['payload']['draw_id'] == shown['id']
    # Rien du tirage secret dans ce que relit un joueur (événements, jets, journal public).
    for suffix in ('events?limit=200', 'rolls'):
        seen = json.dumps(live.client.get(path(live, suffix), headers=auth(live, 'alice')).json(), ensure_ascii=False)
        assert secret['result']['label'] not in seen and secret['id'] not in seen and 'random_table.drawn' not in seen
    public = [e for e in journal(live) if e['visibility'] == 'public']
    assert [e['data']['draw_id'] for e in public] == [shown['id']] and 'Rumeurs' not in json.dumps(public, ensure_ascii=False)
    # Montrer deux fois ne republie rien.
    assert mark(live, 'show', shown['id']).status_code == 200 and len([e for e in journal(live) if e['visibility'] == 'public']) == 1


def test_the_tables_stay_usable_when_a_source_is_down(tables):
    live = tables.live
    tables.codex.tables = None  # réponse du codex invalide
    original = tables.scenes.sources.transport

    def down(request):
        if request.url.path.endswith('/random-tables'):
            return httpx.Response(503, json={})
        return original.handle_request(request)
    tables.scenes.sources.transport = httpx.MockTransport(down)
    body = listing(live).json()
    assert body['unavailable'] == ['rules', 'codex'] and body['tables'] == []


def limits(live, who, items):
    """Limites d'un joueur pour la campagne, gardées par le vrai hub (« Mes limites », GF-1)."""
    user = getattr(live, who)
    live.hub.state.limits.save({'sub': user.id, 'token_use': 'user'}, items, live.campaign.id)


def test_a_row_on_a_player_line_or_removed_from_the_scenario_is_never_drawn(tables):
    """Tables aléatoires, lot 5 (TA-9) : comme pour le MJ IA, le tirage du MJ humain écarte avant le tirage les lignes
    dont un thème est sur la ligne d'un joueur ou retiré du scénario par le créateur ; seuls les identifiants partent."""
    live = tables.live
    limits(live, 'alice', [{'type': 'line', 'theme': 'spiders-insects'}, {'type': 'line', 'text': 'TEXTE_LIBRE'},
                           {'type': 'veil', 'theme': 'gore'}])
    tables.codex.themes = [{'theme': 'torture', 'treatment': 'removed'}, {'theme': 'gore', 'treatment': 'veil'}]
    for _ in range(5):
        done = draw(live, {'table': 'rules:random_table/encounters-underdark'}).json()
        assert done['draw'] and done['draw']['result']['row'] == 'drow', done
    sent = tables.rules.requests[0]['action']
    assert sent['lines'] == ['spiders-insects', 'torture'] and 'TEXTE_LIBRE' not in json.dumps(tables.rules.requests)
    # Choisir soi-même une ligne écartée ne la tire pas non plus.
    assert draw(live, {'table': 'rules:random_table/encounters-underdark', 'choose': 'giant-spider'}).json()['draw'] is None
    # Toutes les lignes écartées : le MJ est prévenu, rien n'est tiré, rien au journal en plus.
    before = len(journal(live))
    done = draw(live, {'table': 'rules:random_table/spiders'}).json()
    assert done == {'draw': None, 'referral': {'reason': 'table_filtered', 'table': 'rules:random_table/spiders', 'missing': None}}
    assert len(journal(live)) == before
    # Ni le journal ni les tirages ne gardent les thèmes écartés.
    assert 'spiders-insects' not in json.dumps(journal(live)) and 'spiders-insects' not in json.dumps(listing(live).json()['draws'])


def test_nothing_is_drawn_when_the_players_limits_cannot_be_read(tables):
    live = tables.live
    original = live.app.state.hub.request

    async def no_limits(method, path_, rid, **kwargs):
        if path_.endswith('/limits/lines'):
            raise TableError(503)
        return await original(method, path_, rid, **kwargs)
    live.app.state.hub.request = no_limits
    done = draw(live, {'table': 'rules:random_table/encounters-forest'}).json()
    assert done == {'draw': None, 'referral': {'reason': 'limits_unavailable', 'table': 'rules:random_table/encounters-forest',
                                               'missing': None}}
    assert tables.rules.requests == [] and journal(live) == []


def test_a_draw_reads_limits_scenario_table_and_sheets_at_the_same_time(tables):
    """Tirage en moins d'une seconde (CDC § 7, YVE-377) : les quatre lectures indépendantes partent ensemble. Chacune
    attend ici que toutes soient parties ; lues l'une après l'autre, la première attendrait en vain."""
    live, scenes = tables.live, tables.scenes
    started, late, ready = set(), [], asyncio.Event()

    def together(name, read):
        async def waiting(*args, **kwargs):
            started.add(name)
            if len(started) == 4:
                ready.set()
            try:
                await asyncio.wait_for(ready.wait(), 1)
            except asyncio.TimeoutError:
                late.append(name)
            return await read(*args, **kwargs)
        return waiting
    codex = scenes.codex

    async def by_path(path_, *args, **kwargs):
        return await together('scenario' if path_.startswith('/entities/') else 'table', codex)(path_, *args, **kwargs)
    scenes.codex = by_path
    scenes.hub.lines = together('limits', scenes.hub.lines)
    scenes.sources.character = together('sheets', scenes.sources.character)
    done = draw(live, {'table': 'codex:random-table/port-rumors'}).json()
    assert done['draw'] and started == {'limits', 'scenario', 'table', 'sheets'}
    assert late == []
    assert tables.rules.requests[0]['action']['party'] == {'level': 3, 'size': 2}


def test_unreadable_limits_win_over_an_unreadable_table_and_nothing_is_drawn(tables):
    live, scenes = tables.live, tables.scenes
    codex = scenes.codex

    async def no_table(path_, *args, **kwargs):
        if path_.startswith('/random-tables/'):
            raise TableError(503)
        return await codex(path_, *args, **kwargs)
    scenes.codex = no_table
    assert draw(live, {'table': 'codex:random-table/port-rumors'}).status_code == 503

    async def no_limits(campaign, rid):
        raise TableError(503)
    scenes.hub.lines = no_limits
    done = draw(live, {'table': 'codex:random-table/port-rumors'}).json()
    assert done == {'draw': None, 'referral': {'reason': 'limits_unavailable', 'table': 'codex:random-table/port-rumors',
                                               'missing': None}}
    assert tables.rules.requests == [] and journal(live) == []
