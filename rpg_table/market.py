"""Butin et commerce, lot 4 (CDC « Butin, inventaire de groupe et commerce », BU-15 à BU-19) : étal d'un marchand.

Le commerce se joue en mode narration (pas de mode « commerce ») :
- le MJ (ou le MJ IA) ouvre l'étal d'un marchand préparé dans le codex (élément `merchant`) ou improvisé ; sans stock
  préparé, le stock est généré par le moteur de règles à partir du type de marchand, du lieu et d'une graine (BU-15) ;
- l'étal s'affiche sur les écrans des joueurs ; achat et vente en un clic, payés depuis la bourse du personnage ou la
  caisse commune (BU-16) ; rpg-characters change bourse, objet et journal ensemble ;
- marchandage par un test de Charisme (Persuasion, Tromperie, Intimidation) contre une difficulté cachée : -10 % à
  l'achat, +10 % à la vente en cas de réussite, une tentative par personnage et par objet (BU-17) ;
- prix d'achat et de rachat (moitié, BU-18) donnés par le moteur de règles, jamais codés ici ;
- le MJ ou le MJ IA joue le marchand : il fixe un autre prix, refuse un objet, montre un stock caché (BU-19).

Rien de caché ne quitte le serveur vers un joueur : ni le stock caché, ni la difficulté du marchandage, ni la
référence du catalogue d'une marchandise ; un objet inconnu du groupe n'a pas de prix tant que le MJ n'en donne pas.
"""
from datetime import datetime, timezone
import re
from typing import Literal
from uuid import UUID, uuid4, uuid5

from fastapi import Request
from pydantic import Field, model_validator
from sqlalchemy import Column, JSON, UniqueConstraint
from sqlmodel import SQLModel, Field as Column_, Session, select

from rpg_table.dice import evaluate, parse
from rpg_table.errors import TableError
from rpg_table.loot import CHARACTER, ITEM, holder
from rpg_table.schemas import Strict

SKILLS = ('persuasion', 'deception', 'intimidation')
KINDS = ('blacksmith', 'general_store', 'stable', 'alchemist', 'magic_shop')
SETTLEMENTS = ('village', 'town', 'city')
RECENT = 3
MAX_QUOTES = 100
# Ce qu'un joueur voit d'une marchandise : jamais sa référence du catalogue ni si elle était cachée.
LINE = r'^line-[0-9a-f]{8}$'
SHOWN = ('line_id', 'name', 'description', 'quantity', 'weight_lb', 'price_cp', 'refused')


class MarketStall(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'author_sub', 'operation_id'),)
    id: str = Column_(primary_key=True)
    session_id: str = Column_(index=True)
    campaign_ref: str
    edition: str
    merchant: str
    merchant_ref: str | None = None
    buys: bool = True
    # Difficulté du marchandage : MJ seul (BU-17).
    haggle_dc: int | None = None
    status: str = 'open'
    # [{line_id, name, description, quantity, weight_lb, ref, price_cp, hidden, refused}]
    stock: list = Column_(sa_column=Column(JSON, nullable=False))
    # Rachat des objets du groupe : {item_id: {name, holder, quantity, price_cp, refused}} (BU-18).
    quotes: dict = Column_(default_factory=dict, sa_column=Column(JSON, nullable=False))
    # Réponses du marchand aux ventes (BU-19) : {item_id: {price_cp?, refused?}}, gardées d'un calcul à l'autre.
    deals: dict = Column_(default_factory=dict, sa_column=Column(JSON, nullable=False))
    # Marchandages : {"<side>:<character_ref>:<line_id|item_id>": {character_ref, side, target, skill, total, success,
    # price_cp, new_price_cp}}.
    haggles: dict = Column_(default_factory=dict, sa_column=Column(JSON, nullable=False))
    # Achats et ventes faits : [{operation_id, side, target, name, character_ref, payer, quantity, price_cp}].
    trades: list = Column_(default_factory=list, sa_column=Column(JSON, nullable=False))
    author_sub: str
    operation_id: str
    lang: str = 'fr'
    created_at: str
    updated_at: str


