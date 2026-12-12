"""Fournisseurs d'IA en production, lots 4 et 5 côté table (CDC FIP-17 à FIP-23 ; §13, §14 critères 4 et 5), vrai hub.

gm-agents annonce chaque relève du fournisseur de la partie (outil MCP `report_provider_relief`) : la table l'annonce à
tous sans montant (« Le MJ IA continue avec la clé de Léa »), l'écrit au journal de l'hôte et, sans relève possible,
donne la main à l'hôte (MJ humain) ou au Claude du membre dont l'abonnement prend la relève ; jamais d'erreur technique.
Tous les écrans savent quel fournisseur fait tourner le MJ IA, avec la clé de qui (contexte du hub, puis relèves)."""
import asyncio
import json
import re
from uuid import uuid4

import pytest
from sqlmodel import Session, select

from tests.test_agents import bridge, command, frame  # noqa: F401 (fixture)
from tests.test_claude_gm import own
from tests.test_claude_relief import co_gm
from tests.test_console import ai_campaign, call, journal
from tests.test_gm_views_v12 import tool
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import ws
from tests.test_voice_private import gm_agents_token

AMOUNTS = re.compile(r'\b(usd|eur|cost|costs|spent|price|limit|limits|budget)\b|_usd|_eur|cap_|[$€]')
LEA = {'member': 'lea', 'user_id': 'user/33333333-3333-4333-8333-333333333333', 'provider': 'openrouter',
       'model': 'anthropic/claude-haiku-5.5'}
MARC = {'member': 'marc', 'user_id': 'user/22222222-2222-4222-8222-222222222222', 'provider': 'claude_api',
        'model': 'claude-sonnet-5-5'}


@pytest.fixture
def game(live):
    ai_campaign(live)
    live.tokens['ai'] = gm_agents_token(live)
    return live


def report(live, who='ai', **body):
    arguments = {'session_id': live.session_id, 'operation_id': str(uuid4()), 'reason': 'cap',
                 'at': '2026-12-06T20:00:00+00:00', 'from_provider': MARC, 'to_provider': LEA} | body
    result = tool(live, who, 'report_provider_relief', arguments)
    return result.get('isError', False), result['structuredContent']


def no_amount(payload):
    return AMOUNTS.search(json.dumps(payload, ensure_ascii=False).lower()) is None


def test_a_relief_to_a_members_key_is_announced_to_everyone_without_amount(game):
    live = game
    with ws(live, 'bob') as bob, ws(live, 'gm') as gm:
        resume(bob)
        resume(gm)
        failed, body = report(live)
        assert not failed, body
        # FIP-18 : tous les écrans, le nom du membre, sa façon et son modèle ; jamais de montant ni de raison.
        seen = until(bob, 'ai.provider_relief')
        assert seen['payload'] == {'outcome': 'key', 'member': 'lea', 'mode': 'openrouter',
                                   'model': 'anthropic/claude-haiku-5.5', 'model_name': None, 'recipient': 'openrouter'}
        # L'hôte voit aussi la raison et le fournisseur précédent (journal de relève), toujours sans montant.
        private = until(gm, 'console.provider_relief')
        assert private['payload'] == {'at': '2026-12-06T20:00:00+00:00', 'reason': 'cap',
                                      'from': MARC | {'model_name': None}, 'to': LEA | {'model_name': None},
                                      'outcome': 'key'}
        assert no_amount(seen) and no_amount(private)
    # La relève ne change pas qui mène : le MJ IA interne continue.
    control = live.app.state.store.ai_control(live.session_id)
    assert control['controller'] == 'ai' and control['suspended'] is False
    assert control['provider'] == {'mode': 'openrouter', 'model': 'anthropic/claude-haiku-5.5', 'model_name': None,
                                   'member': 'lea', 'user_id': LEA['user_id'], 'recipient': 'openrouter',
                                   'accepted': True}
    # Les joueurs ne reçoivent jamais l'entrée du journal de l'hôte (projection côté serveur).
    events = live.client.get(path(live, 'events'), headers=auth(live, 'bob')).json()['items']
    assert 'console.provider_relief' not in [e['type'] for e in events] and no_amount(events)
    entries = [e for e in journal(live)['items'] if e['type'] == 'console.provider_relief']
    assert len(entries) == 1 and 'lea' in entries[0]['summary'] and 'marc' in entries[0]['summary']
    assert 'plafond' in entries[0]['summary'] and no_amount(entries)


