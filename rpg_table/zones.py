"""Zones d'effet (CDC Zones d'effet, lots 0 à 3) : gabarit en direct, créatures touchées, correction du MJ.

- Pendant le glissement, la table relaie le gabarit et les flèches à toute la salle (`zone.preview`, WebSocket),
  sans rien enregistrer et sans appeler rpg-rules (ZE-4, ZE-5b).
- À l'arrêt du doigt, un seul appel à rpg-rules (`area_of_effect`) : portée, créatures touchées et cases, avec le
  seuil de couverture du système ou celui d'une règle maison de l'univers (ZE-6 à ZE-9).
- Le lanceur valide un gabarit à portée ; le MJ corrige la liste puis applique : l'effet est résolu par le moteur de
  règles (ZE-10, ZE-11). Si rpg-rules ne répond pas, le MJ choisit lui-même les créatures, sans bloquer le tour.

Rien d'un système de jeu n'est codé ici : formes, tailles, portées et seuil viennent de rpg-rules.
"""
from copy import deepcopy
import re
from time import monotonic
from typing import Literal
from uuid import UUID, uuid4, uuid5

import httpx
from pydantic import Field, StrictBool, StrictInt, model_validator
from sqlalchemy import Column, JSON, UniqueConstraint
from sqlmodel import Field as SQLField, SQLModel, Session, select

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

SLUG = r'[a-z0-9]+(?:[_-][a-z0-9]+)*'
TOKEN = r'^token/[0-9a-f-]{36}$'
GEOMETRIES = ('radius', 'cone', 'line', 'square_from_face', 'emanation')
HOUSE_RULES_TTL = 30
SPEC_TTL = 60
# Well above the rules round trips of one application (5 s HTTP timeout × at most MAX_STEPS + 1 calls in rules.py):
# a row still `applying` after this was interrupted, not slow, so applying it again cannot resolve the effect twice.
APPLYING_TIMEOUT = 120
# Seules les règles maison qui changent un paramètre des zones comptent pour `area_of_effect`.
ZONE_PARAMETERS = 'parameter/zones-'
# Formes génériques quand rpg-rules ne répond pas : le pavé reste utilisable et le MJ tranche (repli, jamais de blocage).
FALLBACK_SHAPES = {'radius': {'geometry': 'radius', 'width_ratio': 1, 'default_width_feet': None, 'label': 'Cercle'},
                   'cone': {'geometry': 'cone', 'width_ratio': 1, 'default_width_feet': None, 'label': 'Cône'},
                   'line': {'geometry': 'line', 'width_ratio': 1, 'default_width_feet': 5, 'label': 'Ligne'},
                   'square_from_face': {'geometry': 'square_from_face', 'width_ratio': 1, 'default_width_feet': None,
                                        'label': 'Carré'}}


def monotonic_wall():
    from time import time
    return time()


def now():
    from rpg_table.rules import now as utc
    return utc()


class Point(Strict):
    """Point du plateau en cases (la case (x, y) couvre [x, x+1] × [y, y+1])."""
    x: float = Field(ge=-1000, le=1000, allow_inf_nan=False)
    y: float = Field(ge=-1000, le=1000, allow_inf_nan=False)


class Template(Strict):
    """Gabarit posé : forme du système de règles, taille et placement (origine, direction)."""
    shape: str = Field(pattern=r'^' + SLUG + r'$', max_length=40)
    size_feet: float | None = Field(default=None, gt=0, le=10000, allow_inf_nan=False)
    width_feet: float | None = Field(default=None, gt=0, le=1000, allow_inf_nan=False)
    origin: Point | None = None
    direction: Point | None = None


class Drawn(Template):
    """Gabarit dessiné par la table pendant le glissement : la géométrie ne sert qu'à l'affichage."""
    geometry: Literal[GEOMETRIES] = 'radius'
    width_ratio: float = Field(default=1, gt=0, le=10, allow_inf_nan=False)


class Arrow(Strict):
    start: Point
    end: Point


class Preview(Strict):
    """`zone.preview` (WebSocket) : relayé tel quel à la salle, jamais enregistré ni envoyé à rpg-rules."""
    placement_id: UUID
    state: Literal['drag', 'idle', 'clear'] = 'drag'
    template: Drawn | None = None
    arrows: list[Arrow] = Field(default_factory=list, max_length=10)
    user: str | None = Field(default=None, pattern=TOKEN)
    label: str | None = Field(default=None, max_length=120, strict=True)


