"""Plusieurs Claude MJ et relève automatique annoncée (CDC Claude comme MJ IA, lot 5 : CM-15, CM-18 à CM-21), vrai hub.

Acceptation (§14) : un MJ assistant joue un PNJ sans jamais narrer à la place du principal ; une coupure du MJ actif
déclenche la relève vers le suivant de l'ordre défini par l'hôte, annoncée sur la table, annulable par l'hôte.
"""
import time
from uuid import uuid4

import pytest
from sqlmodel import Session

from rpg_table import claude_gm, console as console_module
from tests.test_claude_gm import act, action_row, claude, designate, narrate, table, wait  # noqa: F401 (fixture)
from tests.test_console import call, journal, state
from tests.test_gm_views_v12 import tool
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import ws


def co_gm(live, name='carol'):
    """Un second MJ de la campagne, présent à la session : son Claude peut assister ou prendre la relève (CM-18)."""
    from rpg_hub.core.accounts import User, now
    from rpg_hub.core.campaigns import Membership
    from rpg_hub.core.sessions import SessionParticipant
    with Session(live.accounts.engine, expire_on_commit=False) as db:
        user = User(username=name, password_hash=live.alice.password_hash)
        db.add(user); db.commit(); db.refresh(user)
        db.add(Membership(campaign_id=live.campaign.id, user_id=user.id, role='gm'))
        db.add(SessionParticipant(session_id='session/' + live.session_id, user_id=user.id, last_seen=now()))
        db.commit()
    _, live.cookies[name] = live.accounts.login(name, 'Correct-Horse-Alice-29!', '127.0.0.1')
    live.tokens[name] = live.issuer.user_token(live.cookies[name], 'rpg-table')['access_token']
    setattr(live, name, user)
    return user


def as_(live, operator, name, **arguments):
    """Appel de la passerelle pour le Claude d'un membre donné."""
    result = tool(live, 'ai', name, {'session_id': live.session_id, 'operator_sub': operator} | arguments)
    return result.get('isError', False), result['structuredContent']


def later(seconds=0):
    return time.time() + claude_gm.SILENCE_S + 1 + seconds


def public_types(live, who='bob'):
    return [e['type'] for e in live.client.get(path(live, 'events'), headers=auth(live, who)).json()['items']]


@pytest.fixture
def crew(table):
    live = table
    co_gm(live)
    designate(live)
    return live


# ---- MJ principal + assistants (CM-19) ----

def test_only_gms_of_the_campaign_become_assistants_and_never_the_principal(crew):
    live = crew
    call(live, 'POST', '/ai/assistants', 'alice', 403, assistants=[live.carol.id])
    assert call(live, 'POST', '/ai/assistants', status=422, assistants=[live.alice.id])['error']['code'] == 'claude_operator_not_gm'
    assert call(live, 'POST', '/ai/assistants', status=422, assistants=[live.gm.id])['error']['code'] == 'claude_assistant_is_principal'
    chosen = call(live, 'POST', '/ai/assistants', assistants=[live.carol.id])
    assert [a['operator_sub'] for a in chosen['ai']['assistants']] == [live.carol.id]
    found = tool(live, 'ai', 'claude_find_sessions', {'campaign_ref': live.campaign.id, 'operator_sub': live.carol.id})
    assert found['structuredContent']['items'] == [{'session_id': live.session_id, 'status': 'assistant', 'role': 'assistant',
                                                     'idle_s': None, 'connected': None}]
    # Désigné principal, l'assistant quitte la liste des assistants : une seule voix narrative.
    designated = designate(live, live.carol.id)
    assert designated['ai']['assistants'] == []


