"""Carte de combat en 3D à la table (CDC Décors et cartes de combat en 3D, lot 2, DC-4 à DC-6, DC-18 à DC-20).

La carte 3D du codex (`rpg-codex/docs/maps-3d.md`, contrat `rpg-platform/docs/paquet-carte-3d.md`) apporte une image
complète par ambiance (décor fixe) et, par élément mobile, un petit calque par état. La table ne garde que la
description (ambiances, calques, empreintes) : les fichiers restent au codex et passent par la table, rôle par rôle.

Ce que reçoit un joueur : l'ambiance de l'horloge, et les calques des portes qu'il connaît et des éléments qu'il a
explorés, jamais un calque MJ (piège, trésor, ennemi), jamais le calque d'une porte secrète avant sa découverte, jamais
la scène 3D, ni un chemin ou une empreinte de fichier. Le MJ reçoit tous les calques.
"""
from typing import Annotated

from pydantic import Field, StrictBool, StringConstraints, ValidationError, model_validator

from rpg_table.doors import around, known
from rpg_table.errors import TableError
from rpg_table.schemas import Strict

MAX_LAYERS = 4000
# Ambiances lumineuses de la table (`vision.AMBIANCES`) et ambiances du paquet (DC-4).
NAMES = {'day': 'jour', 'dusk': 'crepuscule', 'night': 'nuit', 'underground': 'souterrain'}
AMBIANCE = r'^[a-z][a-z0-9_-]{0,39}$'
STATE = r'^[a-z0-9][a-z0-9_-]{0,39}$'
ELEMENT = r'^[a-z][a-z0-9_-]{0,39}:[a-z0-9][a-z0-9_-]{0,39}$'
PATH = r'^[A-Za-z0-9_-][A-Za-z0-9_./-]{0,198}$'
Name = Annotated[str, StringConstraints(pattern=AMBIANCE)]
Sha = Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]
Coordinate = Annotated[float, Field(ge=0, le=1, strict=True)]


class Picture(Strict):
    file: Annotated[str, StringConstraints(pattern=PATH)]
    sha256: Sha

    @model_validator(mode='after')
    def safe(self):
        if '..' in self.file or '//' in self.file or self.file.endswith('/'):
            raise ValueError('File path')
        return self


class Ambiance(Picture):
    name: Name


class Layer(Strict):
    element: Annotated[str, StringConstraints(pattern=ELEMENT)]
    kind: Annotated[str, StringConstraints(pattern=r'^(door|prop|gm)$')]
    id: Annotated[str, StringConstraints(pattern=r'^[a-z0-9][a-z0-9_-]{0,39}$')]
    state: Annotated[str, StringConstraints(pattern=r'^[a-z0-9][a-z0-9_-]{0,39}$')] | None
    initial: StrictBool
    visibility: Annotated[str, StringConstraints(pattern=r'^(all|gm)$')]
    secret: StrictBool
    bbox: Annotated[list[Coordinate], Field(min_length=4, max_length=4)]
    files: dict[Name, Picture]

    @model_validator(mode='after')
    def consistent(self):
        if self.element != f'{self.kind}:{self.id}' or self.bbox[0] >= self.bbox[2] or self.bbox[1] >= self.bbox[3]:
            raise ValueError('Layer out of the contract')
        return self


