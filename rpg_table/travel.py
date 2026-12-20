"""Carte du monde, lot 2 (CDC « Carte du monde et voyages », MO-6 à MO-8) : position du groupe, trajet passé, itinéraire
proposé puis validé par le MJ, durée selon les règles et horloge avancée jour par jour.

- Le voyage appartient à la campagne, pas à la séance : la position et le trajet passé se retrouvent à la séance suivante
  (table `TravelRecord`, comme les portes et l'exploration de `vision_store`). Coordonnées en fractions de l'image de la
  carte du codex (`map/<slug>`), comme ses lieux.
- MO-7 : un joueur ou le MJ propose un itinéraire (points cliqués, ou un lieu d'arrivée `to_place`) ; seul le MJ le valide
  (le MJ IA reçoit un tour `travel_route` et tranche par l'outil MCP `decide_route`). Un joueur ne vise qu'une carte et un
  lieu de sa projection (`projection=players`) : un lieu secret n'existe pas pour lui (404), rien ne le distingue d'un
  lieu inconnu. Un itinéraire du MJ reste au MJ tant qu'il n'est pas validé.
- MO-8 : la distance vient de l'échelle de la carte (largeur de l'image en miles, réglée par le MJ pour la campagne), ou
  est donnée avec l'itinéraire ; rpg-rules l'estime (`estimate_duration`, rythme, terrain, bonne route, monture : paquet
  1.12.0). Chaque « jour suivant » avance l'horloge de la table d'une journée (la dernière : le reste du trajet) et
  l'épingle d'autant le long de l'itinéraire ; le trajet passé s'allonge (pointillés).

Lot 3 (MO-10, MO-11) : rencontres en route.
- Le MJ (humain depuis son panneau, ou IA par MCP) **arrête** le voyage à un moment de la journée en cours (`halt`, `at` :
  fraction de la journée) : l'horloge avance jusqu'à l'heure de la rencontre, l'épingle jusqu'à sa position, la scène
  commence. La rencontre vient d'un tirage du MJ dans une table aléatoire (`draw_id`), du scénario, ou du MJ lui-même.
- Une rencontre **prévue par le scénario** est posée sur un tronçon (`plan` : jour et moment) ; le jour venu, `advance`
  s'arrête à son heure au lieu de finir la journée.
- `resume` : le voyage reprend ; le jour suivant ne compte que le reste de la journée entamée, l'horloge totale reste
  celle du trajet.
- Ce qui a été tiré ou prévu (`encounter`, `planned`) reste au MJ : joueurs et télé ne voient que l'arrêt, et la phrase
  que le MJ choisit de dire (`reason`).
"""
import asyncio
import math
from typing import Annotated, Literal, Union
from uuid import UUID, uuid4, uuid5

from pydantic import Field, StrictBool, StrictInt
from sqlalchemy import Column, JSON
from sqlmodel import Field as SQLField, Session, SQLModel

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

DAY = 86400
MAP = r'^map/[a-z0-9]+(?:[_-][a-z0-9]+)*$'
PLACE = r'^location/[a-z0-9]+(?:[_-][a-z0-9]+)*$'
ROUTE = r'^route/[0-9a-f-]{36}$'
TRAIL = 500  # points gardés du trajet passé (les plus anciens tombent)
POINTS = 30
SHOWN = ('known', 'visited', 'heard')
PLANNED = 20  # rencontres prévues par itinéraire
GM_ONLY = ('author_sub', 'encounter', 'planned')
DRAW = r'^draw/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
Moment = Annotated[float, Field(gt=0, lt=1, strict=False, allow_inf_nan=False)]
ESTIMATE = ('days', 'seconds', 'elapsed_seconds', 'pace', 'requested_pace', 'max_pace', 'terrain', 'road', 'mounted',
            'miles_per_day', 'day_seconds', 'last_day_miles', 'last_day_seconds', 'rules')
PACE_FR = {'slow': 'lent', 'normal': 'normal', 'fast': 'rapide'}
Fraction = Annotated[float, Field(ge=0, le=1, strict=False, allow_inf_nan=False)]


class Point(Strict):
    x: Fraction
    y: Fraction


class TravelPlace(Strict):
    """Le MJ pose l'épingle du groupe (début de campagne, téléportation) ; le trajet passé repart de là."""
    action: Literal['place']
    operation_id: UUID
    map_id: str = Field(pattern=MAP, max_length=120)
    x: Fraction
    y: Fraction


