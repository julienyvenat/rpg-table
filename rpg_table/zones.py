"""Zones d'effet (CDC Zones d'effet, lots 0 à 5) : gabarit en direct, créatures touchées, correction du MJ, zones
durables et zones cachées.

- Pendant le glissement, la table relaie le gabarit et les flèches à toute la salle (`zone.preview`, WebSocket),
  sans rien enregistrer et sans appeler rpg-rules (ZE-4, ZE-5b).
- À l'arrêt du doigt, un seul appel à rpg-rules (`area_of_effect`) : portée, créatures touchées et cases, avec le
  seuil de couverture du système ou celui d'une règle maison de l'univers (ZE-6 à ZE-9).
- Le lanceur valide un gabarit à portée ; le MJ corrige la liste puis applique : l'effet est résolu par le moteur de
  règles (ZE-10, ZE-11). Si rpg-rules ne répond pas, le MJ choisit lui-même les créatures, sans bloquer le tour.
- Une zone durable reste active (ZE-12) : la table signale à rpg-rules qu'une créature y entre, y commence ou y finit
  son tour, ou que la zone se déplace sur elle (`zone_trigger`, ZE-13, ZE-15), et la retire quand la concentration est
  rompue ou la durée écoulée (ZE-14).
- Une zone cachée du MJ (piège) n'est envoyée qu'au MJ, par aucun canal, jusqu'à sa découverte ou sa révélation
  (ZE-16, ZE-17).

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
TRIGGERS = ('enter', 'turn_start', 'turn_end', 'moved_into')
ABILITIES = ('str', 'dex', 'con', 'int', 'wis', 'cha')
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
    # A hidden zone of the GM (trap): its frames reach GM screens only (ZE-16).
    hidden: StrictBool = False


class TemplateQuery(Strict):
    """Gabarit d'un sort pour son lanceur : forme, taille et portée données par rpg-rules."""
    user: str = Field(pattern=TOKEN)
    spell: str = Field(pattern=r'^spell/' + SLUG + r'$', max_length=160)
    slot_level: StrictInt | None = Field(default=None, ge=0, le=20)
    lang: Literal['en', 'fr'] = 'en'


class Save(Strict):
    ability: Literal[ABILITIES]
    dc: StrictInt = Field(ge=1, le=40)
    on_success: Literal['none', 'half'] = 'none'


class Damage(Strict):
    dice: str = Field(pattern=r'^[1-9][0-9]?d(?:4|6|8|10|12|20)$')
    bonus: StrictInt = Field(default=0, ge=-50, le=50)
    damage_type: str = Field(pattern=r'^' + SLUG + r'$', max_length=40)


class ZoneEffect(Strict):
    """Effet d'une zone du MJ sans sort (piège, zone durable libre), résolu par rpg-rules à chaque déclenchement :
    sauvegarde, puis dégâts ou état. Sans effet, le déclenchement est seulement signalé au MJ, qui tranche."""
    triggers: list[Literal['enter', 'turn_start', 'turn_end']] = Field(default_factory=lambda: ['enter'], min_length=1, max_length=3)
    save: Save | None = None
    damage: list[Damage] = Field(default_factory=list, max_length=4)
    condition: str | None = Field(default=None, pattern=r'^condition/' + SLUG + r'$', max_length=160)
    # A single-use trap stops acting after its first trigger (it stays on the map, discovered).
    single_use: StrictBool = True

    @model_validator(mode='after')
    def one_outcome(self):
        if self.damage and self.condition or len(set(self.triggers)) != len(self.triggers):
            raise ValueError('A zone effect deals damage or poses a condition, not both')
        return self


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
    # Zones of the GM only: hidden until discovered or revealed (ZE-16), and the effect of a zone without a spell.
    hidden: StrictBool = False
    effect: ZoneEffect | None = None

    @model_validator(mode='after')
    def caster(self):
        if self.spell and not self.user:
            raise ValueError('A spell needs its caster')
        if self.spell and self.effect:
            raise ValueError('A spell zone takes the effect of its recipe')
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


class MoveZone(Strict):
    """A lingering zone moved by its caster when the rules allow it (ZE-15): same shape, new origin or direction."""
    operation_id: UUID
    template: Template
    lang: Literal['en', 'fr'] = 'en'


