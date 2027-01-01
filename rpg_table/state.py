"""Validated table state and audience-specific projections."""
from copy import deepcopy
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictFloat, StrictInt, StringConstraints, field_validator, model_serializer, model_validator
from rpg_table.schemas import Strict

REF = r'[a-z0-9]+(?:[_-][a-z0-9]+)*'
# What players and the TV receive instead of an unidentified creature's identity (CB-DA-4).
UNKNOWN = {'en': 'Unknown creature', 'fr': 'Créature inconnue'}
UNKNOWN_REF = 'codex:npc/unknown'


class Name(Strict):
    en: str | None = Field(default=None, max_length=200)
    fr: str | None = Field(default=None, max_length=200)

    @model_validator(mode='after')
    def not_empty(self):
        if not any(value and value.strip() for value in (self.en, self.fr)):
            raise ValueError('Name required')
        return self


class Map(Strict):
    asset_ref: str | None = Field(default=None, pattern=r'^media:asset/' + REF + r'$', max_length=160)
    width: StrictInt = Field(default=15, ge=1, le=200)
    height: StrictInt = Field(default=15, ge=1, le=200)
    cell_size: StrictInt = Field(default=48, ge=16, le=256)
    distance_per_cell: float = Field(default=5, gt=0, le=1000, strict=True, allow_inf_nan=False)
    unit: Literal['ft', 'm'] = 'ft'
    # Carte sans quadrillage (ZE-5) : gabarits posés librement, sans aimantation. Absent = quadrillée.
    grid: StrictBool = True
    # Carte d'exploration (CDC Direction artistique, EX-DA-1/2/4) : niveau de la carte (grille hexagonale sur une
    # région) et fil d'Ariane monde › région › lieu choisi par le MJ. Publics : le groupe sait où il se trouve.
    kind: Literal['world', 'region', 'place'] | None = None
    path: list[Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=3)
    # Carte du monde (CDC Carte du monde, lot 1) : carte du codex que les écrans montrent à la place du plateau
    # d'exploration (`map/<slug>`, ou `world` : la carte du monde de l'univers, sinon ses lieux connus) ; absent = le plateau. Publique : le groupe sait où il se trouve.
    world_map: str | None = Field(default=None, pattern=r'^(world|map/[a-z0-9]+(?:[_-][a-z0-9]+)*)$', max_length=120)

    @model_serializer(mode='wrap')
    def omit_default_grid(self, handler):
        # A gridded map keeps the exact shape it had before the zones of effect and the exploration map.
        value = handler(self)
        if value.get('grid') is True:
            value.pop('grid')
        if value.get('kind') is None:
            value.pop('kind', None)
        if not value.get('path'):
            value.pop('path', None)
        if value.get('world_map') is None:
            value.pop('world_map', None)
        return value


class HitPoints(Strict):
    current: StrictInt = Field(ge=0, le=100000)
    max: StrictInt = Field(ge=1, le=100000)
    temp: StrictInt = Field(default=0, ge=0, le=100000)


class Usage(Strict):
    """Limited-use counter kept by the table (RM-19); the rule itself comes from rpg-rules (`usage.limit`)."""
    used: StrictInt = Field(default=0, ge=0, le=1000)
    limit: dict | None = None


class ConditionMeta(Strict):
    """What the table knows about a condition instance beyond the rules (CDC États §9): who posed it and who sees it.

    `known`: posed by a player or announced by the GM; `hidden`: GM only until revealed (ET-10, ET-11)."""
    condition: str = Field(min_length=1, max_length=120)
    source: str | None = Field(default=None, max_length=120)
    visibility: Literal['known', 'hidden', 'revealed'] = 'known'
    posed_by: Literal['gm', 'player', 'rules'] = 'rules'
    round: StrictInt | None = Field(default=None, ge=0)
    clock: StrictInt = Field(default=0, ge=0, le=10 ** 11)
    manual: StrictBool = False
    # Clock at which the GM was told that a duration of an hour or more ran out (ET-9): the GM decides, never sent to players.
    due: StrictInt | None = Field(default=None, ge=0, le=10 ** 11)


def condition_key(condition: dict) -> str:
    """Instance key given by rpg-rules; a GM's manual record has none until rpg-rules sees it."""
    return condition.get('instance') or condition['id'] + '#' + (condition.get('source') or '')


def hidden_instances(token: dict) -> set:
    rules = token.get('rules') or {}
    return {key for key, meta in (rules.get('condition_meta') or {}).items() if meta.get('visibility') == 'hidden'}


class TokenRules(Strict):
    """Game data the rules engine reads back with every request (RM-2): the table is the source of truth.

    `conditions` are the instances returned by rpg-rules, stored as received; `condition_meta` is keyed by
    `condition_key` and never sent to rpg-rules."""
    conditions: list[dict] = Field(default_factory=list, max_length=50)
    condition_meta: dict[str, ConditionMeta] = Field(default_factory=dict, max_length=50)
    hit_points: HitPoints | None = None
    usages: dict[str, Usage] = Field(default_factory=dict, max_length=50)
    concentrating_on: str | None = Field(default=None, max_length=200)