class Ware(Strict):
    """Marchandise improvisée par le MJ ou le MJ IA (même forme que le stock d'un marchand du codex)."""
    name: str | dict | None = None
    description: str | dict | None = None
    ref: str | None = Field(default=None, pattern=r'^rules:(equipment|magic_item)/[a-z0-9]+(?:-[a-z0-9]+)*$')
    quantity: int = Field(default=1, ge=1, le=10_000)
    weight_lb: float | None = Field(default=None, ge=0, le=100_000)
    price: dict[str, int] = Field(default_factory=dict, max_length=10)
    # Marchandise inconnue (BU-12) : nom montré aux joueurs ; ses propriétés restent côté serveur.
    identified: bool = True
    properties: dict = Field(default_factory=dict, max_length=50)
    hidden: bool = False

    @model_validator(mode='after')
    def named(self):
        if not self.name and (self.ref is None or not self.identified):
            # Comme rpg-codex : une marchandise inconnue porte le nom montré aux joueurs, jamais celui du catalogue.
            raise ValueError('A ware needs a name or a rules reference; an unknown ware needs a shown name')
        return self


class Merchant(Strict):
    """Forme de l'élément `merchant` du codex (rpg-codex, MerchantData)."""
    name: str | dict
    npc_id: str | None = Field(default=None, pattern=r'^npc/[a-z0-9]+(?:-[a-z0-9]+)*$', max_length=200)
    kind: Literal[KINDS] | None = None
    settlement: Literal[SETTLEMENTS] | None = None
    stock: list[Ware] = Field(default_factory=list, max_length=100)
    haggle_dc: int | None = Field(default=None, ge=1, le=40)
    buys: bool = True


class MarketOpen(Strict):
    operation_id: UUID
    # Marchand préparé dans le codex (prepared/<slug>, type merchant), ou improvisé.
    element_id: str | None = Field(default=None, pattern=r'^prepared/[a-z0-9]+(?:-[a-z0-9]+)*$', max_length=200)
    merchant: Merchant | None = None
    seed: int | None = Field(default=None, ge=0, le=2**53)
    lang: Literal['en', 'fr'] = 'fr'

    @model_validator(mode='after')
    def one_source(self):
        if (self.element_id is None) == (self.merchant is None):
            raise ValueError('A stall needs a prepared merchant or an improvised one')
        return self


class MarketSet(Strict):
    """Le MJ joue le marchand (BU-19) : autre prix, refus, stock caché montré ou repris."""
    stall_id: str = Field(min_length=1, max_length=64)
    line_id: str | None = Field(default=None, pattern=LINE)
    item_id: str | None = Field(default=None, pattern=ITEM)
    price_cp: int | None = Field(default=None, ge=0, le=1_000_000_000)
    refused: bool | None = None
    hidden: bool | None = None

    @model_validator(mode='after')
    def one_target(self):
        if (self.line_id is None) == (self.item_id is None) or self.item_id and self.hidden is not None:
            raise ValueError('Set a stock line or a party item')
        return self


class MarketClose(Strict):
    stall_id: str = Field(min_length=1, max_length=64)


class MarketHaggle(Strict):
    stall_id: str = Field(min_length=1, max_length=64)
    side: Literal['buy', 'sell']
    line_id: str | None = Field(default=None, pattern=LINE)
    item_id: str | None = Field(default=None, pattern=ITEM)
    skill: Literal[SKILLS]
    # MJ : marchandage au nom d'un personnage (sinon celui du joueur).
    character_ref: str | None = Field(default=None, pattern=CHARACTER)

    @model_validator(mode='after')
    def target(self):
        if (self.side == 'buy') != (self.line_id is not None) or (self.side == 'sell') != (self.item_id is not None):
            raise ValueError('Haggle over a stock line to buy, or a party item to sell')
        return self


class MarketTrade(Strict):
    operation_id: UUID
    stall_id: str = Field(min_length=1, max_length=64)
    side: Literal['buy', 'sell']
    line_id: str | None = Field(default=None, pattern=LINE)
    item_id: str | None = Field(default=None, pattern=ITEM)
    quantity: int = Field(default=1, ge=1, le=10_000)
    # Qui paie ou encaisse : la bourse du personnage ou la caisse commune.
    payer: Literal['character', 'party'] = 'character'
    character_ref: str | None = Field(default=None, pattern=CHARACTER)

    @model_validator(mode='after')
    def target(self):
        if (self.side == 'buy') != (self.line_id is not None) or (self.side == 'sell') != (self.item_id is not None):
            raise ValueError('Buy a stock line, or sell a party item')
        return self


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def stall_ref(value):
    try:
        return str(UUID(str(value).removeprefix('market-stall/')))
    except ValueError:
        raise TableError(404) from None


