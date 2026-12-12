"""Butin, lot 1 (CDC Butin BU-4 à BU-7) : écran du butin, réclamations, dé en cas de conflit ; tests du §13.

rpg-characters est simulé ci-dessous avec les règles du lot 0 (idempotence par operation_id, version attendue,
objet déjà pris = 409, partage du reste au sac commun et des pièces à la caisse) ; la permission de la table y est
vérifiée par rpg-characters tests/test_party_inventory.py. Le hub est simulé comme dans tests/test_agents.py."""
import asyncio
from copy import deepcopy
import json
from time import time
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlmodel import Session, select

from rpg_table.errors import TableError
from rpg_table.loot import (Loot, LootAssign, LootClaim, LootCoins, LootOpen, LootReady, LootResolve, contest,
    plan_split)
from rpg_table.realtime import Rooms
from rpg_table.store import JournalDelivery, Store
from tests.test_agents import Hub
from tests.test_table_guard_ws import Identity, Socket

SECRET = {'true_name': 'Anneau de Ssarath', 'bonus': 2}
HIDDEN_WORDS = ('Ssarath', 'properties', 'price', 'rules:', '"ref"', 'Trésor du dragon', 'Couronne')


class Characters:
    """Inventaire de groupe du lot 0, vu par la table (service MJ) : il renvoie aussi ce qui est caché."""

    def __init__(self, campaign):
        self.campaign, self.items, self.loots, self.purse = campaign, {}, {}, {}
        self.operations, self.calls, self.fail, self.denied, self.gone = {}, [], None, None, set()

    def add_loot(self, title, items, status='found', coins=None):
        ident = 'loot/' + str(uuid4())
        self.loots[ident] = {'id': ident, 'title': title, 'status': status, 'coins': coins or {}}
        refs = []
        for item in items:
            ref = 'party-item/' + str(uuid4())
            self.items[ref] = {'id': ref, 'holder': ident, 'quantity': 1, 'weight_lb': 1, 'description': '',
                               'identified': True, 'properties': {}, 'price': {'gp': 5}, 'ref': None,
                               'version': 1} | item
            refs.append(ref)
        return ident, refs

    async def overview(self, context, rid):
        self.calls.append(('overview',))

        def held(holder):
            return [deepcopy(item) for item in self.items.values() if item['holder'] == holder]
        characters = sorted({item['holder'] for item in self.items.values() if item['holder'].startswith('character/')})
        return {'loots': [loot | {'items': held(ident)} for ident, loot in self.loots.items()], 'purse': dict(self.purse),
                'stash': {'items': held('party')}, 'characters': [{'id': ref, 'items': held(ref)} for ref in characters]}

    def replay(self, kind, body):
        self.calls.append((kind, deepcopy(body)))
        if self.fail and self.fail(kind, body):
            raise TableError(503)
        old = self.operations.get(body['operation_id'])
        if old is not None:
            if old[0] != (kind, {k: v for k, v in body.items() if k != 'confirm_over_capacity'}):
                raise TableError(409)
            return old[1]
        return None

    def keep(self, kind, body, result):
        self.operations[body['operation_id']] = ((kind, {k: v for k, v in body.items()
                                                         if k != 'confirm_over_capacity'}), result)
        return result

    async def found(self, context, loot_id, operation, rid):
        body = {'operation_id': operation, 'loot': loot_id}
        if (old := self.replay('found', body)) is not None:
            return old
        self.loots[loot_id]['status'] = 'found'
        return self.keep('found', body, {'id': loot_id, 'status': 'found'})

    async def share(self, context, loot_id, operation, rid):
        body = {'operation_id': operation, 'loot': loot_id}
        if (old := self.replay('share', body)) is not None:
            return old
        if self.denied:
            raise TableError(self.denied)
        if self.loots[loot_id]['status'] != 'found':
            raise TableError(409)
        for item in self.items.values():
            if item['holder'] == loot_id:
                item['holder'], item['version'] = 'party', item['version'] + 1
        for currency, amount in self.loots[loot_id]['coins'].items():
            self.purse[currency] = self.purse.get(currency, 0) + amount
        self.loots[loot_id]['status'] = 'shared'
        return self.keep('share', body, {'id': loot_id, 'status': 'shared'})

    async def move(self, context, body, rid):
        if (old := self.replay('move', body)) is not None:
            return old
        if self.denied:
            raise TableError(self.denied)
        if body['to'] in self.gone:
            raise TableError(422)  # fiche sortie de la campagne
        item = self.items.get(body['item_id'])
        if item is None:
            raise TableError(404)
        if body.get('expected_version') is not None and item['version'] != body['expected_version']:
            raise TableError(409)
        if item['holder'] == body['to']:
            raise TableError(409)
        item['holder'], item['version'] = body['to'], item['version'] + 1
        return self.keep('move', body, {'applied': True, 'movement': {'item_id': item['id'], 'to_holder': body['to']}})

    async def purse_change(self, context, body, rid):
        if (old := self.replay('purse', body)) is not None:
            return old
        total = self.purse.get(body['currency'], 0) + body['amount']
        if total < 0:
            raise TableError(409)
        self.purse[body['currency']] = total
        return self.keep('purse', body, {'purse': dict(self.purse)})

    def where(self):
        """Chaque objet une fois et une seule : (nom, porteur)."""
        return sorted((item['name'], item['holder']) for item in self.items.values())


