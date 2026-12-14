"""Butin et commerce, lot 4 (CDC Butin BU-15 à BU-19) : étal du marchand, achat, vente, marchandage ; tests du §13.

rpg-characters est simulé avec les règles de son lot 4 (échange idempotent par operation_id, bourse jamais négative,
objet vendu retiré) ; le vrai contrat est vérifié par rpg-characters tests/test_party_inventory.py. Le moteur de règles
est simulé avec les nombres du paquet 1.7.0 (prix du SRD, rachat à moitié, ±10 %) ; le vrai barème est vérifié par
rpg-rules tests/test_trade_rules.py. Le hub est simulé comme dans tests/test_agents.py."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from rpg_table.errors import TableError
from rpg_table.market import (Market, MarketClose, MarketHaggle, MarketOpen, MarketSet, MarketTrade, Pricing)
from rpg_table.realtime import Rooms
from rpg_table.store import Store
from tests.test_agents import Hub
from tests.test_loot import Characters, Inventory, Peer, run
from tests.test_table_guard_ws import Identity, Socket

COINS = {'gp': 100, 'sp': 10, 'cp': 1}
CATALOG = {'rules:equipment/longsword': ('Épée longue', 1500), 'rules:equipment/rope': ('Corde', 100),
           'rules:equipment/lantern-hooded': ('Lanterne à capuchon', 500)}
# Ce qui ne doit jamais atteindre un écran de joueur.
SECRET_WORDS = ('Lame elfique', 'Ssarath', 'true_name', 'properties', 'haggle_dc', '"dc"', 'rules:', 'merchant_ref', 'deals', '"hidden"')


class Trades(Characters):
    """Inventaire du lot 0 et échanges du lot 4 de rpg-characters (bourses par personnage)."""

    def __init__(self, campaign):
        super().__init__(campaign)
        self.purses, self.langs = {}, []

    def wallet(self, payer):
        return self.purse if payer == 'party' else self.purses.setdefault(payer, {})

    async def trade(self, context, body, rid, lang='en'):
        self.langs.append(lang)
        if (old := self.replay('trade', body)) is not None:
            return old
        wallet = self.wallet(body['payer'])
        if body['side'] == 'buy':
            value = sum(COINS[cur] * n for cur, n in wallet.items())
            if value < body['price_cp']:
                raise TableError(409, code='insufficient_funds')
            rest = value - body['price_cp']
            wallet.clear()
            wallet.update({'gp': rest // 100, 'sp': rest % 100 // 10, 'cp': rest % 10})
            ref = 'party-item/' + str(uuid4())
            item = body['item']
            self.items[ref] = {'id': ref, 'holder': body['to'], 'quantity': item['quantity'], 'weight_lb': 1,
                               'description': item.get('description', ''), 'identified': True, 'properties': {},
                               'price': {}, 'ref': item.get('ref'), 'version': 1,
                               'name': CATALOG[item['ref']][0] if item.get('ref') else item['name']}
        else:
            item = self.items.get(body['item_id'])
            if item is None:
                raise TableError(404)
            if body.get('from_holder') not in (None, item['holder']):
                raise TableError(409, code='item_taken')
            item['quantity'] -= body.get('quantity', item['quantity'])
            if item['quantity'] <= 0:
                del self.items[body['item_id']]
            wallet['cp'] = wallet.get('cp', 0) + body['price_cp']
        return self.keep('trade', body, {'applied': True, 'purse': dict(wallet)})

    def add(self, holder, **item):
        ref = 'party-item/' + str(uuid4())
        self.items[ref] = {'id': ref, 'holder': holder, 'quantity': 1, 'weight_lb': 1, 'description': '',
                           'identified': True, 'properties': {}, 'price': {}, 'ref': None, 'version': 1} | item
        return ref


class FakePricing(Pricing):
    """Moteur de règles du paquet 1.7.0, simulé : seules les réponses changent, le parcours de Pricing est le vrai."""

    def __init__(self):
        self.calls, self.down = [], False

    async def resolve(self, edition, action, rid, *, creatures=None, rolls=None, lang='fr'):
        self.calls.append(deepcopy(action))
        if self.down:
            return {'outcome': 'gm_referral', 'referral': {'reason': 'rules_unavailable'}}
        kind = action['kind']
        if kind == 'trade_offer':
            if 'item' in action:
                unit = CATALOG['rules:' + action['item']][1]
            else:
                unit = sum(COINS[cur] * n for cur, n in action['price'].items())
            price = unit // 2 if action['side'] == 'sell' else unit
            return {'outcome': 'effects', 'effects': [{'brick': 'outcome.trade_offer', 'unit_cp': unit, 'price_cp': price}]}
        if kind == 'merchant_stock':
            return {'outcome': 'effects', 'effects': [{'brick': 'outcome.merchant_stock', 'items': [
                {'item': 'equipment/rope', 'unit_cp': 100, 'quantity': 4},
                {'item': 'equipment/lantern-hooded', 'unit_cp': 500, 'quantity': 1}]}]}
        assert kind == 'haggle'
        if 'dc' not in action:
            return {'outcome': 'gm_referral', 'referral': {'reason': 'rule_not_validated', 'suggested_dc': 15}}
        if not rolls:
            return {'outcome': 'roll_required', 'rolls': [{'id': 'ability_check:' + action['rollers'][0], 'dice': '1d20'}]}
        total = rolls[0]['dice'][0] + 3
        success = total >= action['dc']
        delta = (action['price_cp'] * 10 + 50) // 100 if success else 0
        return {'outcome': 'effects', 'effects': [
            {'brick': 'outcome.d20_test', 'total': total, 'success': success, 'dc': action['dc']},
            {'brick': 'outcome.haggle', 'success': success, 'price_cp': action['price_cp'],
             'new_price_cp': action['price_cp'] - delta if action['side'] == 'buy' else action['price_cp'] + delta}]}

    async def name(self, edition, ref, lang, rid):
        return CATALOG[ref][0]

    async def creature(self, ref, rid):
        return {'id': ref, 'abilities': {'cha': 16}, 'proficiency_bonus': 2}


class Codex:
    def __init__(self):
        self.elements = {}

    async def codex(self, path, context, rid, **params):
        if path == '/prepared':
            return {'items': [deepcopy(row) for row in self.elements.values() if row['kind'] == params.get('kind')]}
        element = self.elements.get(path.removeprefix('/prepared/'))
        if element is None:
            raise TableError(404)
        return deepcopy(element)


def brann(**extra):
    return {'name': {'fr': 'Brann le forgeron', 'en': 'Brann the smith'}, 'kind': 'blacksmith', 'settlement': 'town',
            'npc_id': 'npc/brann',
            # Forme rangée par rpg-codex (MerchantData, exclude_none) : identified et properties toujours présents.
            'stock': [{'ref': 'rules:equipment/longsword', 'quantity': 2, 'price': {}, 'identified': True,
                       'properties': {}, 'hidden': False},
                      {'name': {'fr': 'Lame elfique', 'en': 'Elven blade'}, 'quantity': 1, 'price': {'gp': 250},
                       'identified': False, 'properties': {'true_name': 'Croc de Ssarath'}, 'hidden': True}],
            'haggle_dc': 15, 'buys': True, **extra}


@pytest.fixture
def world(tmp_path):
    session, campaign = str(uuid4()), 'campaign/' + str(uuid4())
    alice_ref, bob_ref = ('characters:character/' + str(uuid4()) for _ in range(2))

    def actor(sub, role, use='user'):
        return {'sub': sub, 'exp': 2**40, 'token_use': use, 'scope': ['table:read', 'table:state', 'table:write'],
                'campaigns': {campaign: role}}
    store = Store('sqlite:///' + str(tmp_path / 'table.sqlite'))
    store.create(session, campaign)
    hub = Hub(session, campaign, {alice_ref: 'alice', bob_ref: 'bob'})
    rooms = Rooms(None, hub, store, None)
    rooms.scenes = Codex()
    rooms.scenes.elements['brann'] = {'id': 'prepared/brann', 'kind': 'merchant', 'status': 'ready', 'data': brann()}
    characters, pricing = Trades(campaign), FakePricing()
    inventory = Inventory(characters)
    inventory.trade = characters.trade
    rolls = iter([])
    market = rooms.market = Market(rooms, inventory=inventory, pricing=pricing, draw=lambda: next(rolls))
    sent = []
    queue = rooms.queue

    async def recorded(peer, message):
        sent.append((peer.role, peer.view, deepcopy(message)))
        await queue(peer, message)
    rooms.queue = recorded
    value = SimpleNamespace(session=session, store=store, rooms=rooms, market=market, characters=characters,
                            pricing=pricing, sent=sent, alice=actor('alice', 'player'), bob=actor('bob', 'player'),
                            gm=actor('gm', 'gm'), alice_ref=alice_ref, bob_ref=bob_ref)

    def dice(*values):
        nonlocal rolls
        rolls = iter(values)
    value.dice = dice
    yield value
    store.engine.dispose()


def peers(w):
    room = w.market.room(w.session)
    for actor, role, view in ((w.gm, 'gm', 'default'), (w.alice, 'player', 'default'), (w.bob, 'gm', 'tv')):
        room.peers.add(Peer(actor, role, view))


def no_leak(value):
    text = json.dumps(value, ensure_ascii=False)
    for word in SECRET_WORDS:
        assert word not in text, (word, text)


def stall(w, **body):
    body = {'operation_id': uuid4(), 'element_id': 'prepared/brann'} | body
    return run(w.market.open(w.gm, w.session, MarketOpen(**body), 'rid'))


def trade(w, who, view, **body):
    return run(w.market.trade(who, w.session, MarketTrade(**{'operation_id': uuid4(), 'stall_id': view['stall_id'],
                                                             'side': 'buy'} | body), 'rid'))


def players(w):
    return [message['payload'] for role, screen, message in w.sent if role != 'gm' or screen == 'tv']


def test_prepared_merchant_stall_hides_hidden_stock_and_haggle_dc_from_players(world):
    """BU-15, §13 : stock caché et difficulté de marchandage jamais envoyés aux joueurs (tests par rôle)."""
    w = world
    peers(w)
    w.characters.add('party', name='Bouclier', ref='rules:equipment/longsword')
    assert run(w.market.candidates(w.gm, w.session, 'rid'))['items'] == [
        {'element_id': 'prepared/brann', 'owner_id': None, 'name': 'Brann le forgeron'}]
    view = stall(w)
    assert view['merchant'] == 'Brann le forgeron' and view['haggle_dc'] == 15
    sword, blade = view['stock']
    assert (sword['name'], sword['price_cp'], sword['quantity']) == ('Épée longue', 1500, 2)
    assert (blade['name'], blade['price_cp'], blade['hidden']) == ('Lame elfique', 25000, True)
    seen = players(w)
    assert seen and all([line['name'] for line in payload['stock']] == ['Épée longue'] for payload in seen)
    no_leak(seen)
    gm = [message['payload'] for role, screen, message in w.sent if role == 'gm' and screen != 'tv']
    assert gm[-1]['haggle_dc'] == 15
    listing = run(w.market.listing(w.alice, w.session, 'rid'))
    no_leak(listing)
    # Le MJ montre le stock caché : il arrive alors sur les écrans.
    shown = run(w.market.set(w.gm, w.session, MarketSet(stall_id=view['stall_id'], line_id=blade['line_id'],
                                                         hidden=False), 'rid'))
    assert [line['name'] for line in run(w.market.listing(w.alice, w.session, 'rid'))['items'][0]['stock']] == [
        'Épée longue', 'Lame elfique']
    assert shown['stock'][1]['hidden'] is False
    # Un joueur n'achète pas ce qui est encore caché.
    hidden = stall(w)
    with pytest.raises(TableError) as error:
        trade(w, w.alice, hidden, line_id=hidden['stock'][1]['line_id'])
    assert error.value.status == 404


def test_stock_generated_from_rules_and_place_when_none_is_prepared(world):
    w = world
    view = stall(w, element_id=None, merchant={'name': 'Colporteur', 'kind': 'general_store', 'settlement': 'village'},
                 seed=42)
    assert [(line['name'], line['price_cp'], line['quantity']) for line in view['stock']] == [
        ('Corde', 100, 4), ('Lanterne à capuchon', 500, 1)]
    stock = next(call for call in w.pricing.calls if call['kind'] == 'merchant_stock')
    assert stock == {'kind': 'merchant_stock', 'merchant': 'general_store', 'settlement': 'village', 'seed': 42}


def test_one_click_purchase_pays_from_the_character_purse_and_a_replay_buys_nothing_twice(world):
    """BU-16, §13 : achat en un clic depuis la bourse du personnage ; une coupure ne paie ni ne crée rien deux fois."""
    w = world
    w.characters.purses[w.alice_ref.removeprefix('characters:')] = {'gp': 20}
    view = stall(w)
    sword = view['stock'][0]
    body = {'operation_id': uuid4(), 'stall_id': view['stall_id'], 'side': 'buy', 'line_id': sword['line_id']}
    first = run(w.market.trade(w.alice, w.session, MarketTrade(**body), 'rid'))
    assert first['trade']['price_cp'] == 1500 and first['trade']['character_ref'] == w.alice_ref
    again = run(w.market.trade(w.alice, w.session, MarketTrade(**body), 'rid'))
    assert again['trade'] == first['trade']
    [call] = [entry[1] for entry in w.characters.calls if entry[0] == 'trade']
    assert call['payer'] == call['to'] == call['character_id'] == w.alice_ref.removeprefix('characters:')
    assert call['item'] == {'quantity': 1, 'description': '', 'ref': 'rules:equipment/longsword', 'identified': True,
                            'properties': {}}
    assert call['merchant_ref'] == 'codex:prepared/brann' and call['price_cp'] == 1500
    assert w.characters.purses[w.alice_ref.removeprefix('characters:')] == {'gp': 5, 'sp': 0, 'cp': 0}
    assert again['stall']['stock'][0]['quantity'] == 1
    no_leak(first)
    # Bourse vide : refusé par rpg-characters, l'étal ne bouge pas.
    with pytest.raises(TableError) as error:
        trade(w, w.alice, view, line_id=sword['line_id'])
    assert error.value.status == 409
    assert run(w.market.listing(w.gm, w.session, 'rid'))['items'][0]['stock'][0]['quantity'] == 1
    # Caisse commune : payée pour le groupe.
    w.characters.purse.update({'gp': 30})
    paid = trade(w, w.bob, view, line_id=sword['line_id'], payer='party')
    assert paid['trade']['payer'] == 'party' and w.characters.purse['gp'] == 15
    with pytest.raises(TableError) as error:  # plus rien en stock
        trade(w, w.bob, view, line_id=sword['line_id'], payer='party')
    assert error.value.code == 'market_sold_out'


def test_successful_haggle_lowers_the_price_and_the_dc_stays_hidden(world):
    """BU-17, §13 : un marchandage réussi baisse le prix ; la difficulté reste cachée (tests par rôle)."""
    w = world
    peers(w)
    w.characters.purses[w.alice_ref.removeprefix('characters:')] = {'gp': 20}
    view = stall(w)
    sword = view['stock'][0]
    w.dice(14)  # 14 + 3 = 17 ≥ 15
    entry = run(w.market.haggle(w.alice, w.session, MarketHaggle(stall_id=view['stall_id'], side='buy',
                                                                 line_id=sword['line_id'], skill='persuasion'), 'rid'))
    assert entry['success'] is True and entry['new_price_cp'] == 1350 and entry['total'] == 17
    no_leak(entry)
    no_leak(players(w))
    haggle = next(call for call in w.pricing.calls if call['kind'] == 'haggle' and 'dc' in call)
    assert haggle['dc'] == 15 and haggle['price_cp'] == 1500 and haggle['skill'] == 'persuasion'
    # Une tentative par objet : pas de relance.
    with pytest.raises(TableError) as error:
        run(w.market.haggle(w.alice, w.session, MarketHaggle(stall_id=view['stall_id'], side='buy',
                                                             line_id=sword['line_id'], skill='intimidation'), 'rid'))
    assert error.value.code == 'market_already_haggled'
    bought = trade(w, w.alice, view, line_id=sword['line_id'])
    assert bought['trade']['price_cp'] == 1350  # prix marchandé, pour elle seule
    # Bob n'a pas marchandé : prix de l'étal. Raté : le prix ne bouge pas.
    w.dice(2)
    missed = run(w.market.haggle(w.bob, w.session, MarketHaggle(stall_id=view['stall_id'], side='buy',
                                                                line_id=sword['line_id'], skill='deception'), 'rid'))
    assert missed['success'] is False and missed['new_price_cp'] == 1500
    # Sans difficulté préparée : celle que propose le moteur de règles, cachée de même.
    open_dc = stall(w, element_id=None, merchant={'name': 'Colporteur', 'stock': [{'name': 'Pomme', 'price': {'cp': 5}}]})
    w.dice(12)
    run(w.market.haggle(w.alice, w.session, MarketHaggle(stall_id=open_dc['stall_id'], side='buy',
                                                         line_id=open_dc['stock'][0]['line_id'], skill='persuasion'), 'rid'))
    assert [call['dc'] for call in w.pricing.calls if call['kind'] == 'haggle' and 'dc' in call][-1] == 15


def test_a_purchase_asks_rpg_characters_for_the_stall_language(world):
    """FR + EN (§7) : rpg-characters nomme un objet du SRD acheté dans la langue qu'on lui donne ; sans elle, une
    partie en français recevait « Shield » pour le « Bouclier » de l'étal (recette du lot 5, YVE-210)."""
    w = world
    w.characters.purses[w.alice_ref.removeprefix('characters:')] = {'gp': 40}
    for lang in ('fr', 'en'):
        view = stall(w, lang=lang)
        trade(w, w.alice, view, line_id=view['stock'][0]['line_id'])
    assert w.characters.langs == ['fr', 'en']