def test_without_relief_the_host_takes_over_and_players_are_told(game):
    live = game
    with ws(live, 'bob') as bob:
        resume(bob)
        failed, body = report(live, to_provider=None, reason='withdrawn')
        assert not failed, body
        assert until(bob, 'ai.provider_relief')['payload'] == {'outcome': 'human'}
        # FIP-19 : l'hôte reprend la main, les joueurs le voient (« L'hôte mène la partie »), sans erreur technique.
        assert until(bob, 'console.taken_over')['payload'] == {'suspended': True, 'controller': 'human'}
        assert until(bob, 'ai.handover')['payload'] == {'phase': 'applied', 'to': 'human'}
    control = live.app.state.store.ai_control(live.session_id)
    assert control['controller'] == 'human' and control['provider'] is None
    # Les actions des joueurs vont désormais à l'hôte (409 human_gm_control, tests/test_console.py).
    assert call(live, 'GET', '')['ai']['reason'] == 'provider_relief'


def test_a_report_is_idempotent_and_reserved_to_the_ai_gm_service(game):
    live = game
    operation = str(uuid4())
    failed, first = report(live, operation_id=operation)
    again_failed, again = report(live, operation_id=operation)
    assert not failed and not again_failed and first == again
    kinds = [e['type'] for e in live.client.get(path(live, 'events'), headers=auth(live)).json()['items']]
    assert kinds.count('ai.provider_relief') == 1 and kinds.count('console.provider_relief') == 1
    for who in ('gm', 'alice'):
        failed, refused = report(live, who)
        assert failed and refused['error']['code'] == 'forbidden'


def test_a_relief_to_a_claude_subscription_goes_to_that_gms_claude_or_to_the_host(game):
    live = game
    carol = co_gm(live)
    subscription = {'member': 'carol', 'user_id': carol.id, 'provider': 'claude_subscription', 'model': None}
    with ws(live, 'bob') as bob:
        resume(bob)
        assert not report(live, to_provider=subscription)[0]
        assert until(bob, 'ai.provider_relief')['payload'] == {'outcome': 'claude', 'member': 'carol',
                                                                'mode': 'claude_subscription', 'model': None,
                                                                'model_name': None, 'recipient': 'anthropic'}
        assert until(bob, 'ai.handover')['payload'] == {'phase': 'applied', 'to': 'claude'}
    control = live.app.state.store.ai_control(live.session_id)
    assert control['driver'] == 'claude' and control['operator'] == carol.id and control['controller'] == 'ai'
    # Un membre qui n'est pas MJ de la campagne ne peut pas mener par la passerelle : l'hôte reprend la main.
    player = {'member': 'alice', 'user_id': live.alice.id, 'provider': 'claude_subscription', 'model': None}
    assert not report(live, to_provider=player)[0]
    assert live.app.state.store.ai_control(live.session_id)['controller'] == 'human'


def test_every_screen_knows_which_provider_runs_the_ai_gm(game):
    """FIP-21 : le fournisseur choisi au hub (contexte de séance, `browser-context`), puis celui de la relève."""
    live = game
    store = live.app.state.store
    chosen = {'mode': 'claude_api', 'model': 'claude-sonnet-5-5', 'model_name': 'Claude Sonnet 5.5', 'member': 'marc',
              'user_id': MARC['user_id'], 'recipient': 'anthropic', 'accepted': True}
    assert store.ai_provider(live.session_id, {'ai_provider': chosen}) == chosen
    assert store.ai_provider(live.session_id, {}) is None  # hub d'avant le lot 5, ou partie MJ humain
    assert not report(live)[0]
    assert store.ai_provider(live.session_id, {'ai_provider': chosen})['member'] == 'lea'
    assert not report(live, to_provider=None)[0]
    assert store.ai_provider(live.session_id, {'ai_provider': chosen}) is None  # plus de MJ IA : l'hôte mène


def test_a_turn_handed_over_shows_no_technical_error_to_players(bridge):
    """FIP-19 : le tour se termine par `ai_gm_handed_over` (plus de relève) ; l'action est rendue à l'hôte avec ce code,
    et la trame d'erreur reste réservée au MJ : aucun « Le MJ IA est indisponible » chez les joueurs."""
    from rpg_table.actions import Activity
    b = bridge
    turn = str(uuid4())
    b.remote.frames = [frame(turn, 1, 'turn.started'),
                       frame(turn, 2, 'error', error={'code': 'ai_gm_handed_over', 'message': 'The AI GM handed the game over',
                                                      'details': [{'code': 'provider_session_cap'}]}, request_id='rid')]

    async def run():
        row = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        return b.store.get_action(b.session, row['action_id'][7:])
    action = asyncio.run(run())
    assert action.status == 'failed' and action.error_code == 'ai_gm_handed_over'
    with Session(b.store.engine) as db:
        rows = {row.type: row.visibility for row in db.exec(select(Activity)).all()}
    assert rows['agent.error'] == 'gm' and rows['action.failed'] == 'public'


