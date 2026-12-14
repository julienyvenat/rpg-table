"""Butin, lot 1 (CDC « Butin, inventaire de groupe et commerce », BU-4 à BU-7) : écran de partage du butin.

rpg-characters garde les objets (lots 0 et 3) ; la table mène le partage d'un butin trouvé :
- le MJ ouvre un butin de la campagne ; il s'affiche sur les écrans des joueurs présents (BU-4) ;
- chaque joueur réclame des objets pour son personnage ; ce que personne ne réclame va au sac commun ; l'argent va à
  la caisse commune, ou se partage à parts égales si le groupe le choisit (BU-5) ;
- plusieurs réclamants sur un objet : un d20 tiré ici pour chacun, le plus haut l'emporte, relancé entre ex aequo
  (BU-6) ;
- le MJ attribue ou retire un objet à la main à tout moment (BU-7).

Rien de caché ne quitte ce module : un objet n'y garde que nom, description, quantité, poids et « identifié » ; ni
propriétés, ni prix, ni référence du catalogue. Un butin préparé n'apparaît que dans la liste du MJ.

Robustesse : réclamations sérialisées sous le verrou de la salle et gardées en base (une coupure du joueur ne perd
rien). Le partage décide d'abord (dés tirés une fois, gardés), puis écrit dans rpg-characters avec des identifiants
d'opération dérivés du partage et la version de chaque objet : un renvoi après une coupure rejoue les mêmes
mouvements sans rien dupliquer, et un objet déplacé entre-temps n'est jamais repris à son porteur.
"""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4, uuid5

from fastapi import Request
from pydantic import Field
from sqlalchemy import Column, JSON, UniqueConstraint
from sqlmodel import SQLModel, Field as Column_, Session, select

from rpg_table.dice import evaluate, parse
from rpg_table.errors import TableError
from rpg_table.schemas import Strict

DIE = '1d20'
MAX_ROUNDS = 20
RECENT = 5
CHARACTER = r'^characters:character/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
ITEM = r'^party-item/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
LOOT = r'^loot/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
# Ce qu'un écran reçoit d'un objet (BU-12) : jamais ses propriétés, son prix ni sa référence.
SHOWN = ('name', 'description', 'quantity', 'weight_lb', 'identified')


class LootShare(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'author_sub', 'operation_id'),)
    id: str = Column_(primary_key=True)
    session_id: str = Column_(index=True)
    campaign_ref: str
    loot_id: str
    title: str
    # [{item_id, name, description, quantity, weight_lb, identified, version, assigned_to}]
    items: list = Column_(sa_column=Column(JSON, nullable=False))
    coins: dict = Column_(sa_column=Column(JSON, nullable=False))
    coin_mode: str = 'purse'
    claims: dict = Column_(default_factory=dict, sa_column=Column(JSON, nullable=False))
    ready: list = Column_(default_factory=list, sa_column=Column(JSON, nullable=False))
    # Décision gardée avant toute écriture : {item_id: {to, rounds, status}} ; parts égales : {currency: {each, to}}.
    outcome: dict | None = Column_(default=None, sa_column=Column(JSON, nullable=True))
    split: dict | None = Column_(default=None, sa_column=Column(JSON, nullable=True))
    status: str = 'open'
    author_sub: str
    operation_id: str
    lang: str = 'fr'
    created_at: str
    updated_at: str
    shared_at: str | None = None


class LootOpen(Strict):
    operation_id: UUID
    loot_id: str = Field(pattern=LOOT)
    lang: Literal['en', 'fr'] = 'fr'


class LootClaim(Strict):
    share_id: str = Field(min_length=1, max_length=64)
    item_id: str = Field(pattern=ITEM)
    claimed: bool = True


class LootCoins(Strict):
    share_id: str = Field(min_length=1, max_length=64)
    mode: Literal['purse', 'split']


class LootReady(Strict):
    share_id: str = Field(min_length=1, max_length=64)
    ready: bool = True


class LootResolve(Strict):
    share_id: str = Field(min_length=1, max_length=64)