class TravelScale(Strict):
    """Échelle d'une carte pour la campagne : largeur de l'image en miles (null : la retirer)."""
    action: Literal['scale']
    operation_id: UUID
    map_id: str = Field(pattern=MAP, max_length=120)
    miles_across: float | None = Field(default=None, gt=0, le=100000, strict=False, allow_inf_nan=False)


class TravelPropose(Strict):
    action: Literal['propose']
    operation_id: UUID
    map_id: str = Field(pattern=MAP, max_length=120)
    waypoints: list[Point] = Field(default_factory=list, max_length=POINTS)
    to_place: str | None = Field(default=None, pattern=PLACE, max_length=200)
    pace: Literal['slow', 'normal', 'fast'] = 'normal'
    terrain: str | None = Field(default=None, pattern=r'^[a-z]{1,30}$')
    road: StrictBool = False
    mounted: StrictBool = False
    distance_miles: float | None = Field(default=None, gt=0, le=100000, strict=False, allow_inf_nan=False)
    lang: Literal['en', 'fr'] = 'en'


class TravelDecide(Strict):
    """`validate` / `refuse` un itinéraire proposé (`withdraw` : son auteur le retire, joueur compris) ; `stop` arrête un voyage en cours là où est le groupe. `days` : durée
    décidée par le MJ quand les règles ne l'estiment pas (voie d'eau, moteur indisponible)."""
    action: Literal['validate', 'refuse', 'stop', 'withdraw']
    operation_id: UUID
    route_id: str = Field(pattern=ROUTE)
    days: StrictInt | None = Field(default=None, ge=1, le=365)
    reason: str | None = Field(default=None, min_length=1, max_length=500)


class TravelAdvance(Strict):
    """Jour suivant : l'horloge avance d'une journée de voyage, l'épingle d'autant."""
    action: Literal['advance']
    operation_id: UUID
    route_id: str = Field(pattern=ROUTE)
    lang: Literal['en', 'fr'] = 'en'


class TravelHalt(Strict):
    """Rencontre en route : le voyage s'arrête à `at` (fraction de la journée en cours). `reason` est dit aux joueurs ;
    `label`, `ref` et le tirage `draw_id` restent au MJ."""
    action: Literal['halt']
    operation_id: UUID
    route_id: str = Field(pattern=ROUTE)
    at: Moment
    reason: str | None = Field(default=None, min_length=1, max_length=500)
    label: str | None = Field(default=None, min_length=1, max_length=300)
    ref: str | None = Field(default=None, min_length=1, max_length=200)
    draw_id: str | None = Field(default=None, pattern=DRAW)
    lang: Literal['en', 'fr'] = 'en'


class TravelResume(Strict):
    action: Literal['resume']
    operation_id: UUID
    route_id: str = Field(pattern=ROUTE)


class TravelPlan(Strict):
    """Rencontre prévue par le scénario sur un tronçon : le jour `day` du voyage, au moment `at` de la journée."""
    action: Literal['plan']
    operation_id: UUID
    route_id: str = Field(pattern=ROUTE)
    day: StrictInt = Field(ge=1, le=365)
    at: Moment
    label: str = Field(min_length=1, max_length=300)
    ref: str | None = Field(default=None, min_length=1, max_length=200)


TravelCommand = Annotated[Union[TravelPlace, TravelScale, TravelPropose, TravelDecide, TravelAdvance, TravelHalt,
                                TravelResume, TravelPlan],
                          Field(discriminator='action')]


class TravelRecord(SQLModel, table=True):
    """Voyage d'une campagne (CDC §9) : carte, position, trajet passé, échelles, itinéraire et progression."""
    campaign_ref: str = SQLField(primary_key=True)
    data: dict = SQLField(sa_column=Column(JSON, nullable=False))
    revision: int = 0


class TravelOperation(SQLModel, table=True):
    campaign_ref: str = SQLField(primary_key=True)
    actor_sub: str = SQLField(primary_key=True)
    operation_id: str = SQLField(primary_key=True)
    command_hash: str
    response: dict = SQLField(sa_column=Column(JSON, nullable=False))


def empty():
    return {'map_id': None, 'position': None, 'trail': [], 'scales': {}, 'route': None, 'decision': None}