class TemplateQuery(Strict):
    """Gabarit d'un sort pour son lanceur : forme, taille et portée données par rpg-rules."""
    user: str = Field(pattern=TOKEN)
    spell: str = Field(pattern=r'^spell/' + SLUG + r'$', max_length=160)
    slot_level: StrictInt | None = Field(default=None, ge=0, le=20)
    lang: Literal['en', 'fr'] = 'en'


class Placement(Strict):
    """Gabarit à vérifier (arrêt du doigt) ou à valider : un sort de son lanceur, ou une forme libre du MJ."""
    placement_id: UUID
    user: str | None = Field(default=None, pattern=TOKEN)
    spell: str | None = Field(default=None, pattern=r'^spell/' + SLUG + r'$', max_length=160)
    slot_level: StrictInt | None = Field(default=None, ge=0, le=20)
    template: Template
    range_feet: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    label: str | None = Field(default=None, max_length=120, strict=True)
    lang: Literal['en', 'fr'] = 'en'

    @model_validator(mode='after')
    def caster(self):
        if self.spell and not self.user:
            raise ValueError('A spell needs its caster')
        return self


class Submit(Placement):
    operation_id: UUID


class Apply(Strict):
    """Liste confirmée par le MJ (ZE-10) : ajouts et retraits compris."""
    operation_id: UUID
    expected_version: StrictInt = Field(ge=1)
    targets: list[str] = Field(max_length=200)
    confirm_consumption: StrictBool = False
    lang: Literal['en', 'fr'] = 'en'

    @model_validator(mode='after')
    def tokens(self):
        if len(set(self.targets)) != len(self.targets) or any(not re.fullmatch(TOKEN[1:-1], t) for t in self.targets):
            raise ValueError('Invalid targets')
        return self


class Cancel(Strict):
    operation_id: UUID


class ZonePlacement(SQLModel, table=True):
    """Gabarit validé par son lanceur, en attente du MJ puis appliqué ou annulé (lot 3)."""
    __table_args__ = (UniqueConstraint('session_id', 'actor_sub', 'operation_id'),)
    id: str = SQLField(primary_key=True)
    session_id: str = SQLField(index=True)
    placement_id: str
    actor_sub: str
    operation_id: str
    status: str = 'pending'
    user: str | None = None
    spell: str | None = None
    slot_level: int | None = None
    label: str | None = None
    template: dict = SQLField(sa_column=Column(JSON, nullable=False))
    # Résultat de rpg-rules à la validation : portée, créatures touchées (toutes, et celles que voient les joueurs).
    check: dict = SQLField(sa_column=Column(JSON, nullable=False))
    targets: list | None = SQLField(default=None, sa_column=Column(JSON, nullable=True))
    outcome: str | None = None
    resolution_id: str | None = None
    decided_by: str | None = None
    created_at: str
    decided_at: str | None = None


def view(row, gm):
    """Vue d'un gabarit validé ; les joueurs ne voient que les créatures qu'ils voient sur la carte."""
    check = deepcopy(row.check)
    public = check.pop('touched_public', [])
    # A zone cast from a GM-only token never tells players or the TV where that token stands (origin, cells, id).
    secret = check.pop('secret_user', False)
    user, template = row.user, row.template
    if not gm:
        check['touched'] = public
        check['coverage'] = {k: v for k, v in check.get('coverage', {}).items() if k in public}
        for key in ('command_hash', 'apply_operation', 'cancel_operation', 'applying_since', 'applying_operation',
                    'applying_targets'):
            check.pop(key, None)
        if secret:
            user, check['cells'] = None, None
            template = {k: v for k, v in template.items() if k in ('shape', 'geometry', 'size_feet', 'width_feet')}
    targets = row.targets
    if not gm and targets is not None:
        targets = [t for t in targets if t in public or t in check.get('targets_public', [])]
    check.pop('targets_public', None)
    return {'id': 'zone/' + row.id, 'placement_id': row.placement_id, 'status': row.status, 'actor_sub': row.actor_sub,
            'user': user, 'spell': row.spell, 'slot_level': row.slot_level, 'label': row.label,
            'template': template, 'check': check, 'targets': targets, 'outcome': row.outcome,
            'resolution_id': row.resolution_id, 'decided_by': row.decided_by if gm else None,
            'created_at': row.created_at, 'decided_at': row.decided_at}


