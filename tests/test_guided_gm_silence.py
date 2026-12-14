"""Messages d'erreur guidés, lot 1 côté table (CDC ME-4, ME-5, ME-11 ; §13 ; §14 critères 1 et 2).

gm-agents signale qu'il tarde puis qu'il réessaie (`provider.waiting`, `provider.retrying`) : la table les passe à tous
les écrans, sans aucun détail. Le MJ IA muet ne bloque jamais la partie : l'hôte (tout MJ humain de la campagne) relance
le tour en un clic (`console/ai/retry`), passe à la relève (`console/ai/relieve`) ou reprend en MJ humain ; les joueurs
n'ont aucune de ces commandes."""
import asyncio
from uuid import uuid4

import pytest
from sqlmodel import Session, select

from rpg_table.actions import Activity, Operation
from rpg_table.console import Console
from rpg_table.errors import TableError
from rpg_table.state import project_event
from tests.test_agents import bridge, command, frame  # noqa: F401 (fixture)
from tests.test_rooms import auth, live  # noqa: F401 (fixture)


def failed_turn():
    turn = str(uuid4())
    return [frame(turn, 1, 'turn.started'), frame(turn, 2, 'provider.waiting'), frame(turn, 3, 'provider.retrying'),
            frame(turn, 4, 'provider.waiting'),
            frame(turn, 5, 'error', error={'code': 'service_unavailable', 'message': 'LLM provider unavailable',
                                           'details': [{'code': 'llm_unavailable'}]}, request_id='rid')]


def good_turn():
    turn = str(uuid4())
    return [frame(turn, 1, 'turn.started'), frame(turn, 2, 'narration', text='La porte grince.', lang='fr',
                                                  visibility='all'), frame(turn, 3, 'turn.completed')]


def console_of(b):
    b.agents.rooms.agents = b.agents
    return Console(b.agents.rooms)


def fail_once(b):
    b.remote.frames = failed_turn()

    async def run():
        row = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        return b.store.get_action(b.session, row['action_id'][7:])
    return asyncio.run(run())


def activities(b):
    with Session(b.store.engine) as db:
        return db.exec(select(Activity).order_by(Activity.seq)).all()


def test_waiting_and_retry_signals_reach_every_screen_without_detail(bridge):
    b = bridge
    action = fail_once(b)
    assert action.status == 'failed'
    rows = [row for row in activities(b) if row.type.startswith('agent.provider.')]
    assert [row.type for row in rows] == ['agent.provider.waiting', 'agent.provider.retrying', 'agent.provider.waiting']
    assert {row.visibility for row in rows} == {'public'}
    for row in rows:
        event = {'type': row.type, 'visibility': row.visibility, 'payload': dict(row.payload)}
        assert project_event(event, 'player')['payload']['data'] == {}