class Inventory:
    def __init__(self, characters):
        self.characters = characters
        self.overview, self.found, self.share, self.move = (characters.overview, characters.found, characters.share,
                                                            characters.move)
        self.purse = characters.purse_change


@pytest.fixture
def world(tmp_path):
    session, campaign = str(uuid4()), 'campaign/' + str(uuid4())
    alice_ref, bob_ref = ('characters:character/' + str(uuid4()) for _ in range(2))

    def actor(sub, role, use='user'):
        return {'sub': sub, 'exp': time() + 900, 'token_use': use, 'scope': ['table:read', 'table:state', 'table:write'],
                'campaigns': {campaign: role}}
    store = Store('sqlite:///' + str(tmp_path / 'table.sqlite'))
    store.create(session, campaign)
    hub = Hub(session, campaign, {alice_ref: 'alice', bob_ref: 'bob'})
    rooms = Rooms(None, hub, store, None)
    events = []
    broadcast = rooms.broadcast

    async def recorded(room, event):
        events.append(deepcopy(event))
        await broadcast(room, event)
    rooms.broadcast = recorded
    characters = Characters(campaign)
    rolls = iter([])
    loot = rooms.loot = Loot(rooms, inventory=Inventory(characters), draw=lambda: next(rolls))
    value = SimpleNamespace(session=session, campaign=campaign, store=store, hub=hub, rooms=rooms, loot=loot,
                            characters=characters, events=events, alice=actor('alice', 'player'),
                            bob=actor('bob', 'player'), gm=actor('gm', 'gm'), carol=actor('carol', 'player'),
                            alice_ref=alice_ref, bob_ref=bob_ref)

    def dice(*values):
        nonlocal rolls
        rolls = iter(values)
    value.dice = dice
    yield value
    store.engine.dispose()


class Peer:
    def __init__(self, actor, role, view):
        self.actor, self.role, self.view = actor, role, view
        self.queue, self.task = asyncio.Queue(maxsize=1000), None


def run(coroutine):
    return asyncio.run(coroutine)


def opened(w, title='Gobelins du pont', coins=None, status='found', items=None):
    loot_id, refs = w.characters.add_loot(title, items or [
        {'name': 'Épée longue'}, {'name': 'Anneau étrange', 'description': 'Un anneau froid gravé de runes.',
                                  'identified': False, 'properties': SECRET, 'ref': 'rules:magic_item/ring'},
        {'name': 'Corde'}], status=status, coins=coins or {'gp': 45})
    share = run(w.loot.open(w.gm, w.session, LootOpen(operation_id=uuid4(), loot_id=loot_id), 'rid'))
    return share, refs