def test_the_trade_request_to_rpg_characters_carries_the_language():
    from rpg_table.loot import Inventory as Characters_
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={'applied': True})

    async def token(*args, **kw):
        return 'token'
    sources = SimpleNamespace(origins={'characters': 'http://characters.test'}, transport=None, _token=token,
                              transports={'characters': httpx.MockTransport(handler)})
    run(Characters_(sources).trade({'campaign_ref': 'campaign/c1'}, {'side': 'buy'}, 'rid', lang='fr'))
    assert seen[0].url.path == '/api/v1/campaigns/c1/inventory/trades' and seen[0].url.params['lang'] == 'fr'


def test_sale_at_half_price_and_the_merchant_refuses_or_counters(world):
    """BU-18 : rachat à moitié du prix ; BU-19 : le marchand propose un autre prix ou refuse ; un joueur ne vend que ce
    que tient son personnage ou le sac commun ; un objet inconnu n'a pas de prix (sa valeur dirait ce qu'il est)."""
    w = world
    peers(w)
    alice = w.alice_ref.removeprefix('characters:')
    rope = w.characters.add(alice, name='Corde', ref='rules:equipment/rope')
    gem = w.characters.add('party', name='Gemme', price={'gp': 50})
    ring = w.characters.add('party', name='Anneau terne', identified=False, price={'gp': 900},
                            properties={'true_name': 'Anneau de Ssarath'})
    mine = w.characters.add(w.bob_ref.removeprefix('characters:'), name='Dague')
    view = stall(w)
    assert view['quotes'][rope]['price_cp'] == 50 and view['quotes'][gem]['price_cp'] == 2500
    assert view['quotes'][ring]['price_cp'] is None and 'Ssarath' not in json.dumps(view['quotes'])
    sold = trade(w, w.alice, view, side='sell', line_id=None, item_id=rope)
    assert sold['trade']['price_cp'] == 50 and rope not in w.characters.items
    assert w.characters.purses[alice] == {'cp': 50}
    with pytest.raises(TableError) as error:  # objet du personnage de Bob
        trade(w, w.alice, view, side='sell', line_id=None, item_id=mine)
    assert error.value.status == 403
    with pytest.raises(TableError) as error:  # inconnu : pas de prix tant que le MJ n'en donne pas
        trade(w, w.alice, view, side='sell', line_id=None, item_id=ring)
    assert error.value.code == 'market_refused'
    # Le marchand propose 30 po pour la gemme, puis refuse l'anneau.
    countered = run(w.market.set(w.gm, w.session, MarketSet(stall_id=view['stall_id'], item_id=gem, price_cp=3000), 'rid'))
    assert countered['quotes'][gem]['price_cp'] == 3000
    run(w.market.set(w.gm, w.session, MarketSet(stall_id=view['stall_id'], item_id=ring, refused=True), 'rid'))
    assert trade(w, w.alice, view, side='sell', line_id=None, item_id=gem, payer='party')['trade']['price_cp'] == 3000
    assert w.characters.purse == {'cp': 3000}
    # Un objet refusé à l'achat aussi.
    run(w.market.set(w.gm, w.session, MarketSet(stall_id=view['stall_id'], line_id=view['stock'][0]['line_id'], refused=True), 'rid'))
    with pytest.raises(TableError) as error:
        trade(w, w.alice, view, line_id=view['stock'][0]['line_id'])
    assert error.value.code == 'market_refused'
    # Marchand qui ne rachète rien, étal fermé.
    closed = stall(w, element_id=None, merchant={'name': 'Avare', 'stock': [{'name': 'Pomme', 'price': {'cp': 5}}],
                                                 'buys': False})
    with pytest.raises(TableError):
        trade(w, w.alice, closed, side='sell', line_id=None, item_id=mine)
    run(w.market.close(w.gm, w.session, MarketClose(stall_id=closed['stall_id']), 'rid'))
    with pytest.raises(TableError) as error:
        trade(w, w.alice, closed, line_id=closed['stock'][0]['line_id'])
    assert error.value.code == 'market_closed'
    no_leak(players(w))