class LootAssign(Strict):
    """BU-7 : le MJ attribue (personnage) ou retire (sac commun) un objet du groupe, dans un partage ou après."""
    operation_id: UUID
    item_id: str = Field(pattern=ITEM)
    to: str = Field(pattern=r'^(party|characters:character/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$')
    share_id: str | None = Field(default=None, min_length=1, max_length=64)


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def share_ref(value):
    try:
        return str(UUID(str(value).removeprefix('loot-share/')))
    except ValueError:
        raise TableError(404) from None


def holder(ref):
    """characters:character/<uuid> (table) -> character/<uuid> (rpg-characters)."""
    return ref.removeprefix('characters:')


def share_view(row):
    return {'share_id': 'loot-share/' + row.id, 'loot_id': row.loot_id, 'title': row.title, 'status': row.status,
        'coins': row.coins, 'coin_mode': row.coin_mode,
        'items': [{key: item.get(key) for key in ('item_id', *SHOWN, 'assigned_to')} for item in row.items],
        'claims': row.claims, 'ready': row.ready, 'outcome': row.outcome, 'split': row.split, 'lang': row.lang,
        'created_at': row.created_at, 'updated_at': row.updated_at, 'shared_at': row.shared_at}


def updated_event(view):
    return {'v': 1, 'type': 'loot.updated', 'event_id': str(uuid4()), 'created_at': view['updated_at'], 'payload': view}


def contest(claimants, draw=None):
    """BU-6 : un dé pour chaque réclamant ; les ex aequo en tête relancent entre eux. Rend (gagnant, manches)."""
    draw = draw or (lambda: evaluate(parse(DIE))['total'])
    contenders, rounds = sorted(claimants), []
    for _ in range(MAX_ROUNDS):
        rolls = [{'character_ref': ref, 'total': draw()} for ref in contenders]
        rounds.append(rolls)
        top = max(roll['total'] for roll in rolls)
        contenders = [roll['character_ref'] for roll in rolls if roll['total'] == top]
        if len(contenders) == 1:
            break
    return contenders[0], rounds


def decide(row, draw=None):
    """Destination de chaque objet non attribué par le MJ : réclamant unique, gagnant du dé ou sac commun."""
    outcome = {}
    for item in row.items:
        if item.get('assigned_to'):
            continue
        claimants = row.claims.get(item['item_id']) or []
        if not claimants:
            outcome[item['item_id']] = {'to': 'party', 'rounds': [], 'status': 'done'}
        elif len(claimants) == 1:
            outcome[item['item_id']] = {'to': claimants[0], 'rounds': [], 'status': 'pending'}
        else:
            winner, rounds = contest(claimants, draw)
            outcome[item['item_id']] = {'to': winner, 'rounds': rounds, 'status': 'pending'}
    return outcome


def plan_split(coins, characters):
    """BU-5 : parts égales (entières) par monnaie ; le reste ne se divise pas et reste dans la caisse commune."""
    if not characters:
        return {}
    plan = {}
    for currency, amount in sorted(coins.items()):
        each = int(amount) // len(characters)
        if each > 0:
            plan[currency] = {'each': each, 'to': sorted(characters), 'paid': []}
    return plan


TEXT = {'fr': {'contest': 'Butin · {name} : {rolls} → {winner}', 'shared': 'Butin partagé · {title}'},
        'en': {'contest': 'Loot · {name}: {rolls} → {winner}', 'shared': 'Loot shared · {title}'}}