def claim(w, who, share, item, claimed=True):
    return run(w.loot.claim(who, w.session, LootClaim(share_id=share['share_id'], item_id=item, claimed=claimed), 'rid'))


def no_leak(value):
    text = json.dumps(value, ensure_ascii=False)
    for word in HIDDEN_WORDS:
        assert word not in text, (word, text)


def test_contest_rerolls_ties_and_keeps_every_round():
    values = iter([12, 12, 5, 9, 3])
    winner, rounds = contest(['b', 'a', 'c'], lambda: next(values))
    # Premier tour : a 12, b 12, c 5 ; a et b relancent : a 9, b 3.
    assert winner == 'a'
    assert rounds == [[{'character_ref': 'a', 'total': 12}, {'character_ref': 'b', 'total': 12},
                       {'character_ref': 'c', 'total': 5}],
                      [{'character_ref': 'a', 'total': 9}, {'character_ref': 'b', 'total': 3}]]


def test_server_die_is_a_d20():
    totals = {contest(['a', 'b'])[1][0][0]['total'] for _ in range(200)}
    assert totals <= set(range(1, 21)) and len(totals) > 10


def test_equal_split_keeps_the_remainder_in_the_purse():
    assert plan_split({'gp': 45, 'sp': 1}, ['x', 'y']) == {'gp': {'each': 22, 'to': ['x', 'y'], 'paid': []}}
    assert plan_split({'gp': 45}, []) == {}


def test_two_claims_give_one_die_each_one_winner_nothing_lost_or_duplicated(world):
    """§13 : deux réclamations sur un objet donnent un dé, un seul gagnant, aucun objet perdu ou dupliqué."""
    w = world
    share, (sword, ring, rope) = opened(w)
    claim(w, w.alice, share, ring)
    claim(w, w.bob, share, ring)
    claim(w, w.alice, share, sword)
    w.dice(7, 15)  # alice puis bob (ordre des références)
    first, second = sorted([w.alice_ref, w.bob_ref])
    done = run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid'))
    assert done['status'] == 'shared'
    entry = done['outcome'][ring]
    winner = second  # 15 > 7
    assert entry['to'] == winner and entry['status'] == 'done'
    assert entry['rounds'] == [[{'character_ref': first, 'total': 7}, {'character_ref': second, 'total': 15}]]
    assert done['outcome'][sword] == {'to': w.alice_ref, 'rounds': [], 'status': 'done'}
    assert done['outcome'][rope]['to'] == 'party'
    holders = dict((name, holder) for name, holder in w.characters.where())
    assert holders == {'Épée longue': w.alice_ref.removeprefix('characters:'),
                       'Anneau étrange': winner.removeprefix('characters:'), 'Corde': 'party'}
    assert len(w.characters.items) == 3 and w.characters.purse == {'gp': 45}  # caisse commune par défaut
    # Le dé est au journal de la partie, public.
    with Session(w.store.engine) as db:
        [entry] = [row.entry for row in db.exec(select(JournalDelivery)).all() if 'loot_share' in row.entry['data']]
    assert entry['visibility'] == 'public' and entry['data']['winner'] == winner and 'Anneau étrange' in entry['text']
    # Partage rejoué (double clic, autre écran) : rien ne bouge de nouveau.
    calls = len(w.characters.calls)
    assert run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid')) == done
    assert len(w.characters.calls) == calls