def test_players_cannot_play_the_merchant(world):
    w = world
    view = stall(w)
    with pytest.raises(TableError) as error:
        run(w.market.set(w.alice, w.session, MarketSet(stall_id=view['stall_id'], line_id=view['stock'][0]['line_id'], price_cp=1), 'rid'))
    assert error.value.status == 403
    with pytest.raises(TableError):
        run(w.market.open(w.alice, w.session, MarketOpen(operation_id=uuid4(), element_id='prepared/brann'), 'rid'))
    with pytest.raises(TableError) as error:  # un joueur ne marchande pas pour un autre personnage
        run(w.market.haggle(w.alice, w.session, MarketHaggle(stall_id=view['stall_id'], side='buy', line_id=view['stock'][0]['line_id'],
                                                             skill='persuasion', character_ref=w.bob_ref), 'rid'))
    assert error.value.status == 403


def test_pricing_rolls_the_haggle_die_and_never_invents_a_price():
    """Le vrai parcours de Pricing face au contrat du moteur : DD proposé, jet demandé puis conclu ; moteur
    injoignable : pas de prix inventé."""
    calls = []

    class Gateway:
        async def resolve(self, edition, request, lang, rid):
            calls.append(deepcopy(request))
            return await FakePricing().resolve(edition, request['action'], rid, rolls=request.get('rolls'))
    pricing = Pricing.__new__(Pricing)
    pricing.gateway = Gateway()
    creature = {'id': 'characters:character/x', 'abilities': {'cha': 16}}
    result = run(pricing.haggle('dnd5e', creature, 'persuasion', 'sell', 1000, None, lambda: 20, 'rid'))
    assert result == {'success': True, 'new_price_cp': 1100, 'total': 23}
    assert [call['action'].get('dc') for call in calls] == [None, 15, 15] and calls[-1]['rolls'][0]['dice'] == [20]
    assert all(call['context']['creatures'] == [creature] for call in calls)

    class Down:
        async def resolve(self, edition, request, lang, rid):
            return {'outcome': 'gm_referral', 'referral': {'reason': 'rules_unavailable'}}
    pricing.gateway = Down()
    assert run(pricing.offer('dnd5e', 'buy', 'rid', ref='rules:equipment/rope')) is None