class Inventory:
    """Inventaire de groupe dans rpg-characters, au nom du MJ (jeton de service de la table, characters:state)."""

    def __init__(self, sources):
        self.sources = sources

    @staticmethod
    def campaign(context):
        return context['campaign_ref'].removeprefix('campaign/')

    async def overview(self, context, rid):
        # Lecture en service MJ : tout y est, y compris les propriétés cachées ; le filtre se fait ici (SHOWN).
        return await self.sources.read('characters', f'/api/v1/campaigns/{self.campaign(context)}/inventory', rid,
                                       maximum=4 * 1024 * 1024)

    async def write(self, context, path, body, rid):
        import httpx
        from rpg_table.auth import bounded_json
        token = await self.sources._token('characters', rid, scopes=['characters:state'])
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                    transport=self.sources.transports.get('characters', self.sources.transport)) as client:
                return await bounded_json(client, 'POST', self.sources.origins['characters']
                    + f'/api/v1/campaigns/{self.campaign(context)}{path}',
                    headers={'X-Request-ID': rid, 'Authorization': 'Bearer ' + token}, json=body)
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
            raise TableError(503) from None

    async def found(self, context, loot_id, operation, rid):
        return await self.write(context, f'/loot/{loot_id.removeprefix("loot/")}/found', {'operation_id': operation}, rid)

    async def share(self, context, loot_id, operation, rid):
        return await self.write(context, f'/loot/{loot_id.removeprefix("loot/")}/share', {'operation_id': operation}, rid)

    async def move(self, context, body, rid):
        return await self.write(context, '/inventory/moves', body, rid)

    async def purse(self, context, body, rid):
        return await self.write(context, '/purse', body, rid)

    async def trade(self, context, body, rid, lang='en'):
        # Achat ou vente chez un marchand (lot 4) : bourse, objet et journal changent ensemble dans rpg-characters,
        # qui nomme un objet du SRD acheté dans la langue de l'étal.
        return await self.write(context, f'/inventory/trades?lang={lang}', body, rid)