def test_simultaneous_claims_are_all_kept(world):
    """Réclamations simultanées : sérialisées sous le verrou de la salle, aucune n'en efface une autre."""
    w = world
    share, (sword, ring, rope) = opened(w)

    async def both():
        return await asyncio.gather(*(w.loot.claim(who, w.session, LootClaim(share_id=share['share_id'], item_id=item),
                                                   'rid') for who in (w.alice, w.bob) for item in (sword, ring, rope)))
    run(both())
    [view] = w.loot.recent(w.session)
    assert all(view['claims'][item] == sorted([w.alice_ref, w.bob_ref]) for item in (sword, ring, rope))


def test_network_cut_during_the_share_never_loses_nor_duplicates(world):
    """§13 : coupure vers rpg-characters au milieu du partage ; le renvoi rejoue la même décision, les mêmes dés."""
    w = world
    share, (sword, ring, rope) = opened(w, coins={'gp': 45})
    run(w.loot.coins(w.bob, w.session, LootCoins(share_id=share['share_id'], mode='split'), 'rid'))
    claim(w, w.alice, share, ring)
    claim(w, w.bob, share, ring)
    claim(w, w.bob, share, sword)
    w.dice(18, 4)
    cut = {'on': True}
    w.characters.fail = lambda kind, body: cut['on'] and kind == 'share'
    with pytest.raises(TableError) as error:
        run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid'))
    assert error.value.status == 503 and error.value.code == 'loot_share_interrupted'
    [view] = w.loot.recent(w.session)
    assert view['status'] == 'resolving' and view['outcome'][ring]['status'] == 'done'
    # Le joueur relance le partage interrompu (il ne peut pas le lancer à la place du MJ) ; plus de dé tiré.
    cut['on'] = False
    w.dice()
    done = run(w.loot.resolve(w.alice, w.session, LootResolve(share_id=share['share_id']), 'rid'))
    assert done['status'] == 'shared' and done['outcome'][ring]['rounds'] == view['outcome'][ring]['rounds']
    assert [name for name, _ in w.characters.where()] == ['Anneau étrange', 'Corde', 'Épée longue']
    moves = [call for call in w.characters.calls if call[0] == 'move']
    assert len({call[1]['operation_id'] for call in moves}) == 2  # même opération renvoyée, jamais une seconde
    # Parts égales : 22 po chacun depuis la caisse, 1 po de reste.
    assert w.characters.purse == {'gp': 1}
    assert done['split']['gp']['paid'] == sorted([w.alice_ref, w.bob_ref])
    # Coupure de nouveau : tout est déjà fait, rien n'est réécrit.
    assert run(w.loot.resolve(w.alice, w.session, LootResolve(share_id=share['share_id']), 'rid'))['status'] == 'shared'


def test_item_moved_meanwhile_is_never_taken_back(world):
    w = world
    share, (sword, ring, rope) = opened(w)
    claim(w, w.alice, share, sword)
    w.characters.items[sword]['holder'], w.characters.items[sword]['version'] = 'party', 9  # pris ailleurs
    done = run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid'))
    assert done['outcome'][sword]['status'] == 'skipped'
    assert dict(w.characters.where())['Épée longue'] == 'party'


