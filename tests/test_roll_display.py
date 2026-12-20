"""Jets en un clic, lot 4 : jets au vrai dé gardés par la table, télé, journal, correction d'une faute de frappe (JU-15 à JU-17).

Vrai hub ; doubles HTTP de rpg-rules (attaque avec avantage proposé) et de rpg-characters. Le double de rpg-rules
rend le jet tapé (`outcome.d20_test`) ; la table en tire une trace de jet (télé, journal, correction).
"""
import json
from uuid import uuid4

import pytest
from sqlmodel import Session, select

from rpg_table.store import JournalDelivery
from tests.test_battlemap import operation
from tests.test_one_click import Characters, Rules, table  # noqa: F401 (fixture)
from tests.test_ranges import table as ranges_table, version  # noqa: F401 (fixture)
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)


class Combat(Characters):
    async def combat_mechanics(self, token, context, rid, *, owners=None):
        return {'bonus': 2, 'walk_speed_ft': 30, 'provenance': {'edition_id': context['edition_id'],
                'catalog': {'version': '1', 'sha256': 'a' * 64}, 'sources': {'license': 'CC-BY-4.0', 'attribution': 'x'}}}


def action(t):
    return {'kind': 'attack_roll', 'user': t['hero'], 'rollers': [{'creature': t['hero'], 'modifier': 5}], 'target': t['rat']}


def resolve(live, t, who='alice', dice=None, **extra):
    """One click with real dice: the resolution with the typed dice (`dice=[14, 7]`), or the server's own."""
    body = operation(version(live)) | {'action': action(t), 'lang': 'fr', 'dice': 'manual' if dice else 'server'} | extra
    if dice:
        body['rolls'] = [{'id': 'attack_roll:' + t['hero'], 'dice': dice}]
    response = live.client.post(path(live, 'resolve'), headers=auth(live, who), json=body)
    assert response.status_code == 200, response.text
    return response.json()


def rolls(live, who='alice'):
    return live.client.get(path(live, 'rolls'), headers=auth(live, who)).json()


def journal(live):
    with Session(live.app.state.store.engine) as db:
        return [row.entry for row in db.exec(select(JournalDelivery).order_by(JournalDelivery.event_id)).all()]


def correct(live, roll, entered, who='alice', status=200, operation_id=None):
    ident = roll['roll_id'].removeprefix('roll/')
    response = live.client.post(path(live, f'rolls/{ident}/correction'), headers=auth(live, who),
                                json={'operation_id': operation_id or str(uuid4()), 'entered': entered, 'lang': 'fr'})
    assert response.status_code == status, response.text
    return response.json()


def screen(live, who, view=None):
    socket = live.client.websocket_connect(path(live), headers=auth(live, who), subprotocols=['rpg-table.v1'])
    opened = socket.__enter__()
    opened.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0} | ({'view': view} if view else {})})
    until(opened, 'session.ready')
    return socket, opened


def seen(socket, kinds, count=1):
    found = []
    for _ in range(30):
        event = socket.receive_json()
        if event['type'] in kinds:
            found.append(event)
            if len(found) == count:
                return found
    raise AssertionError('Expected ' + str(kinds))


def test_real_dice_roll_reaches_the_tv_the_phones_and_the_journal(table):
    """JU-16, JU-17 : le jet au vrai dé s'affiche sur la télé (dé, bonus, total) et va au journal avec sa source."""
    live, _, t = table
    tv, tv_socket = screen(live, 'gm', 'tv')
    bob, bob_socket = screen(live, 'bob')
    try:
        resolve(live, t, dice=[14, 7])
        for socket in (tv_socket, bob_socket):
            [event] = seen(socket, {'roll.result'})
            payload = event['payload']
            assert payload['source'] == 'manual' and payload['dice'] == [14, 7] and payload['kept'] == [14]
            assert payload['modifier'] == 5 and payload['total'] == 19 and payload['visibility'] == 'public'
    finally:
        tv.__exit__(None, None, None)
        bob.__exit__(None, None, None)
    [item] = rolls(live, 'bob')['items']
    assert item['payload']['total'] == 19 and item['payload']['actor_sub']
    [entry] = journal(live)
    assert entry['type'] == 'roll' and entry['visibility'] == 'public' and entry['data']['source'] == 'manual'
    assert entry['data']['total'] == 19


def test_server_dice_roll_keeps_its_virtual_source_in_the_journal(table):
    """JU-17 : un jet tiré par la table porte la source `server` (icône du dé virtuel)."""
    live, _, t = table
    resolve(live, t)
    entries = [entry for entry in journal(live) if entry['type'] == 'roll']
    assert entries and all(entry['data']['source'] == 'server' for entry in entries)


def test_preview_and_replay_record_nothing_twice(table):
    """Un aperçu (sans dés) ne laisse aucune trace ; rejouer la même opération ne double pas le jet."""
    live, _, t = table
    body = operation(version(live)) | {'action': action(t), 'lang': 'fr', 'dice': 'manual'}
    assert live.client.post(path(live, 'resolve'), headers=auth(live, 'alice'), json=body).status_code == 200
    assert rolls(live)['total'] == 0 and journal(live) == []
    typed = body | {'operation_id': str(uuid4()), 'rolls': [{'id': 'attack_roll:' + t['hero'], 'dice': [14, 7]}]}
    for _ in range(2):
        assert live.client.post(path(live, 'resolve'), headers=auth(live, 'alice'), json=typed).status_code == 200
    assert rolls(live)['total'] == 1 and len(journal(live)) == 1