def test_websocket_market_commands_and_the_tv_only_watches(world):
    """Commandes WebSocket par le vrai gestionnaire (`Rooms.connect`) ; la télé n'achète rien."""
    w = world
    view = stall(w)

    async def scenario():
        sockets = {}
        for name, actor, screen in (('alice', w.alice, 'default'), ('tv', w.bob, 'tv')):
            socket = Socket()
            w.rooms.identity = Identity(actor)
            task = asyncio.create_task(w.rooms.connect(socket, w.session))
            socket.push('resume', {'after_seq': 0, 'lang': 'fr', 'view': screen})
            await socket.until(lambda m: m.get('type') == 'state.snapshot')
            sockets[name] = (socket, task)
        alice, tv = sockets['alice'][0], sockets['tv'][0]
        sent = alice.push('market.haggle', {'stall_id': view['stall_id'], 'side': 'buy', 'line_id': view['stock'][0]['line_id'],
                                            'skill': 'persuasion'})
        ack = await alice.until(lambda m: m.get('type') == 'ack' and m.get('request_id') == sent)
        update = await tv.until(lambda m: m.get('type') == 'market.updated')
        refused = tv.push('market.trade', {'operation_id': str(uuid4()), 'stall_id': view['stall_id'], 'side': 'buy',
                                           'line_id': view['stock'][0]['line_id']})
        error = await tv.until(lambda m: m.get('type') == 'error' and m.get('request_id') == refused)
        for socket, task in sockets.values():
            socket.inbox.put_nowait({'type': 'websocket.disconnect'})
            await asyncio.wait_for(task, 5)
        market = [m for m in alice.sent + tv.sent if m.get('type') == 'market.updated' or m.get('request_id') == sent]
        return ack, update, error, market

    w.dice(15)
    ack, update, error, everything = run(scenario())
    assert ack['payload']['success'] is True and update['payload']['haggles'][0]['character_ref'] == w.alice_ref
    assert error['payload']['error']['code'] == 'forbidden'
    assert everything
    no_leak(everything)