def test_unknown_properties_and_prepared_loot_never_reach_a_player(world):
    """§13 : butin non encore trouvé et propriétés d'objets inconnus jamais envoyés aux joueurs (tests par rôle)."""
    w = world
    w.characters.add_loot('Trésor du dragon', [{'name': 'Couronne'}], status='prepared')
    share, (sword, ring, rope) = opened(w)
    item = next(item for item in share['items'] if item['item_id'] == ring)
    assert item == {'item_id': ring, 'name': 'Anneau étrange', 'description': 'Un anneau froid gravé de runes.',
                    'quantity': 1, 'weight_lb': 1, 'identified': False, 'assigned_to': None}
    no_leak(w.events)
    no_leak(run(w.loot.listing(w.alice, w.session, 'rid')))
    no_leak(claim(w, w.alice, share, ring))
    # La liste des butins de la campagne (préparés compris) est au MJ seul.
    with pytest.raises(TableError) as error:
        run(w.loot.candidates(w.alice, w.session, 'rid'))
    assert error.value.status == 403
    titles = {row['title']: row['status'] for row in run(w.loot.candidates(w.gm, w.session, 'rid'))['items']}
    assert titles == {'Trésor du dragon': 'prepared', 'Gobelins du pont': 'found'}
    # Un joueur n'ouvre pas de butin, ne partage pas à la place du MJ, n'attribue rien.
    for call in (w.loot.open(w.alice, w.session, LootOpen(operation_id=uuid4(), loot_id='loot/' + str(uuid4())), 'rid'),
                 w.loot.resolve(w.alice, w.session, LootResolve(share_id=share['share_id']), 'rid'),
                 w.loot.assign(w.alice, w.session, LootAssign(operation_id=uuid4(), item_id=sword, to='party'), 'rid')):
        with pytest.raises(TableError) as error:
            run(call)
        assert error.value.status == 403


def test_opening_a_prepared_loot_reveals_it_once(world):
    w = world
    operation = uuid4()
    loot_id, _ = w.characters.add_loot('Coffre', [{'name': 'Dague'}], status='prepared', coins={})
    first = run(w.loot.open(w.gm, w.session, LootOpen(operation_id=operation, loot_id=loot_id), 'rid'))
    assert w.characters.loots[loot_id]['status'] == 'found'
    assert run(w.loot.open(w.gm, w.session, LootOpen(operation_id=operation, loot_id=loot_id), 'rid')) == first
    with pytest.raises(TableError) as error:
        run(w.loot.open(w.gm, w.session, LootOpen(operation_id=uuid4(), loot_id=loot_id), 'rid'))
    assert error.value.code == 'loot_already_open'
    assert [event['type'] for event in w.events] == ['loot.updated']


def test_everyone_present_ready_shares_without_the_gm(world):
    """MJ IA ou MJ occupé : quand tous les joueurs présents ont fini, le partage se fait seul (moins d'une minute)."""
    w = world
    share, (sword, ring, rope) = opened(w)
    room = w.loot.room(w.session)
    room.peers.update({Peer(w.alice, 'player', 'default'), Peer(w.bob, 'player', 'default'),
                       Peer({'sub': 'tv', 'token_use': 'tv'}, 'player', 'tv')})
    claim(w, w.alice, share, rope)
    first = run(w.loot.ready(w.alice, w.session, LootReady(share_id=share['share_id']), 'rid'))
    assert first['status'] == 'open' and first['ready'] == [w.alice_ref]
    done = run(w.loot.ready(w.bob, w.session, LootReady(share_id=share['share_id']), 'rid'))
    assert done['status'] == 'shared' and dict(w.characters.where())['Corde'] == w.alice_ref.removeprefix('characters:')
    with pytest.raises(TableError) as error:
        claim(w, w.bob, share, sword)
    assert error.value.code == 'loot_closed'


def test_gm_assigns_or_withdraws_an_item_by_hand(world):
    """BU-7 : le MJ attribue un objet du partage à un personnage, puis le retire (sac commun)."""
    w = world
    share, (sword, ring, rope) = opened(w)
    claim(w, w.bob, share, ring)
    result = run(w.loot.assign(w.gm, w.session, LootAssign(operation_id=uuid4(), item_id=ring, to=w.alice_ref,
                                                           share_id=share['share_id']), 'rid'))
    assert result['share']['claims'] == {} or ring not in result['share']['claims']
    assert next(i for i in result['share']['items'] if i['item_id'] == ring)['assigned_to'] == w.alice_ref
    with pytest.raises(TableError):
        claim(w, w.bob, share, ring)
    done = run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid'))
    assert ring not in done['outcome']
    run(w.loot.assign(w.gm, w.session, LootAssign(operation_id=uuid4(), item_id=ring, to='party'), 'rid'))
    assert dict(w.characters.where())['Anneau étrange'] == 'party'
    # Un personnage hors de la partie : refusé.
    with pytest.raises(TableError) as error:
        run(w.loot.assign(w.gm, w.session, LootAssign(operation_id=uuid4(), item_id=sword,
                                                      to='characters:character/' + str(uuid4())), 'rid'))
    assert error.value.status == 422