def test_the_host_retries_the_silent_turn_in_one_click(bridge):
    b = bridge
    failed = fail_once(b)
    console = console_of(b)
    b.remote.frames = good_turn()

    async def run():
        op = Operation(operation_id=uuid4())
        # ME-4 : un joueur n'a pas ce bouton, le serveur refuse aussi.
        with pytest.raises(TableError) as player:
            await console.ai_retry(b.alice, b.session, op, 'rid')
        assert player.value.status == 403
        done = await console.ai_retry(b.gm, b.session, op, 'rid')
        # Rejouée (double clic, réseau), la commande rend son reçu sans relancer une seconde fois.
        assert await console.ai_retry(b.gm, b.session, op, 'rid') == done
        await b.agents.drain(b.session)
        return done
    done = asyncio.run(run())
    again = b.store.get_action(b.session, done['retried'][7:])
    # Même joueur, même personnage, même texte ; nouvelle opération en amont (le tour échoué reste échoué).
    assert again.status == 'completed' and again.actor_sub == 'alice' and again.id != failed.id
    assert again.payload['text'] == failed.payload['text'] and again.payload['character_ref'] == b.ref
    first, second = b.remote.posts
    assert first['text'] == second['text'] and first['operation_id'] != second['operation_id']
    assert second['subject_sub'] == 'alice'
    # Plus rien à relancer : refus clair (catalogue), jamais d'erreur technique.
    with pytest.raises(TableError) as nothing:
        asyncio.run(console.ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid'))
    assert (nothing.value.status, nothing.value.code) == (409, 'nothing_to_retry')


def test_the_host_passes_to_the_relief_then_the_turn_is_played_again(bridge):
    b = bridge
    fail_once(b)
    console = console_of(b)
    asked = []
    plain = b.remote.request

    async def request(method, path, rid, *, body=None, subject=None):
        if path.endswith('/provider-relief'):
            asked.append(body)
            return {'outcome': 'key'}
        return await plain(method, path, rid, body=body, subject=subject)
    b.remote.request = request
    b.remote.frames = good_turn()

    async def run():
        done = await console.ai_relieve(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        await b.agents.drain(b.session)
        return done
    done = asyncio.run(run())
    assert done['outcome'] == 'key' and asked[0]['subject_sub'] == 'gm'
    assert b.store.get_action(b.session, done['retried'][7:]).status == 'completed'


def test_two_clicks_on_relief_for_the_same_turn_relieve_a_single_provider(bridge):
    """Deux MJ (ou deux clics) passent à la relève pour le même tour : une seule relève chez gm-agents (même
    opération), sinon le second clic sauterait un fournisseur de la chaîne."""
    b = bridge
    fail_once(b)
    console = console_of(b)
    asked = []
    plain = b.remote.request

    async def request(method, path, rid, *, body=None, subject=None):
        if path.endswith('/provider-relief'):
            asked.append(body)
            return {'outcome': 'key'}
        return await plain(method, path, rid, body=body, subject=subject)
    b.remote.request = request
    b.remote.frames = good_turn()

    async def run():
        one = await console.ai_relieve(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        two = await console.ai_relieve(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        await b.agents.drain(b.session)
        return one, two
    one, two = asyncio.run(run())
    assert len(asked) == 2 and asked[0]['operation_id'] == asked[1]['operation_id']
    assert one['retried'] == two['retried']


def test_without_relief_left_the_turn_is_not_played_again(bridge):
    """Plus de relève : gm-agents a prévenu la table (l'hôte a la main, FIP-19) ; rien n'est relancé."""
    b = bridge
    fail_once(b)
    console = console_of(b)
    plain = b.remote.request

    async def request(method, path, rid, *, body=None, subject=None):
        if path.endswith('/provider-relief'):
            return {'outcome': 'human'}
        return await plain(method, path, rid, body=body, subject=subject)
    b.remote.request = request
    done = asyncio.run(console.ai_relieve(b.gm, b.session, Operation(operation_id=uuid4()), 'rid'))
    assert done['outcome'] == 'human' and done['retried'] is None


def test_a_game_without_provider_chain_has_no_relief(bridge):
    b = bridge
    fail_once(b)
    console = console_of(b)
    plain = b.remote.request

    async def request(method, path, rid, *, body=None, subject=None):
        if path.endswith('/provider-relief'):
            raise TableError(409)
        return await plain(method, path, rid, body=body, subject=subject)
    b.remote.request = request
    with pytest.raises(TableError) as refused:
        asyncio.run(console.ai_relieve(b.gm, b.session, Operation(operation_id=uuid4()), 'rid'))
    assert (refused.value.status, refused.value.code) == (409, 'relief_unavailable')
    with pytest.raises(TableError) as player:
        asyncio.run(console.ai_relieve(b.alice, b.session, Operation(operation_id=uuid4()), 'rid'))
    assert player.value.status == 403


def test_a_turn_still_running_is_cancelled_then_played_again(bridge):
    """Le MJ IA tarde encore (message clair après le délai) : « Réessayer » annule le tour en cours, puis le rejoue."""
    b = bridge
    console = console_of(b)
    turn = str(uuid4())
    plain = b.remote.stream

    async def stream(session, body, rid):
        if not b.remote.posts:
            b.remote.frames = [frame(turn, 1, 'turn.started'), frame(turn, 2, 'provider.waiting')]
            b.remote.wait = asyncio.Event()  # le fournisseur ne répond pas ; l'annulation le libère
        else:
            b.remote.frames, b.remote.wait, b.remote.status = good_turn(), None, 'completed'
        async for item in plain(session, body, rid):
            yield item
    b.remote.stream = stream

    async def run():
        row = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        worker = asyncio.create_task(b.agents.drain(b.session))
        for _ in range(200):
            if b.remote.posts:
                break
            await asyncio.sleep(.01)
        done = await console.ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        await asyncio.wait_for(worker, 10)
        return row, done
    row, done = asyncio.run(run())
    first = b.store.get_action(b.session, row['action_id'][7:])
    assert first.cancel_requested and first.status == 'cancelled' and b.remote.cancelled
    assert b.store.get_action(b.session, done['retried'][7:]).status == 'completed'
    assert len(b.remote.posts) == 2


def test_only_a_gm_of_the_campaign_reaches_the_buttons_over_rest(live):
    """Par rôle, vrai hub (§13) : joueurs, MJ IA et inconnus n'ont ni « Réessayer » ni « Passer à la relève » ; le MJ
    humain de la campagne les a (ici, rien à relancer : refus clair du catalogue)."""
    from tests.test_console import ai_campaign, call
    from tests.test_voice_private import gm_agents_token
    ai_campaign(live)
    live.tokens['ai'] = gm_agents_token(live)
    for who, status in (('alice', 403), ('bob', 403), ('ai', 403), ('outsider', 404)):
        call(live, 'POST', '/ai/retry', who, status)
        call(live, 'POST', '/ai/relieve', who, status)
    assert call(live, 'POST', '/ai/retry', 'gm', 409)['error']['code'] == 'nothing_to_retry'
    assert call(live, 'POST', '/ai/relieve', 'gm', 409)['error']['code'] == 'relief_unavailable'


def test_a_turn_that_already_changed_the_table_is_never_played_twice(bridge):
    """Le narrateur s'est tu après l'application des dégâts : rejouer le tour les appliquerait deux fois."""
    b = bridge
    turn = str(uuid4())
    b.remote.frames = [frame(turn, 1, 'turn.started'), frame(turn, 2, 'effect.applied', effect_id='e1', kind='damage'),
                       frame(turn, 3, 'error', error={'code': 'service_unavailable', 'message': 'x', 'details': []})]

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
    asyncio.run(run())
    console = console_of(b)
    with pytest.raises(TableError) as refused:
        asyncio.run(console.ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid'))
    assert refused.value.code == 'retry_after_effects' and len(b.remote.posts) == 1


def test_a_turn_cut_by_the_table_deadline_can_be_retried_and_keeps_its_place(bridge):
    b = bridge
    failed = fail_once(b)
    console = console_of(b)
    b.store.update_action(failed.id, status='cancelled')  # délai d'un tour dépassé : annulé sans demande de personne

    async def run():
        b.remote.frames = good_turn()
        later = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')  # une autre action arrive pendant ce temps
        done = await console.ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        return later, done
    later, done = asyncio.run(run())
    # La copie garde la place de l'original : elle passe avant l'action arrivée après.
    assert b.store.claim_action(b.session).id == done['retried'][7:]


def test_a_retry_with_the_players_token_about_to_expire_is_refused_clearly(bridge):
    b = bridge
    failed = fail_once(b)
    with Session(b.store.engine) as db:
        from rpg_table.actions import AgentAction
        row = db.get(AgentAction, failed.id)
        row.actor = dict(row.actor) | {'exp': 1}
        db.add(row); db.commit()
    with pytest.raises(TableError) as late:
        asyncio.run(console_of(b).ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid'))
    assert late.value.code == 'retry_too_late'


def hanging_then(b, after):
    """Premier tour : le fournisseur se tait jusqu'à l'annulation, puis le tour envoie `after` ; les suivants
    réussissent."""
    plain = b.remote.stream

    async def stream(session, body, rid):
        if not b.remote.posts:
            turn = str(uuid4())
            b.remote.frames = [frame(turn, 1, 'turn.started'), frame(turn, 2, 'provider.waiting')]
            b.remote.wait = asyncio.Event()
            async for item in plain(session, body, rid):
                yield item
            for i, (name, data) in enumerate(after):
                yield frame(turn, 3 + i, name, **data)
            return
        b.remote.frames, b.remote.wait, b.remote.status = good_turn(), None, 'completed'
        async for item in plain(session, body, rid):
            yield item
    b.remote.stream = stream


async def started(b):
    worker = asyncio.create_task(b.agents.drain(b.session))
    for _ in range(200):
        if b.remote.posts:
            break
        await asyncio.sleep(.01)
    return worker


def test_two_clicks_on_retry_queue_a_single_copy_of_the_turn(bridge):
    """Deux MJ (ou deux clics) relancent le même tour muet : une seule copie, rejouée une seule fois."""
    b = bridge
    console = console_of(b)
    hanging_then(b, [('turn.cancelled', {})])

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        worker = await started(b)
        one = await console.ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        two = await console.ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        await asyncio.wait_for(worker, 10)
        return one, two
    one, two = asyncio.run(run())
    assert one['retried'] == two['retried'] and len(b.remote.posts) == 2


def test_effects_applied_while_the_retry_stops_the_turn_are_never_applied_twice(bridge):
    """Le fournisseur répond pendant que l'hôte relance : les dégâts arrivent après la vérification ; la copie ne part
    pas et l'hôte lit le message clair (terminer en MJ humain)."""
    b = bridge
    console = console_of(b)
    hanging_then(b, [('effect.applied', {'effect_id': 'e1', 'kind': 'damage'}), ('turn.cancelled', {})])

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        worker = await started(b)
        done = await console.ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        await asyncio.wait_for(worker, 10)
        return done
    done = asyncio.run(run())
    copy = b.store.get_action(b.session, done['retried'][7:])
    assert copy.status == 'failed' and copy.error_code == 'retry_after_effects' and len(b.remote.posts) == 1
    # Relancer la copie refusée (autre écran, onglet périmé) rejouerait les mêmes dégâts : refusé aussi.
    with pytest.raises(TableError) as refused:
        asyncio.run(console.ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid'))
    assert refused.value.code == 'retry_after_effects' and len(b.remote.posts) == 1


def test_a_turn_answered_while_the_retry_stops_it_is_not_played_again(bridge):
    """Le fournisseur finit par répondre pendant que l'hôte relance, sans effet : le joueur a déjà sa narration (et ses
    jets) ; la copie ne part pas, sinon il aurait une seconde narration et de nouveaux jets."""
    b = bridge
    console = console_of(b)
    hanging_then(b, [('narration', {'text': 'La porte grince.', 'lang': 'fr', 'visibility': 'all'}), ('turn.completed', {})])

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        worker = await started(b)
        done = await console.ai_retry(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        await asyncio.wait_for(worker, 10)
        return done
    done = asyncio.run(run())
    copy = b.store.get_action(b.session, done['retried'][7:])
    assert copy.status == 'failed' and copy.error_code == 'retry_already_answered' and len(b.remote.posts) == 1


def test_relief_leaves_a_turn_that_already_changed_the_table_to_finish(bridge):
    """« Passer à la relève » pendant un tour qui a déjà appliqué un effet : le tour n'est ni coupé ni rejoué (il finit
    avec le fournisseur suivant), et l'hôte lit pourquoi."""
    b = bridge
    console = console_of(b)
    turn = str(uuid4())
    b.remote.frames = [frame(turn, 1, 'turn.started'), frame(turn, 2, 'effect.applied', effect_id='e1', kind='damage')]
    b.remote.wait = asyncio.Event()
    plain = b.remote.request

    async def request(method, path, rid, *, body=None, subject=None):
        if path.endswith('/provider-relief'):
            return {'outcome': 'key'}
        return await plain(method, path, rid, body=body, subject=subject)
    b.remote.request = request

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        worker = await started(b)
        for _ in range(200):
            if any(a.type == 'agent.effect.applied' for a in activities(b)):
                break
            await asyncio.sleep(.01)
        done = await console.ai_relieve(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        b.remote.wait.set()
        await asyncio.wait_for(worker, 10)
        return done
    done = asyncio.run(run())
    assert done['refusal'] == 'retry_after_effects' and done['retried'] is None
    assert not b.remote.cancelled and len(b.remote.posts) == 1