def test_secret_real_dice_roll_never_reaches_the_tv_nor_a_player(table):
    """JU-16 : le jet secret du MJ ne sort pas du serveur vers la télé ni vers un joueur (test par rôle)."""
    live, _, t = table
    tv, tv_socket = screen(live, 'gm', 'tv')
    alice, alice_socket = screen(live, 'alice')
    gm, gm_socket = screen(live, 'gm')
    try:
        resolve(live, t, who='gm', dice=[18, 2], visibility='gm')
        [event] = seen(gm_socket, {'roll.result'})
        assert event['payload']['total'] == 23
        for socket in (tv_socket, alice_socket):
            [indicator] = seen(socket, {'gm.rolling', 'roll.result'})
            assert indicator['type'] == 'gm.rolling' and indicator['payload'] == {}
    finally:
        for socket in (tv, alice, gm):
            socket.__exit__(None, None, None)
    for who in ('alice', 'bob'):
        assert rolls(live, who)['total'] == 0
        listed = live.client.get(path(live, 'events'), headers=auth(live, who)).json()
        assert not any(item['type'] == 'roll.result' for item in listed['items']) and '"total": 23' not in json.dumps(listed)
    assert rolls(live, 'gm')['total'] == 1
    assert [entry['visibility'] for entry in journal(live)] == ['gm']


def test_player_corrects_a_typo_before_the_turn_passes(table):
    """JU-15 : le joueur corrige son jet ; le résultat est remplacé partout et la correction est notée au journal."""
    live, _, t = table
    tv, tv_socket = screen(live, 'gm', 'tv')
    try:
        resolve(live, t, dice=[14, 7])
        [first] = rolls(live)['items']
        seen(tv_socket, {'roll.result'})
        operation_id = str(uuid4())
        corrected = correct(live, first['payload'], [3, 9], operation_id=operation_id)
        assert corrected['total'] == 14 and corrected['dice'] == [3, 9] and corrected['kept'] == [9]
        assert corrected['corrections'][0]['previous_total'] == 19 and corrected['corrections'][0]['by'] == 'player'
        [event] = seen(tv_socket, {'roll.corrected'})
        assert event['payload']['total'] == 14 and event['payload']['roll_id'] == first['payload']['roll_id']
        assert event['seq'] > first['seq'] and event['event_id'] != first['event_id']
        # The same operation answers again without a second correction; another content under it is refused.
        assert correct(live, first['payload'], [3, 9], operation_id=operation_id)['total'] == 14
        correct(live, first['payload'], [4, 9], operation_id=operation_id, status=409)
    finally:
        tv.__exit__(None, None, None)
    [item] = rolls(live)['items']
    assert item['payload']['total'] == 14 and item['seq'] == event['seq']
    notes = [entry for entry in journal(live) if entry['data'].get('corrects')]
    assert len(notes) == 1 and notes[0]['type'] == 'roll' and notes[0]['data']['corrects'] == first['payload']['roll_id']
    assert notes[0]['data']['previous_total'] == 19 and notes[0]['data']['total'] == 14 and notes[0]['data']['source'] == 'manual'
    assert 'Correction' in notes[0]['text'] and notes[0]['visibility'] == 'public'


def test_correction_is_refused_to_others_for_server_dice_and_for_impossible_faces(table):
    """Seul l'auteur (ou le MJ) corrige ; un jet de la table ne se corrige pas ; une face impossible est refusée."""
    live, _, t = table
    resolve(live, t, dice=[14, 7])
    [first] = rolls(live)['items']
    correct(live, first['payload'], [3, 9], who='bob', status=403)
    correct(live, first['payload'], [23, 9], status=422)
    correct(live, first['payload'], [3], status=422)
    resolve(live, t)
    server = next(item for item in rolls(live)['items'] if item['payload']['source'] == 'server')
    correct(live, server['payload'], [3], status=422)
    assert next(item for item in rolls(live)['items'] if item['payload']['roll_id'] == first['payload']['roll_id'])['payload']['total'] == 19


def test_after_the_turn_only_the_gm_corrects_and_the_journal_says_so(table):
    """JU-15 : le tour passé, le joueur est refusé ; la correction du MJ est acceptée et notée au journal."""
    live, _, t = table
    live.app.state.rooms.sources = Combat(Rules())
    resolve(live, t, dice=[14, 7])
    [first] = rolls(live)['items']
    started = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(version(live)) | {'token_ids': [t['hero'], t['goblin']]})
    assert started.status_code == 200, started.text
    refused = correct(live, first['payload'], [3, 9], status=403)
    assert refused['error']['code'] == 'turn_passed'
    corrected = correct(live, first['payload'], [3, 9], who='gm')
    assert corrected['total'] == 14 and corrected['corrections'][0]['by'] == 'gm'
    [note] = [entry for entry in journal(live) if entry['data'].get('corrects')]
    assert note['data']['by'] == 'gm' and 'MJ' in note['text']
    assert next(i for i in rolls(live)['items'] if i['payload']['roll_id'] == first['payload']['roll_id'])['payload']['total'] == 14