def view(data, revision, gm):
    """Le MJ voit tout ; joueurs et télé, sans l'itinéraire du MJ pas encore validé (il peut viser un lieu secret)."""
    result = {key: data.get(key) for key in empty()} | {'revision': revision}
    if gm:
        return result
    route = result['route']
    if route and route['status'] == 'proposed' and route['by'] != 'player':
        route = None
    result['route'] = route and {k: v for k, v in route.items() if k not in GM_ONLY}
    # Échelles des seules cartes où le groupe est ou va : l'id d'une carte cachée aux joueurs ne sort pas.
    shown = {result['map_id'], route['map_id'] if route else None}
    result['scales'] = {k: v for k, v in (result['scales'] or {}).items() if k in shown}
    return result


def scaled(points, ratio):
    """Points en unités de la largeur de l'image : x tel quel, y multiplié par hauteur / largeur."""
    return [(x, y * ratio) for x, y in points]


def length(points, ratio):
    pts = scaled(points, ratio)
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def walk(points, ratio, fraction):
    """Position à `fraction` de la longueur de l'itinéraire, et sommets dépassés depuis le départ."""
    pts = scaled(points, ratio)
    total = length(points, ratio)
    target, run = total * max(0.0, min(1.0, fraction)), 0.0
    passed = [points[0]]
    for (a, b), (pa, pb) in zip(zip(pts, pts[1:]), zip(points, points[1:])):
        step = math.dist(a, b)
        if run + step >= target and step > 0:
            t = (target - run) / step
            return [round(pa[0] + (pb[0] - pa[0]) * t, 6), round(pa[1] + (pb[1] - pa[1]) * t, 6)], passed
        run += step
        passed.append(pb)
    return list(points[-1]), passed