def test_review_fixes_stale_holder_haggle_on_new_price_party_sale_and_replay_after_a_cut(world):
    """Revue : vente d'un objet qui a changé de mains, marchandage appliqué au prix courant, objet du sac commun vendu
    pour la caisse, achat interrompu puis renvoyé à l'identique, stock caché absent du journal des joueurs."""
    w = world
    peers(w)
    alice = w.alice_ref.removeprefix('characters:')
    w.characters.purses[alice] = {'gp': 50}
    bag = w.characters.add('party', name='Gemme', price={'gp': 50})
    view = stall(w)
    sword, blade = view['stock']
    # L'objet a quitté le sac commun pour le personnage de Bob depuis l'étal : rien n'est vendu.
    w.characters.items[bag]['holder'] = w.bob_ref.removeprefix('characters:')
    with pytest.raises(TableError) as error:
        trade(w, w.alice, view, side='sell', line_id=None, item_id=bag)
    assert error.value.status == 409 and bag in w.characters.items
    assert not run(w.market.listing(w.gm, w.session, 'rid'))['items'][0]['trades']  # réservation rendue
    # Un objet du sac commun se vend pour la caisse, même si l'écran demande la bourse.
    gem = w.characters.add('party', name='Perle', price={'gp': 10})
    view = run(w.market.set(w.gm, w.session, MarketSet(stall_id=view['stall_id'], item_id=gem, price_cp=1000), 'rid'))
    sold = trade(w, w.alice, view, side='sell', line_id=None, item_id=gem, payer='character')
    assert sold['trade']['payer'] == 'party' and w.characters.purse == {'cp': 1000}
    # Marchandage réussi (-10 %) puis le MJ baisse le prix : l'écart suit le prix courant.
    w.dice(19)
    run(w.market.haggle(w.alice, w.session, MarketHaggle(stall_id=view['stall_id'], side='buy',
                                                         line_id=sword['line_id'], skill='persuasion'), 'rid'))
    run(w.market.set(w.gm, w.session, MarketSet(stall_id=view['stall_id'], line_id=sword['line_id'], price_cp=1000), 'rid'))
    # Coupure vers rpg-characters : la réservation reste ; le renvoi rejoue le même échange, même après un autre prix.
    w.characters.fail = lambda kind, body: kind == 'trade'
    body = {'operation_id': uuid4(), 'stall_id': view['stall_id'], 'side': 'buy', 'line_id': sword['line_id']}
    with pytest.raises(TableError) as error:
        run(w.market.trade(w.alice, w.session, MarketTrade(**body), 'rid'))
    assert error.value.status == 503
    gm_view = run(w.market.listing(w.gm, w.session, 'rid'))['items'][0]
    assert gm_view['stock'][0]['quantity'] == 1 and gm_view['trades'][-1]['status'] == 'pending'
    w.characters.fail = None
    run(w.market.set(w.gm, w.session, MarketSet(stall_id=view['stall_id'], line_id=sword['line_id'], price_cp=5000), 'rid'))
    done = run(w.market.trade(w.alice, w.session, MarketTrade(**body), 'rid'))
    assert done['trade']['price_cp'] == 900 and done['trade']['status'] == 'done'
    assert [entry[1]['price_cp'] for entry in w.characters.calls if entry[0] == 'trade'][-2:] == [900, 900]
    assert done['stall']['stock'][0]['quantity'] == 1 and 'body' not in json.dumps(done)
    no_leak(players(w))
    # Le MJ achète la marchandise cachée : pas de trace dans l'étal des joueurs ; inconnue, elle le reste chez le groupe.
    w.sent.clear()
    w.characters.purse.update({'gp': 300})
    run(w.market.trade(w.gm, w.session, MarketTrade(operation_id=uuid4(), stall_id=view['stall_id'], side='buy',
                                                    line_id=blade['line_id'], payer='party'), 'rid'))
    bought = [entry[1] for entry in w.characters.calls if entry[0] == 'trade'][-1]
    assert bought['item']['identified'] is False and bought['item']['name'] == 'Lame elfique'
    assert bought['item']['properties'] == {'true_name': 'Croc de Ssarath'}
    seen = run(w.market.listing(w.alice, w.session, 'rid'))['items'][0]
    assert blade['line_id'] not in json.dumps(seen) and blade['line_id'] not in json.dumps(players(w))
    [owned] = [q for q in seen['quotes'].values() if q['name'] == 'Lame elfique']  # désormais au groupe, sans prix
    assert owned['price_cp'] is None and 'Ssarath' not in json.dumps(players(w))


def test_an_unknown_ware_needs_a_shown_name():
    from rpg_table.market import Ware
    with pytest.raises(ValueError):
        Ware(ref='rules:equipment/longsword', identified=False)
    assert Ware(ref='rules:equipment/longsword').ref