def test_an_assistant_plays_an_npc_without_ever_narrating_in_place_of_the_principal(crew):
    """§14, critère 6 : l'assistant propose la réplique d'un PNJ ; seul le principal parle à la table."""
    live = crew
    call(live, 'POST', '/ai/assistants', assistants=[live.carol.id])
    action = act(live, 'alice', 'Je demande au tavernier ce qu’il sait du phare')
    with ws(live, 'bob') as bob:
        resume(bob, state(live)['last_seq'])
        # L'assistant suit la partie sans rien prendre : l'action reste au principal.
        failed, seen = as_(live, live.carol.id, 'claude_wait_for_event', timeout_s=1)
        assert not failed and seen['status'] == 'assistant'
        assert [a['action_id'] for a in seen['pending']['actions']] == [action]
        assert not [e for e in seen['events'] if e['type'] == 'player_action']
        assert action_row(live, action).status == 'queued'
        assert 'ne narrez jamais' in seen['instructions']
        # Il ne parle jamais à la table, même s'il essaie.
        failed, refused = as_(live, live.carol.id, 'claude_narrate', operation_id=str(uuid4()), text='« Le phare ? Maudit. »',
                              speaker='Tavernier')
        assert failed and refused['error']['code'] == 'claude_assistant_only'
        failed, refused = as_(live, live.carol.id, 'claude_write_summary', operation_id=str(uuid4()), text='Résumé')
        assert failed and refused['error']['code'] == 'claude_assistant_only'
        # Il propose la réplique au principal.
        failed, note = as_(live, live.carol.id, 'claude_send_note', operation_id=str(uuid4()), kind='npc', speaker='Tavernier',
                           text='« Le phare ? Personne n’y monte plus depuis la tempête. »')
        assert not failed, note
        got = wait(live)
        # Le principal a aussi appris le choix de ses assistants (événement de contrôle).
        got['events'] = [e for e in got['events'] if e['type'] != 'control']
        assert [e['type'] for e in got['events']] == ['player_action', 'gm_note']
        proposal = got['events'][1]
        assert proposal == proposal | {'from': live.carol.id, 'role': 'assistant', 'kind': 'npc', 'speaker': 'Tavernier'}
        # Le principal garde le dernier mot : il publie la réplique, une seule fois, sous le nom du PNJ.
        narrate(live, '« Le phare ? Personne n’y monte plus depuis la tempête. »', speaker='Tavernier', in_reply_to=[action])
        assert until(bob, 'narration.published')['payload']['speaker'] == 'Tavernier'
    # Les joueurs ne voient jamais les notes entre MJ ; l'hôte les voit dans son journal.
    assert 'ai.note' not in public_types(live)
    entries = journal(live)['items']
    assert any(e['type'] == 'ai.note' and e['hidden'] and 'Tavernier' in e['summary'] for e in entries)
    narrations = [e for e in live.client.get(path(live, 'events'), headers=auth(live)).json()['items']
                  if e['type'] == 'narration.published']
    assert [n['payload']['operator_sub'] for n in narrations] == [live.gm.id]
    # L'assistant voit la narration du principal à son appel suivant, et la consigne du principal lui parvient.
    as_(live, live.gm.id, 'claude_send_note', operation_id=str(uuid4()), kind='note', text='Gère les gobelins au prochain combat.')
    failed, seen = as_(live, live.carol.id, 'claude_wait_for_event', timeout_s=1)
    kinds = [e['type'] for e in seen['events']]
    assert 'narration' in kinds and 'gm_note' in kinds
    assert [e['from'] for e in seen['events'] if e['type'] == 'gm_note'] == [live.gm.id]


def test_an_assistant_never_counts_as_the_principal_being_alive(crew):
    """Les appels de l'assistant ne lèvent pas l'alerte du principal et ne touchent pas à sa boucle."""
    live = crew
    call(live, 'POST', '/ai/assistants', assistants=[live.carol.id])
    wait(live, timeout_s=1)
    action = act(live)
    vigil = live.app.state.claude
    assert live.client.portal.call(vigil.check, later()) == [live.session_id]
    as_(live, live.carol.id, 'claude_wait_for_event', timeout_s=1)
    as_(live, live.carol.id, 'claude_current_state')
    assert live.app.state.store.ai_control(live.session_id)['unresponsive'] is True
    got = wait(live, timeout_s=1)  # le principal revient : l'action lui est remise, une fois
    assert [e['action_id'] for e in got['events'] if e['type'] == 'player_action'] == [action]