def test_a_player_without_character_claims_nothing(world):
    w = world
    share, (sword, ring, rope) = opened(w)
    for who in (w.carol, w.gm):
        with pytest.raises(TableError) as error:
            claim(w, who, share, sword)
        assert error.value.status == 403


def test_websocket_claim_reaches_every_screen_and_the_tv_cannot_claim(world):
    """Événements WebSocket par le vrai gestionnaire (`Rooms.connect`) : la réclamation arrive à tous les écrans."""
    w = world
    share, (sword, ring, rope) = opened(w)
    w.events.clear()

    async def scenario():
        sockets = {}
        for name, actor, view in (('alice', w.alice, 'default'), ('tv', w.bob, 'tv')):
            socket = Socket()
            w.rooms.identity = Identity(actor)
            task = asyncio.create_task(w.rooms.connect(socket, w.session))
            socket.push('resume', {'after_seq': 0, 'lang': 'fr', 'view': view})
            await socket.until(lambda m: m.get('type') == 'state.snapshot')
            sockets[name] = (socket, task)
        alice, tv = sockets['alice'][0], sockets['tv'][0]
        sent = alice.push('loot.claim', {'share_id': share['share_id'], 'item_id': ring})
        await alice.until(lambda m: m.get('type') == 'ack' and m.get('request_id') == sent)
        update = await tv.until(lambda m: m.get('type') == 'loot.updated')
        refused = tv.push('loot.claim', {'share_id': share['share_id'], 'item_id': sword})
        error = await tv.until(lambda m: m.get('type') == 'error' and m.get('request_id') == refused)
        # Alice est la seule joueuse connectée (la télé ne compte pas) : « J'ai fini » lance le partage, que
        # rpg-characters interrompt. La connexion reste ouverte, l'écran peut reprendre.
        w.characters.fail = lambda kind, body: kind == 'share'
        ready = alice.push('loot.ready', {'share_id': share['share_id'], 'ready': True})
        cut = await alice.until(lambda m: m.get('type') == 'error' and m.get('request_id') == ready)
        assert cut['payload']['error']['code'] == 'loot_share_interrupted'
        ping = alice.push('ping')
        await alice.until(lambda m: m.get('type') == 'pong' and m.get('request_id') == ping)
        assert alice.closed is None
        w.characters.fail = None
        again = alice.push('loot.resolve', {'share_id': share['share_id']})
        await alice.until(lambda m: m.get('type') == 'ack' and m.get('request_id') == again)
        for socket, task in sockets.values():
            socket.inbox.put_nowait({'type': 'websocket.disconnect'})
            await asyncio.wait_for(task, 5)
        return update, error, alice.sent + tv.sent

    update, error, everything = run(scenario())
    assert update['payload']['claims'] == {ring: [w.alice_ref]}
    assert error['payload']['error']['code'] == 'forbidden'
    no_leak(everything)


def test_lasting_errors_skip_one_item_and_never_leave_the_share_stuck(world):
    """Revue : une fiche sortie de la campagne (422) ou un objet disparu (404) ne bloque pas le partage ; un 404 alors
    que l'objet est toujours là (accès refusé à la campagne) l'interrompt sans rien marquer « pris ailleurs »."""
    w = world
    share, (sword, ring, rope) = opened(w)
    claim(w, w.alice, share, sword)
    claim(w, w.bob, share, rope)
    w.characters.denied = 404
    with pytest.raises(TableError) as error:
        run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid'))
    assert error.value.code == 'loot_share_interrupted'
    [view] = w.loot.recent(w.session)
    assert {entry['status'] for entry in view['outcome'].values() if entry['to'] != 'party'} == {'pending'}
    w.characters.denied = None
    w.characters.gone = {w.alice_ref.removeprefix('characters:')}
    done = run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid'))
    assert done['status'] == 'shared' and done['outcome'][sword]['status'] == 'skipped'
    assert dict(w.characters.where()) == {'Épée longue': 'party', 'Anneau étrange': 'party',
                                          'Corde': w.bob_ref.removeprefix('characters:')}