def public_tokens(state):
    from rpg_table.state import project_state
    return {t['id'] for t in project_state(state, 'player')['tokens']}


class Zones:
    """Autorité de la table pour les zones d'effet ; rpg-rules calcule, la table relaie et enregistre."""

    def __init__(self, rooms, resolver):
        self.rooms, self.resolver = rooms, resolver
        self.specs = {}
        self.house = {}
        self.shapes = {}
        self.authors = {}  # placement_id -> actor_sub of its first live frame

    @property
    def store(self):
        return self.rooms.store

    @property
    def gateway(self):
        return self.resolver.gateway

    # Gabarit en direct (ZE-4, ZE-5b) -------------------------------------------------------------------------

    async def preview(self, peer, actor, session_id, command):
        """Relais immédiat à la salle (télé, « Voir la carte », MJ) ; rien n'est vérifié par les règles ici."""
        if actor.get('token_use') == 'tv':
            raise TableError(403)
        from rpg_table.realtime import Room
        room = self.rooms.rooms.setdefault(session_id, Room())
        self.claim(session_id, command.placement_id, actor, peer.role == 'gm')
        payload = command.model_dump(mode='json', exclude_none=True) | {'actor_sub': actor['sub']}
        event = {'v': 1, 'type': 'zone.preview', 'transient': True, 'payload': payload}
        if peer.role == 'gm' and command.user:
            # A template drawn from a GM-only token (a breath from a hidden dragon) stays on GM screens: its origin
            # would show where the token stands. A player's own caster is always a public token (checked at check time).
            state = self.store.snapshot(session_id, peer.campaign, role='gm')
            if command.user not in public_tokens(state):
                event['visibility'] = 'gm'
        await self.rooms.broadcast(room, event)

    def claim(self, session_id, placement_id, actor, gm):
        """A player never moves, checks or clears someone else's live template (frames are keyed by placement)."""
        author = self.authors.setdefault((session_id, str(placement_id)), actor['sub'])
        if author != actor['sub'] and not gm:
            raise TableError(403)
        if len(self.authors) > 4096:
            self.authors.pop(next(iter(self.authors)))

    # Catalogue et gabarit d'un sort ------------------------------------------------------------------------

    async def authorize(self, actor, session_id, rid, user=None, *, gm_only=False):
        """Contexte, état complet et ensemble des jetons que voit l'appelant (None : le MJ voit tout)."""
        from rpg_table.auth import scope
        writer = bool(actor['campaigns']) and 'table:write' in actor['scope']
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='write' if writer else 'state', gm=gm_only)
        gm = context['role'] == 'gm'
        scope(actor, 'write' if gm else 'state')
        current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        visible = None
        if not gm:
            if user is not None:
                # Un joueur ne vise qu'avec un personnage à lui, et ne voit que ce que voient les joueurs.
                owners = await self.rooms.hub.owners(context, session_id, rid)
                mine = next((t for t in current['tokens'] if t['id'] == user), None)
                if (mine is None or mine['visibility'] != 'public' or not mine['source_ref'].startswith('characters:')
                        or owners.get(mine['source_ref']) != actor['sub']):
                    raise TableError(403)
            visible = public_tokens(current)
        elif user is not None and not any(t['id'] == user for t in current['tokens']):
            raise TableError(422)
        return context, current, gm, visible

    async def catalog(self, actor, session_id, rid, lang='en'):
        """Formes de zone du système (ZE-6) et grille de la carte."""
        context, current, _, _ = await self.authorize(actor, session_id, rid)
        shapes = await self.system(context['edition_id'], lang, rid)
        if shapes is None:
            return {'available': False, 'shapes': deepcopy(FALLBACK_SHAPES), 'grid': self.grid(current)}
        return {'available': True, **shapes, 'grid': self.grid(current)}

    async def system(self, edition, lang, rid):
        """Formes, seuil et paramètres réglables publiés par rpg-rules ; lus une fois par édition, None si indisponible."""
        key = (edition, lang)
        if key not in self.shapes:
            try:
                body = await self.gateway.call('GET', f'/api/v1/editions/{edition}/resolution', rid, params={'lang': lang})
                data = body.get('data') or {}
                zones = data.get('zones') or {}
                labels = data.get('labels') or {}
                shapes = {}
                for name, spec in sorted((zones.get('shapes') or {}).items()):
                    if re.fullmatch(SLUG, name) and isinstance(spec, dict) and spec.get('geometry') in GEOMETRIES:
                        shapes[name] = {'geometry': spec['geometry'], 'width_ratio': spec.get('width_ratio', 1),
                                        'default_width_feet': spec.get('default_width_feet'),
                                        'label': labels.get('shape:' + name) or labels.get(name) or name}
                self.shapes[key] = {'shapes': shapes, 'coverage_threshold': zones.get('coverage_threshold'),
                                    'parameters': data.get('house_rule_parameters') or {}}
            except (TableError, httpx.HTTPError, ValueError, TypeError, AttributeError, OSError) as error:
                if isinstance(error, TableError) and error.status == 401:
                    raise
                return None
        return deepcopy(self.shapes[key])

    @staticmethod
    def grid(state):
        game_map = state['map']
        return {'snap': game_map.get('grid', True), 'distance_per_cell': game_map['distance_per_cell'], 'unit': game_map['unit']}

    async def spell_template(self, actor, session_id, command, rid):
        """Forme, taille et portée d'un sort, lues par rpg-rules dans la recette (aperçu du lancement)."""
        context, current, _, _ = await self.authorize(actor, session_id, rid, command.user)
        return await self.spec(context, current, session_id, command.user, command.spell, command.slot_level, command.lang, rid)

    async def spec(self, context, current, session_id, user, spell, slot_level, lang, rid):
        key = (session_id, user, spell, slot_level, lang)
        cached = self.specs.get(key)
        if cached and monotonic() - cached[0] < SPEC_TTL:
            return deepcopy(cached[1])
        from rpg_table.state import State
        state = {k: v for k, v in current.items() if k in State.model_fields}
        rules_context, _ = await self.resolver.context(state, context, rid, lang, visible={user})
        action = {'kind': 'cast_spell', 'spell': spell, 'user': user, 'preview': True}
        if slot_level is not None:
            action['slot_level'] = slot_level
        data = await self.gateway.resolve(context['edition_id'], {'contract_version': '1', 'context': rules_context,
                                                                  'action': action}, lang, rid)
        effects = data.get('effects') or []
        preview = next((e for e in effects if e.get('brick') == 'spell.preview'), None)
        refusal = next((e for e in effects if e.get('brick') == 'spell.refusal'), None)
        if data['outcome'] != 'effects' or preview is None or refusal is not None:
            reason = (refusal or {}).get('reason') or (data.get('referral') or {}).get('reason') or 'unavailable'
            # Pas mis en cache : le sort peut redevenir disponible (emplacement récupéré, rpg-rules revenu).
            return {'spell': spell, 'available': False, 'reason': str(reason)[:100]}
        area = preview.get('area') if isinstance(preview.get('area'), dict) else None
        reach = preview.get('range') if isinstance(preview.get('range'), dict) else {}
        spec = {'spell': spell, 'available': True, 'status': preview.get('status'), 'slot_level': preview.get('slot_level'),
                'area': {k: area[k] for k in ('shape', 'size_feet', 'width_feet') if area.get(k) is not None} if area else None,
                'range': {'kind': reach.get('kind'), 'feet': reach.get('feet')} if reach else None,
                'range_feet': reach.get('feet') if reach.get('kind') == 'feet' else 0 if reach.get('kind') == 'self' else None}
        self.specs[key] = (monotonic(), spec)
        if len(self.specs) > 2048:
            self.specs.pop(next(iter(self.specs)))
        return deepcopy(spec)

    # Créatures touchées (ZE-6 à ZE-9) ---------------------------------------------------------------------

    async def house_rules(self, context, rid):
        """Règles maison validées de l'univers qui règlent les zones (seuil, ZE-7) ; [] si le codex ne répond pas."""
        universe = context.get('universe_ref') or ''
        if not re.fullmatch('codex:universe/' + SLUG, universe):
            return [], 'house_rules_unavailable'
        cached = self.house.get(universe)
        if cached and monotonic() - cached[0] < HOUSE_RULES_TTL:
            return deepcopy(cached[1]), None
        try:
            body = await self.rooms.sources.read('codex', f'/api/v1/universes/{universe.split("/")[-1]}/house-rules/context',
                                                 rid, params={'campaign_ref': context['campaign_ref']})
            rules = body.get('house_rules')
            if not isinstance(rules, list) or body.get('edition_id') not in (None, context['edition_id']):
                raise ValueError()
            rules = [r for r in rules if isinstance(r, dict) and str(r.get('target', '')).startswith(ZONE_PARAMETERS)][:20]
        except (TableError, ValueError, TypeError, AttributeError, KeyError) as error:
            if isinstance(error, TableError) and error.status == 401:
                raise
            return [], 'house_rules_unavailable'
        self.house[universe] = (monotonic(), rules)
        if len(self.house) > 256:
            self.house.pop(next(iter(self.house)))
        return deepcopy(rules), None

    async def evaluate(self, context, current, session_id, command, rid):
        """Un seul appel à rpg-rules : le gabarit, toutes les créatures et leurs positions."""
        from rpg_table.rules import context_of
        area = command.template.model_dump(mode='json', exclude_none=True)
        range_feet = command.range_feet
        spec = None
        if command.spell:
            spec = await self.spec(context, current, session_id, command.user, command.spell, command.slot_level, command.lang, rid)
            if not spec['available']:
                if spec.get('reason') != 'rules_unavailable':
                    raise TableError(422)
                # rpg-rules ne répond pas : le gabarit posé reste validable, non vérifié, et le MJ choisira les créatures.
                cached = (self.shapes.get((context['edition_id'], 'en')) or {}).get('shapes') or FALLBACK_SHAPES
                geometry = (cached.get(area['shape']) or {}).get('geometry')
                return self.unchecked(dict(area, geometry=geometry) if geometry else area, None, 'rules_unavailable',
                                      bool(command.user) and command.user not in public_tokens(current))
            if spec['area']:
                # Le sort fixe la forme et la taille ; le lanceur ne choisit que le point visé et l'orientation.
                area.update(spec['area'])
            range_feet = spec['range_feet']
        elif context['role'] != 'gm':
            range_feet = None  # un joueur ne fixe pas lui-même la portée d'une forme libre
        system = await self.system(context['edition_id'], 'en', rid)
        geometry = (((system or {}).get('shapes') or FALLBACK_SHAPES).get(area['shape']) or {}).get('geometry')
        if geometry == 'emanation':
            # Une émanation part de l'emprise de son lanceur, pas d'un point visé.
            area.pop('origin', None)
            area.pop('direction', None)
            if command.user:
                area['origin_creature'] = command.user
        # Toutes les créatures, cachées comprises (ZE-6) : le MJ doit voir un dragon caché dans la boule de feu d'un joueur.
        # Le joueur et la télé n'en reçoivent que `touched_public` (audience, view, project_zone_event).
        tokens = current['tokens']
        creatures = [{'id': t['id'], 'position': {'x': t['x'], 'y': t['y']}, 'size_cells': t.get('size', 1)} for t in tokens]
        if not creatures:
            creatures = [{'id': 'zone'}]
        rules_context = context_of(current, creatures, command.lang)
        house, note = await self.house_rules(context, rid)
        rules_context['house_rules'] = house
        action = {'kind': 'area_of_effect', 'area': area, 'include_cells': True}
        if command.label:
            action['label'] = command.label
        if command.user:
            action['user'] = command.user
        if range_feet is not None:
            action['range_feet'] = range_feet
        data = await self.gateway.resolve(context['edition_id'], {'contract_version': '1', 'context': rules_context,
                                                                  'action': action}, command.lang, rid)
        zone = next((e for e in data.get('effects') or [] if e.get('brick') == 'outcome.zone'), None)
        public = public_tokens(current)
        known = {t['id'] for t in tokens}
        template = dict(area, geometry=geometry) if geometry else dict(area)
        # A GM-only caster is never named to players and the TV, even by its opaque token id.
        secret = bool(command.user) and command.user not in public
        if data['outcome'] != 'effects' or zone is None:
            # rpg-rules indisponible ou requête refusée : le MJ choisira les créatures, le tour continue.
            reason = (data.get('referral') or {}).get('reason') or 'rules_unavailable'
            return self.unchecked(template, range_feet, reason, secret, note)
        touched = [t['creature'] for t in zone.get('touched') or [] if t.get('creature') in known]
        cells = zone.get('cells') if isinstance(zone.get('cells'), list) and len(zone['cells']) <= 2000 else None
        applied = [r.get('target') for r in (data.get('catalog') or {}).get('house_rules') or [] if isinstance(r, dict)]
        return {'status': 'checked', 'fallback': None, 'in_range': zone.get('in_range'), 'range_feet': zone.get('range_feet'),
                'touched': touched, 'touched_public': [t for t in touched if t in public],
                'coverage': {t['creature']: t.get('max_coverage') for t in zone.get('touched') or [] if t.get('creature') in known},
                'cells': cells, 'coverage_threshold': zone.get('coverage_threshold'), 'house_rules': applied,
                'template': template, 'secret_user': secret, 'notes': [note] if note else []}

    @staticmethod
    def unchecked(template, range_feet, reason, secret, note=None):
        return {'status': 'unchecked', 'fallback': str(reason)[:100], 'in_range': None, 'range_feet': range_feet,
                'touched': [], 'touched_public': [], 'coverage': {}, 'cells': None, 'coverage_threshold': None,
                'template': template, 'secret_user': secret, 'notes': [note] if note else []}

    async def check(self, actor, session_id, command, rid):
        """Arrêt du doigt (ZE-5b, 3 à 5) : portée et créatures touchées, montrées à toute la salle."""
        context, current, gm, _ = await self.authorize(actor, session_id, rid, command.user)
        self.claim(session_id, command.placement_id, actor, gm)
        result = await self.evaluate(context, current, session_id, command, rid)
        await self.announce(session_id, actor, command, result, 'checked')
        return self.audience(result, gm)

    @staticmethod
    def audience(result, gm):
        value = deepcopy(result)
        value.pop('secret_user', None)
        public = value.pop('touched_public', [])
        if not gm:
            value['touched'] = public
            value['coverage'] = {k: v for k, v in value['coverage'].items() if k in public}
        return value

    async def announce(self, session_id, actor, command, result, state):
        """Surbrillance en direct (ZE-8) : le MJ reçoit toute la liste, les joueurs et la télé ce qu'ils voient."""
        from rpg_table.realtime import Room
        room = self.rooms.rooms.setdefault(session_id, Room())
        payload = {'placement_id': str(command.placement_id), 'actor_sub': actor['sub'], 'state': state,
                   'user': command.user, 'spell': command.spell, 'label': command.label, 'template': result['template'],
                   'in_range': result['in_range'], 'fallback': result['fallback'], 'cells': result['cells'],
                   'touched': result['touched'], 'touched_public': result['touched_public']}
        event = {'v': 1, 'type': 'zone.preview', 'transient': True, 'payload': {k: v for k, v in payload.items() if v is not None}}
        if result.get('secret_user'):
            event['visibility'] = 'gm'  # cast from a GM-only token: GM screens only, until applied
        await self.rooms.broadcast(room, event)

    # Validation, correction et application (ZE-10, ZE-11) ---------------------------------------------------

    def row(self, db, session_id, ident):
        row = db.get(ZonePlacement, ident)
        if row is None or row.session_id != session_id:
            raise TableError(404)
        return row

    async def submit(self, actor, session_id, command, rid):
        """« Valider » : bloqué hors de portée (ZE-9) ; le gabarit attend ensuite la liste confirmée par le MJ."""
        from rpg_table.realtime import Room
        from rpg_table.rules import digest
        context, current, gm, _ = await self.authorize(actor, session_id, rid, command.user)
        self.claim(session_id, command.placement_id, actor, gm)
        self.store.assert_running(session_id)
        command_hash = digest(command.model_dump(mode='json'))
        with self.store.lock, Session(self.store.engine) as db:
            previous = db.exec(select(ZonePlacement).where(ZonePlacement.session_id == session_id,
                ZonePlacement.actor_sub == actor['sub'], ZonePlacement.operation_id == str(command.operation_id))).first()
            if previous is not None:
                if previous.check.get('command_hash') != command_hash:
                    raise TableError(409)
                return view(previous, gm)
        result = await self.evaluate(context, current, session_id, command, rid)
        # Hors de portée, ou gabarit que rpg-rules refuse : jamais validé. Seule l'absence des règles laisse le MJ trancher.
        if result['in_range'] is False or result['fallback'] not in (None, 'rules_unavailable'):
            raise TableError(422)
        room = self.rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                previous = db.exec(select(ZonePlacement).where(ZonePlacement.session_id == session_id,
                    ZonePlacement.actor_sub == actor['sub'], ZonePlacement.operation_id == str(command.operation_id))).first()
                if previous is not None:  # same operation validated meanwhile by a concurrent retry
                    if previous.check.get('command_hash') != command_hash:
                        raise TableError(409)
                    return view(previous, gm)
                twice = db.exec(select(ZonePlacement).where(ZonePlacement.session_id == session_id,
                    ZonePlacement.actor_sub == actor['sub'], ZonePlacement.placement_id == str(command.placement_id), ZonePlacement.status.in_(('pending', 'applying')))).first()
                if twice is not None:
                    raise TableError(409)  # this template already waits for the GM
                row = ZonePlacement(id=str(uuid4()), session_id=session_id, placement_id=str(command.placement_id),
                    actor_sub=actor['sub'], operation_id=str(command.operation_id), user=command.user, spell=command.spell,
                    slot_level=command.slot_level, label=command.label, template=result['template'],
                    check={k: v for k, v in result.items() if k != 'template'} | {'command_hash': command_hash},
                    created_at=now())
                db.add(row)
                db.commit()
                db.refresh(row)
                gm_view, public_view = view(row, True), view(row, False)
            await self.rooms.broadcast(room, {'v': 1, 'type': 'zone.pending', 'visibility': 'gm', 'payload': gm_view})
        await self.announce(session_id, actor, command, result, 'submitted')
        return gm_view if gm else public_view

    def placements(self, actor_sub, session_id, gm, status=None, limit=50, offset=0):
        with self.store.lock, Session(self.store.engine) as db:
            statement = select(ZonePlacement).where(ZonePlacement.session_id == session_id)
            if not gm:
                statement = statement.where(ZonePlacement.actor_sub == actor_sub)
            if status == 'pending':
                # An application in progress (or interrupted) stays in the GM's list.
                statement = statement.where(ZonePlacement.status.in_(('pending', 'applying')))
            elif status:
                statement = statement.where(ZonePlacement.status == status)
            rows = db.exec(statement.order_by(ZonePlacement.created_at.desc()).offset(offset).limit(limit)).all()
            return [view(row, gm) for row in rows]

    async def list(self, actor, session_id, rid, status=None, limit=50, offset=0):
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        self.store.snapshot(session_id, context['campaign_ref'])
        return self.placements(actor['sub'], session_id, context['role'] == 'gm', status, limit, offset)

    async def apply(self, actor, session_id, ident, command, rid):
        """Le MJ applique la liste qu'il a confirmée : seules ces créatures subissent l'effet du sort."""
        from rpg_table.realtime import Room
        from rpg_table.rules import RulesCommand
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True)
        self.store.assert_running(session_id)
        current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        known = {t['id'] for t in current['tokens']}
        if not set(command.targets) <= known:
            raise TableError(422)
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = self.row(db, session_id, ident)
            if row.status == 'applied' and row.check.get('apply_operation') == str(command.operation_id):
                return view(row, True)
            if row.status != 'pending' and not self.stale(row):
                raise TableError(409)
            # An earlier application may have been resolved by the rules, then interrupted before the row was updated
            # (restart): it is finished from that stored resolution, with its targets, never resolved a second time.
            done = self.resolved(db, session_id, row.check.get('applying_operation'))
            targets = row.check.get('applying_targets', list(command.targets)) if done else list(command.targets)
            row.status = 'applying'
            row.check = dict(row.check, applying_since=monotonic_wall())
            if not done:
                row.check = dict(row.check, applying_operation=str(command.operation_id), applying_targets=targets)
            db.add(row)
            db.commit()
            spell, user, slot_level, label = row.spell, row.user, row.slot_level, row.label
        result = done
        try:
            if spell and not done:
                action = {'kind': 'cast_spell', 'spell': spell, 'user': user, 'targets': targets,
                          'confirm_consumption': command.confirm_consumption}
                if slot_level is not None:
                    action['slot_level'] = slot_level
                if label:
                    action['label'] = label
                rules = RulesCommand(operation_id=uuid5(command.operation_id, 'zone'), expected_version=command.expected_version,
                                     action=action, lang=command.lang)
                result = await self.resolver.resolve(actor, session_id, rules, rid)
        except BaseException:
            self.reset(session_id, ident)
            raise
        bricks = {e.get('brick') for e in ((result or {}).get('rules') or {}).get('effects') or []}
        if result is not None and bricks & {'spell.confirmation', 'spell.refusal'}:
            # Composante consommée à confirmer, ou sort refusé : le gabarit reste en attente du MJ.
            self.reset(session_id, ident)
            return {'status': 'pending', 'needs': 'confirmation' if 'spell.confirmation' in bricks else 'refusal',
                    'rules': result['rules']}
        room = self.rooms.rooms.setdefault(session_id, Room())
        public = public_tokens(self.store.snapshot(session_id, context['campaign_ref'], role='gm'))
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = self.row(db, session_id, ident)
            row.status, row.targets, row.decided_by, row.decided_at = 'applied', targets, actor['sub'], now()
            row.outcome = result['outcome'] if result else 'manual'
            row.resolution_id = result.get('resolution_id') if result else None
            row.check = dict(row.check, apply_operation=str(command.operation_id),
                             targets_public=[t for t in targets if t in public])
            db.add(row)
            db.commit()
            db.refresh(row)
            gm_view, public_view = view(row, True), view(row, False)
        await self.rooms.broadcast(room, {'v': 1, 'type': 'zone.pending', 'visibility': 'gm', 'payload': gm_view})
        await self.rooms.broadcast(room, {'v': 1, 'type': 'zone.applied', 'visibility': 'public', 'payload': public_view,
                                          'gm_payload': gm_view})
        await self.clear(room, actor, row.placement_id)
        return gm_view | ({'rules': result['rules'], 'applied': result['applied']} if result else {})

    @staticmethod
    def resolved(db, session_id, operation):
        """The stored rules resolution of an earlier attempt that took effect (not one asking to confirm), or None."""
        from rpg_table.rules import RulesResolution
        if not operation:
            return None
        stored = db.exec(select(RulesResolution).where(RulesResolution.session_id == session_id,
            RulesResolution.operation_id == str(uuid5(UUID(operation), 'zone')))).first()
        result = deepcopy(stored.result) if stored else None
        bricks = {e.get('brick') for e in ((result or {}).get('rules') or {}).get('effects') or []}
        return None if result is None or bricks & {'spell.confirmation', 'spell.refusal'} else result

    @staticmethod
    def stale(row):
        """An application interrupted by a restart (still `applying` long after) may be applied again by the GM."""
        return row.status == 'applying' and monotonic_wall() - row.check.get('applying_since', 0) > APPLYING_TIMEOUT

    def reset(self, session_id, ident):
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = self.row(db, session_id, ident)
            if row.status == 'applying':
                row.status = 'pending'
                db.add(row)
                db.commit()

    async def cancel(self, actor, session_id, ident, command, rid):
        """Le lanceur ou le MJ retire un gabarit en attente ; rien n'est appliqué."""
        from rpg_table.realtime import Room
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='state')
        gm = context['role'] == 'gm'
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = self.row(db, session_id, ident)
            if not gm and row.actor_sub != actor['sub']:
                raise TableError(404)
            if row.status == 'cancelled' and row.check.get('cancel_operation') == str(command.operation_id):
                return view(row, gm)
            if row.status != 'pending' and not self.stale(row):
                raise TableError(409)
            row.status, row.decided_by, row.decided_at = 'cancelled', actor['sub'], now()
            row.check = dict(row.check, cancel_operation=str(command.operation_id))
            db.add(row)
            db.commit()
            db.refresh(row)
            gm_view = view(row, True)
            result = view(row, gm)
        room = self.rooms.rooms.setdefault(session_id, Room())
        await self.rooms.broadcast(room, {'v': 1, 'type': 'zone.pending', 'visibility': 'gm', 'payload': gm_view})
        await self.clear(room, actor, row.placement_id)
        return result

    async def clear(self, room, actor, placement_id):
        await self.rooms.broadcast(room, {'v': 1, 'type': 'zone.preview', 'transient': True,
                                          'payload': {'placement_id': placement_id, 'state': 'clear', 'actor_sub': actor['sub']}})


def project_zone_event(event, role):
    """Projection des événements de zone : les joueurs et la télé ne reçoivent que les créatures qu'ils voient."""
    payload = event['payload']
    if event['type'] == 'zone.preview':
        public = payload.pop('touched_public', None)
        if role != 'gm' and public is not None:
            payload['touched'] = public
    elif event['type'] == 'zone.applied':
        gm_payload = event.pop('gm_payload', None)
        if role == 'gm' and gm_payload is not None:
            event['payload'] = gm_payload
    event.pop('transient', None)
    return event