def test_a_removed_assistant_loses_the_table(crew):
    live = crew
    call(live, 'POST', '/ai/assistants', assistants=[live.carol.id])
    call(live, 'POST', '/ai/assistants', assistants=[])
    failed, body = as_(live, live.carol.id, 'claude_wait_for_event', timeout_s=1)
    assert failed and body['error']['code'] == 'claude_not_designated'


# ---- relève automatique annoncée (CM-15, CM-21) ----

def test_a_silent_principal_is_relieved_by_the_next_of_the_order_announced_on_the_table(crew):
    """§14, critère 5 : coupure simulée → relève vers le suivant de l'ordre, annoncée sur la table, sans rien perdre."""
    live = crew
    order = [{'kind': 'claude', 'subject': live.carol.id}, {'kind': 'ai'}, {'kind': 'human', 'subject': live.gm.id}]
    call(live, 'PUT', '/relief', order=order)
    wait(live, timeout_s=1)
    action = act(live)
    wait(live)  # le principal prend l'action… puis se tait (limite d'usage)
    vigil = live.app.state.claude
    with ws(live, 'bob') as bob, ws(live) as gm:
        last = state(live)['last_seq']
        resume(bob, last); resume(gm, last)
        assert live.client.portal.call(vigil.check, later()) == [live.session_id]
        pending = call(live, 'GET', '')['relief']['pending']
        assert pending['to'] == order[0] and pending['auto'] is True and pending['chosen'] is False
        assert until(gm, 'console.relief_announced')['payload']['pending']['auto'] is True
        # Les joueurs voient « Changement de MJ », sans détail du MJ suivant.
        assert until(bob, 'ai.handover')['payload'] == {'phase': 'announced', 'to': 'claude'}
        # Rien n'est appliqué avant la fin du délai laissé à l'hôte.
        assert live.client.portal.call(vigil.check, later()) == []
        assert call(live, 'GET', '')['ai']['claude']['operator_sub'] == live.gm.id
        applied = live.client.portal.call(vigil.check, later(console_module.RELIEF_GRACE_S + 1))
        assert applied == []  # pas de nouvelle alerte ; la relève est appliquée
        control = until(bob, 'console.driver')['payload']
        assert control == {'suspended': False, 'controller': 'ai', 'driver': 'claude', 'operator': live.carol.id}
        assert until(bob, 'ai.handover')['payload'] == {'phase': 'applied', 'to': 'claude'}
    now_state = call(live, 'GET', '')
    assert now_state['relief']['pending'] is None and now_state['relief']['last']['to'] == order[0]
    assert now_state['ai']['claude']['by'] == 'relief'
    # Le Claude de relève reprend depuis le résumé et l'état courant ; l'action en cours lui revient, jamais deux fois.
    assert action_row(live, action).status == 'queued'
    failed, current = as_(live, live.carol.id, 'claude_current_state')
    assert not failed and current['status'] == 'active'
    failed, got = as_(live, live.carol.id, 'claude_wait_for_event', timeout_s=2)
    assert [e['action_id'] for e in got['events'] if e['type'] == 'player_action'] == [action]
    failed, refused = as_(live, live.gm.id, 'claude_wait_for_event', timeout_s=1)
    assert failed and refused['error']['code'] == 'claude_not_designated'
    failed, receipt = as_(live, live.carol.id, 'claude_narrate', operation_id=str(uuid4()), text='Le vent tourne.',
                          in_reply_to=[action])
    assert not failed and receipt['answered'] == [action]
    kinds = [e['type'] for e in journal(live)['items']]
    assert {'ai.alert', 'console.relief_announced', 'console.relief_applied'} <= set(kinds)