class Travel:
    def __init__(self, rooms):
        self.rooms = rooms
        self.locks = {}

    @property
    def store(self):
        return self.rooms.store

    def load(self, campaign):
        with Session(self.store.engine) as db:
            row = db.get(TravelRecord, campaign)
            return (empty() | row.data, row.revision) if row else (empty(), 0)

    async def get(self, actor, session_id, rid):
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        data, revision = self.load(context['campaign_ref'])
        return view(data, revision, context['role'] == 'gm' and actor.get('token_use') != 'tv')

    async def command(self, actor, session_id, command, rid):
        from rpg_table.realtime import Room
        from rpg_table.rules import digest
        if actor.get('token_use') == 'tv':
            raise TableError(403)
        gm_only = command.action not in ('propose', 'withdraw')
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='write' if gm_only else 'state', gm=gm_only)
        gm = context['role'] == 'gm'
        ai = actor.get('token_use') == 'service'
        if (command.action in ('validate', 'refuse') and context['gm_type'] == 'ai' and not ai
                and self.store.ai_control(session_id).get('controller') != 'human'):
            raise TableError(409, code='ai_gm_decides')  # le MJ IA tranche, sauf si l'hôte a repris la main
        campaign = context['campaign_ref']
        command_hash = digest(command.model_dump(mode='json') | {'kind': 'travel'})
        async with self.locks.setdefault(campaign, asyncio.Lock()):
            with Session(self.store.engine) as db:
                old = db.get(TravelOperation, (campaign, actor['sub'], str(command.operation_id)))
                if old is not None:
                    if old.command_hash != command_hash:
                        raise TableError(409)
                    return old.response
            data, revision = self.load(campaign)
            extra = {}
            if command.action in ('place', 'validate'):
                await self.shown(actor, session_id, context, command, data, rid)
            if command.action == 'place':
                data.update(map_id=command.map_id, position=[command.x, command.y], trail=[[command.x, command.y]])
            elif command.action == 'scale':
                scales = dict(data['scales'])
                if command.miles_across is None:
                    scales.pop(command.map_id, None)
                else:
                    scales[command.map_id] = command.miles_across
                data['scales'] = scales
            elif command.action == 'propose':
                data['route'] = await self.propose(actor, session_id, context, data, command, gm, ai, rid)
                data['decision'] = None
            elif command.action == 'advance':
                extra = await self.advance(actor, session_id, context, data, command, rid)
            elif command.action == 'halt':
                encounter = await self.encounter(session_id, command)
                extra = await self.halt(actor, session_id, context, data, command, command.at, encounter, rid)
                data['route']['halt_reason'] = command.reason
            elif command.action == 'resume':
                self.route(data, command.route_id, 'halted').update(status='validated', halt_reason=None, encounter=None)
            elif command.action == 'plan':
                self.plan(data, command)
            else:
                self.decide(data, command, actor['sub'])
            revision += 1
            response = view(data, revision, gm) | extra
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                row = db.get(TravelRecord, campaign) or TravelRecord(campaign_ref=campaign, data={})
                row.data, row.revision = data, revision
                db.add(row)
                db.add(TravelOperation(campaign_ref=campaign, actor_sub=actor['sub'], operation_id=str(command.operation_id),
                                       command_hash=command_hash, response=response))
                db.commit()
            room = self.rooms.rooms.setdefault(session_id, Room())
            await self.rooms.broadcast(room, {'v': 1, 'type': 'travel.updated', 'visibility': 'public',
                                              'payload': view(data, revision, False), 'gm_payload': view(data, revision, True)})
        if command.action == 'propose' and not gm and context['gm_type'] == 'ai':
            await self.ai_turn(actor, session_id, context, command, data['route'], rid)
        return response

    async def cards(self, actor, session_id, rid, lang):
        """Cartes de l'audience, telles que le codex les rend (projection des joueurs pour un joueur)."""
        from rpg_table.world_map import WorldMap
        return await WorldMap(self.rooms).cards(actor, session_id, rid, lang, 'default')

    async def shown(self, actor, session_id, context, command, data, rid):
        """Le groupe n'est jamais posé sur une carte que les joueurs ne voient pas : son id (`map/<slug>`) leur serait
        envoyé avec la position. Révéler d'abord la région, ou rester sur la carte parente."""
        from rpg_table.world_map import WorldMap
        route = data.get('route')
        target = command.map_id if command.action == 'place' else route['map_id'] if route and route['id'] == command.route_id else None
        if target is None:
            return
        cards = await WorldMap(self.rooms).cards(actor, session_id, rid, 'en', 'default', (context, True))
        if not any(card['id'] == target for card in cards):
            raise TableError(409, code='map_hidden_from_players')

    async def propose(self, actor, session_id, context, data, command, gm, ai, rid):
        route = data.get('route')
        if route and route['status'] in ('validated', 'halted'):
            raise TableError(409, code='travel_in_progress')
        if not gm and route and route['status'] == 'proposed':
            raise TableError(409, code='route_pending')  # le MJ tranche d'abord l'itinéraire en attente
        card = next((c for c in await self.cards(actor, session_id, rid, command.lang) if c['id'] == command.map_id), None)
        if card is None:
            raise TableError(404)
        points = [[p.x, p.y] for p in command.waypoints]
        if command.to_place is not None:
            place = next((p for p in card.get('places') or [] if p.get('location_id') == command.to_place
                          and (gm or p.get('state') in SHOWN)), None)
            if place is None or not all(isinstance(place.get(k), (int, float)) for k in ('x', 'y')):
                raise TableError(404, code='unknown_place')
            points.append([place['x'], place['y']])
        if data['position'] and data['map_id'] == command.map_id:
            points.insert(0, list(data['position']))
        if len(points) < 2:
            raise TableError(422, code='route_too_short')
        width, height = card.get('width'), card.get('height')
        ratio = height / width if isinstance(width, (int, float)) and isinstance(height, (int, float)) and width > 0 else 1
        miles = command.distance_miles
        if miles is None:
            scale = data['scales'].get(command.map_id)
            if not scale:
                raise TableError(422, code='distance_required')
            miles = round(length(points, ratio) * scale, 2)
            if miles <= 0:
                raise TableError(422, code='route_too_short')
        activity = {'type': 'travel', 'pace': command.pace, 'distance_miles': miles} \
            | ({'terrain': command.terrain} if command.terrain else {}) | ({'road': True} if command.road else {}) \
            | ({'mounted': True} if command.mounted else {})
        result = await self.rooms.resolver.gateway.resolve(context['edition_id'], {
            'context': {'phase': 'out_of_combat', 'creatures': [{'id': 'clock'}]},
            'action': {'kind': 'estimate_duration', 'activity': activity}}, command.lang, rid)
        brick = next((e for e in result.get('effects') or [] if e.get('brick') == 'time.estimate'), None)
        estimate = {k: brick[k] for k in ESTIMATE if k in brick} if result.get('outcome') == 'effects' and brick else None
        if estimate is not None and not (type(estimate.get('days')) is int and type(estimate.get('elapsed_seconds')) is int):
            estimate = None
        referral = None if estimate else ((result.get('referral') or {}).get('reason') or 'not_estimated')
        return {'id': 'route/' + str(uuid4()), 'status': 'proposed', 'by': 'ai' if ai else 'gm' if gm else 'player',
                'author_sub': actor['sub'], 'map_id': command.map_id, 'points': points, 'ratio': ratio,
                'pace': command.pace, 'terrain': command.terrain, 'road': command.road, 'mounted': command.mounted,
                'distance_miles': miles, 'estimate': estimate, 'referral': referral,
                # Moins d'un mile : 0 journée pour les règles, une étape (la dernière) pour la table.
                'days': max(1, estimate['days']) if estimate else None, 'day': 0, 'fraction': 0.0}

    def decide(self, data, command, sub):
        route = data.get('route')
        if not route or route['id'] != command.route_id or command.action == 'withdraw' and route.get('author_sub') != sub:
            raise TableError(404)
        wanted = ('validated', 'halted') if command.action == 'stop' else ('proposed',)
        if route['status'] not in wanted:
            raise TableError(409, code='route_' + route['status'])
        if command.action == 'validate':
            days = command.days or route['days']
            if not days:
                raise TableError(422, code='days_required')
            route.update(status='validated', days=days, reason=command.reason)
            data['decision'] = None
            if data['map_id'] != route['map_id'] or not data['position']:
                data.update(map_id=route['map_id'], position=list(route['points'][0]), trail=[list(route['points'][0])])
        else:
            # Refusé, ou arrêté là où est le groupe (rencontre, changement d'avis) : la raison est montrée à tous.
            data['route'] = None
            # Montrée seulement pour un itinéraire que les joueurs ont vu : jamais pour un brouillon du MJ ni un retrait.
            seen = route['by'] == 'player' or route['status'] in ('validated', 'halted')
            data['decision'] = None if command.action == 'withdraw' or not seen else {'route_id': route['id'], 'status': 'refused' if command.action == 'refuse' else 'stopped',
                                                                                      'reason': command.reason}

    @staticmethod
    def route(data, route_id, *statuses):
        route = data.get('route')
        if not route or route['id'] != route_id:
            raise TableError(404)
        if route['status'] not in statuses:
            raise TableError(409, code='route_' + route['status'])
        return route

    @staticmethod
    def stage(route, day):
        """Journée `day` du voyage (1 = la première) : sa durée en secondes et la part de l'itinéraire faite à son soir."""
        days, estimate = route['days'], route['estimate']
        if day <= 0:
            return 0, 0.0
        last = day >= days
        estimated = estimate and days == max(1, estimate['days'])
        seconds = estimate['elapsed_seconds'] - (days - 1) * DAY if last and estimated else DAY  # dernière : le reste
        if last:
            fraction = 1.0
        elif estimated and estimate.get('miles_per_day'):
            fraction = min(1.0, day * estimate['miles_per_day'] / route['distance_miles'])
        else:
            fraction = day / days
        return seconds, fraction

    async def move(self, actor, session_id, context, data, route, seconds, fraction, operation, lang, rid):
        """L'horloge avance de `seconds`, l'épingle jusqu'à `fraction` de l'itinéraire ; le trajet passé s'allonge."""
        from rpg_table.rules import ClockCommand
        _, already = walk(route['points'], route['ratio'], route['fraction'])
        position, passed = walk(route['points'], route['ratio'], fraction)
        clock = None
        if seconds > 0:
            version = self.store.snapshot(session_id, context['campaign_ref'], role='gm')['version']
            clock = (await self.rooms.resolver.clock(actor, session_id, ClockCommand(
                operation_id=uuid5(operation, 'travel-clock'), expected_version=version, seconds=seconds, lang=lang), rid)).get('clock')
        trail = list(data['trail']) + [list(p) for p in passed[len(already):]] + [position]
        data.update(map_id=route['map_id'], position=position, trail=trail[-TRAIL:])
        route['fraction'] = fraction
        return {'clock': clock, 'seconds': seconds}

    async def advance(self, actor, session_id, context, data, command, rid):
        route = self.route(data, command.route_id, 'validated')
        day = route['day'] + 1
        at = route.get('at') or 0.0
        due = sorted((p for p in route.get('planned') or [] if p['day'] == day and p['at'] > at), key=lambda p: p['at'])
        if due:  # rencontre prévue sur ce tronçon : la journée s'arrête à son heure
            planned = due[0]
            route['planned'] = [p for p in route['planned'] if p is not planned]
            return await self.halt(actor, session_id, context, data, command, planned['at'],
                                   {'source': 'scenario'} | {k: planned[k] for k in ('label', 'ref') if planned.get(k)}, rid)
        seconds, fraction = self.stage(route, day)
        extra = await self.move(actor, session_id, context, data, route, seconds - (route.get('spent') or 0), fraction,
                                command.operation_id, command.lang, rid)
        route.update(day=day, spent=0, at=0.0, status='arrived' if day >= route['days'] else 'validated')
        return extra

    async def halt(self, actor, session_id, context, data, command, at, encounter, rid):
        """MO-11 : arrêt au moment `at` de la journée en cours ; l'horloge s'arrête à l'heure de la rencontre."""
        route = self.route(data, command.route_id, 'validated')
        day = route['day'] + 1
        if at <= (route.get('at') or 0.0):
            raise TableError(409, code='moment_passed')
        seconds, end = self.stage(route, day)
        _, begin = self.stage(route, day - 1)
        spent = round(seconds * at)
        extra = await self.move(actor, session_id, context, data, route, spent - (route.get('spent') or 0),
                                begin + (end - begin) * at, command.operation_id, getattr(command, 'lang', 'en'), rid)
        route.update(status='halted', spent=spent, at=at, encounter=encounter | {'day': day, 'at': at})
        # Une rencontre prévue plus tôt dans la journée et dépassée par un arrêt du MJ ne se déclenchera plus.
        route['planned'] = [p for p in route.get('planned') or [] if (p['day'], p['at']) > (day, at)]
        return extra

    async def encounter(self, session_id, command):
        """Ce que le MJ a tiré (table aléatoire de son panneau), prévu ou décidé : gardé au MJ avec l'arrêt."""
        if command.draw_id is None:
            found = {'source': 'gm'}
        else:
            tables = getattr(self.rooms, 'random_tables', None)
            draw = next((d for d in (tables.draws(session_id) if tables else []) if d['id'] == command.draw_id), None)
            if draw is None:
                raise TableError(404)
            found = {'source': 'table', 'label': str((draw.get('result') or {}).get('label') or draw.get('name') or '')[:300],
                     'draw_id': draw['id']}
        return found | {k: v for k, v in (('label', command.label), ('ref', command.ref)) if v is not None}

    def plan(self, data, command):
        route = self.route(data, command.route_id, 'proposed', 'validated')
        if not route['days']:
            raise TableError(422, code='days_required')  # bateau : la durée vient de la validation
        if command.day > route['days']:
            raise TableError(422, code='day_after_arrival')
        if command.day <= route['day'] or command.day == route['day'] + 1 and command.at <= (route.get('at') or 0.0):
            raise TableError(409, code='moment_passed')
        planned = list(route.get('planned') or [])
        if len(planned) >= PLANNED:
            raise TableError(409, code='too_many_encounters')
        planned.append({'day': command.day, 'at': command.at, 'label': command.label}
                       | ({'ref': command.ref} if command.ref else {}))
        route['planned'] = sorted(planned, key=lambda p: (p['day'], p['at']))

    async def ai_turn(self, actor, session_id, context, command, route, rid):
        """MO-7 avec un MJ IA : il reçoit un tour pour valider ou refuser l'itinéraire du joueur (`decide_route`)."""
        from rpg_table.actions import TravelRouteTurn
        agents = getattr(self.rooms, 'agents', None)
        if agents is None or self.store.ai_control(session_id).get('driver') == 'claude':
            return
        estimate = route['estimate'] or {}
        words = {'fr': (f"Un joueur propose un itinéraire de {route['distance_miles']:g} miles au rythme {PACE_FR[route['pace']]}"
                        + (f", environ {estimate['days']} jour(s)" if estimate.get('days') else '')
                        + ". " + ("Les règles n'en donnent pas la durée : si vous le validez, donnez days. " if route['referral'] else '')
                        + "Validez-le avec decide_route s'il convient à l'histoire, sinon refusez en expliquant pourquoi."),
                 'en': (f"A player proposes a {route['distance_miles']:g}-mile route at a {route['pace']} pace"
                        + (f", about {estimate['days']} day(s)" if estimate.get('days') else '')
                        + ". " + ("The rules give no duration: if you validate it, give days. " if route['referral'] else '')
                        + "Validate it with decide_route if it suits the story, otherwise refuse and explain why.")}
        character = next((p.get('character_ref') for p in context.get('participants') or []
                          if p.get('user_id') == actor['sub'] and isinstance(p.get('character_ref'), str)), None)
        if character is None:
            return
        turn = TravelRouteTurn(operation_id=uuid5(command.operation_id, 'travel-route-turn'),
                               text=words[command.lang], character_ref=character,
                               lang=command.lang, route_id=route['id'])
        try:
            await agents.enqueue(actor, session_id, turn, rid, visibility='gm')
        except Exception:  # noqa: BLE001 - l'itinéraire est enregistré : jamais d'échec côté joueur
            pass