class Clock(Strict):
    """Single game clock in seconds (RM-21); shown to players unless the GM hides it."""
    seconds: StrictInt = Field(default=0, ge=0, le=10 ** 11)
    visible: StrictBool = True


class CarriedLight(Strict):
    """MV-14: a light carried by a token (torch, lantern, spell); it follows the token. Radii in feet."""
    bright: float = Field(default=0, ge=0, le=1000, strict=False, allow_inf_nan=False)
    dim: float = Field(gt=0, le=1000, strict=False, allow_inf_nan=False)
    color: str | None = Field(default=None, pattern=r'^#[0-9a-f]{6}$')
    on: StrictBool = True

    @model_validator(mode='after')
    def radii(self):
        if self.dim < self.bright:
            raise ValueError('Dim light reaches at least as far as bright light')
        return self


class Senses(Strict):
    """What the vision and the secret doors read of a creature (MV-15, MV-23): filled from the sheet or the stat block,
    corrected by the GM. GM data, never sent to players."""
    darkvision_ft: StrictInt | None = Field(default=None, ge=0, le=1000)
    passive_perception: StrictInt | None = Field(default=None, ge=0, le=60)


class Token(Strict):
    id: str = Field(pattern=r'^token/[0-9a-f-]{36}$')
    source_ref: str = Field(pattern=r'^(characters:character|codex:(npc|monster))/' + REF + r'$', max_length=160)
    name: Name
    x: StrictInt = Field(ge=0)
    y: StrictInt = Field(ge=0)
    size: StrictInt = Field(default=1, ge=1, le=4)
    visibility: Literal['public', 'gm'] = 'gm'
    asset_ref: str | None = Field(default=None, pattern=r'^media:asset/' + REF + r'$', max_length=160)
    rules: TokenRules | None = None
    # CB-DA-4: a spotted creature the party has not identified reaches players as a nameless silhouette.
    identified: StrictBool = True
    # MV-12: characters who perceive this creature without seeing it (noise, Perception, GM's call); GM bookkeeping.
    spotted_by: list[Annotated[str, StringConstraints(pattern=r'^characters:character/' + REF + r'$', max_length=160)]] = Field(
        default_factory=list, max_length=20)
    light: CarriedLight | None = None
    senses: Senses | None = None
    # MV-25: the GM lets this creature move through walls (passe-muraille, forme gazeuse); GM data.
    through_walls: StrictBool = False
    # HA-1: altitude in metres above the map (0, omitted, by default); its rules (climbing, flying, falling) are rpg-rules'.
    altitude_m: StrictInt | StrictFloat | None = Field(default=None, ge=-10000, le=10000)

    @model_serializer(mode='wrap')
    def omit_empty_rules(self, handler):
        # Tokens without rules data, or already identified, keep the exact shape they had before.
        value = handler(self)
        if value.get('rules') is None:
            value.pop('rules', None)
        if value.get('identified') is True:
            value.pop('identified', None)
        if not value.get('spotted_by'):
            value.pop('spotted_by', None)
        if not value.get('through_walls'):
            value.pop('through_walls', None)
        if not value.get('altitude_m'):
            value.pop('altitude_m', None)
        for key in ('light', 'senses'):
            if value.get(key) is None:
                value.pop(key, None)
        return value

    @field_validator('id')
    @classmethod
    def canonical_id(cls, value):
        if str(UUID(value[6:])) != value[6:]:
            raise ValueError('Canonical UUID required')
        return value


class Combatant(Strict):
    token_id: str = Field(pattern=r'^token/[0-9a-f-]{36}$')
    initiative: StrictInt
    bonus: StrictInt = Field(ge=-10000, le=10000)
    roll_id: str = Field(pattern=r'^roll/[0-9a-f-]{36}$')
    walk_speed_ft: float = Field(ge=0, le=100000, strict=True, allow_inf_nan=False)
    source_ref: str
    provenance: dict


class CombatState(Strict):
    round: StrictInt = Field(ge=1)
    active_token_id: str
    order: list[Combatant] = Field(min_length=1, max_length=200)
    moved_ft: float = Field(default=0, ge=0, le=1000000, strict=True, allow_inf_nan=False)
    # CB-DA-5, SR-12: action pips of the rules module used, per combatant, until the start of its next turn.
    spent: dict[str, list[Annotated[str, Field(pattern=r'^[a-z][a-z0-9_]{0,39}$')]]] = Field(default_factory=dict, max_length=200)


MODES = ('narration', 'exploration', 'combat')


class Rect(Strict):
    x: StrictInt = Field(ge=0, le=199)
    y: StrictInt = Field(ge=0, le=199)
    w: StrictInt = Field(ge=1, le=200)
    h: StrictInt = Field(ge=1, le=200)


# A rectangle of cells hidden from players by the NAS fog painter; the GM always sees through it.
FogRect = Rect