def test_a_turn_handed_over_recovered_after_a_broken_stream_shows_no_technical_error(bridge):
    """Même passage de main, mais la trame d'erreur arrive par la reprise du flux coupé (`recover`)."""
    from rpg_table.actions import Activity
    b = bridge
    turn = str(uuid4())
    handed = frame(turn, 2, 'error', error={'code': 'ai_gm_handed_over', 'message': 'The AI GM handed the game over',
                                            'details': [{'code': 'provider_session_cap'}]}, request_id='rid')

    async def stream(session, body, rid):
        yield frame(turn, 1, 'turn.started')  # flux coupé avant la fin du tour

    async def lookup(session, op, subject, rid):
        return 'failed', turn, [frame(turn, 1, 'turn.started'), handed]
    b.remote.stream = stream
    b.remote.lookup_turn = lookup

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
    asyncio.run(run())
    with Session(b.store.engine) as db:
        rows = {row.type: row.visibility for row in db.exec(select(Activity)).all()}
    assert rows['agent.error'] == 'gm'


# Rapport réel produit par gm-agents (MemberRouter.announce, tests/test_provider_relief.py de rpg-gm-agents), capturé tel
# quel : la table doit l'accepter sans transformation (contrat de l'outil MCP report_provider_relief).
GM_AGENTS_REPORT = {"operation_id": "8fc365b6-b2ae-5919-86d3-2cf7103e4b7f", "reason": "cap",
                    "at": "2026-12-06T00:56:06.383422+00:00",
                    "from_provider": {"member": "marc", "user_id": "user/22222222-2222-4222-8222-222222222222",
                                      "provider": "claude_api", "model": "claude-haiku-5-5", "model_name": "Claude Haiku 5.5"},
                    "to_provider": {"member": "lea", "user_id": "user/33333333-3333-4333-8333-333333333333",
                                    "provider": "openrouter", "model": "anthropic/claude-haiku-5.5",
                                    "model_name": "Claude Haiku 5.5 (OpenRouter)"}}


def test_the_report_sent_by_gm_agents_is_accepted_as_is(game):
    live = game
    result = tool(live, 'ai', 'report_provider_relief', {'session_id': live.session_id, **GM_AGENTS_REPORT})
    assert not result.get('isError', False), result
    provider = live.app.state.store.ai_control(live.session_id)['provider']
    assert provider['model_name'] == 'Claude Haiku 5.5 (OpenRouter)' and provider['member'] == 'lea'


def test_screens_go_back_to_the_hosts_choice_when_the_internal_ai_gm_takes_over_again(game):
    """Après un passage de main, l'hôte relance le MJ IA interne (ou repasse au MJ IA interne) : gm-agents repart du
    fournisseur principal, les écrans aussi. Une relève vers une clé, elle, reste affichée après une pause."""
    live = game
    store = live.app.state.store
    chosen = {'mode': 'claude_api', 'model': 'claude-sonnet-5-5', 'member': 'marc'}
    assert not report(live)[0]
    call(live, 'POST', '/ai/suspend')
    call(live, 'POST', '/ai/resume')
    assert store.ai_provider(live.session_id, {'ai_provider': chosen})['member'] == 'lea'
    assert not report(live, to_provider=None)[0]
    call(live, 'POST', '/ai/resume')
    assert store.ai_provider(live.session_id, {'ai_provider': chosen}) == chosen
    carol = co_gm(live)
    assert not report(live, to_provider={'member': 'carol', 'user_id': carol.id, 'provider': 'claude_subscription'})[0]
    assert store.ai_provider(live.session_id, {'ai_provider': chosen})['mode'] == 'claude_subscription'
    # Une pause puis une reprise laissent le Claude de Carol aux commandes, et affiché comme tel.
    call(live, 'POST', '/ai/suspend')
    call(live, 'POST', '/ai/resume')
    assert store.ai_provider(live.session_id, {'ai_provider': chosen})['member'] == 'carol'
    call(live, 'POST', '/ai/driver', driver='internal')
    assert store.ai_provider(live.session_id, {'ai_provider': chosen}) == chosen