def test_the_host_cancels_or_redirects_an_announced_relief(crew):
    live = crew
    call(live, 'PUT', '/relief', order=[{'kind': 'claude', 'subject': live.carol.id}])
    act(live)
    vigil = live.app.state.claude
    with ws(live, 'bob') as bob:
        resume(bob, state(live)['last_seq'])
        live.client.portal.call(vigil.check, later())
        assert until(bob, 'ai.handover')['payload']['phase'] == 'announced'
        call(live, 'POST', '/relief/decision', decision='cancel')
        assert until(bob, 'ai.handover')['payload'] == {'phase': 'cancelled', 'to': None}
    live.client.portal.call(vigil.check, later(console_module.RELIEF_GRACE_S + 1))
    assert call(live, 'GET', '')['ai']['claude']['operator_sub'] == live.gm.id  # rien n'a changé
    # L'hôte choisit quelqu'un d'autre : reprendre la main lui-même.
    call(live, 'POST', '/relief/announce')
    call(live, 'POST', '/relief/decision', decision='choose', to={'kind': 'human', 'subject': live.gm.id})
    live.client.portal.call(vigil.check, later(console_module.RELIEF_GRACE_S + 1))
    ai = call(live, 'GET', '')['ai']
    assert ai['controller'] == 'human' and ai['suspended'] is True


def test_a_principal_back_before_the_handover_withdraws_the_automatic_relief(crew):
    live = crew
    call(live, 'PUT', '/relief', order=[{'kind': 'claude', 'subject': live.carol.id}])
    act(live)
    vigil = live.app.state.claude
    live.client.portal.call(vigil.check, later())
    assert call(live, 'GET', '')['relief']['pending']['auto'] is True
    wait(live, timeout_s=1)  # il revient à temps
    assert call(live, 'GET', '')['relief']['pending'] is None
    live.client.portal.call(vigil.check, later(console_module.RELIEF_GRACE_S + 1))
    assert call(live, 'GET', '')['ai']['claude']['operator_sub'] == live.gm.id
    assert 'console.relief_withdrawn' in [e['type'] for e in journal(live)['items']]


def test_the_relief_skips_who_cannot_take_over_and_a_silent_successor_hands_on_down_the_order(crew):
    """Le MJ IA interne non relié est sauté ; le Claude de relève qui ne vient jamais passe la main au suivant."""
    live = crew
    order = [{'kind': 'ai'}, {'kind': 'claude', 'subject': live.carol.id}, {'kind': 'human', 'subject': live.gm.id}]
    call(live, 'PUT', '/relief', order=order)
    act(live)
    vigil = live.app.state.claude
    live.client.portal.call(vigil.check, later())
    assert call(live, 'GET', '')['relief']['pending']['to'] == order[1]
    live.client.portal.call(vigil.check, later(console_module.RELIEF_GRACE_S + 1))
    assert call(live, 'GET', '')['ai']['claude']['operator_sub'] == live.carol.id
    # Carol ne vient jamais : son silence est compté depuis sa désignation, puis la main passe au MJ humain.
    at = later(2 * console_module.RELIEF_GRACE_S + claude_gm.SILENCE_S + 5)
    live.client.portal.call(vigil.check, at)
    assert call(live, 'GET', '')['relief']['pending']['to'] == order[2]
    live.client.portal.call(vigil.check, at + console_module.RELIEF_GRACE_S + 1)
    ai = call(live, 'GET', '')['ai']
    assert ai['controller'] == 'human'
    # Au bout de l'ordre, plus de relève automatique : l'alerte reste à l'hôte, la partie n'est jamais bloquée.


def test_without_order_the_alert_stays_with_the_host(crew):
    live = crew
    act(live)
    vigil = live.app.state.claude
    assert live.client.portal.call(vigil.check, later()) == [live.session_id]
    assert call(live, 'GET', '')['relief']['pending'] is None