def text(value, lang):
    """Texte localisé du codex ({"fr": …, "en": …}) dans la langue de la partie, à défaut l'autre."""
    if isinstance(value, dict):
        value = value.get(lang) or next((v for v in value.values() if isinstance(v, str) and v), '')
    return str(value or '')


def view(row, gm):
    """Vue de l'étal. Joueur (et télé) : ni stock caché, ni difficulté, ni référence du catalogue (BU-15, BU-17)."""
    stock = [dict(line) if gm else {key: line.get(key) for key in SHOWN}
             for line in row.stock if gm or not line.get('hidden')]
    hidden = {line['line_id'] for line in row.stock if line.get('hidden')}
    trades = [{key: value for key, value in trade.items() if key != 'body'} for trade in row.trades
              if gm or trade['target'] not in hidden]
    value = {'stall_id': 'market-stall/' + row.id, 'merchant': row.merchant, 'status': row.status, 'buys': row.buys,
             'stock': stock, 'quotes': row.quotes if row.buys or gm else {}, 'haggles': list(row.haggles.values()),
             'trades': trades[-20:], 'lang': row.lang, 'created_at': row.created_at, 'updated_at': row.updated_at}
    if gm:
        value |= {'haggle_dc': row.haggle_dc, 'merchant_ref': row.merchant_ref, 'deals': row.deals}
    return value


