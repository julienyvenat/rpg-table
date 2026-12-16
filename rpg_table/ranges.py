"""Mesure des distances, lot 2 : portée quand on vise, cibles hors de portée grisées, « Demander au MJ » (MD-7, MD-12 à MD-14).

- Quand un joueur vise avec une arme ou un sort, la table demande à rpg-rules (`check_range`, paquet 1.8.0) la bande de
  chaque cible qu'il voit : portée normale, portée longue (désavantage) ou hors de portée (MD-7). Le moteur ne reçoit que
  les créatures que ce joueur perçoit : une portée ne révèle rien de caché.
- Un jet d'attaque d'un joueur qui dit sa source de portée (`range`) est vérifié au serveur : portée longue, la table
  ajoute le désavantage ; hors de portée, rien ne part (409 `out_of_range`), sauf exception accordée par le MJ. Le MJ
  n'est jamais bloqué.
- « Demander au MJ » (MD-12) : la cible grisée reste sélectionnable ; la demande va au MJ et à son auteur seulement. Le MJ
  humain accepte ou refuse d'un clic (MD-13) ; le MJ IA reçoit un tour `range_request` et tranche par l'outil MCP
  `decide_range_request`, en expliquant un refus (MD-14). Accordée, l'exception est notée au journal de la partie et sert
  au jet suivant de ce personnage sur cette cible, une fois.
- Le MJ peut couper les demandes pour la séance (`state.range_requests`).
- Moteur indisponible : distance à plat calculée par la table, signalée approximative, aucune cible grisée, aucun refus.
"""
from copy import deepcopy
from typing import Literal
from uuid import UUID, uuid4, uuid5

from pydantic import Field, StrictBool, model_validator
from sqlalchemy import Column, JSON, UniqueConstraint, func
from sqlmodel import Field as SQLField, Session, SQLModel, select

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

DISTANCE_PARAMETERS = 'parameter/distances-'
METERS_PER_FOOT = 0.3
TOKEN = r'^token/[0-9a-f-]{36}$'
LONG_RANGE = {'fr': 'portée longue', 'en': 'long range'}


class RangeSource(Strict):
    """Une source de portée et une seule : une arme du catalogue ou un sort du catalogue (contrat `check_range`)."""
    item: str | None = Field(default=None, pattern=r'^equipment/[a-z0-9][a-z0-9-]{0,99}$')
    spell: str | None = Field(default=None, pattern=r'^spell/[a-z0-9][a-z0-9-]{0,99}$')

    @model_validator(mode='after')
    def one(self):
        if (self.item is None) == (self.spell is None):
            raise ValueError('One range source')
        return self

    def action(self):
        return {'item': self.item} if self.item else {'spell': self.spell}


class RangeCheck(Strict):
    user: str = Field(pattern=TOKEN)
    source: RangeSource
    lang: Literal['en', 'fr'] = 'en'


class RangeAsk(Strict):
    operation_id: UUID
    user: str = Field(pattern=TOKEN)
    target: str = Field(pattern=TOKEN)
    source: RangeSource
    label: str | None = Field(default=None, min_length=1, max_length=120)
    lang: Literal['en', 'fr'] = 'en'


class RangeDecision(Strict):
    operation_id: UUID
    accepted: StrictBool
    reason: str | None = Field(default=None, min_length=1, max_length=500)


class RangeRequest(SQLModel, table=True):
    """Demande d'exception de portée (CDC §9) : demandeur, cible, décision, auteur de la décision."""
    __table_args__ = (UniqueConstraint('session_id', 'actor_sub', 'operation_id'),)
    id: str = SQLField(primary_key=True)
    session_id: str = SQLField(index=True)
    seq: int
    actor_sub: str
    operation_id: str
    user: str
    target: str
    source: dict = SQLField(sa_column=Column(JSON, nullable=False))
    label: str | None = None
    lang: str = 'en'
    range: dict = SQLField(sa_column=Column(JSON, nullable=False))
    status: str = 'pending'  # pending, accepted, refused, used
    decided_by: str | None = None  # gm (MJ humain) ou ai (MJ IA)
    reason: str | None = None
    created_at: str
    decided_at: str | None = None
    decision_operation_id: str | None = None