class Loot:
    """Contrôleur commun aux commandes WebSocket et à la REST."""

    def __init__(self, rooms, inventory=None, draw=None):
        self.rooms, self.store = rooms, rooms.store
        self.inventory = inventory or Inventory(rooms.sources)
        self.draw = draw

    # ---- base ----
    def recent(self, session_id):
        """Partages en cours et derniers partages terminés (résultat des dés), du plus ancien au plus récent."""
        with self.store.lock, Session(self.store.engine) as db:
            mine = LootShare.session_id == session_id
            opened = db.exec(select(LootShare).where(mine, LootShare.status != 'shared')).all()
            closed = db.exec(select(LootShare).where(mine, LootShare.status == 'shared')
                .order_by(LootShare.shared_at.desc(), LootShare.id.desc()).limit(RECENT)).all()
            return [share_view(row) for row in sorted([*opened, *closed], key=lambda row: (row.created_at, row.id))]

    def change(self, session_id, ident, apply):
        """Relit la ligne dans la transaction qui écrit ; `apply` la modifie ou lève une TableError."""
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = db.get(LootShare, ident)
            if row is None or row.session_id != session_id:
                raise TableError(404)
            apply(row)
            row.updated_at = now()
            # Colonnes JSON : une nouvelle valeur pour que SQLAlchemy écrive la modification.
            for key in ('items', 'claims', 'ready', 'outcome', 'split'):
                value = getattr(row, key)
                setattr(row, key, None if value is None else (list(value) if isinstance(value, list) else dict(value)))
            db.add(row)
            db.commit()
            db.refresh(row)
            return share_view(row)

    async def publish(self, session_id, view):
        await self.rooms.broadcast(self.room(session_id), updated_event(view))

    def room(self, session_id):
        from rpg_table.realtime import Room
        return self.rooms.rooms.setdefault(session_id, Room())

    async def authorize(self, actor, session_id, rid, *, gm=False, permission='state'):
        from rpg_table.auth import scope
        scope(actor, permission)
        return await self.rooms.hub.authorize(actor, session_id, rid, permission=permission, gm=gm)

    async def character_of(self, actor, context, session_id, rid):
        """Le personnage du joueur dans cette session ; un MJ ou un compte sans personnage ne réclame rien."""
        if actor.get('token_use') != 'user' or context['role'] != 'player':
            raise TableError(403)
        owners = await self.rooms.hub.owners(context, session_id, rid)
        mine = sorted(ref for ref, subject in owners.items() if subject == actor['sub'])
        if not mine:
            raise TableError(403)
        return mine[0]

    # ---- MJ : butins de la campagne et ouverture (BU-4) ----
    async def candidates(self, actor, session_id, rid):
        context = await self.authorize(actor, session_id, rid, gm=True, permission='write')
        body = await self.inventory.overview(context, rid)
        return {'items': [{'loot_id': loot.get('id'), 'title': loot.get('title'), 'status': loot.get('status'),
                           'coins': loot.get('coins') or {}, 'items': len(loot.get('items') or [])}
                          for loot in body.get('loots') or [] if loot.get('status') in ('prepared', 'found')]}

    async def open(self, actor, session_id, command, rid):
        context = await self.authorize(actor, session_id, rid, gm=True, permission='write')
        operation = str(command.operation_id)
        async with self.room(session_id).lock:
            with self.store.lock, Session(self.store.engine) as db:
                old = db.exec(select(LootShare).where(LootShare.session_id == session_id,
                    LootShare.author_sub == actor['sub'], LootShare.operation_id == operation)).first()
                if old is not None:
                    if old.loot_id != command.loot_id:
                        raise TableError(409)
                    return share_view(old)
                if db.exec(select(LootShare).where(LootShare.campaign_ref == context['campaign_ref'],
                        LootShare.loot_id == command.loot_id, LootShare.status != 'shared')).first() is not None:
                    raise TableError(409, code='loot_already_open')
            loot = next((row for row in (await self.inventory.overview(context, rid)).get('loots') or []
                         if row.get('id') == command.loot_id), None)
            if loot is None:
                raise TableError(404)
            if loot.get('status') == 'shared':
                raise TableError(409, code='loot_already_shared')
            if loot.get('status') == 'prepared':
                # Le MJ ouvre un butin préparé : il est trouvé, donc visible des joueurs (lot 0).
                await self.inventory.found(context, command.loot_id, str(uuid5(command.operation_id, 'found')), rid)
            items = []
            for item in loot.get('items') or []:
                shown = {key: item.get(key) for key in SHOWN}
                shown['identified'] = item.get('identified') is not False
                items.append(shown | {'item_id': item['id'], 'version': item.get('version'), 'assigned_to': None})
            stamp = now()
            row = LootShare(id=str(uuid4()), session_id=session_id, campaign_ref=context['campaign_ref'],
                loot_id=command.loot_id, title=str(loot.get('title') or '')[:200], items=items,
                coins={key: int(value) for key, value in (loot.get('coins') or {}).items()},
                author_sub=actor['sub'], operation_id=operation, lang=command.lang, created_at=stamp, updated_at=stamp)
            with self.store.lock, Session(self.store.engine) as db:
                db.add(row)
                db.commit()
                db.refresh(row)
                view = share_view(row)
            await self.publish(session_id, view)
        return view

    # ---- joueurs : réclamer, choisir le partage de l'argent, « J'ai fini » (BU-5) ----
    async def claim(self, actor, session_id, command, rid):
        context = await self.authorize(actor, session_id, rid)
        async with self.room(session_id).lock:
            ref = await self.character_of(actor, context, session_id, rid)

            def apply(row):
                item = next((item for item in row.items if item['item_id'] == command.item_id), None)
                if row.status != 'open':
                    raise TableError(409, code='loot_closed')
                if item is None:
                    raise TableError(404)
                if item.get('assigned_to'):
                    raise TableError(409, code='loot_item_assigned')
                claims = dict(row.claims)
                who = [other for other in claims.get(command.item_id, []) if other != ref]
                claims[command.item_id] = sorted(who + [ref]) if command.claimed else who
                row.claims = claims
            view = self.change(session_id, share_ref(command.share_id), apply)
            await self.publish(session_id, view)
        return view

    async def coins(self, actor, session_id, command, rid):
        await self.authorize(actor, session_id, rid)
        async with self.room(session_id).lock:
            def apply(row):
                if row.status != 'open':
                    raise TableError(409, code='loot_closed')
                row.coin_mode = command.mode
            view = self.change(session_id, share_ref(command.share_id), apply)
            await self.publish(session_id, view)
        return view

    async def ready(self, actor, session_id, command, rid):
        context = await self.authorize(actor, session_id, rid)
        ident = share_ref(command.share_id)
        async with self.room(session_id).lock:
            ref = await self.character_of(actor, context, session_id, rid)

            def apply(row):
                if row.status != 'open':
                    raise TableError(409, code='loot_closed')
                others = [other for other in row.ready if other != ref]
                row.ready = sorted(others + [ref]) if command.ready else others
            view = self.change(session_id, ident, apply)
            await self.publish(session_id, view)
            # Tous les joueurs présents ont fini : le partage se fait sans attendre le MJ (MJ IA compris).
            present = await self.present(context, session_id, rid)
            if present and present <= set(view['ready']):
                view = await self.settle(context, session_id, ident, rid)
        return view

    async def present(self, context, session_id, rid):
        """Personnages des joueurs connectés (hors télé)."""
        subjects = {peer.actor['sub'] for peer in tuple(self.room(session_id).peers)
                    if peer.actor.get('token_use') == 'user' and peer.role == 'player' and peer.view != 'tv'}
        owners = await self.rooms.hub.owners(context, session_id, rid)
        # Comme character_of : un joueur réclame pour son premier personnage, il compte une fois.
        return {min(ref for ref, owner in owners.items() if owner == subject) for subject in subjects
                if subject in owners.values()}

    async def resolve(self, actor, session_id, command, rid):
        """Le MJ partage quand il veut ; un joueur ne fait que relancer un partage interrompu (coupure réseau)."""
        context = await self.authorize(actor, session_id, rid)
        ident = share_ref(command.share_id)
        async with self.room(session_id).lock:
            with self.store.lock, Session(self.store.engine) as db:
                row = db.get(LootShare, ident)
                if row is None or row.session_id != session_id:
                    raise TableError(404)
                status = row.status
            if context['role'] != 'gm' and status == 'open':
                raise TableError(403)
            return await self.settle(context, session_id, ident, rid)

    # ---- partage : décider une fois, puis écrire dans rpg-characters (idempotent) ----
    async def settle(self, context, session_id, ident, rid):
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(LootShare, ident)
            if row.status == 'shared':
                return share_view(row)
            first = row.status == 'open'
        if first:
            owners = await self.rooms.hub.owners(context, session_id, rid)

            def apply(row):
                if row.status != 'open':
                    return
                row.outcome = decide(row, self.draw)
                row.split = plan_split(row.coins, list(owners)) if row.coin_mode == 'split' else {}
                row.status = 'resolving'
            view = self.change(session_id, ident, apply)
            await self.announce(context, session_id, view, rid)
            await self.publish(session_id, view)
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(LootShare, ident)
            outcome, versions = dict(row.outcome or {}), {item['item_id']: item.get('version') for item in row.items}
            split, loot_id = dict(row.split or {}), row.loot_id
        base = UUID(ident)
        try:
            for item_id, entry in outcome.items():
                if entry['status'] != 'pending':
                    continue
                body = {'operation_id': str(uuid5(base, item_id)), 'item_id': item_id, 'to': holder(entry['to']),
                        'confirm_over_capacity': True}
                if versions.get(item_id):
                    body['expected_version'] = versions[item_id]
                result, status = None, 'done'
                try:
                    result = await self.inventory.move(context, body, rid)
                except TableError as error:
                    # 409 : déplacé ou changé entre-temps (MJ, autre écran), jamais repris à son porteur ; 422 : fiche
                    # sortie de la campagne. Un 404 n'est un objet disparu que si l'inventaire ne l'a plus : sinon la
                    # table n'a pas accès à la campagne, et le partage attend un renvoi.
                    if error.status not in (404, 409, 422) or error.status == 404 and await self.exists(context, item_id, rid):
                        raise
                    status = 'skipped'
                level = ((result or {}).get('encumbrance') or {}).get('after_status')
                self.mark(session_id, ident, item_id, status, level)
            try:
                await self.inventory.share(context, loot_id, str(uuid5(base, 'share')), rid)
            except TableError as error:
                if error.status not in (404, 409) or error.status == 404 and await self.still_found(context, loot_id, rid):
                    raise  # un 404 sur un butin toujours là : la table n'a pas accès à la campagne
                # Butin déjà partagé autrement : ses pièces ne viennent pas de ce partage, aucune part n'est versée.
                split = {}
                self.change(session_id, ident, lambda row: setattr(row, 'split', {}))
            for currency, part in split.items():
                for ref in part['to']:
                    if ref in part.get('paid', []) or ref in part.get('missed', []):
                        continue
                    try:
                        await self.inventory.purse(context, {'operation_id': str(uuid5(base, f'split:{currency}:{ref}')),
                            'currency': currency, 'amount': -part['each'], 'reason': 'loot_share',
                            'character_id': holder(ref), 'transfer': True}, rid)  # dans sa bourse (lot 4)
                        self.paid(session_id, ident, currency, ref, 'paid')
                    except TableError as error:
                        if error.status not in (409, 422):
                            raise
                        # Caisse dépensée entre-temps ou fiche sortie de la campagne : l'argent reste dans la caisse.
                        self.paid(session_id, ident, currency, ref, 'missed')
        except TableError:
            # Coupure vers rpg-characters : la décision et ce qui est déjà écrit sont gardés ; un renvoi termine.
            view = self.change(session_id, ident, lambda row: None)
            await self.publish(session_id, view)
            raise TableError(503, code='loot_share_interrupted') from None

        def done(row):
            row.status, row.shared_at = 'shared', now()
        view = self.change(session_id, ident, done)
        await self.publish(session_id, view)
        return view

    async def exists(self, context, item_id, rid):
        body = await self.inventory.overview(context, rid)
        holders = [body.get('stash') or {}, *(body.get('characters') or []), *(body.get('loots') or [])]
        return any(item.get('id') == item_id for place in holders for item in place.get('items') or [])

    async def still_found(self, context, loot_id, rid):
        body = await self.inventory.overview(context, rid)
        return any(loot.get('id') == loot_id and loot.get('status') == 'found' for loot in body.get('loots') or [])

    def mark(self, session_id, ident, item_id, status, level):
        def apply(row):
            outcome = dict(row.outcome)
            outcome[item_id] = dict(outcome[item_id], status=status, **({'encumbrance': level} if level else {}))
            row.outcome = outcome
        self.change(session_id, ident, apply)

    def paid(self, session_id, ident, currency, ref, key):
        def apply(row):
            split = dict(row.split)
            split[currency] = dict(split[currency], **{key: sorted(set(split[currency].get(key, [])) | {ref})})
            row.split = split
        self.change(session_id, ident, apply)

    async def names(self, context, refs, rid):
        """Nom de chaque personnage pour le journal ; à défaut (fiche injoignable), le début de son identifiant."""
        result = {}
        for ref in refs:
            try:
                name = (await self.rooms.sources.character(ref, context, rid)).get('name')
            except (TableError, AttributeError):
                name = None
            result[ref] = name if isinstance(name, str) and name.strip() else ref.rsplit('/', 1)[-1][:8]
        return result

    async def announce(self, context, session_id, view, rid):
        """Chaque dé de réclamation au journal de la partie (BU-6) : public, comme un jet ordinaire."""
        from rpg_table.store import JournalDelivery
        words = TEXT.get(view['lang'], TEXT['fr'])
        names = {item['item_id']: item['name'] for item in view['items']}
        disputed = {roll['character_ref'] for entry in (view['outcome'] or {}).values() for rolls in entry['rounds']
                    for roll in rolls}
        who = await self.names(context, sorted(disputed), rid) if disputed else {}
        with self.store.lock, Session(self.store.engine) as db:
            for item_id, entry in (view['outcome'] or {}).items():
                if not entry['rounds']:
                    continue
                rolls = ' ; '.join(', '.join(f"{who[roll['character_ref']]} {roll['total']}" for roll in rolls)
                                   for rolls in entry['rounds'])
                ident = str(uuid4())
                db.add(JournalDelivery(event_id=ident, session_id=session_id, entry={'event_id': ident, 'type': 'roll',
                    'text': words['contest'].format(name=names.get(item_id, ''), rolls=rolls,
                                                    winner=who[entry['to']])[:2000],
                    'visibility': 'public', 'data': {'loot_share': view['share_id'], 'item_id': item_id,
                        'rounds': entry['rounds'], 'winner': entry['to'], 'source_ref': 'table:table/' + session_id}}))
            db.commit()

    # ---- MJ : attribuer ou retirer à la main (BU-7) ----
    async def assign(self, actor, session_id, command, rid):
        context = await self.authorize(actor, session_id, rid, gm=True, permission='write')
        if command.to != 'party':
            owners = await self.rooms.hub.owners(context, session_id, rid)
            if command.to not in owners:
                raise TableError(422)
        async with self.room(session_id).lock:
            ident = share_ref(command.share_id) if command.share_id else None
            if ident:
                with self.store.lock, Session(self.store.engine) as db:
                    row = db.get(LootShare, ident)
                    if row is None or row.session_id != session_id:
                        raise TableError(404)
                    if row.status != 'open' or all(item['item_id'] != command.item_id for item in row.items):
                        raise TableError(409, code='loot_closed')
            result = await self.inventory.move(context, {'operation_id': str(command.operation_id),
                'item_id': command.item_id, 'to': holder(command.to), 'confirm_over_capacity': True}, rid)
            view = None
            if ident:
                def apply(row):
                    items = [dict(item, assigned_to=command.to) if item['item_id'] == command.item_id else item
                             for item in row.items]
                    row.items = items
                    row.claims = {key: value for key, value in row.claims.items() if key != command.item_id}
                view = self.change(session_id, ident, apply)
                await self.publish(session_id, view)
        return {'applied': bool(result.get('applied', True)), 'to': command.to, 'share': view}

    async def listing(self, actor, session_id, rid):
        await self.authorize(actor, session_id, rid, permission='read')
        items = self.recent(session_id)
        return {'items': items, 'total': len(items)}

    async def command(self, actor, session_id, kind, payload, rid):
        """Commandes WebSocket loot.open|claim|coins|ready|resolve|assign."""
        model, handler = {'loot.open': (LootOpen, self.open), 'loot.claim': (LootClaim, self.claim),
            'loot.coins': (LootCoins, self.coins), 'loot.ready': (LootReady, self.ready),
            'loot.resolve': (LootResolve, self.resolve), 'loot.assign': (LootAssign, self.assign)}[kind]
        return await handler(actor, session_id, model.model_validate(payload), rid)