def unit_price(row, side, target, character_ref):
    """Prix unitaire pour ce personnage : marchandé s'il a réussi, sinon prix de l'étal ou offre de rachat."""
    if side == 'buy':
        line = next((line for line in row.stock if line['line_id'] == target), None)
        base = None if line is None else line.get('price_cp')
    else:
        base = (row.quotes.get(target) or {}).get('price_cp')
    haggle = row.haggles.get(f'{side}:{character_ref}:{target}') if character_ref else None
    if haggle and haggle.get('success') and base is not None and haggle['price_cp'] > 0:
        # Même écart que le marchandage, appliqué au prix courant (le MJ a pu le changer depuis).
        return (base * haggle['new_price_cp'] + haggle['price_cp'] // 2) // haggle['price_cp']
    return base


class Pricing:
    """Moteur de règles (paquet 1.7.0) : prix d'achat et de rachat, stock généré, marchandage. Sans réponse du moteur,
    rien n'est inventé : la marchandise reste sans prix (le MJ en donne un) et le marchandage attend."""

    def __init__(self, rooms):
        from rpg_table.rules import RulesGateway
        self.rooms, self.gateway = rooms, RulesGateway(rooms)

    async def resolve(self, edition, action, rid, *, creatures=None, rolls=None, lang='fr'):
        request = {'contract_version': '1', 'context': {'phase': 'out_of_combat',
                   'creatures': creatures or [{'id': 'merchant', 'kind': 'npc'}]}, 'action': action}
        if rolls:
            request['rolls'] = rolls
        return await self.gateway.resolve(edition, request, lang, rid)

    @staticmethod
    def brick(data, name):
        return next((effect for effect in data.get('effects') or [] if effect.get('brick') == name), None)

    async def offer(self, edition, side, rid, *, ref=None, price=None):
        """Prix unitaire en pc ; None si le moteur ne le donne pas (objet sans prix, moteur injoignable)."""
        action = {'kind': 'trade_offer', 'side': side}
        if ref:
            action['item'] = ref.removeprefix('rules:')
        elif price:
            action['price'] = price
        else:
            return None
        offer = self.brick(await self.resolve(edition, action, rid), 'outcome.trade_offer')
        return offer.get('price_cp') if offer and type(offer.get('price_cp')) is int else None

    async def stock(self, edition, kind, settlement, seed, rid):
        data = await self.resolve(edition, {'kind': 'merchant_stock', 'merchant': kind, 'settlement': settlement,
                                            'seed': seed}, rid)
        found = self.brick(data, 'outcome.merchant_stock')
        if found is None:
            raise TableError(503, code='market_rules_unavailable')
        return [item for item in found.get('items') or [] if isinstance(item, dict) and isinstance(item.get('item'), str)]

    async def name(self, edition, ref, lang, rid):
        typ, _, slug = ref.removeprefix('rules:').partition('/')
        try:
            body = await self.rooms.sources.read('rules', f'/api/v1/editions/{edition}/entities/{typ}/{slug}', rid,
                                                 params={'lang': lang})
        except (TableError, AttributeError):
            return None
        data = body.get('data') if isinstance(body, dict) else None
        return text((data or {}).get('name'), lang) or None

    async def creature(self, ref, rid):
        sheet = await self.gateway.sheet(ref, rid)
        if sheet is None:
            raise TableError(503, code='market_rules_unavailable')
        return {**sheet['creature'], 'id': ref}

    async def haggle(self, edition, creature, skill, side, price_cp, dc, draw, rid):
        """Test de Charisme contre la difficulté du marchand (ou celle que propose le moteur) ; le d20 est tiré ici."""
        action = {'kind': 'haggle', 'skill': skill, 'side': side, 'price_cp': price_cp, 'rollers': [creature['id']]}
        if dc is None:
            referral = (await self.resolve(edition, action, rid, creatures=[creature])).get('referral') or {}
            dc = referral.get('suggested_dc')
            if type(dc) is not int:
                raise TableError(503, code='market_rules_unavailable')
        action['dc'] = dc
        data = await self.resolve(edition, action, rid, creatures=[creature])
        if data.get('outcome') == 'roll_required':
            rolls = []
            for roll in data.get('rolls') or []:
                count = re.match(r'(\d+)d20', str(roll.get('dice') or '1d20'))
                rolls.append({'id': roll['id'], 'dice': [draw() for _ in range(int(count.group(1)) if count else 1)]})
            data = await self.resolve(edition, action, rid, creatures=[creature], rolls=rolls)
        outcome, test = self.brick(data, 'outcome.haggle'), self.brick(data, 'outcome.d20_test')
        if outcome is None:
            raise TableError(503, code='market_rules_unavailable')
        return {'success': bool(outcome.get('success')), 'new_price_cp': outcome.get('new_price_cp'),
                'total': (test or {}).get('total')}


class Market:
    """Contrôleur commun aux commandes WebSocket, à la REST et aux outils MCP du MJ IA."""

    def __init__(self, rooms, inventory=None, pricing=None, draw=None):
        from rpg_table.loot import Inventory
        self.rooms, self.store = rooms, rooms.store
        self.inventory = inventory or Inventory(rooms.sources)
        self.pricing = pricing or Pricing(rooms)
        self.draw = draw or (lambda: evaluate(parse('1d20'))['total'])

    # ---- base ----
    def room(self, session_id):
        from rpg_table.realtime import Room
        return self.rooms.rooms.setdefault(session_id, Room())

    async def authorize(self, actor, session_id, rid, *, gm=False, permission='state'):
        from rpg_table.auth import scope
        scope(actor, permission)
        return await self.rooms.hub.authorize(actor, session_id, rid, permission=permission, gm=gm)

    def read(self, session_id, ident):
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(MarketStall, ident)
            if row is None or row.session_id != session_id:
                raise TableError(404)
            db.expunge(row)
            return row

    def change(self, session_id, ident, apply):
        """Relit la ligne dans la transaction qui écrit ; `apply` la modifie ou lève une TableError."""
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = db.get(MarketStall, ident)
            if row is None or row.session_id != session_id:
                raise TableError(404)
            apply(row)
            row.updated_at = now()
            for key in ('stock', 'quotes', 'deals', 'haggles', 'trades'):  # nouvelle valeur : la colonne JSON est écrite
                value = getattr(row, key)
                setattr(row, key, list(value) if isinstance(value, list) else dict(value))
            db.add(row)
            db.commit()
            db.refresh(row)
            db.expunge(row)
            return row

    async def publish(self, session_id, row):
        """Chacun reçoit sa vue : le MJ tout, les joueurs et la télé sans rien de caché."""
        gm, player = view(row, True), view(row, False)
        for peer in tuple(self.room(session_id).peers):
            payload = gm if peer.role == 'gm' and peer.view != 'tv' else player
            await self.rooms.queue(peer, {'v': 1, 'type': 'market.updated', 'event_id': str(uuid4()),
                                          'created_at': row.updated_at, 'payload': payload})

    async def character_of(self, actor, context, session_id, rid, ref=None):
        """Le personnage qui achète, vend ou marchande : celui du joueur, ou celui que le MJ nomme."""
        owners = await self.rooms.hub.owners(context, session_id, rid)
        if context['role'] == 'gm':
            if ref is None:
                return None
            if ref not in owners:
                raise TableError(422)
            return ref
        mine = sorted(owner for owner, subject in owners.items() if subject == actor['sub'])
        if actor.get('token_use') != 'user' or not mine or ref not in (None, mine[0]):
            raise TableError(403)
        return mine[0]

    # ---- MJ : ouvrir l'étal (BU-15) ----
    async def merchant(self, context, command, rid):
        if command.merchant is not None:
            return command.merchant.model_dump(mode='json'), None
        element = await self.rooms.scenes.codex('/prepared/' + command.element_id.removeprefix('prepared/'), context, rid)
        if not isinstance(element, dict) or element.get('kind') != 'merchant' or element.get('status') != 'ready':
            raise TableError(404)
        try:
            return Merchant.model_validate(element.get('data') or {}).model_dump(mode='json'), command.element_id
        except ValueError:
            raise TableError(422) from None

    async def lines(self, edition, data, seed, lang, rid):
        wares = data['stock']
        if not wares:
            # Pas de stock préparé : généré par le moteur de règles (type de marchand, lieu, graine).
            if data.get('kind') is None or data.get('settlement') is None:
                raise TableError(422)
            wares = [{'ref': 'rules:' + item['item'], 'quantity': int(item.get('quantity') or 1), 'unit_cp': item.get('unit_cp')}
                     for item in await self.pricing.stock(edition, data['kind'], data['settlement'], seed, rid)]
        lines = []
        for ware in wares[:100]:
            ref, price = ware.get('ref'), ware.get('price') or {}
            unit = (await self.pricing.offer(edition, 'buy', rid, price=price) if price
                    else ware.get('unit_cp') if type(ware.get('unit_cp')) is int
                    else await self.pricing.offer(edition, 'buy', rid, ref=ref))
            name = text(ware.get('name'), lang) or (await self.pricing.name(edition, ref, lang, rid) if ref else '') \
                or (ref or '').rsplit('/', 1)[-1].replace('-', ' ')
            # Identifiant opaque : la numérotation ne trahit pas un stock caché.
            lines.append({'line_id': 'line-' + uuid4().hex[:8], 'name': name[:200], 'description': text(ware.get('description'), lang)[:2000],
                          'quantity': int(ware.get('quantity') or 1), 'weight_lb': ware.get('weight_lb'), 'ref': ref,
                          'price_cp': unit, 'hidden': bool(ware.get('hidden')), 'refused': False,
                          'identified': ware.get('identified', True) is not False, 'properties': ware.get('properties') or {}})
        return lines

    async def open(self, actor, session_id, command, rid):
        context = await self.authorize(actor, session_id, rid, gm=True, permission='write')
        operation = str(command.operation_id)
        async with self.room(session_id).lock:
            with self.store.lock, Session(self.store.engine) as db:
                old = db.exec(select(MarketStall).where(MarketStall.session_id == session_id,
                    MarketStall.author_sub == actor['sub'], MarketStall.operation_id == operation)).first()
                if old is not None:
                    return view(old, True)
            data, element = await self.merchant(context, command, rid)
            edition = context.get('edition_id') or ''
            seed = command.seed if command.seed is not None else command.operation_id.int % 2**53
            stamp = now()
            row = MarketStall(id=str(uuid4()), session_id=session_id, campaign_ref=context['campaign_ref'],
                edition=edition, merchant=text(data['name'], command.lang)[:200], merchant_ref=element,
                buys=data['buys'], haggle_dc=data.get('haggle_dc'),
                stock=await self.lines(edition, data, seed, command.lang, rid),
                author_sub=actor['sub'], operation_id=operation, lang=command.lang, created_at=stamp, updated_at=stamp)
            row.quotes = await self.quotes(context, row, rid)
            with self.store.lock, Session(self.store.engine) as db:
                db.add(row)
                db.commit()
                db.refresh(row)
                db.expunge(row)
            await self.publish(session_id, row)
        return view(row, True)

    async def quotes(self, context, row, rid):
        """Offre de rachat de chaque objet du sac commun et des personnages (BU-18), avec les réponses du marchand.
        Un objet inconnu n'a pas de prix tant que le MJ n'en donne pas (sa valeur dirait ce qu'il est)."""
        body = await self.inventory.overview(context, rid)
        places = [('party', (body.get('stash') or {}).get('items') or [])]
        places += [(character.get('id'), character.get('items') or []) for character in body.get('characters') or []]
        cache, quotes = {}, {}
        for place, items in places:
            for item in items:
                if len(quotes) >= MAX_QUOTES or not isinstance(item.get('id'), str):
                    continue
                unit = None
                if item.get('identified', True) is not False:
                    key = item.get('ref') or repr(sorted((item.get('price') or {}).items()))
                    if key not in cache:
                        cache[key] = await self.pricing.offer(row.edition, 'sell', rid, ref=item.get('ref'),
                                                              price=item.get('price') or None)
                    unit = cache[key]
                deal = row.deals.get(item['id']) or {}
                quotes[item['id']] = {'name': str(item.get('name') or '')[:200], 'holder': 'characters:' + place
                                      if place != 'party' else 'party', 'quantity': item.get('quantity') or 1,
                                      'price_cp': deal['price_cp'] if 'price_cp' in deal else unit,
                                      'refused': bool(deal.get('refused'))}
        return quotes

    # ---- MJ : le marchand répond (BU-19) ----
    async def set(self, actor, session_id, command, rid):
        context = await self.authorize(actor, session_id, rid, gm=True, permission='write')
        ident = stall_ref(command.stall_id)
        async with self.room(session_id).lock:
            def apply(row):
                if row.status != 'open':
                    raise TableError(409, code='market_closed')
                if command.line_id:
                    line = next((line for line in row.stock if line['line_id'] == command.line_id), None)
                    if line is None:
                        raise TableError(404)
                    changed = dict(line)
                    for key in ('price_cp', 'refused', 'hidden'):
                        if getattr(command, key) is not None:
                            changed[key] = getattr(command, key)
                    row.stock = [changed if other is line else other for other in row.stock]
                else:
                    deal = dict(row.deals.get(command.item_id) or {})
                    if command.price_cp is not None:
                        deal['price_cp'] = command.price_cp
                    if command.refused is not None:
                        deal['refused'] = command.refused
                    row.deals = dict(row.deals, **{command.item_id: deal})
            row = self.change(session_id, ident, apply)
            if command.item_id:
                fresh = await self.quotes(context, row, rid)
                row = self.change(session_id, ident, lambda row: setattr(row, 'quotes', fresh))
            await self.publish(session_id, row)
        return view(row, True)

    async def close(self, actor, session_id, command, rid):
        await self.authorize(actor, session_id, rid, gm=True, permission='write')
        async with self.room(session_id).lock:
            row = self.change(session_id, stall_ref(command.stall_id), lambda row: setattr(row, 'status', 'closed'))
            await self.publish(session_id, row)
        return view(row, True)

    # ---- joueurs : marchander (BU-17) ----
    async def haggle(self, actor, session_id, command, rid):
        context = await self.authorize(actor, session_id, rid)
        ident = stall_ref(command.stall_id)
        target = command.line_id or command.item_id
        async with self.room(session_id).lock:
            ref = await self.character_of(actor, context, session_id, rid, command.character_ref)
            if ref is None:
                raise TableError(422)
            row = self.read(session_id, ident)
            key = f'{command.side}:{ref}:{target}'
            if row.status != 'open':
                raise TableError(409, code='market_closed')
            if key in row.haggles:
                raise TableError(409, code='market_already_haggled')  # une tentative par objet : pas de relance
            self.check(row, context, command.side, target, ref)
            price = unit_price(row, command.side, target, None)
            result = await self.pricing.haggle(row.edition, await self.pricing.creature(ref, rid), command.skill,
                                               command.side, price, row.haggle_dc, self.draw, rid)
            entry = {'character_ref': ref, 'side': command.side, 'target': target, 'skill': command.skill,
                     'total': result['total'], 'success': result['success'], 'price_cp': price,
                     'new_price_cp': result['new_price_cp'] if result['success'] else price}
            row = self.change(session_id, ident, lambda row: setattr(row, 'haggles', dict(row.haggles, **{key: entry})))
            await self.publish(session_id, row)
        return entry

    def check(self, row, context, side, target, ref):
        """La marchandise existe, a un prix et n'est pas refusée ; un joueur ne vend que ce que tient son personnage
        ou le sac commun."""
        if side == 'buy':
            line = next((line for line in row.stock if line['line_id'] == target), None)
            if line is None or line.get('hidden') and context['role'] != 'gm':
                raise TableError(404)
            if line.get('refused') or line.get('price_cp') is None:
                raise TableError(409, code='market_refused')
            return line
        if not row.buys:
            raise TableError(409, code='market_refused')
        quote = row.quotes.get(target)
        if quote is None:
            raise TableError(404)
        if context['role'] != 'gm' and quote['holder'] not in ('party', ref):
            raise TableError(403)
        if quote.get('refused') or quote.get('price_cp') is None:
            raise TableError(409, code='market_refused')
        return quote

    # ---- achat et vente en un clic (BU-16) ----
    async def trade(self, actor, session_id, command, rid):
        """Réservé dans l'étal (stock décompté, échange noté « en cours ») avant d'écrire dans rpg-characters : un
        renvoi après une coupure renvoie le même échange, à l'identique, même si le prix ou le stock ont changé
        depuis. Refusé par rpg-characters (bourse vide, objet pris) : la réservation est rendue."""
        context = await self.authorize(actor, session_id, rid)
        ident = stall_ref(command.stall_id)
        target = command.line_id or command.item_id
        gm = context['role'] == 'gm'
        async with self.room(session_id).lock:
            ref = await self.character_of(actor, context, session_id, rid, command.character_ref)
            row = self.read(session_id, ident)
            operation = str(uuid5(UUID(ident), f"{actor['sub']}:{command.operation_id}"))
            entry = next((trade for trade in row.trades if trade['operation_id'] == operation), None)
            if entry is not None and entry['status'] == 'done':
                return {'trade': {k: v for k, v in entry.items() if k != 'body'}, 'stall': view(row, gm)}
            if entry is None:
                entry = self.reserve(session_id, ident, row, context, command, ref, operation, target)
            try:
                await self.inventory.trade(context, entry['body'], rid, lang=row.lang)
            except TableError as error:
                if error.status >= 500:
                    raise  # coupure : la réservation reste, un renvoi termine
                self.release(session_id, ident, entry)
                raise

            def done(row):
                row.trades = [dict(trade, status='done') if trade['operation_id'] == operation else trade
                              for trade in row.trades]
            row = self.change(session_id, ident, done)
            fresh = await self.quotes(context, row, rid)
            row = self.change(session_id, ident, lambda row: setattr(row, 'quotes', fresh))
            await self.publish(session_id, row)
        entry = next(trade for trade in row.trades if trade['operation_id'] == operation)
        return {'trade': {k: v for k, v in entry.items() if k != 'body'}, 'stall': view(row, gm)}

    def reserve(self, session_id, ident, row, context, command, ref, operation, target):
        if row.status != 'open':
            raise TableError(409, code='market_closed')
        ware = self.check(row, context, command.side, target, ref)
        payer = command.payer
        if command.side == 'sell' and ware['holder'] == 'party' and context['role'] != 'gm':
            payer = 'party'  # un objet du sac commun se vend au profit de la caisse
        if ref is None and payer == 'character':
            raise TableError(422)
        if command.quantity > int(ware.get('quantity', 1)):
            raise TableError(409, code='market_sold_out')
        price = unit_price(row, command.side, target, ref) * command.quantity
        body = {'operation_id': operation, 'side': command.side, 'price_cp': price, 'merchant': row.merchant,
                'payer': holder(ref) if payer == 'character' else 'party'}
        if row.merchant_ref:
            body['merchant_ref'] = 'codex:' + row.merchant_ref
        if ref:
            body['character_id'] = holder(ref)
        if command.side == 'buy':
            item = {'quantity': command.quantity, 'description': ware.get('description') or '',
                    'identified': ware.get('identified', True), 'properties': ware.get('properties') or {}}
            if ware.get('ref'):
                item['ref'] = ware['ref']
            if not ware.get('ref') or not item['identified']:
                item['name'] = ware['name'] or 'Marchandise'
            if not ware.get('ref') and ware.get('weight_lb') is not None:
                item['weight_lb'] = ware['weight_lb']
            body |= {'item': item, 'to': body['payer']}
        else:
            # Qui tient l'objet d'après l'étal : s'il a bougé depuis, rpg-characters refuse (409 item_taken).
            body |= {'item_id': target, 'quantity': command.quantity, 'from_holder': holder(ware['holder'])}
        entry = {'operation_id': operation, 'side': command.side, 'target': target, 'name': ware['name'],
                 'character_ref': ref, 'payer': payer, 'quantity': command.quantity, 'price_cp': price,
                 'status': 'pending', 'created_at': now(), 'body': body}

        def apply(row):
            if command.side == 'buy':
                row.stock = [dict(line, quantity=line['quantity'] - command.quantity) if line['line_id'] == target
                             else line for line in row.stock]
            row.trades = [*row.trades, entry]
        self.change(session_id, ident, apply)
        return entry

    def release(self, session_id, ident, entry):
        def apply(row):
            if entry['side'] == 'buy':
                row.stock = [dict(line, quantity=line['quantity'] + entry['quantity'])
                             if line['line_id'] == entry['target'] else line for line in row.stock]
            row.trades = [trade for trade in row.trades if trade['operation_id'] != entry['operation_id']]
        self.change(session_id, ident, apply)

    async def candidates(self, actor, session_id, rid):
        """MJ : marchands préparés du scénario (codex, type merchant, prêts), à ouvrir en un geste."""
        context = await self.authorize(actor, session_id, rid, gm=True, permission='write')
        page = await self.rooms.scenes.codex('/prepared', context, rid, kind='merchant', status='ready', limit=200)
        lang = 'fr' if context.get('lang') != 'en' else 'en'
        return {'items': [{'element_id': row['id'], 'owner_id': row.get('owner_id'),
                           'name': text((row.get('data') or {}).get('name'), lang)}
                          for row in page.get('items') or [] if isinstance(row, dict) and isinstance(row.get('id'), str)]}

    async def listing(self, actor, session_id, rid):
        context = await self.authorize(actor, session_id, rid, permission='read')
        with self.store.lock, Session(self.store.engine) as db:
            mine = MarketStall.session_id == session_id
            opened = db.exec(select(MarketStall).where(mine, MarketStall.status == 'open')).all()
            closed = db.exec(select(MarketStall).where(mine, MarketStall.status == 'closed')
                .order_by(MarketStall.updated_at.desc()).limit(RECENT)).all()
            items = [view(row, context['role'] == 'gm')
                     for row in sorted([*opened, *closed], key=lambda row: (row.created_at, row.id))]
        return {'items': items, 'total': len(items)}

    async def command(self, actor, session_id, kind, payload, rid):
        """Commandes WebSocket market.open|set|close|haggle|trade."""
        model, handler = {'market.open': (MarketOpen, self.open), 'market.set': (MarketSet, self.set),
            'market.close': (MarketClose, self.close), 'market.haggle': (MarketHaggle, self.haggle),
            'market.trade': (MarketTrade, self.trade)}[kind]
        return await handler(actor, session_id, model.model_validate(payload), rid)


def attach_market(app, rooms, actor, query):
    market = rooms.market = Market(rooms)

    @app.get('/api/v1/sessions/{ident}/market-stalls')
    async def market_list(ident: UUID, request: Request):
        query(request, set())
        return await market.listing(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/market-stalls/candidates')
    async def market_candidates(ident: UUID, request: Request):
        query(request, set())
        return await market.candidates(await actor(request), str(ident), request.state.request_id)

    async def run(ident, request, kind, body):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await market.command(principal, str(ident), kind, body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/market-stalls')
    async def market_open(ident: UUID, body: MarketOpen, request: Request):
        return await run(ident, request, 'market.open', body.model_dump(mode='json', exclude_none=True))

    @app.post('/api/v1/sessions/{ident}/market-stalls/{stall}/answers')
    async def market_set(ident: UUID, stall: UUID, body: dict, request: Request):
        return await run(ident, request, 'market.set', body | {'stall_id': str(stall)})

    @app.post('/api/v1/sessions/{ident}/market-stalls/{stall}/close')
    async def market_close(ident: UUID, stall: UUID, request: Request):
        return await run(ident, request, 'market.close', {'stall_id': str(stall)})

    @app.post('/api/v1/sessions/{ident}/market-stalls/{stall}/haggles')
    async def market_haggle(ident: UUID, stall: UUID, body: dict, request: Request):
        return await run(ident, request, 'market.haggle', body | {'stall_id': str(stall)})

    @app.post('/api/v1/sessions/{ident}/market-stalls/{stall}/trades')
    async def market_trade(ident: UUID, stall: UUID, body: dict, request: Request):
        return await run(ident, request, 'market.trade', body | {'stall_id': str(stall)})

    return market