def view(row):
    return {'id': 'range-request/' + row.id, 'seq': row.seq, 'status': row.status, 'actor_sub': row.actor_sub,
            'user': row.user, 'target': row.target, 'source': row.source, 'label': row.label, 'range': row.range,
            'decided_by': row.decided_by, 'reason': row.reason, 'created_at': row.created_at, 'decided_at': row.decided_at}


def meters(feet):
    return None if feet is None else round(feet * METERS_PER_FOOT, 1)


def number(value, lang):
    text = f'{value:g}'
    return text.replace('.', ',') if lang == 'fr' else text


def name(token, lang):
    names = token.get('name') or {}
    return names.get(lang) or names.get('en') or names.get('fr') or '?'


def flat(user, target, map_):
    """Repli sans moteur : une case par pas entre les deux jetons, diagonales comprises, sans taille ni hauteur."""
    cells = max(abs(target['x'] - user['x']), abs(target['y'] - user['y']))
    per_cell = map_['distance_per_cell'] / METERS_PER_FOOT if map_.get('unit') == 'm' else map_['distance_per_cell']
    return round(cells * per_cell, 2), cells


def band_view(target, feet, band=None, normal=None, long=None, disadvantage=False, cells=None):
    return {'target': target, 'band': band, 'disadvantage': disadvantage, 'distance_cells': cells, 'distance_feet': feet,
            'distance_meters': meters(feet),
            'normal_feet': normal, 'normal_meters': meters(normal), 'long_feet': long, 'long_meters': meters(long)}


def ask_text(row, user, target, lang):
    """Ce que le MJ IA lit dans son tour, et ce que le journal garde quand l'exception est accordée."""
    r = row.range
    what = row.label or (row.source.get('item') or row.source.get('spell') or '').split('/')[-1]
    reach = number(r['normal_meters'], lang) + ' m' if r.get('normal_meters') is not None else None
    if r.get('long_meters') is not None:
        reach += (f', longue {number(r["long_meters"], lang)} m' if lang == 'fr' else f', long {number(r["long_meters"], lang)} m')
    distance = number(r['distance_meters'], lang) + ' m' if r.get('distance_meters') is not None else '?'
    if lang == 'fr':
        return (f"{name(user, lang)} demande une exception de portée : viser {name(target, lang)} à {distance} avec {what}"
                + (f" (portée {reach})." if reach else '.'))
    return (f"{name(user, lang)} asks for a range exception: aiming at {name(target, lang)} at {distance} with {what}"
            + (f" (range {reach})." if reach else '.'))


