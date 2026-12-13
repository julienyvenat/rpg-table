"""Messages d'erreur guidés, lot 2 (ME-14) : joueur déconnecté pendant son tour — pause, reprise, puis tour passé."""
import time

import pytest

from tests.test_combat import configured, next_turn, snapshot, start
from tests.test_rooms import auth, live, path, resume


def events(socket, kinds, limit=40):
    """Les prochaines trames de ces types, en ignorant le reste (présence, voyant, …)."""
    for _ in range(limit):
        event = socket.receive_json()
        if event['type'] in kinds:
            return event
    raise AssertionError('Expected one of ' + ', '.join(kinds))


@pytest.fixture
def quick(live, monkeypatch):
    monkeypatch.setattr('rpg_table.turn_pause.GRACE', 0.2)
    pauses = live.app.state.rooms.turn_pauses
    monkeypatch.setattr(pauses, 'delay', lambda session: 1)
    return live


def connect(live, who):
    return live.client.websocket_connect(path(live), headers=auth(live, who), subprotocols=['rpg-table.v1'])


def test_disconnected_player_turn_pauses_resumes_then_passes(quick, monkeypatch):
    live = quick
    ids, _ = configured(live, monkeypatch)
    pc = ids[0]
    with connect(live, 'gm') as gm:
        resume(gm)
        start(live, ids)  # le loup du MJ commence : jamais de pause pour une créature du MJ
        with connect(live, 'alice') as alice:
            resume(alice)
            next_turn(live)
            assert snapshot(live)['combat']['active_token_id'] == pc
            time.sleep(0.5)
            assert live.app.state.rooms.turn_pauses.paused == {}  # joueuse présente : rien en pause
        # Déconnectée pendant son tour : pause annoncée à tous les écrans restants.
        paused = events(gm, ('turn.paused',))
        assert paused['payload']['token_id'] == pc and paused['payload']['seconds'] == 1
        assert 'owner' not in str(paused['payload'])
        # Elle revient avant le délai : le tour reprend, rien n'est passé.
        monkeypatch.setattr(live.app.state.rooms.turn_pauses, 'delay', lambda session: 30)
        with connect(live, 'alice') as alice:
            resume(alice)
            assert events(gm, ('turn.resumed',))['payload'] == {'token_id': pc, 'reason': 'back'}
        assert snapshot(live)['combat']['active_token_id'] == pc
        # Partie à nouveau : cette fois le délai passe et la table passe le tour elle-même.
        monkeypatch.setattr(live.app.state.rooms.turn_pauses, 'delay', lambda session: 1)
        assert events(gm, ('turn.paused',))['payload']['token_id'] == pc
        passed = events(gm, ('state.updated',))
        assert passed['payload']['change'] == {'type': 'combat.turn_passed', 'token_id': pc}
        assert events(gm, ('turn.resumed',))['payload'] == {'token_id': pc, 'reason': 'passed'}
    state = snapshot(live)
    assert state['combat']['active_token_id'] == ids[1] and state['combat']['round'] == 2
    # Elle retrouve tout là où elle en était : la même table, son personnage, le tour suivant.
    with connect(live, 'alice') as alice:
        mine = resume(alice)['payload']
        assert mine['version'] == state['version'] and any(t['id'] == pc for t in mine['tokens'])
        assert live.client.get(path(live, 'events'), headers=auth(live, 'alice')).status_code == 200


def test_a_quick_reconnection_or_the_gm_moving_on_never_passes_the_turn(quick, monkeypatch):
    live = quick
    ids, _ = configured(live, monkeypatch)
    pc = ids[0]
    pauses = live.app.state.rooms.turn_pauses
    monkeypatch.setattr(pauses, 'delay', lambda session: 30)
    monkeypatch.setattr('rpg_table.turn_pause.GRACE', 2.0)
    with connect(live, 'gm') as gm:
        resume(gm)
        with connect(live, 'alice') as alice:
            resume(alice)
            start(live, ids)
            next_turn(live)
        # Coupure plus courte que la reconnexion automatique : aucune pause.
        with connect(live, 'alice') as alice:
            resume(alice)
            time.sleep(2.5)
            assert pauses.paused == {}
        assert events(gm, ('turn.paused',))['payload']['token_id'] == pc
        # Le MJ passe lui-même au suivant pendant la pause : elle s'arrête, sans second passage.
        next_turn(live)
        assert events(gm, ('turn.resumed',))['payload'] == {'token_id': pc, 'reason': 'changed'}
    assert snapshot(live)['combat']['active_token_id'] == ids[1] and pauses.paused == {}


def test_turn_pause_messages_carry_no_technical_detail(quick, monkeypatch):
    live = quick
    ids, _ = configured(live, monkeypatch)
    start(live, ids)
    next_turn(live)
    with connect(live, 'gm') as gm:
        resume(gm)
        paused = events(gm, ('turn.paused',))
    assert set(paused['payload']) == {'token_id', 'seconds', 'remaining'}
    text = str(paused)
    assert 'service/table' not in text and 'user/' not in text and 'Traceback' not in text


def test_a_second_combat_passes_the_same_player_turn_again(quick, monkeypatch):
    """Revue : un nouveau combat repart au round 1 ; la même clé de tour ne doit ni bloquer ni boucler."""
    live = quick
    ids, metrics = configured(live, monkeypatch)
    pc = ids[0]
    from rpg_table.dice import evaluate
    results = iter([9, 8, 9, 8])
    monkeypatch.setattr('rpg_table.store.evaluate', lambda expression: evaluate(expression, randbelow=lambda _: next(results)))
    with connect(live, 'gm') as gm:
        resume(gm)
        for _ in range(2):
            start(live, ids)
            next_turn(live)
            assert events(gm, ('turn.paused',))['payload']['token_id'] == pc
            assert events(gm, ('turn.resumed',))['payload'] == {'token_id': pc, 'reason': 'passed'}
            assert snapshot(live)['combat']['active_token_id'] == ids[1]
            from tests.test_battlemap import operation
            assert live.client.post(path(live, 'combat/end'), headers=auth(live),
                                    json=operation(snapshot(live)['version'])).status_code == 200