class Reveal(Strict):
    """The GM shows a hidden zone: revealed at will, or discovered (successful Perception check, ZE-17)."""
    operation_id: UUID
    reason: Literal['revealed', 'discovered'] = 'revealed'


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
    # Zone durable ou cachée (lots 4 et 5) : visibilité, déclencheurs, fin, effet d'une zone du MJ, créatures déjà
    # frappées ce tour. Absent pour un gabarit instantané.
    durable: dict | None = SQLField(default=None, sa_column=Column(JSON, nullable=True))


# What players and the TV may know of a visible lingering zone; the effect of a trap (DC, damage) stays with the GM.
PUBLIC_DURABLE = ('visibility', 'triggers', 'once_per_turn', 'moves', 'concentration', 'expires_at', 'armed', 'revealed',
                  'end_reason')


def hidden(row):
    return (row.durable or {}).get('visibility') == 'hidden'


def view(row, gm):
    """Vue d'un gabarit validé ; les joueurs ne voient que les créatures qu'ils voient sur la carte.

    Une zone cachée n'a aucune vue pour les joueurs et la télé (None) : ni sa forme, ni sa position, ni son existence."""
    if not gm and hidden(row):
        return None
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
        if secret and row.status in ('active', 'ended'):
            # A lingering cloud is on the map for all to see (ZE-12): its cells, never the token it came from.
            user = None
            template = {k: v for k, v in template.items() if k != 'origin_creature'}
        elif secret:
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
            'created_at': row.created_at, 'decided_at': row.decided_at,
            'durable': (deepcopy(row.durable) if gm else {k: deepcopy(v) for k, v in row.durable.items() if k in PUBLIC_DURABLE})
            if row.durable else None}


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
        if actor.get('token_use') == 'tv' or command.hidden and peer.role != 'gm':
            raise TableError(403)
        from rpg_table.realtime import Room
        room = self.rooms.rooms.setdefault(session_id, Room())
        self.claim(session_id, command.placement_id, actor, peer.role == 'gm')
        payload = command.model_dump(mode='json', exclude_none=True, exclude={'hidden'}) | {'actor_sub': actor['sub']}
        event = {'v': 1, 'type': 'zone.preview', 'transient': True, 'payload': payload}
        if command.hidden or peer.role == 'gm' and self.secret_placement(session_id, command.placement_id):
            event['visibility'] = 'gm'  # a hidden zone being placed or moved: never on players' screens or the TV (ZE-16)
        elif peer.role == 'gm' and command.user:
            # A template drawn from a GM-only token (a breath from a hidden dragon) stays on GM screens: its origin
            # would show where the token stands. A player's own caster is always a public token (checked at check time).
            state = self.store.snapshot(session_id, peer.campaign, role='gm')
            if command.user not in public_tokens(state):
                event['visibility'] = 'gm'
        await self.rooms.broadcast(room, event)

    def secret_placement(self, session_id, placement_id):
        """A hidden zone moved on the pad keeps its placement id: its frames and checks stay with the GM."""
        with self.store.lock, Session(self.store.engine) as db:
            rows = db.exec(select(ZonePlacement).where(ZonePlacement.session_id == session_id,
                                                       ZonePlacement.placement_id == str(placement_id))).all()
            return any(hidden(row) for row in rows)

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
                                        'label': labels.get('shape/' + name) or labels.get('shape:' + name)
                                                 or labels.get(name) or name}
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

    async def house_rules(self, context, rid, prefix=ZONE_PARAMETERS):
        """Règles maison validées de l'univers qui règlent les zones (seuil, ZE-7), ou celles d'un autre paramètre
        (`prefix`, ex. coût du terrain difficile) ; [] si le codex ne répond pas."""
        universe = context.get('universe_ref') or ''
        if not re.fullmatch('codex:universe/' + SLUG, universe):
            return [], 'house_rules_unavailable'
        cached = self.house.get(universe)
        if cached and monotonic() - cached[0] < HOUSE_RULES_TTL:
            return deepcopy([r for r in cached[1] if str(r.get('target', '')).startswith(prefix)][:20]), None

        async def load():
            body = await self.rooms.sources.read('codex', f'/api/v1/universes/{universe.split("/")[-1]}/house-rules/context',
                                                 rid, params={'campaign_ref': context['campaign_ref']})
            rules = body.get('house_rules')
            if not isinstance(rules, list) or body.get('edition_id') not in (None, context['edition_id']):
                raise ValueError()
            rules = [r for r in rules if isinstance(r, dict) and str(r.get('target', '')).startswith('parameter/')][:100]
            self.house[universe] = (monotonic(), rules)
            if len(self.house) > 256:
                self.house.pop(next(iter(self.house)))
            return rules
        try:
            key = ('house_rules', context['campaign_ref'], universe, context['edition_id'])
            # Jamais plus de 2 s : une attaque l'attend. Sans réponse, le réglage standard et sa note, pas l'ancienne valeur.
            rules = await self.rooms.codex_reads.read(key, load, rid, stale=False)
        except (TableError, ValueError, TypeError, AttributeError, KeyError) as error:
            if isinstance(error, TableError) and error.status == 401:
                raise
            return [], 'house_rules_unavailable'
        return deepcopy([r for r in rules if str(r.get('target', '')).startswith(prefix)][:20]), None

    async def evaluate(self, context, current, session_id, command, rid, *, fixed=None):
        """Un seul appel à rpg-rules : le gabarit, toutes les créatures et leurs positions.

        `fixed` : portée d'une zone déjà lancée qu'on déplace (ZE-15) ; le sort n'est pas relancé, il peut ne plus rester
        d'emplacement à son lanceur."""
        from rpg_table.rules import context_of
        area = command.template.model_dump(mode='json', exclude_none=True)
        range_feet = command.range_feet
        spec = None
        if fixed is not None:
            range_feet = fixed.get('range_feet')
        elif command.spell:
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
        # HA-9: a creature in the air is touched by a sphere within its radius, not beyond; the rules need its altitude.
        creatures = [{'id': t['id'], 'position': {'x': t['x'], 'y': t['y']} | ({'altitude_m': t['altitude_m']} if t.get('altitude_m') else {}),
                      'size_cells': t.get('size', 1)} for t in tokens]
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
        if (command.hidden or command.effect) and not gm:
            raise TableError(403)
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
        if result.get('secret_user') or command.hidden or self.secret_placement(session_id, command.placement_id):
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
        if (command.hidden or command.effect) and not gm:
            raise TableError(403)  # only the GM hides a zone or sets the effect of a zone without a spell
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
                durable = None
                if command.effect:
                    # A zone of the GM without a spell (trap, lingering zone): armed at once, the GM placed it himself.
                    durable = {'visibility': 'hidden' if command.hidden else 'public', 'triggers': list(command.effect.triggers),
                               'once_per_turn': True, 'effect': command.effect.model_dump(mode='json', exclude_none=True),
                               'concentration': False, 'expires_at': None, 'armed': True, 'hits': {}}
                elif command.hidden:
                    durable = {'visibility': 'hidden'}
                row = ZonePlacement(id=str(uuid4()), session_id=session_id, placement_id=str(command.placement_id),
                    actor_sub=actor['sub'], operation_id=str(command.operation_id), user=command.user, spell=command.spell,
                    slot_level=command.slot_level, label=command.label, template=result['template'],
                    check={k: v for k, v in result.items() if k != 'template'} | {'command_hash': command_hash},
                    status='active' if command.effect else 'pending', durable=durable, created_at=now())
                if command.effect:
                    row.decided_by, row.decided_at, row.outcome = actor['sub'], row.created_at, 'manual'
                db.add(row)
                db.commit()
                db.refresh(row)
                gm_view, public_view = view(row, True), view(row, False)
            if command.effect:
                await self.publish(room, 'zone.active', row, gm_view, public_view)
            else:
                await self.rooms.broadcast(room, {'v': 1, 'type': 'zone.pending', 'visibility': 'gm', 'payload': gm_view})
        if command.effect:
            await self.clear(room, actor, row.placement_id, hidden(row))
        else:
            await self.announce(session_id, actor, command, result, 'submitted')
        return gm_view if gm else public_view

    async def publish(self, room, kind, row, gm_view, public_view):
        """A zone event for the whole room: GM screens only while the zone is hidden (ZE-16)."""
        if public_view is None:
            await self.rooms.broadcast(room, {'v': 1, 'type': kind, 'visibility': 'gm', 'payload': gm_view})
        else:
            await self.rooms.broadcast(room, {'v': 1, 'type': kind, 'visibility': 'public', 'payload': public_view,
                                              'gm_payload': gm_view})

    def placements(self, actor_sub, session_id, gm, status=None, limit=50, offset=0):
        with self.store.lock, Session(self.store.engine) as db:
            statement = select(ZonePlacement).where(ZonePlacement.session_id == session_id)
            if not gm and status not in ('active', 'ended'):
                # Pending templates are their author's; lingering zones are on the map for everyone (ZE-12).
                statement = statement.where(ZonePlacement.actor_sub == actor_sub)
            if status == 'pending':
                # An application in progress (or interrupted) stays in the GM's list.
                statement = statement.where(ZonePlacement.status.in_(('pending', 'applying')))
            elif status:
                statement = statement.where(ZonePlacement.status == status)
            if not gm:
                rows = [row for row in db.exec(statement.order_by(ZonePlacement.created_at.desc())).all() if not hidden(row)]
                return [view(row, gm) for row in rows[offset:offset + limit]]
            rows = db.exec(statement.order_by(ZonePlacement.created_at.desc()).offset(offset).limit(limit)).all()
            return [view(row, gm) for row in rows]

    async def list(self, actor, session_id, rid, status=None, limit=50, offset=0, view='default'):
        """`view=tv` : la télé, même ouverte avec le compte du MJ, ne reçoit que la vue publique (ZE-16)."""
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        self.store.snapshot(session_id, context['campaign_ref'])
        gm = context['role'] == 'gm' and view != 'tv'
        if view == 'tv' and status not in ('active', 'ended'):
            return []  # the TV shows the map, never anyone's pending templates
        return self.placements(actor['sub'], session_id, gm, status, limit, offset)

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
            spell, user, slot_level, label, secret = row.spell, row.user, row.slot_level, row.label, hidden(row)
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
                                     action=action, lang=command.lang, visibility='gm' if secret else 'public')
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
        after = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        public = public_tokens(after)
        cast = next((e for e in ((result or {}).get('rules') or {}).get('effects') or []
                     if e.get('brick') == 'spell.cast' and e.get('creature') == user and isinstance(e.get('lingering'), dict)), None)
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = self.row(db, session_id, ident)
            row.status, row.targets, row.decided_by, row.decided_at = 'applied', targets, actor['sub'], now()
            if cast is not None:
                # ZE-12: the zone stays on the map for the spell's duration; the creatures it just hit are not hit
                # again this turn by a zone that acts once per turn.
                row.status, row.durable = 'active', lingering_record(row, cast, after, targets)
            row.outcome = result['outcome'] if result else 'manual'
            row.resolution_id = result.get('resolution_id') if result else None
            row.check = dict(row.check, apply_operation=str(command.operation_id),
                             targets_public=[t for t in targets if t in public])
            db.add(row)
            db.commit()
            db.refresh(row)
            gm_view, public_view = view(row, True), view(row, False)
        await self.rooms.broadcast(room, {'v': 1, 'type': 'zone.pending', 'visibility': 'gm', 'payload': gm_view})
        await self.publish(room, 'zone.applied', row, gm_view, public_view)
        if row.status == 'active':
            await self.publish(room, 'zone.active', row, gm_view, public_view)
            if row.durable.get('concentration'):
                # One concentration at a time: the same spell cast again ends the zone of the first casting (ZE-14).
                for other in self.active_rows(session_id):
                    if other.id != row.id and other.user == row.user and (other.durable or {}).get('concentration'):
                        await self.finish(session_id, other.id, 'concentration')
        await self.clear(room, actor, row.placement_id, hidden(row))
        await self.sweep(session_id, context['campaign_ref'])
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
        await self.clear(room, actor, row.placement_id, hidden(row))
        return result

    # Zones durables et cachées (lots 4 et 5, ZE-12 à ZE-17) ---------------------------------------------------

    def active_rows(self, session_id):
        with self.store.lock, Session(self.store.engine) as db:
            return db.exec(select(ZonePlacement).where(ZonePlacement.session_id == session_id,
                                                       ZonePlacement.status == 'active')).all()

    async def sweep(self, session_id, campaign):
        """ZE-14: a lingering zone ends with its spell, when the caster's concentration is broken (or it concentrates on
        another spell) or when the game clock passes its duration. Called after every change of the rules state."""
        rows = self.active_rows(session_id)
        if not rows:
            return []
        state = self.store.snapshot(session_id, campaign, role='gm')
        tokens = {t['id']: t for t in state['tokens']}
        ending = []
        for row in rows:
            durable = row.durable or {}
            caster = tokens.get(row.user) if row.user else None
            if durable.get('concentration') and ((caster or {}).get('rules') or {}).get('concentrating_on') != row.spell:
                ending.append((row.id, 'concentration'))
            elif durable.get('expires_at') is not None and state['clock']['seconds'] >= durable['expires_at']:
                ending.append((row.id, 'duration'))
        return [await self.finish(session_id, ident, reason) for ident, reason in ending]

    async def finish(self, session_id, ident, reason, actor_sub=None, operation=None):
        from rpg_table.realtime import Room
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = self.row(db, session_id, ident)
            if row.status != 'active':
                return view(row, True)
            row.status = 'ended'
            row.durable = dict(row.durable or {}, end_reason=reason, ended_at=now(),
                               **({'end_operation': operation} if operation else {}))
            if actor_sub:
                row.decided_by = actor_sub
            db.add(row)
            db.commit()
            db.refresh(row)
            gm_view, public_view = view(row, True), view(row, False)
        await self.publish(self.rooms.rooms.setdefault(session_id, Room()), 'zone.ended', row, gm_view, public_view)
        return gm_view

    async def end(self, actor, session_id, ident, command, rid):
        """The GM, or the caster's player, ends a lingering zone by hand (spell dismissed, trap disarmed)."""
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='state')
        gm = context['role'] == 'gm'
        with self.store.lock, Session(self.store.engine) as db:
            row = self.row(db, session_id, ident)
            if not gm and (row.actor_sub != actor['sub'] or hidden(row)):
                raise TableError(404)
            if row.status == 'ended' and (row.durable or {}).get('end_operation') == str(command.operation_id):
                return view(row, gm)
            if row.status != 'active':
                raise TableError(409)
        result = await self.finish(session_id, ident, 'manual', actor['sub'], str(command.operation_id))
        return result if gm else view(self.get(session_id, ident), False)

    def get(self, session_id, ident):
        with self.store.lock, Session(self.store.engine) as db:
            return self.row(db, session_id, ident)

    async def reveal(self, actor, session_id, ident, command, rid):
        """ZE-17: the GM shows a hidden zone, revealed or discovered; from then on everyone sees it."""
        from rpg_table.realtime import Room
        await self.rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True, running=False)
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = self.row(db, session_id, ident)
            if not hidden(row):
                if ((row.durable or {}).get('revealed') or {}).get('operation') == str(command.operation_id):
                    return view(row, True)
                raise TableError(409)
            row.durable = dict(row.durable, visibility='revealed',
                               revealed={'reason': command.reason, 'at': now(), 'operation': str(command.operation_id)})
            db.add(row)
            db.commit()
            db.refresh(row)
            gm_view, public_view = view(row, True), view(row, False)
        await self.publish(self.rooms.rooms.setdefault(session_id, Room()), 'zone.revealed', row, gm_view, public_view)
        return gm_view

    async def move(self, actor, session_id, ident, command, rid):
        """ZE-15: the caster moves a lingering zone the rules let move, with the same range check as when placing it;
        a creature the zone moves onto is signalled to the rules (`moved_into`)."""
        from rpg_table.realtime import Room
        with self.store.lock, Session(self.store.engine) as db:
            row = self.row(db, session_id, ident)
            snapshot = deepcopy(row)
        context, current, gm, _ = await self.authorize(actor, session_id, rid)
        durable = snapshot.durable or {}
        if not gm and (snapshot.actor_sub != actor['sub'] or hidden(snapshot)):
            raise TableError(404)
        if durable.get('move_operation') == str(command.operation_id):
            return view(snapshot, gm)
        if snapshot.status != 'active' or not gm and not durable.get('moves'):
            raise TableError(409)  # only a zone the rules let move, unless the GM moves it
        self.store.assert_running(session_id)
        template = Template.model_validate({**{k: v for k, v in snapshot.template.items() if k in ('shape', 'size_feet', 'width_feet')},
                                            **command.template.model_dump(mode='json', exclude_none=True, include={'origin', 'direction'})})
        placement = Placement(placement_id=UUID(snapshot.placement_id), user=snapshot.user, spell=snapshot.spell,
                              slot_level=snapshot.slot_level, template=template, label=snapshot.label, lang=command.lang)
        result = await self.evaluate(context, current, session_id, placement, rid,
                                     fixed={'range_feet': snapshot.check.get('range_feet')})
        if result['in_range'] is False or result['fallback'] not in (None, 'rules_unavailable'):
            raise TableError(422)
        before = snapshot.check.get('cells')
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = self.row(db, session_id, ident)
            if row.status != 'active':
                raise TableError(409)
            row.template = result['template']
            row.check = dict(row.check, **{k: v for k, v in result.items() if k != 'template'})
            row.durable = dict(row.durable or {}, move_operation=str(command.operation_id))
            db.add(row)
            db.commit()
            db.refresh(row)
            gm_view, public_view = view(row, True), view(row, False)
        await self.publish(self.rooms.rooms.setdefault(session_id, Room()), 'zone.moved', row, gm_view, public_view)
        moved = [(row.id, t['id'], 'moved_into') for t in current['tokens']
                 if inside(t, result['cells']) and not inside(t, before)]
        await self.fire(actor, session_id, moved, str(command.operation_id), rid)
        return view(self.get(session_id, ident), gm)

    async def after_move(self, actor, session_id, before, token_id, operation, rid):
        """ZE-13: a creature moved into a lingering zone (or onto a trap)."""
        old = next((t for t in before['tokens'] if t['id'] == token_id), None)
        rows = self.active_rows(session_id)
        if old is None or not rows:
            return []
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read')
        token = next((t for t in self.store.snapshot(session_id, context['campaign_ref'], role='gm')['tokens'] if t['id'] == token_id), None)
        found = [(row.id, token_id, 'enter') for row in rows
                 if token and inside(token, row.check.get('cells')) and not inside(old, row.check.get('cells'))]
        return await self.fire(actor, session_id, found, operation, rid)

    async def after_turn(self, actor, session_id, before, operation, rid):
        """ZE-13: the creature whose turn ends, then the one whose turn starts, inside a lingering zone."""
        previous = (before or {}).get('combat')
        rows = self.active_rows(session_id)
        if not previous or not rows:
            return []
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read')
        state = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        combat = state.get('combat')
        if not combat:
            return []
        tokens = {t['id']: t for t in state['tokens']}
        found = []
        # A turn end counts in the turn that ends: « once per turn » must not spend the next creature's turn.
        for kind, creature, turn in (('turn_end', previous['active_token_id'], turn_key(before)),
                                     ('turn_start', combat['active_token_id'], turn_key(state))):
            for row in rows:
                if creature in tokens and inside(tokens[creature], row.check.get('cells')):
                    found.append((row.id, creature, kind, turn))
        return await self.fire(actor, session_id, found, operation, rid)

    async def fire(self, actor, session_id, found, operation, rid):
        """Resolve what each lingering zone does to a creature, by the rules (`zone_trigger`), with the table's dice.

        A zone of the GM without a spell resolves its own effect (save, damage or condition), or is only signalled
        to the GM. A hidden trap that goes off is discovered (ZE-17). Never blocks the move or the turn."""
        from rpg_table.realtime import Room
        from rpg_table.rules import RulesCommand, apply_response, sheet_brick, clean
        from rpg_table.state import State
        from rpg_table.battlemap import Versioned
        if not found:
            return []
        rooms, resolver = self.rooms, self.resolver
        room = rooms.rooms.setdefault(session_id, Room())
        writer = bool(actor['campaigns']) and 'table:write' in actor['scope']
        fired, events = [], []
        async with room.lock:
            context = await rooms.hub.authorize(actor, session_id, rid, permission='write' if writer else 'state')
            current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
            state = {k: deepcopy(v) for k, v in current.items() if k in State.model_fields}
            tokens = {t['id'] for t in state['tokens']}
            masked = {t['id'] for t in state['tokens'] if t['visibility'] == 'gm'}
            combat = state.get('combat')
            for ident, creature, kind, *at in found:
                turn = at[0] if at else turn_key(state)
                row = self.get(session_id, ident)
                durable = deepcopy(row.durable or {})
                if (row.status != 'active' or not durable.get('armed', True) or creature not in tokens
                        or kind not in durable.get('triggers', [])):
                    continue
                if durable.get('once_per_turn') and turn is not None and durable.get('hits', {}).get(creature) == turn:
                    continue
                # A hidden zone that acts on a visible creature is discovered at once (below): its effect is known.
                secret = creature in masked
                action = trigger_action(row, creature, kind)
                command = RulesCommand(operation_id=uuid5(UUID(operation), f'zone:{row.id}:{creature}:{kind}'),
                                       expected_version=current['version'], action=action or {'kind': 'zone_trigger'},
                                       visibility='gm' if secret else 'public')
                item = {'zone': 'zone/' + row.id, 'creature': creature, 'trigger': kind, 'outcome': 'manual', 'applied': []}
                if action is not None:
                    rules_context, sheets = await resolver.context(state, context, rid, 'en')
                    data, _, rolls, _ = await resolver.run(state, context, {'contract_version': '1', 'context': rules_context,
                        'action': action}, command, actor, session_id, rid, step_prefix=f'zone:{row.id}:{creature}:{kind}:',
                        visibility_of=lambda roll: 'gm' if secret or roll.get('creature') in masked else 'public')
                    events += rolls
                    header = next((e for e in data.get('effects') or [] if e.get('brick') == 'outcome.zone_trigger'), None)
                    if header is not None and header.get('triggered') is False:
                        continue  # the rules say this zone does nothing on that event
                    pose = {'visibility': 'hidden' if secret else 'known', 'posed_by': 'rules',
                            'round': combat['round'] if combat else None, 'clock': state['clock']['seconds']}
                    to_sheets, applied, unapplied = apply_response(state, data, sheets, pose)
                    for ref, effects in to_sheets.items():
                        try:
                            await resolver.gateway.sheet_effects(ref, [sheet_brick(e) for e in effects],
                                sheets[ref]['character_version'], str(uuid5(command.operation_id, 'sheet:' + ref)), False, rid)
                        except (TableError, httpx.HTTPError, OSError, ValueError, AttributeError):
                            unapplied += effects  # the sheet refused or is unreachable: the GM decides
                    result, referral = resolver.record(session_id, actor['sub'], str(command.operation_id), '',
                        {'outcome': data['outcome'], 'rules': data, 'applied': applied, 'unapplied': unapplied}, data, action)
                    item.update(outcome=data['outcome'], applied=applied[:20], resolution_id=result['resolution_id'],
                                unapplied=len(unapplied))
                    if referral:
                        events.append({'v': 1, 'type': 'rules.referral', 'visibility': 'gm', 'payload': referral})
                durable.setdefault('hits', {})[creature] = turn
                changed = {}
                if durable.get('effect') and durable['effect'].get('single_use', True):
                    durable['armed'] = False
                if durable.get('visibility') == 'hidden' and creature not in masked:
                    # A trap that goes off in front of the players is discovered (ZE-17).
                    durable.update(visibility='revealed', revealed={'reason': 'triggered', 'at': now()})
                    changed['revealed'] = True
                with self.store.lock, Session(self.store.engine) as db:
                    self.store.transaction(db)
                    stored = self.row(db, session_id, ident)
                    stored.durable = durable
                    db.add(stored)
                    db.commit()
                    db.refresh(stored)
                    gm_view, public_view = view(stored, True), view(stored, False)
                fired.append(item | {'hidden': secret, 'label': row.label or row.spell})
                if changed.get('revealed'):
                    events.append(('zone.revealed', stored, gm_view, public_view))
            state_event = None
            if state != {k: v for k, v in current.items() if k in State.model_fields}:
                owners = await rooms.hub.owners(context, session_id, rid)
                update = Versioned(operation_id=uuid5(UUID(operation), 'zones'), expected_version=current['version'])
                state_event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], update, owners,
                    action='zones.triggered', transform=lambda _: State.model_validate(clean(state)),
                    change={'type': 'zones.triggered', 'items': [{k: f[k] for k in ('zone', 'creature', 'trigger')}
                                                                 | ({'hidden': True} if f['hidden'] else {}) for f in fired][:50]})
                if not created:
                    state_event = None
            for event in events:
                if isinstance(event, tuple):
                    await self.publish(room, *event)
                else:
                    await rooms.broadcast(room, event)
            if state_event is not None:
                await rooms.broadcast(room, state_event)
            for item in fired:
                payload = {k: v for k, v in item.items() if k != 'hidden'}
                public = {**payload, 'applied': [a for a in payload['applied'] if a.get('creature') not in masked]}
                await rooms.broadcast(room, {'v': 1, 'type': 'zone.triggered', 'visibility': 'gm' if item['hidden'] else 'public',
                                             'payload': public, 'gm_payload': payload})
        if fired:
            await self.sweep(session_id, context['campaign_ref'])
        return fired

    async def clear(self, room, actor, placement_id, gm_only=False):
        event = {'v': 1, 'type': 'zone.preview', 'transient': True,
                 'payload': {'placement_id': placement_id, 'state': 'clear', 'actor_sub': actor['sub']}}
        await self.rooms.broadcast(room, event | ({'visibility': 'gm'} if gm_only else {}))