def test_the_relief_script_sees_when_its_claude_is_awaited(crew):
    """Le script local de relève lit `idle_s` : le silence du principal, compté depuis sa désignation ou son dernier appel."""
    live = crew
    found = tool(live, 'ai', 'claude_find_sessions', {'campaign_ref': live.campaign.id, 'operator_sub': live.gm.id})
    item = found['structuredContent']['items'][0]
    assert item['role'] == 'principal' and 0 <= item['idle_s'] < 30 and item['connected'] is False
    with Session(live.app.state.store.engine) as db:
        link = db.get(claude_gm.ClaudeLink, live.session_id)
        link.last_call_at -= 600
        db.add(link); db.commit()
    found = tool(live, 'ai', 'claude_find_sessions', {'campaign_ref': live.campaign.id, 'operator_sub': live.gm.id})
    assert found['structuredContent']['items'][0]['idle_s'] >= 600


@pytest.mark.parametrize('command', ['take-over', 'suspend', 'driver'])
def test_a_host_decision_during_the_grace_period_cancels_the_announced_relief(crew, command):
    """L'hôte garde la main : reprendre, suspendre ou confier la partie à quelqu'un pendant le délai annule la relève."""
    live = crew
    call(live, 'PUT', '/relief', order=[{'kind': 'claude', 'subject': live.carol.id}])
    act(live)
    vigil = live.app.state.claude
    with ws(live, 'bob') as bob:
        resume(bob, state(live)['last_seq'])
        live.client.portal.call(vigil.check, later())
        assert until(bob, 'ai.handover')['payload']['phase'] == 'announced'
        if command == 'driver':
            call(live, 'POST', '/ai/driver', driver='internal')
        else:
            call(live, 'POST', '/ai/' + command)
        assert until(bob, 'ai.handover')['payload'] == {'phase': 'cancelled', 'to': None}
    assert call(live, 'GET', '')['relief']['pending'] is None
    before = call(live, 'GET', '')['ai']
    live.client.portal.call(vigil.check, later(console_module.RELIEF_GRACE_S + 1))
    after = call(live, 'GET', '')['ai']
    assert {k: after[k] for k in ('controller', 'suspended', 'driver', 'claude')} == \
        {k: before[k] for k in ('controller', 'suspended', 'driver', 'claude')}


def test_a_stale_relief_never_overrides_a_changed_gm(crew, monkeypatch):
    """Course : l'hôte reprend la main pendant que la vigie vérifie le MJ suivant au hub ; la relève n'écrase rien."""
    live = crew
    call(live, 'PUT', '/relief', order=[{'kind': 'claude', 'subject': live.carol.id}])
    act(live)
    vigil = live.app.state.claude
    live.client.portal.call(vigil.check, later())
    console = live.app.state.console

    async def eligible(session, campaign, entry, data):
        with Session(live.app.state.store.engine) as db:  # la prise de main arrive pendant l'appel au hub
            row = db.get(console_module.ConsoleState, live.session_id)
            row.data = dict(row.data, ai=dict(row.data['ai'], controller='human', suspended=True))
            db.add(row); db.commit()
        return True
    monkeypatch.setattr(console, 'eligible', eligible)
    assert live.client.portal.call(console.apply_due, later(console_module.RELIEF_GRACE_S + 1)) == []
    current = call(live, 'GET', '')
    assert current['ai']['controller'] == 'human' and current['ai']['claude']['operator_sub'] == live.gm.id
    assert current['relief']['pending'] is None


def test_the_former_principal_cannot_narrate_once_relieved(crew):
    live = crew
    call(live, 'PUT', '/relief', order=[{'kind': 'claude', 'subject': live.carol.id}])
    act(live)
    vigil = live.app.state.claude
    live.client.portal.call(vigil.check, later())
    live.client.portal.call(vigil.check, later(console_module.RELIEF_GRACE_S + 1))
    failed, body = as_(live, live.gm.id, 'claude_narrate', operation_id=str(uuid4()), text='Je reviens.')
    assert failed and body['error']['code'] == 'claude_not_designated'