class Fog(Strict):
    """Two complementary GM tools, both enforced server-side for player and TV projections.

    ``enabled``/``revealed`` (lot 1): when enabled, everything outside the revealed rectangles is hidden.
    ``hidden`` (NAS staging): rectangles always hidden, whatever ``enabled`` says.
    """
    enabled: StrictBool = False
    revealed: list[Rect] = Field(default_factory=list, max_length=256)
    hidden: list[Rect] = Field(default_factory=list, max_length=100)

    @model_validator(mode='before')
    @classmethod
    def legacy_list(cls, value):
        # States written by the NAS build stored the hidden rectangles as a bare list.
        return normalize_fog(value) if isinstance(value, list) else value


class Element(Strict):
    """A hidden or discovered scene element; players only ever receive public ones."""
    id: str = Field(pattern=r'^element/[0-9a-f-]{36}$')
    kind: Literal['clue', 'item', 'trap', 'door', 'place', 'note'] = 'clue'
    label: Name
    detail: str = Field(default='', max_length=1000, strict=True)
    x: StrictInt | None = Field(default=None, ge=0)
    y: StrictInt | None = Field(default=None, ge=0)
    visibility: Literal['public', 'gm'] = 'gm'
    # MJ-7: GM bookkeeping for places ("lieux non visités"); never sent to players.
    visited: StrictBool = False

    @field_validator('id')
    @classmethod
    def canonical_id(cls, value):
        if str(UUID(value[8:])) != value[8:]:
            raise ValueError('Canonical UUID required')
        return value


class Notes(Strict):
    """GM-only preparation shown on the GM tablet and to the AI GM, never to players."""
    scenario: str = Field(default='', max_length=4000, strict=True)
    next_step: str = Field(default='', max_length=2000, strict=True)
    goal: str = Field(default='', max_length=2000, strict=True)
    # MJ-6: the scene being played, and the GM's one-click "hors scénario" declaration (PS-18).
    current_scene: str = Field(default='', max_length=2000, strict=True)
    off_script: StrictBool = False


class Scene(Strict):
    title: str = Field(default='', max_length=200, strict=True)


class Effects(Strict):
    """GM settings of the session for combat visual effects (CDC Effets visuels, lot 5, EV-7): on or cut, and reduced
    animations for the whole table (no flashes nor shaking, TV included)."""
    enabled: StrictBool = True
    reduced: StrictBool = False