def test_no_equal_shares_when_the_loot_was_shared_elsewhere(world):
    """Revue : le butin déjà partagé autrement a mis ses pièces dans la caisse ; ce partage n'en verse aucune part."""
    w = world
    share, _ = opened(w, coins={'gp': 40})
    run(w.loot.coins(w.alice, w.session, LootCoins(share_id=share['share_id'], mode='split'), 'rid'))
    run(w.characters.share(None, share['loot_id'], str(uuid4()), 'rid'))
    done = run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid'))
    assert done['status'] == 'shared' and done['split'] == {} and w.characters.purse == {'gp': 40}
    assert not [call for call in w.characters.calls if call[0] == 'purse']


def test_one_open_share_per_loot_in_the_whole_campaign(world):
    w = world
    share, _ = opened(w)
    with pytest.raises(TableError) as error:
        run(w.loot.open(w.gm, str(uuid4()), LootOpen(operation_id=uuid4(), loot_id=share['loot_id']), 'rid'))
    assert error.value.code == 'loot_already_open'


def test_a_player_with_two_characters_counts_once_and_the_journal_names_characters(world):
    w = world
    extra = 'characters:character/' + str(uuid4())
    w.hub.current_owners[extra] = 'alice'

    async def character(ref, context, rid, **kwargs):
        return {'name': {w.alice_ref: 'Lyra', w.bob_ref: 'Bram', extra: 'Lyra bis'}[ref]}
    w.rooms.sources = SimpleNamespace(character=character)
    share, (sword, ring, rope) = opened(w)
    w.loot.room(w.session).peers.update({Peer(w.alice, 'player', 'default'), Peer(w.bob, 'player', 'default')})
    claim(w, w.alice, share, ring)
    claim(w, w.bob, share, ring)
    w.dice(3, 19)
    run(w.loot.ready(w.alice, w.session, LootReady(share_id=share['share_id']), 'rid'))
    done = run(w.loot.ready(w.bob, w.session, LootReady(share_id=share['share_id']), 'rid'))
    assert done['status'] == 'shared'
    with Session(w.store.engine) as db:
        [entry] = [row.entry for row in db.exec(select(JournalDelivery)).all() if 'loot_share' in row.entry['data']]
    mine = min(w.alice_ref, extra)  # Alice réclame pour son premier personnage
    first, second = sorted([mine, w.bob_ref])
    names = {w.alice_ref: 'Lyra', w.bob_ref: 'Bram', extra: 'Lyra bis'}
    assert entry['text'] == f'Butin · Anneau étrange : {names[first]} 3, {names[second]} 19 → {names[second]}'


def test_share_denied_on_a_loot_still_found_is_interrupted(world):
    """Revue : un 404 sur le partage alors que le butin est toujours trouvé n'est pas « partagé ailleurs »."""
    w = world
    share, _ = opened(w)
    w.characters.denied = 404
    with pytest.raises(TableError) as error:
        run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid'))
    assert error.value.code == 'loot_share_interrupted' and w.loot.recent(w.session)[0]['status'] == 'resolving'
    w.characters.denied = None
    assert run(w.loot.resolve(w.gm, w.session, LootResolve(share_id=share['share_id']), 'rid'))['status'] == 'shared'
    assert dict(w.characters.where()) == {'Épée longue': 'party', 'Anneau étrange': 'party', 'Corde': 'party'}
