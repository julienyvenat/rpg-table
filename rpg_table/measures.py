"""Mesure des distances (CDC Mesure des distances, lot 1) : outil « Mesurer », règle multi-segments, partage sur la télé.

- Pendant le glissement, l'écran de l'auteur dessine la règle et sa distance à plat lui-même (moins de 150 ms) ; rien ne
  part vers la table.
- À l'arrêt du doigt, un seul appel à rpg-rules (`measure_path`, paquet 1.8.0) : mètres, cases et méthode des diagonales
  du système, ou celle d'une règle maison validée de l'univers (MD-1, MD-2).
- Une mesure est privée par défaut : elle ne quitte pas son auteur (MD-8). Partagée d'un geste, elle va à la télé et à
  tous les écrans de la salle (`measure.shared`), et « ne plus partager » l'en retire (`measure.cleared`, MD-9). Le MJ
  mesure et montre comme un joueur (MD-11) ; il peut retirer de la télé une mesure partagée.
- Hauteur (lot 5, MD-3, HA-11) : un point posé sur un jeton que l'auteur perçoit prend l'altitude de ce jeton, et le
  moteur (paquet 1.9.0) compte la hauteur entre deux jetons. Un jeton que l'auteur ne perçoit pas ne prête rien : la
  mesure est celle d'une case vide.
- Rien n'est enregistré : les mesures vivent en mémoire de la table, jamais dans le journal (non conservées après la
  partie). Le moteur ne reçoit que les points de la règle (et leur altitude), aucune créature : une mesure ne révèle
  rien de caché.
- Moteur indisponible : distance à plat calculée par la table (une case par pas, diagonales comprises), signalée
  approximative ; jamais de blocage.
"""
from copy import deepcopy
from time import monotonic
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

DISTANCE_PARAMETERS = 'parameter/distances-'
MAX_POINTS = 50
MAX_CELLS = 2000  # `max_path_cells` du paquet 1.8.0 : au-delà, le moteur refuserait le trajet
PER_AUTHOR = 5
METERS_PER_FOOT = 0.3


class Cell(Strict):
    """Case du plateau, coin haut gauche comme les jetons."""
    x: StrictInt = Field(ge=0, le=1000)
    y: StrictInt = Field(ge=0, le=1000)


class Measure(Strict):
    """Règle posée : un point de départ, puis un point de passage par appui (MD-2)."""
    measure_id: UUID
    points: list[Cell] = Field(min_length=2, max_length=MAX_POINTS)
    shared: StrictBool = False
    lang: Literal['en', 'fr'] = 'en'


def map_key(map_):
    """Ce qui fait d'une carte la même carte : une mesure posée sur une autre carte n'a plus de sens."""
    map_ = map_ or {}
    return [map_.get(k) for k in ('kind', 'asset_ref', 'width', 'height', 'cell_size', 'distance_per_cell', 'unit')]


def cells_of(points):
    return sum(max(abs(b['x'] - a['x']), abs(b['y'] - a['y'])) for a, b in zip(points, points[1:]))


def altitudes(points, tokens):
    """HA-11: the altitude of the token under each point, among those the author perceives (the one drawn on top when
    several share a cell); 0 elsewhere."""
    found = []
    for p in points:
        under = [t for t in tokens if t['x'] <= p['x'] < t['x'] + t.get('size', 1) and t['y'] <= p['y'] < t['y'] + t.get('size', 1)]
        found.append(under[-1].get('altitude_m') or 0 if under else 0)
    return found


def flat(points, map_):
    """Repli sans moteur : une case par pas, diagonales comprises (diagonales du SRD), sans hauteur."""
    cells = cells_of(points)
    per_cell = map_['distance_per_cell'] / METERS_PER_FOOT if map_.get('unit') == 'm' else map_['distance_per_cell']
    feet = round(cells * per_cell, 2)
    return {'cells': cells, 'feet': feet, 'meters': round(feet * METERS_PER_FOOT, 2)}