class ScreenImage(Strict):
    """Image montrée sur l'écran salle : une publication média de la séance (image, carte ou document, ES-8)."""
    kind: Literal['image', 'map', 'document'] = 'image'
    asset_ref: str = Field(pattern=r'^media:asset/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    title: str = Field(default='', max_length=120, strict=True)


class ScreenZoom(Strict):
    """Zone agrandie : centre en fraction de l'affichage (0 à 1) et facteur de 1 à 4."""
    x: float = Field(ge=0, le=1, allow_inf_nan=False)
    y: float = Field(ge=0, le=1, allow_inf_nan=False)
    scale: float = Field(ge=1, le=4, allow_inf_nan=False)


class Screen(Strict):
    """Écran salle (CDC Écran salle, lot 1, ES-7/ES-8), commun à tous les écrans de la partie : `follow` suit le mode de
    la table, `show` impose une image au plein écran, `pause` fige l'écran sur une image d'ambiance (ou l'écran sombre).
    Seul le MJ le change (`screen.set`) ; le zoom vaut pour `follow` et `show`."""
    mode: Literal['follow', 'show', 'pause'] = 'follow'
    content: ScreenImage | None = None
    zoom: ScreenZoom | None = None

    @model_validator(mode='after')
    def coherent(self):
        if (self.mode == 'show' and self.content is None) or (self.mode == 'follow' and self.content is not None):
            raise ValueError('Content required to show, forbidden to follow')
        if self.mode == 'pause' and self.zoom is not None:
            raise ValueError('No zoom while paused')
        return self


# Pupitre d'ambiance (PA-1) : vocabulaire de la bibliothèque libre de rpg-media (lot 0) — modes, tons, taverne.
AMBIANCES = ('narration', 'exploration', 'combat', 'calme', 'tension', 'mystere', 'victoire', 'repos', 'taverne')
# Piste du pupitre : bibliothèque libre (`track/…`) ou morceau de la bibliothèque musicale de l'univers (`music/…`, codex).
TRACK = r'^(?:track/[a-z0-9]+(?:-[a-z0-9]+)*|music/[0-9a-f]{12})$'


class Volumes(Strict):
    """Curseurs de la TV (PA-5, PA-6), 0 à 100 ; ceux d'un joueur à distance restent sur son appareil."""
    music: StrictInt = Field(default=70, ge=0, le=100)
    sfx: StrictInt = Field(default=80, ge=0, le=100)
    voice: StrictInt = Field(default=100, ge=0, le=100)


PLAYER = r'^[A-Za-z0-9_.:-]{1,200}$'


class Ambiance(Strict):
    """Ambiance sonore pilotée par le serveur : suit le mode tant que le MJ ne l'a pas verrouillée (PA-9)."""
    ambiance: Literal[AMBIANCES] = 'narration'
    # Piste précise choisie au pupitre ; sinon chaque écran prend la première musique de l'ambiance dans la bibliothèque.
    track: str | None = Field(default=None, pattern=TRACK, max_length=120)
    # Choix du MJ humain au pupitre : passe devant la musique préparée de la scène, jusqu'au prochain changement auto.
    manual: StrictBool = False
    music: Literal['playing', 'stopped'] = 'playing'
    locked: StrictBool = False
    tv: Volumes = Field(default_factory=Volumes)
    # Lot 2 (PA-2) : scène lancée dont l'ambiance préparée joue (son ton, et sa musique préparée sur les écrans) ; tout
    # autre changement (mode, combat, pupitre, MJ IA) la remet à null.
    scene_id: str | None = Field(default=None, pattern=r'^scene/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=200)
    # Lot 4 (PA-4) : style musical de l'univers, vocabulaire de la bibliothèque ; null : `default_style` de la bibliothèque.
    # Point d'accroche de la partie « son » de la fiche de direction artistique de l'univers (docs/ambiance.md).
    style: str | None = Field(default=None, pattern=r'^[a-z]{1,30}$')
    # Lot 4 (PA-11 à PA-13) : source musicale choisie par l'hôte ; Music Assistant joue dans sa pièce, sur `player`.
    source: Literal['library', 'music_assistant'] = 'library'
    player: str | None = Field(default=None, pattern=PLAYER, max_length=200)


class State(Strict):
    map: Map = Field(default_factory=Map)
    tokens: list[Token] = Field(default_factory=list, max_length=200)
    phase: Literal['narrative', 'combat'] = 'narrative'
    combat: CombatState | None = None
    # Display mode chosen only by the GM; distinct from the mechanical combat phase.
    mode: Literal['narration', 'exploration', 'combat'] = 'narration'
    fog: Fog = Field(default_factory=Fog)
    elements: list[Element] = Field(default_factory=list, max_length=100)
    notes: Notes = Field(default_factory=Notes)
    scene: Scene = Field(default_factory=Scene)
    clock: Clock = Field(default_factory=Clock)
    effects: Effects = Field(default_factory=Effects)
    # « Demander au MJ » (CDC Mesure des distances, MD-12) : le MJ peut couper les demandes d'exception pour la séance.
    range_requests: StrictBool = True
    # Dessin et pointeur partagé (DP-9) : le MJ peut couper le pointeur et le dessin des joueurs pour la séance.
    player_drawing: StrictBool = True
    ambiance: Ambiance = Field(default_factory=Ambiance)
    # Écran salle (lot 1) : suivi automatique, image imposée par le MJ, zoom ou pause ; public, comme le mode.
    screen: Screen = Field(default_factory=Screen)

    @model_validator(mode='after')
    def token_invariants(self):
        if len({token.id for token in self.tokens}) != len(self.tokens):
            raise ValueError('Duplicate token')
        for token in self.tokens:
            if token.x + token.size > self.map.width or token.y + token.size > self.map.height:
                raise ValueError('Token outside map')
        if len({element.id for element in self.elements}) != len(self.elements):
            raise ValueError('Duplicate element')
        for element in self.elements:
            if (element.x is None) != (element.y is None):
                raise ValueError('Element position requires x and y')
            if element.x is not None and (element.x >= self.map.width or element.y >= self.map.height):
                raise ValueError('Element outside map')
        for rect in self.fog.revealed + self.fog.hidden:
            if rect.x + rect.w > self.map.width or rect.y + rect.h > self.map.height:
                raise ValueError('Fog outside map')
        if self.combat is not None:
            ids = [entry.token_id for entry in self.combat.order]
            if (self.phase != 'combat' or len(set(ids)) != len(ids)
                    or not set(ids) <= {t.id for t in self.tokens} or self.combat.active_token_id not in ids):
                raise ValueError('Invalid combat state')
        elif self.phase == 'combat':
            raise ValueError('Combat authority required')
        return self


class Update(Strict):
    operation_id: UUID
    expected_version: StrictInt = Field(ge=1)
    state: State


DEFAULTS = {'mode': 'narration', 'fog': {'enabled': False, 'revealed': [], 'hidden': []}, 'elements': [],
    'notes': {'scenario': '', 'next_step': '', 'goal': ''}, 'scene': {'title': ''},
    'clock': {'seconds': 0, 'visible': True}, 'effects': {'enabled': True, 'reduced': False}, 'range_requests': True,
    'player_drawing': True, 'ambiance': Ambiance().model_dump(mode='json'), 'screen': Screen().model_dump(mode='json')}


def normalize_fog(fog) -> dict:
    """Canonical fog object; accepts the NAS list of hidden rectangles and pre-merge objects."""
    if isinstance(fog, list):
        return {'enabled': False, 'revealed': [], 'hidden': [dict(r) for r in fog]}
    if not isinstance(fog, dict):
        return deepcopy(DEFAULTS['fog'])
    return {'enabled': False, 'revealed': [], 'hidden': []} | fog


def with_defaults(state: dict):
    """States persisted before the display modes keep working without a data migration."""
    result = deepcopy(state)
    for key, value in DEFAULTS.items():
        result.setdefault(key, deepcopy(value))
    result['fog'] = normalize_fog(result['fog'])
    return result


def overlaps(r: dict, x: int, y: int, size: int = 1):
    return r['x'] < x + size and x < r['x'] + r['w'] and r['y'] < y + size and y < r['y'] + r['h']


def cell_fogged(fog: dict, x: int, y: int, size: int = 1) -> bool:
    """True when the footprint touches a painted hidden area, or lies outside every revealed area of an active fog."""
    if any(overlaps(r, x, y, size) for r in fog['hidden']):
        return True
    return fog['enabled'] and not revealed(fog, x, y, size)


def fogged(token: dict, fog) -> bool:
    """Creatures touching a hidden area stay secret; the party's own characters never do."""
    if token['source_ref'].startswith('characters:'):
        return False
    return cell_fogged(normalize_fog(fog), token['x'], token['y'], token.get('size', 1))


def clip_rects(rects: list, width: int, height: int) -> list:
    """Keep the rectangles that still fit a resized map, trimmed to its borders."""
    result = []
    for r in rects:
        w, h = min(r['w'], width - r['x']), min(r['h'], height - r['y'])
        if w >= 1 and h >= 1:
            result.append({'x': r['x'], 'y': r['y'], 'w': w, 'h': h})
    return result


def clip_fog(fog, width: int, height: int) -> dict:
    """A smaller map clips both revealed and hidden areas instead of refusing the GM's resize."""
    fog = normalize_fog(fog)
    return dict(fog, revealed=clip_rects(fog['revealed'], width, height), hidden=clip_rects(fog['hidden'], width, height))


def revealed(fog: dict, x: int, y: int, size: int = 1):
    """True when any cell of the footprint lies in a revealed rectangle."""
    return any(overlaps(r, x, y, size) for r in fog.get('revealed', []))


def project_vision(result: dict, view: dict):
    """MV-5 to MV-13: on a map with walls, keep only what the audience's characters see or remember.

    `view` comes from the store: `visible` and `explored` cell masks of the audience (a player's characters, or the
    whole party for the TV) and `characters`, the refs that may have spotted a creature (None: any, for the TV).
    The GM's fog tools still apply on top. Creatures out of sight are not sent at all, unless spotted (silhouette)."""
    import numpy as np
    from rpg_table.vision import cell_states, manual
    grid = result['map']
    open_cells = manual(result['fog'], grid['width'], grid['height'])
    visible, explored = view['visible'] & open_cells, (view['explored'] | view['visible']) & open_cells
    clear = visible if view.get('clear') is None else view['clear'] & visible
    tokens = []
    for token in result['tokens']:
        if token['source_ref'].startswith('characters:') or token.get('perception') == 'spotted':
            # The party always knows where its own characters stand; a silhouette is already projected (snapshot).
            tokens.append(token)
            continue
        size = token.get('size', 1)
        if np.any(clear[token['y']:token['y'] + size, token['x']:token['x'] + size]):
            tokens.append(token | {'perception': 'seen'})
        elif np.any(visible[token['y']:token['y'] + size, token['x']:token['x'] + size]) or token.get('spotted_by') and (
                view['characters'] is None or set(token['spotted_by']) & view['characters']):
            # In dim light without darkvision (MV-12, MV-15), or spotted by the party: position perceived without a
            # clear view, nothing that names or shows the creature.
            tokens.append({'id': token['id'], 'source_ref': UNKNOWN_REF, 'name': dict(UNKNOWN), 'x': token['x'],
                           'y': token['y'], 'size': size, 'visibility': 'public', 'asset_ref': None,
                           'identified': False, 'perception': 'spotted'}
                          | ({'altitude_m': token['altitude_m']} if token.get('altitude_m') else {}))
    result['tokens'] = tokens
    result['elements'] = [element for element in result['elements']
                          if element.get('x') is None or explored[element['y'], element['x']]]
    result['vision'] = {'cells': cell_states(visible, explored)}
    if view.get('light') is not None:
        # MV-14 for the renderer: light perceived on each visible cell (0 dark, 1 dim, 2 bright), 0 out of sight.
        result['vision']['light'] = (np.where(visible, view['light'], 0).astype(np.uint8) + ord('0')).tobytes().decode('ascii')
    if view.get('ambiance'):
        result['vision']['ambiance'] = view['ambiance']
    if view.get('walls'):
        # Lot 5: the doors the audience knows of, next to what it sees (never a secret, a difficulty or a lock).
        from rpg_table.doors import player_doors
        doors = player_doors(view['walls'], grid['width'], grid['height'], visible)
        if doors:
            result['vision']['doors'] = doors


def known_cells(result: dict):
    """MD-10: (height, width) booleans, the cells a projected audience knows: in view or explored on a map with walls,
    out of the GM's fog everywhere."""
    import numpy as np
    from rpg_table.vision import manual
    grid = result['map']
    if 'vision' in result:
        cells = np.frombuffer(result['vision']['cells'].encode('ascii'), dtype=np.uint8)
        return cells.reshape(grid['height'], grid['width']) != ord('0')
    return manual(result['fog'], grid['width'], grid['height'])


def project_terrain(result: dict, cells):
    """MD-10, MD-15: the difficult cells the audience knows (in view or explored on a map with walls, out of the GM's
    fog everywhere); nothing when it knows none, so not even the existence of mud leaks."""
    from rpg_table.vision_store import mask_text
    grid = result['map']
    if cells.shape != (grid['height'], grid['width']):
        return
    shown = cells & known_cells(result)
    if shown.any():
        result['difficult_terrain'] = {'cells': mask_text(shown)}


def unname(value, hidden: set):
    if isinstance(value, dict):
        return {unname(key, hidden): unname(item, hidden) for key, item in value.items()}
    if isinstance(value, list):
        return [unname(item, hidden) for item in value]
    if isinstance(value, str) and any(ident in value for ident in hidden):
        if value in hidden:
            return None
        for ident in hidden:
            value = value.replace(ident, '')
    return value


def project_state(state: dict, role: str, view: dict | None = None):
    """`view`: vision of the audience on a map with walls (lot 3), None elsewhere; for the GM, the vision status.
    Its `terrain` (CDC Mesure des distances, lot 4) gives `difficult_terrain`: zones and cells for the GM, only the
    difficult cells the audience knows for players and the TV."""
    result = with_defaults(state)
    terrain = (view or {}).get('terrain')
    if view is not None and terrain is not None:
        view = {k: v for k, v in view.items() if k != 'terrain'}
    # CDC Décors et cartes de combat en 3D, lot 2: the picture and layers of the audience, already filtered by role.
    scene3d = None
    if view is not None and view.get('scene3d') is not None:
        scene3d, view = view['scene3d'], {k: v for k, v in view.items() if k != 'scene3d'}
        result['scene3d'] = scene3d
    if role == 'gm' and view:
        result['vision'] = view
    if role == 'gm' and terrain is not None:
        from rpg_table.vision_store import mask_text
        result['difficult_terrain'] = {'zones': terrain['zones'], 'cells': mask_text(terrain['cells'])}
    if role != 'gm':
        fog = result['fog']
        # Player characters stay visible; other public tokens must also be outside the fog.
        result['tokens'] = [token for token in result.get('tokens', [])
            if token['visibility'] == 'public' and not fogged(token, fog)]
        # A public element standing in an undiscovered area (place, clue…) stays hidden like the creatures there.
        result['elements'] = [{k: v for k, v in element.items() if k != 'visited'}
            for element in result['elements'] if element['visibility'] == 'public'
            and (element.get('x') is None or not cell_fogged(fog, element['x'], element['y']))]
        if scene3d is not None:
            # A layer standing in an area the GM keeps hidden (fog) is not sent, like a creature or an element there.
            width, height = result['map']['width'], result['map']['height']
            result['scene3d'] = dict(scene3d, layers=[
                layer for layer in scene3d['layers'] if not cell_fogged(
                    fog, int((layer['bbox'][0] + layer['bbox'][2]) / 2 * width), int((layer['bbox'][1] + layer['bbox'][3]) / 2 * height))])
        if view:
            try:
                project_vision(result, view)
            except Exception as exc:
                # Fail closed, never block: the party's characters only, nothing seen nor explored; the GM is told.
                from rpg_table.logging_utils import log_event
                log_event('vision_failed', 'Vision projection failed', 'ERROR', error_type=type(exc).__name__)
                if view.get('failed') is not None:
                    view['failed']()
                result['tokens'] = [{k: v for k, v in t.items() if k != 'rules'} for t in result['tokens']
                                    if str(t.get('source_ref', '')).startswith('characters:')]
                result['elements'] = [e for e in result['elements'] if e.get('x') is None]
                result['vision'] = {'cells': '0' * (result['map']['width'] * result['map']['height'])}
        if terrain is not None:
            project_terrain(result, terrain['cells'])
        for token in result['tokens']:
            token.pop('spotted_by', None)
            token.pop('senses', None)
            token.pop('through_walls', None)
        result.pop('notes', None)
        if not result['clock']['visible']:
            result['clock'] = {'seconds': None, 'visible': False}
        for token in result['tokens']:
            rules = token.get('rules')
            if rules:
                # Players see conditions; counters and creature hit points stay with the GM.
                token['rules'] = {key: value for key, value in rules.items() if key not in ('usages', 'hit_points')
                    or key == 'hit_points' and token['source_ref'].startswith('characters:')}
                # Hidden conditions never leave the server before a reveal (CDC États §7, ET-11).
                secret = hidden_instances(token)
                # An included condition names its parent in its key: it stays as secret as the parent.
                from rpg_table.rules import descendants
                secret = descendants(token['rules'].get('conditions', []), secret)
                token['rules']['conditions'] = [c for c in token['rules'].get('conditions', []) if condition_key(c) not in secret]
                private = {'manual', 'due'} | (set() if result['clock']['visible'] else {'clock'})  # a pose time would date a hidden clock
                token['rules']['condition_meta'] = {key: {k: v for k, v in meta.items() if k not in private}
                    for key, meta in (token['rules'].get('condition_meta') or {}).items() if key not in secret}
                if not result['clock']['visible'] and token['rules'].get('conditions'):
                    # An absolute expiry would reveal the hidden clock and the state's duration.
                    token['rules']['conditions'] = [{k: v for k, v in condition.items() if k != 'expires_at'}
                        for condition in token['rules']['conditions']]
        hidden = {t['id'] for t in state.get('tokens', [])} - {t['id'] for t in result['tokens']}
        for token in result['tokens']:
            if token.get('rules') and hidden:
                # A condition names creatures (`source`, keys, instances, `applied_turn`): blanked when GM-only, under
                # the fog or out of sight (YVE-433). Only now: blanked keys may merge, the secret ones are already gone.
                token['rules'] = unname(token['rules'], hidden)
        anonymous = set()
        for token in result['tokens']:
            if not token.get('identified', True) and not token['source_ref'].startswith('characters:'):
                # CB-DA-4: a silhouette, never the creature's name, portrait or codex reference (§7, filtered here).
                anonymous.add(token['id'])
                token.update(name=dict(UNKNOWN), asset_ref=None, source_ref=UNKNOWN_REF)
        if result.get('combat'):
            visible = {t['id'] for t in result['tokens']}
            result['combat']['order'] = [entry for entry in result['combat']['order'] if entry['token_id'] in visible]
            result['combat']['spent'] = {k: v for k, v in result['combat'].get('spent', {}).items() if k in visible}
            for entry in result['combat']['order']:
                if entry['token_id'] in anonymous:
                    entry['source_ref'] = UNKNOWN_REF
                provenance = entry['provenance']
                sources = provenance.get('sources', {})
                def legal(source):
                    return {key: value for key, value in source.items() if key in ('license', 'attribution', 'modifications')}
                metadata = [legal(source) for source in sources if isinstance(source, dict)] if isinstance(sources, list) else legal(sources)
                entry['provenance'] = {'edition_id': provenance.get('edition_id'), 'sources': metadata}
            if result['combat']['active_token_id'] not in visible:
                result['combat']['active_token_id'] = None
                result['combat']['moved_ft'] = 0
    return result


def chat_visible(payload: dict, role: str, subject: str | None):
    """Private messages reach their author, their recipient and the GMs only."""
    recipient = payload.get('to')
    if recipient is None or role == 'gm':
        return True
    return subject is not None and subject in (payload.get('actor_sub'), recipient)


def project_event(event: dict, role: str, subject: str | None = None, vision=None):
    """`vision`: the audience (`vision_store.Audience`) on a map with walls: its view of states, and no event names a
    creature it does not perceive."""
    if str(event.get('type', '')).startswith('observer_chat.'):
        return None  # Chat des observateurs (OB-8) : la table ne le projette pour personne, il a son propre chemin
    if str(event.get('type', '')).startswith('voice.'):
        # Chat vocal (lot 0) : chaque trame est déjà adressée à son seul écran par la table, et ne parle d'aucune créature.
        return {key: deepcopy(value) for key, value in event.items() if key != 'transient'}
    result = audience_event(event, role, subject, vision)
    if result is None or role == 'gm' or vision is None:
        return result
    return conceal(event, result, vision)


def conceal(event: dict, result: dict, vision):
    """MV-27: no event names a creature out of the audience's perception, not even by its opaque id. Entries naming it
    are removed and any other mention blanked, so the event (and its version) still reaches the audience."""
    import json
    if event.get('type') == 'fx.played':
        from rpg_table.visual_effects import screen
        return screen(result, vision)  # EV-11: what this screen's characters perceive, a zone clipped to it
    if event.get('type') in ('state.updated', 'state.snapshot'):
        raw = event['payload']['state'] if event['type'] == 'state.updated' else event['payload']
        shown = result['payload']['state'] if event['type'] == 'state.updated' else result['payload']
        if 'vision' not in shown:
            return result  # no walls: the existing projections already decide
        unseen = {t['id'] for t in raw.get('tokens', [])} - {t['id'] for t in shown.get('tokens', [])}
    elif 'token/' not in json.dumps(result):
        return result
    else:
        unseen = vision.unseen()
    return scrub(result, unseen) if unseen else result


def scrub(value, unseen: set):
    def named(item):
        return any(ident in json.dumps(item) for ident in unseen)
    import json
    if isinstance(value, dict):
        return {key: scrub(item, unseen) for key, item in value.items()}
    if isinstance(value, list):
        # An entry about the creature itself goes; any other entry stays, its mention blanked.
        return [scrub(item, unseen) for item in value if not (isinstance(item, str) and named(item)) and not (
            isinstance(item, dict) and any(item.get(key) in unseen for key in ('creature', 'token_id', 'target', 'id')))]
    if isinstance(value, str) and named(value):
        return None
    return value


def audience_event(event: dict, role: str, subject: str | None = None, vision=None):
    if event.get('visibility') == 'gm' and role != 'gm':
        return None
    if str(event.get('type', '')).startswith('zone.'):
        from rpg_table.zones import project_zone_event
        return project_zone_event(deepcopy(event), role)
    if str(event.get('type', '')).startswith('measure.'):
        # Mesure des distances (MD-8, MD-9) : seules les mesures partagées sont diffusées, les mêmes pour tous.
        return {key: deepcopy(value) for key, value in event.items() if key != 'transient'}
    if str(event.get('type', '')).startswith(('pointer.', 'drawing')):
        # Dessin et pointeur (DP-6, DP-7) : tout le groupe, la télé comprise ; un dessin privé, son seul auteur.
        if event.get('private_to') is not None and event['private_to'] != subject:
            return None
        return {key: deepcopy(value) for key, value in event.items() if key not in ('transient', 'private_to')}
    if event.get('type') == 'notebook.document' and (subject is None or event['payload'].get('recipient_sub') != subject):
        return None  # Carnet du joueur (CJ-4) : l'avis ne va qu'au destinataire du document, ni au MJ, ni à la télé, ni aux autres
    if event.get('type') == 'range_request.updated' and role != 'gm' and event['payload'].get('actor_sub') != subject:
        return None  # « Demander au MJ » (MD-12) : le MJ et l'auteur de la demande, personne d'autre
    if event.get('type') == 'chat.message' and not chat_visible(event['payload'], role, subject):
        return None
    if event.get('type') in ('roll.result', 'roll.corrected') and event['payload']['visibility'] == 'gm' and role != 'gm':
        return None
    if event.get('type') == 'hidden_roll.updated':
        # Difficulty, outcome and GM reason never leave the server before a reveal (SEC-1).
        from rpg_table.hidden_rolls import project_hidden_roll
        item = project_hidden_roll(deepcopy(event['payload']), role)
        return None if item is None else dict(deepcopy(event), payload=item)
    if event.get('type') == 'hidden_rolls.snapshot':
        from rpg_table.hidden_rolls import project_hidden_roll
        items = [item for item in (project_hidden_roll(deepcopy(view), role) for view in event['payload']['items'])
            if item is not None]
        return dict(event, payload={'items': items}) if items else None
    result = deepcopy(event)
    gm_payload = result.pop('gm_payload', None)
    if role == 'gm' and gm_payload is not None:
        result['payload'] = gm_payload
    if event.get('type') == 'state.updated':
        state = event['payload']['state']
        result['payload']['state'] = project_state(state, role, vision.view(state) if vision else None)
        change = result['payload'].get('change')
        if role != 'gm' and isinstance(change, dict) and change.get('type') == 'terrain.update':
            change.pop('zones', None)  # MD-10: how many zones the GM drew says where mud hides
        if role != 'gm' and isinstance(change, dict) and change.get('type') == 'clock.advanced' and not change.get('visible', True):
            change.pop('seconds', None)  # a hidden clock hides how much time passed (rest, ellipse)
        if role != 'gm' and isinstance(change, dict):
            # Rules changes name creatures: a GM-only token is never named to players and the TV.
            visible = {t['id'] for t in result['payload']['state']['tokens']}
            for key in ('applied', 'ended'):
                if isinstance(change.get(key), list):
                    change[key] = [e for e in change[key] if not isinstance(e, dict) or e.get('creature') in (None, *visible)]
        if role != 'gm' and isinstance(change, dict) and isinstance(change.get('ended'), list):
            # The end of a hidden condition is as secret as the condition itself.
            change['ended'] = [{k: v for k, v in e.items() if k != 'hidden'} for e in change['ended']
                               if isinstance(e, dict) and not e.get('hidden')]
        if role != 'gm' and isinstance(change, dict) and isinstance(change.get('items'), list) and change.get('type') == 'zones.triggered':
            # A lingering zone acting on a GM-only token, or a hidden zone, is never named to players (ZE-16).
            change['items'] = [{k: v for k, v in e.items() if k != 'hidden'} for e in change['items']
                               if isinstance(e, dict) and not e.get('hidden')]
        if role != 'gm' and isinstance(change, dict) and change.get('type') in ('conditions.revealed', 'conditions.changed', 'rules.applied') and change.get('hidden'):
            result['payload']['change'] = {'type': change['type']}
        unseen = {t['id'] for t in state.get('tokens', [])} - visible if role != 'gm' and isinstance(change, dict) else set()
        if unseen:
            # Any other mention (`token_id`, `posed`, `instance`, `removed`…) of a GM-only or fogged token, walls or not (YVE-440).
            result['payload']['change'] = scrub(result['payload']['change'], unseen)
    elif role != 'gm' and event.get('type') == 'agent.effect.applied':
        data = result['payload']['data']
        result['payload']['data'] = {key: value for key, value in data.items() if key in ('effect_id', 'kind', 'target')}
    elif role != 'gm' and event.get('type') == 'agent.rule.cited':
        data = result['payload']['data']
        result['payload']['data'] = {key: value for key, value in data.items() if key in ('ref', 'edition_id', 'license', 'attribution', 'modifications', 'content_lang')}
    elif role != 'gm' and event.get('type') in ('agent.provider.waiting', 'agent.provider.retrying'):
        result['payload']['data'] = {}  # Messages d'erreur guidés (ME-11) : le signal seul, jamais de détail
    elif role != 'gm' and event.get('type') == 'agent.error':
        result['payload']['data'] = {'code': 'service_unavailable', 'message': 'Agent turn failed'}
    elif event.get('type') == 'state.snapshot':
        result['payload'] = project_state(event['payload'], role, vision.view(event['payload']) if vision else None)
    return result