def turn_key(state):
    """The current turn (round and active creature) for zones that act once per turn; None outside combat."""
    combat = state.get('combat')
    return f"{combat['round']}:{combat['active_token_id']}" if combat else None


def inside(token, cells):
    """A creature is in a zone when one of the cells it occupies is one of the zone's cells (computed by the rules)."""
    if not token or not isinstance(cells, list):
        return False
    size = max(1, int(token.get('size') or 1))
    x, y = int(token['x'] // 1), int(token['y'] // 1)
    zone = {(c[0], c[1]) for c in cells if isinstance(c, (list, tuple)) and len(c) == 2}
    return any((x + i, y + j) in zone for i in range(size) for j in range(size))


def lingering_record(row, cast, state, targets):
    """What the table keeps of a lingering spell (`spell.cast`): triggers, once per turn, move, and its end."""
    lingering, duration = cast['lingering'], cast.get('duration') or {}
    seconds = duration.get('seconds')
    turn = turn_key(state)
    record = {'visibility': (row.durable or {}).get('visibility', 'public'),
              'triggers': [t for t in lingering.get('triggers') or [] if t in TRIGGERS],
              'once_per_turn': bool(lingering.get('once_per_turn')), 'concentration': bool(cast.get('concentration')),
              'expires_at': state['clock']['seconds'] + seconds if type(seconds) is int else None,
              'armed': True, 'hits': {t: turn for t in targets} if turn is not None else {}}
    if isinstance(lingering.get('moves'), dict):
        record['moves'] = lingering['moves']
    return record


def trigger_action(row, creature, kind):
    """The rules action for a zone acting on a creature; None when only the GM decides (zone without effect)."""
    if row.spell:
        action = {'kind': 'zone_trigger', 'spell': row.spell, 'user': row.user, 'targets': [creature],
                  'event': {'type': kind, 'creature': creature}, 'label': (row.label or row.spell)[:120]}
        if row.slot_level is not None:
            action['slot_level'] = row.slot_level
        return action
    effect = (row.durable or {}).get('effect') or {}
    check = ({'test': 'saving_throw', 'ability': effect['save']['ability'], 'dc': effect['save']['dc']}
             if effect.get('save') else None)
    label = (row.label or 'zone')[:120]
    if effect.get('damage'):
        return {'kind': 'damage', 'targets': [creature], 'label': label, 'damage': deepcopy(effect['damage']),
                **({'check': check | {'on_success': effect['save'].get('on_success', 'none')}} if check else {})}
    if effect.get('condition'):
        return {'kind': 'apply_condition', 'target': creature, 'condition': effect['condition'], 'label': label,
                **({'check': check} if check else {})}
    return None


def project_zone_event(event, role):
    """Projection des événements de zone : les joueurs et la télé ne reçoivent que les créatures qu'ils voient."""
    payload = event['payload']
    if event['type'] == 'zone.preview':
        public = payload.pop('touched_public', None)
        if role != 'gm' and public is not None:
            payload['touched'] = public
    else:
        gm_payload = event.pop('gm_payload', None)
        if role == 'gm' and gm_payload is not None:
            event['payload'] = gm_payload
    event.pop('transient', None)
    return event