class Measures:
    """Mesures en cours de chaque partie, en mémoire seulement : {session: {measure_id: mesure}}."""

    def __init__(self, rooms, zones):
        self.rooms, self.zones = rooms, zones
        self.sessions = {}

    async def authorize(self, actor, session_id, rid):
        """Un participant humain ou le MJ IA de la partie ; la télé ne mesure pas, elle montre les mesures partagées."""
        from rpg_table.auth import scope
        if actor.get('token_use') == 'tv':
            raise TableError(403)
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='state')
        scope(actor, 'state')
        return context

    def mine(self, session_id, ident, actor):
        """La mesure de l'appelant ; celle d'un autre n'existe pas pour lui si elle est privée (MD-8)."""
        found = self.sessions.get(session_id, {}).get(str(ident))
        if found is None:
            return None
        if found['actor_sub'] != actor['sub']:
            raise TableError(403 if found['shared'] else 404)
        return found

    async def put(self, actor, session_id, command, rid):
        context = await self.authorize(actor, session_id, rid)
        self.rooms.store.assert_running(session_id)
        current = self.rooms.store.snapshot(session_id, context['campaign_ref'], role='gm')
        map_ = current['map']
        points = [p.model_dump() for p in command.points]
        if any(p['x'] >= map_['width'] or p['y'] >= map_['height'] for p in points) or cells_of(points) > MAX_CELLS:
            raise TableError(422)
        perceived = current['tokens']
        if context['role'] == 'gm' and command.shared:
            # Shown on the TV and every screen: a GM ruler lends only the heights the party perceives.
            perceived = self.rooms.store.snapshot(session_id, context['campaign_ref'])['tokens']
        elif context['role'] != 'gm':
            # MD-10: a player measures only what their characters know; the refusal reads the player's own view, so it
            # says the same before a hidden enemy, a secret door or an empty unexplored cell.
            from rpg_table.state import known_cells
            mine = self.rooms.store.snapshot(session_id, context['campaign_ref'], subject=actor['sub'])
            perceived = mine['tokens']
            known = known_cells(mine)
            for token in mine['tokens']:
                # A creature the player perceives (a silhouette in the dark) is already on their screen: measurable.
                size = token.get('size', 1)
                known[token['y']:token['y'] + size, token['x']:token['x'] + size] = True
            if not all(known[p['y'], p['x']] for p in points):
                raise TableError(422, code='measure_out_of_sight')
        heights = altitudes(points, perceived)
        ident = str(command.measure_id)
        previous = self.mine(session_id, ident, actor)
        if previous is not None and previous['points'] == points and previous.get('altitudes_m', [0] * len(points)) == heights:
            result = {key: deepcopy(previous[key]) for key in ('distance', 'approximate', 'diagonal_method', 'notes')}
        else:
            result = await self.engine(context, current, points, heights, command.lang, rid)
        if any(heights):
            result['altitudes_m'] = heights
        item = {'measure_id': ident, 'actor_sub': actor['sub'], 'points': points, 'shared': command.shared, **result}
        if session_id not in self.sessions and len(self.sessions) > 256:
            self.sessions.pop(next(iter(self.sessions)))  # bounded memory: the oldest games lose their rulers
        measures = self.sessions.setdefault(session_id, {})
        measures.pop(ident, None)
        measures[ident] = item | {'at': monotonic(), 'map': map_key(map_)}
        # An author keeps a few rulers at most: the oldest goes (and leaves the TV if it was there).
        theirs = [m for m in measures.values() if m['actor_sub'] == actor['sub']]
        for old in theirs[:-PER_AUTHOR]:
            await self.drop(session_id, old['measure_id'])
        if command.shared:
            await self.announce(session_id, 'measure.shared', self.view(item))
        elif previous is not None and previous['shared']:
            await self.announce(session_id, 'measure.cleared', {'measure_id': ident})
        return self.view(item)

    async def engine(self, context, current, points, heights, lang, rid):
        """Un appel à rpg-rules ; à défaut, la distance à plat de la table, signalée approximative."""
        from rpg_table.rules import context_of
        # No creature at all: the ruler's points are the whole question, so a hidden token cannot weigh on the answer.
        rules_context = context_of(current, [{'id': 'measure'}], lang)
        house, note = await self.zones.house_rules(context, rid, prefix=DISTANCE_PARAMETERS)
        rules_context['house_rules'] = house
        data = await self.rooms.resolver.gateway.resolve(context['edition_id'], {
            'contract_version': '1', 'context': rules_context, 'action': {'kind': 'measure_path', 'path': [
                p | {'altitude_m': h} if h else p for p, h in zip(points, heights)]}}, lang, rid)
        effect = next((e for e in data.get('effects') or [] if e.get('brick') == 'outcome.distance'), None)
        notes = [note] if note else []
        if data.get('outcome') != 'effects' or effect is None:
            reason = (data.get('referral') or {}).get('reason') or 'rules_unavailable'
            return {'distance': flat(points, current['map']), 'approximate': True, 'diagonal_method': None,
                    'notes': [str(reason)[:100]]}
        try:
            distance = {'cells': int(effect['cells']), 'feet': float(effect['feet']), 'meters': float(effect['meters'])}
        except (KeyError, TypeError, ValueError):
            return {'distance': flat(points, current['map']), 'approximate': True, 'diagonal_method': None,
                    'notes': ['rules_unavailable']}
        return {'distance': distance, 'approximate': False, 'diagonal_method': str(effect.get('diagonal_method') or '')[:40] or None,
                'notes': notes}

    async def remove(self, actor, session_id, ident, rid):
        """L'auteur retire sa mesure ; le MJ retire de la télé une mesure partagée (jamais une mesure privée)."""
        context = await self.authorize(actor, session_id, rid)
        found = self.sessions.get(session_id, {}).get(str(ident))
        if found is None or found['actor_sub'] != actor['sub'] and not found['shared']:
            raise TableError(404)
        if found['actor_sub'] != actor['sub'] and context['role'] != 'gm':
            raise TableError(403)
        await self.drop(session_id, str(ident))

    async def follow(self, session_id, payload):
        """Après chaque changement d'état : fin de partie, toutes les mesures partent ; autre carte, celles de l'ancienne."""
        measures = self.sessions.get(session_id)
        if not measures:
            return
        ended = (payload.get('change') or {}).get('type') == 'session.end'
        current = map_key((payload.get('state') or {}).get('map'))
        for item in [m for m in measures.values() if ended or m['map'] != current]:
            await self.drop(session_id, item['measure_id'])
        if ended:
            self.sessions.pop(session_id, None)

    async def drop(self, session_id, ident):
        found = self.sessions.get(session_id, {}).pop(ident, None)
        if found is not None and found['shared']:
            await self.announce(session_id, 'measure.cleared', {'measure_id': ident})

    async def list(self, actor, session_id, rid, view='default'):
        """Mesures partagées, et les siennes ; la télé (ou `view=tv`) ne reçoit que les partagées."""
        # Vue de la télé (télé appairée, observateur, ou écran qui la demande) : les partagées seules, en simple lecture.
        if actor.get('token_use') == 'tv' or view == 'tv':
            view = 'tv'
            await self.rooms.hub.authorize(actor, session_id, rid, permission='read')
        else:
            await self.authorize(actor, session_id, rid)
        return [self.view(m) for m in self.sessions.get(session_id, {}).values()
                if m['shared'] or view != 'tv' and m['actor_sub'] == actor['sub']]

    @staticmethod
    def view(item):
        return {key: deepcopy(value) for key, value in item.items() if key not in ('at', 'map')}

    async def announce(self, session_id, kind, payload):
        from rpg_table.realtime import Room
        room = self.rooms.rooms.setdefault(session_id, Room())
        await self.rooms.broadcast(room, {'v': 1, 'type': kind, 'transient': True, 'payload': payload})