def attach_loot(app, rooms, actor, query):
    loot = rooms.loot = Loot(rooms)

    @app.get('/api/v1/sessions/{ident}/loot-shares')
    async def loot_list(ident: UUID, request: Request):
        query(request, set())
        return await loot.listing(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/loot-shares/candidates')
    async def loot_candidates(ident: UUID, request: Request):
        query(request, set())
        return await loot.candidates(await actor(request), str(ident), request.state.request_id)

    async def run(ident, request, kind, body):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await loot.command(principal, str(ident), kind, body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/loot-shares')
    async def loot_open(ident: UUID, body: LootOpen, request: Request):
        return await run(ident, request, 'loot.open', body.model_dump(mode='json'))

    @app.post('/api/v1/sessions/{ident}/loot-shares/{share}/claims')
    async def loot_claim(ident: UUID, share: UUID, body: dict, request: Request):
        return await run(ident, request, 'loot.claim', body | {'share_id': str(share)})

    @app.post('/api/v1/sessions/{ident}/loot-shares/{share}/coins')
    async def loot_coins(ident: UUID, share: UUID, body: dict, request: Request):
        return await run(ident, request, 'loot.coins', body | {'share_id': str(share)})

    @app.post('/api/v1/sessions/{ident}/loot-shares/{share}/ready')
    async def loot_ready(ident: UUID, share: UUID, body: dict, request: Request):
        return await run(ident, request, 'loot.ready', body | {'share_id': str(share)})

    @app.post('/api/v1/sessions/{ident}/loot-shares/{share}/resolve')
    async def loot_resolve(ident: UUID, share: UUID, request: Request):
        return await run(ident, request, 'loot.resolve', {'share_id': str(share)})

    @app.post('/api/v1/sessions/{ident}/loot-assignments')
    async def loot_assign(ident: UUID, body: LootAssign, request: Request):
        return await run(ident, request, 'loot.assign', body.model_dump(mode='json', exclude_none=True))

    return loot