class Scene(Strict):
    source: Annotated[str, StringConstraints(pattern=r'^codex:map/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=160)]
    ambiances: Annotated[list[Ambiance], Field(min_length=1, max_length=8)]
    layers: Annotated[list[Layer], Field(max_length=MAX_LAYERS)]
    props: dict[str, str] = {}

    @model_validator(mode='after')
    def once(self):
        if len({item.name for item in self.ambiances}) != len(self.ambiances):
            raise ValueError('Ambiance twice')
        return self


def file_of(value) -> str:
    """Path of a codex file from its `url` (`…/maps/<map>/files/<path>`)."""
    if not isinstance(value, str) or '/files/' not in value:
        raise ValueError('File url')
    return value.split('/files/', 1)[1]


def scene_of_layout(source: str, layout: dict) -> dict | None:
    """The scene kept for a codex map: None for a 2D map. A broken description is refused whole (never half applied)."""
    found = layout.get('scene3d')
    if not found:
        return None
    try:
        ambiances = [{'name': item['name'], 'file': file_of(item['url']), 'sha256': item['sha256']} for item in found['ambiances']]
        layers = [{key: item[key] for key in Layer.model_fields if key != 'files'}
                  | {'files': {name: {'file': file_of(ref['url']), 'sha256': ref['sha256']} for name, ref in item['files'].items()}}
                  for item in found['layers']]
        return Scene.model_validate({'source': source, 'ambiances': ambiances, 'layers': layers}).model_dump(mode='json')
    except (ValidationError, ValueError, KeyError, TypeError, AttributeError):
        raise TableError(422) from None


def ambiance_name(scene: dict, light: str) -> str:
    """The picture of the table's ambiance (`day`, `dusk`, `night`, `underground`); a package without it shows its
    first picture (its default, DC-4), the night for a missing underground."""
    names = [item['name'] for item in scene['ambiances']]
    wanted = NAMES.get(light)
    if wanted is not None and wanted in names:
        return wanted
    return 'nuit' if light == 'underground' and 'nuit' in names else names[0]


def door_state(wall: dict) -> str:
    """A locked door shows as closed, like everywhere else on the table (MV-21)."""
    return 'open' if wall.get('door') == 'open' else 'closed'


def current(scene: dict, walls: list) -> list[dict]:
    """The layer of each element in its current state, for the GM: a door by its wall, an element by the state the GM
    gave it, an element of the GM (trap, treasure, enemy) as it is."""
    by_element: dict[str, list] = {}
    for layer in scene['layers']:
        by_element.setdefault(layer['element'], []).append(layer)
    wall_of = {wall['id']: wall for wall in walls or []}
    chosen = []
    for element, layers in by_element.items():
        initial = next((item for item in layers if item['initial']), layers[0])
        wanted = initial['state']
        if initial['kind'] == 'door' and initial['id'] in wall_of:
            wanted = door_state(wall_of[initial['id']])
        elif initial['kind'] == 'prop':
            wanted = scene.get('props', {}).get(element, wanted)
        chosen.append(next((item for item in layers if item['state'] == wanted), initial))
    return chosen


def entry(layer: dict, role: str) -> dict:
    found = {'element': layer['element'], 'state': layer['state'], 'bbox': layer['bbox']}
    if role == 'gm':
        found |= {'visibility': layer['visibility'], 'secret': layer['secret']}
    return found


def view(scene: dict, walls: list, role: str, light: str, width: int, height: int, visible=None, explored=None) -> dict:
    """What an audience receives (`state.scene3d`): the picture to show and the layers to lay over it. `visible` and
    `explored` (boolean grids) give a player the doors and elements it may know of; without them, a player gets
    the picture alone."""
    shown: dict = {'ambiance': ambiance_name(scene, light), 'layers': []}
    name = shown['ambiance']
    wall_of = {wall['id']: wall for wall in walls or []}
    for layer in current(scene, walls):
        if name not in layer['files']:
            continue
        if role == 'gm':
            shown['layers'].append(entry(layer, role))
            continue
        # Players: no element of the GM, whatever its state (DC-19).
        every = [item for item in scene['layers'] if item['element'] == layer['element']]
        if any(item['visibility'] != 'all' for item in every) or visible is None:
            continue
        x0, y0, x1, y1 = layer['bbox']
        if layer['kind'] == 'door':
            wall = wall_of.get(layer['id'])
            # DC-18: the secret version only once the door is discovered; a secret layer on an ordinary door stays secret.
            if wall is None or not known(wall) or layer['secret'] and not wall.get('secret'):
                continue
            cells = around(wall, width, height)
            state = door_state(wall) if any(visible[y, x] for x, y in cells) else 'closed'
            if not any(visible[y, x] or explored[y, x] for x, y in cells):
                continue
            layer = next((item for item in every if item['state'] == state), layer)
        elif layer['secret'] or not _known_cell(visible, explored, (x0 + x1) / 2 * width, (y0 + y1) / 2 * height, width, height):
            continue
        elif not _known_cell(visible, visible, (x0 + x1) / 2 * width, (y0 + y1) / 2 * height, width, height):
            layer = next((item for item in every if item['initial']), layer)  # seen long ago: what everyone knows
        shown['layers'].append(entry(layer, role))
    return shown


def _known_cell(visible, explored, x, y, width, height) -> bool:
    column, row = min(max(int(x), 0), width - 1), min(max(int(y), 0), height - 1)
    return bool(visible[row, column] or explored[row, column])