class Ranges:
    def __init__(self, rooms):
        self.rooms = rooms

    # Portées (MD-7) ------------------------------------------------------------------------------------------

    async def engine(self, context, state, rules_context, user, targets, source, lang, rid):
        """Bande de chaque cible selon rpg-rules ; à défaut, distance à plat et aucune bande (`approximate`)."""
        house, note = await self.rooms.zones.house_rules(context, rid, prefix=DISTANCE_PARAMETERS)
        rules_context = dict(rules_context, house_rules=house)
        placed = {c['id'] for c in rules_context['creatures'] if 'position' in c}
        targets = [t for t in targets if t in placed and t != user]
        if user not in placed or not targets:
            return {'approximate': False, 'targets': [], 'notes': [note] if note else []}
        data = await self.rooms.resolver.gateway.resolve(context['edition_id'], {
            'contract_version': '1', 'context': rules_context,
            'action': {'kind': 'check_range', 'user': user, 'targets': targets, **source.action()}}, lang, rid)
        found = {e.get('target'): e for e in data.get('effects') or [] if e.get('brick') == 'outcome.range'}
        if data.get('outcome') == 'effects' and all(t in found for t in targets):
            try:
                return {'approximate': False, 'notes': [note] if note else [], 'targets': [band_view(
                    t, float(found[t]['distance_feet']), str(found[t]['band']), found[t].get('normal_feet'),
                    found[t].get('long_feet'), found[t].get('disadvantage') is True, found[t].get('distance_cells')) for t in targets]}
            except (KeyError, TypeError, ValueError):
                pass
        reason = (data.get('referral') or {}).get('reason') or 'rules_unavailable'
        tokens = {t['id']: t for t in state['tokens']}
        return {'approximate': True, 'notes': [str(reason)[:100]],
                'targets': [band_view(t, feet, cells=cells) for t in targets
                            for feet, cells in [flat(tokens[user], tokens[t], state['map'])]]}

    async def sight(self, actor, session_id, rid, *, permission='state'):
        """Contexte, état et créatures que l'appelant voit (toutes pour le MJ) ; la télé ne vise pas."""
        from rpg_table.auth import scope
        from rpg_table.state import project_state
        if actor.get('token_use') == 'tv':
            raise TableError(403)
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission=permission)
        scope(actor, permission)
        current = self.rooms.store.snapshot(session_id, context['campaign_ref'], role='gm')
        if context['role'] == 'gm':
            return context, current, None
        sight = self.rooms.store.vision_view(current, context['campaign_ref'], 'player', actor['sub'])
        return context, current, {t['id'] for t in project_state(current, 'player', sight)['tokens']}

    async def own(self, actor, session_id, context, current, user, rid):
        """Un joueur ne vise qu'avec un personnage à lui (même règle que la résolution)."""
        if context['role'] == 'gm':
            return
        owners = await self.rooms.hub.owners(context, session_id, rid)
        mine = next((t for t in current['tokens'] if t['id'] == user), None)
        if (mine is None or mine['visibility'] != 'public' or not mine['source_ref'].startswith('characters:')
                or owners.get(mine['source_ref']) != actor['sub']):
            raise TableError(403)

    async def bands(self, actor, session_id, context, current, visible, user, source, lang, rid, targets=None):
        from rpg_table.state import State
        state = {k: v for k, v in current.items() if k in State.model_fields}
        rules_context, _ = await self.rooms.resolver.context(state, context, rid, lang, visible=visible)
        if targets is None:
            targets = [c['id'] for c in rules_context['creatures']]
        return await self.engine(context, state, rules_context, user, targets, source, lang, rid)

    async def check(self, actor, session_id, command, rid):
        context, current, visible = await self.sight(actor, session_id, rid)
        await self.own(actor, session_id, context, current, command.user, rid)
        result = await self.bands(actor, session_id, context, current, visible, command.user, command.source, command.lang, rid)
        return {'user': command.user, 'source': command.source.model_dump(exclude_none=True), **result}

    async def guard(self, command, request, rules_context, context, state, session_id, actor, gm, rid):
        """Jet d'attaque d'un joueur avec sa source de portée : désavantage en portée longue, refus hors de portée sauf
        exception accordée. Renvoie l'exception à consommer après le jet, ou None."""
        action = command.action
        target, user = action.get('target'), action.get('user')
        if command.range is None or action.get('kind') != 'attack_roll' or not isinstance(target, str) or not isinstance(user, str):
            return None
        result = await self.engine(context, state, rules_context, user, [target], command.range, command.lang, rid)
        if result['approximate'] or not result['targets']:
            return None  # moteur indisponible ou cible inconnue : jamais de blocage, la résolution dira le reste
        band = result['targets'][0]
        if band['disadvantage']:
            request['action']['disadvantage'] = [*(request['action'].get('disadvantage') or []), LONG_RANGE[command.lang]]
        if band['band'] != 'out_of_range' or gm:
            return None
        granted = command.range_exception and self.granted(session_id, actor['sub'], command.range_exception, user, target,
                                                           command.range.model_dump(exclude_none=True))
        if not granted:
            raise TableError(409, code='out_of_range')
        return granted

    def granted(self, session_id, actor_sub, ident, user, target, source):
        """L'exception accordée à ce joueur, pour ce personnage, cette cible et cette arme ou ce sort seulement."""
        with Session(self.rooms.store.engine) as db:
            row = db.get(RangeRequest, ident.removeprefix('range-request/'))
            if (row is None or row.session_id != session_id or row.actor_sub != actor_sub or row.status != 'accepted'
                    or row.user != user or row.target != target or row.source != source):
                return None
            return row.id

    async def use(self, ident, room):
        """L'exception a servi : un jet résolu (pas seulement des dés demandés) ; l'écran du joueur le sait."""
        with self.rooms.store.lock, Session(self.rooms.store.engine) as db:
            self.rooms.store.transaction(db)
            row = db.get(RangeRequest, ident)
            if row is None or row.status != 'accepted':
                return
            row.status = 'used'
            db.add(row)
            db.commit()
            db.refresh(row)
            item = view(row)
        await self.announce(room, item)

    # Demandes d'exception (MD-12 à MD-14) --------------------------------------------------------------------

    async def ask(self, actor, session_id, command, rid):
        from rpg_table.realtime import Room
        from rpg_table.rules import now
        room = self.rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            context, current, visible = await self.sight(actor, session_id, rid)
            self.rooms.store.assert_running(session_id)
            with Session(self.rooms.store.engine) as db:
                old = db.exec(select(RangeRequest).where(RangeRequest.session_id == session_id,
                    RangeRequest.actor_sub == actor['sub'], RangeRequest.operation_id == str(command.operation_id))).first()
                if old is not None:
                    return view(old)
            if not current.get('range_requests', True):
                raise TableError(409, code='range_requests_disabled')
            await self.own(actor, session_id, context, current, command.user, rid)
            tokens = {t['id']: t for t in current['tokens']}
            if command.target not in tokens or (visible is not None and command.target not in visible) or command.target == command.user:
                raise TableError(404)
            result = await self.bands(actor, session_id, context, current, visible, command.user, command.source, command.lang, rid,
                                      targets=[command.target])
            band = result['targets'][0] if result['targets'] else band_view(command.target, None)
            with self.rooms.store.lock, Session(self.rooms.store.engine) as db:
                self.rooms.store.transaction(db)
                count = db.exec(select(func.count()).select_from(RangeRequest).where(RangeRequest.session_id == session_id)).one()
                row = RangeRequest(id=str(uuid4()), session_id=session_id, seq=count + 1, actor_sub=actor['sub'],
                    operation_id=str(command.operation_id), user=command.user, target=command.target,
                    source=command.source.model_dump(exclude_none=True), label=command.label, lang=command.lang,
                    range=band | {'approximate': result['approximate']}, created_at=now())
                db.add(row)
                db.commit()
                db.refresh(row)
                item = view(row)
                text = ask_text(row, tokens[command.user], tokens[command.target], command.lang)
            await self.announce(room, item)
        if context['gm_type'] == 'ai':
            await self.ai_turn(actor, session_id, command, item, tokens[command.user], text, rid)
        return item

    async def ai_turn(self, actor, session_id, command, item, user, text, rid):
        """MD-14 : le MJ IA reçoit un tour pour trancher ; une file pleine ou un MJ IA absent laisse la demande en attente
        (il la retrouve avec `list_range_requests`)."""
        from rpg_table.actions import RangeRequestTurn
        agents = getattr(self.rooms, 'agents', None)
        if agents is None or self.rooms.store.ai_control(session_id).get('driver') == 'claude':
            return
        words = {'fr': " Accordez-la si une capacité ou la situation le justifie selon les règles, sinon refusez en expliquant pourquoi.",
                 'en': " Grant it if an ability or the situation justifies it under the rules, otherwise refuse and explain why."}
        turn = RangeRequestTurn(operation_id=uuid5(command.operation_id, 'range-request-turn'),
            text=(text + words[command.lang])[:2000], character_ref=user['source_ref'], lang=command.lang,
            range_request_id=item['id'])
        try:
            # Le texte nomme la cible et sa distance : le tour reste au MJ (jamais `action.queued` public, MD-12).
            await agents.enqueue(actor, session_id, turn, rid, visibility='gm')
        except Exception:  # noqa: BLE001 - la demande est enregistrée : jamais d'échec côté joueur
            pass

    async def decide(self, actor, session_id, ident, command, rid):
        from rpg_table.realtime import Room
        from rpg_table.rules import now
        from rpg_table.store import JournalDelivery
        room = self.rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True)
            ai = actor.get('token_use') == 'service'
            if (context['gm_type'] == 'ai' and not ai
                    and self.rooms.store.ai_control(session_id).get('controller') != 'human'):
                raise TableError(409, code='ai_gm_decides')  # MD-14 : le MJ IA tranche, sauf si l'hôte a repris la main
            current = self.rooms.store.snapshot(session_id, context['campaign_ref'], role='gm')
            tokens = {t['id']: t for t in current['tokens']}
            with self.rooms.store.lock, Session(self.rooms.store.engine) as db:
                self.rooms.store.transaction(db)
                row = db.get(RangeRequest, ident)
                if row is None or row.session_id != session_id:
                    raise TableError(404)
                if row.status != 'pending':
                    if row.decision_operation_id == str(command.operation_id):
                        return view(row)
                    raise TableError(409)
                row.status = 'accepted' if command.accepted else 'refused'
                row.decided_by, row.reason = 'ai' if ai else 'gm', command.reason
                row.decided_at, row.decision_operation_id = now(), str(command.operation_id)
                db.add(row)
                if command.accepted:
                    # MD-13 : l'exception est notée dans le journal de la partie (un message : le hub n'a pas d'autre type
                    # pour une décision du MJ ; `data.kind` la distingue).
                    event = str(uuid4())
                    words = {'fr': 'Exception de portée accordée par le MJ', 'en': 'Range exception granted by the GM'}
                    user, target = tokens.get(row.user, {}), tokens.get(row.target, {})
                    said = ask_text(row, user, target, row.lang).split(':', 1)[-1].strip()
                    db.add(JournalDelivery(event_id=event, session_id=session_id, entry={'event_id': event, 'type': 'message',
                        'visibility': 'public', 'text': f"{words.get(row.lang, words['en'])} : {said}"
                        + (f" {command.reason}" if command.reason else ''),
                        'data': {'kind': 'range_exception', 'source_ref': 'table:table/' + session_id, 'range_request_id': 'range-request/' + row.id,
                                 'actor_sub': row.actor_sub, 'decided_by': row.decided_by, 'target': row.target,
                                 'range': deepcopy(row.range)}}))
                db.commit()
                db.refresh(row)
                item = view(row)
            await self.announce(room, item)
            return item

    async def list(self, actor, session_id, status, rid):
        """Toutes pour le MJ ; les siennes pour un joueur."""
        if actor.get('token_use') == 'tv':
            raise TableError(403)
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        with Session(self.rooms.store.engine) as db:
            statement = select(RangeRequest).where(RangeRequest.session_id == session_id)
            if context['role'] != 'gm':
                statement = statement.where(RangeRequest.actor_sub == actor['sub'])
            if status:
                statement = statement.where(RangeRequest.status == status)
            return [view(row) for row in db.exec(statement.order_by(RangeRequest.seq.desc()).limit(50)).all()]

    async def announce(self, room, item):
        """Au MJ et à l'auteur de la demande, jamais aux autres joueurs ni à la télé."""
        await self.rooms.broadcast(room, {'v': 1, 'type': 'range_request.updated', 'visibility': 'public', 'payload': item})
