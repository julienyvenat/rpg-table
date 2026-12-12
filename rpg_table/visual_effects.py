"""Combat visual effects (CDC « Effets visuels de combat », lots 2 and 3 : EV-3 to EV-6, EV-11 to EV-13).

The table turns the events of a resolved action (rpg-rules `events[]`, lot 1) into a short plan of cues, with the
family and theme the codex associates with each element (EV-8, lot 1), as modified in the Studio and in the universe's
style (EV-9, EV-10, lot 4). The plan is computed after the resolution (EV-6), filtered here for players, then for each
screen by what its characters perceive (EV-11, lot 3); browsers only draw it (EV-13).
Nothing here is a game rule: the events already say who hit whom, and how.
"""
from copy import deepcopy

MAX_MS = 2000  # CDC §7: an effect never lasts more than 2 s, so a turn is never slowed down
MAX_CUES = 40
MAX_ELEMENTS = 50  # codex `visual-effects/resolve` accepts 1 to 50 elements
# Start and length (ms) of each beat: travel from the source, landing on the target or zone, reaction of the targets.
TRAVEL, LAND, REACT = 0, 450, 800
LENGTH = {'projectile': 450, 'ray': 700, 'zone_burst': 1100, 'aura': 1200, 'impact': 700, 'healing': 1100,
          'condition': 1100, 'critical': 900, 'miss': 700, 'death': 1100}
ZONE_KEYS = ('shape', 'size_feet', 'width_feet', 'origin', 'direction', 'feet_per_cell')
STYLES = ('default', 'crystalline', 'smoky')  # rendu du style de l'univers (rpg-codex, lot 4, EV-10)


def element_key(element):
    """The codex key of an element: `ref`, else `label:<label>`, else `kind` (rpg-codex docs/visual-effects.md)."""
    if not isinstance(element, dict):
        return None
    if element.get('ref'):
        return str(element['ref'])
    if element.get('label'):
        return 'label:' + str(element['label'])
    return str(element.get('kind') or '') or None


def elements(events):
    """Each element of the events once, in order, for one codex call."""
    seen, items = set(), []
    for event in events if isinstance(events, list) else []:
        element = event.get('element') if isinstance(event, dict) else None
        key = element_key(element)
        if key and key not in seen and len(items) < MAX_ELEMENTS:
            seen.add(key)
            items.append(element)
    return items


def plan(events, associations):
    """Cues of one resolution, in play order. `associations`: codex association by element key (may be empty)."""
    events = [e for e in events if isinstance(e, dict)] if isinstance(events, list) else []
    cues = []

    def style(event):
        found = associations.get(element_key(event.get('element'))) or {}
        params = found.get('params') if isinstance(found.get('params'), dict) else {}
        return found.get('effect'), {'theme': params.get('theme'), 'color': params.get('color'), 'size': params.get('size'),
                                     'style': params.get('style') if params.get('style') in STYLES else None}

    def cue(family, start, look, **fields):
        cues.append({'family': family, **look, 'start_ms': start, 'duration_ms': LENGTH[family], **fields})

    def token(value):
        return value if isinstance(value, str) and value else None

    travelled, landed = set(), set()
    for event in events:
        kind, family, look = event.get('type'), *style(event)
        source, target = token(event.get('source')), token(event.get('target'))
        if kind == 'spell_cast':
            if family in ('projectile', 'ray') and source:
                for each in event.get('targets') or []:
                    if token(each) and (source, each) not in travelled:
                        travelled.add((source, each))
                        cue(family, TRAVEL, look, source=source, target=each)
            elif family == 'aura' and source:
                cue('aura', LAND, look, target=source)
        elif kind == 'zone_placed':
            zone = {k: deepcopy(event.get(k)) for k in ZONE_KEYS}
            if not isinstance(zone['origin'], dict):
                continue
            if family == 'ray' or zone['shape'] == 'line':
                cue('ray', TRAVEL, look, source=source, zone=zone)
                continue
            # A spell thrown at a distance travels to the zone first (parcours §5, the fireball).
            if source and (event.get('element') or {}).get('range') == 'feet' and family in (None, 'zone_burst', 'projectile'):
                cue('projectile', TRAVEL, look, source=source, at=deepcopy(zone['origin']))
            cue('aura' if family == 'aura' else 'zone_burst', LAND, look, source=source, zone=zone, quake=True)
        elif kind == 'attack_resolved' and target:
            if family in ('projectile', 'ray') and source and (source, target) not in travelled:
                travelled.add((source, target))
                cue(family, TRAVEL, look, source=source, target=target)
            if event.get('hit') is False:
                cue('miss', LAND, look, target=target)
            elif event.get('critical') is True:
                cue('critical', REACT, look, target=target, slow=True, quake=True)
        elif kind == 'damage' and target:
            if target not in landed:
                landed.add(target)
                cue('impact', LAND, look, target=target, shake=True)
            if event.get('dropped_to_zero') is True:
                cue('death', REACT, look, target=target)
        elif kind == 'healing' and target:
            cue('healing', LAND, look, target=target)
        elif kind in ('condition_applied', 'condition_removed') and target and isinstance(event.get('condition'), str):
            cue('condition', LAND, look, target=target, condition=event['condition'], removed=kind == 'condition_removed')
    # Without travel the landing comes first; critical and death always come after the landing.
    if not any(c['start_ms'] == TRAVEL and c['family'] in ('projectile', 'ray') for c in cues):
        for c in cues:
            c['start_ms'] = max(0, c['start_ms'] - LAND)
    cues.sort(key=lambda c: c['start_ms'])
    return cues[:MAX_CUES]


def public(cues, shown, *, hidden=(), hidden_rolls=False):
    """The players' plan: no cue on a creature they cannot see, no source they cannot see (EV-13), no hidden result.

    `shown`: the token ids players see. `hidden_rolls`: a roll of the resolution stayed with the GM (EV-12), so a
    critical or a miss would tell its result. `hidden`: (token, condition id) of the secret instances (ET-11), never shown
    posed or ended, even when the same condition is known on another creature; nor a condition redacted to `hidden`."""
    kept = []
    for cue in deepcopy(cues):
        if cue.get('target') is not None and cue['target'] not in shown:
            continue
        if cue.get('source') is not None and cue['source'] not in shown:
            if cue['family'] in ('projectile', 'ray') and 'zone' not in cue:
                continue  # an arrow out of nowhere would show where the unseen archer stands
            if (cue.get('zone') or {}).get('shape') in ANCHORED:
                continue  # nor a line, cone or emanation that starts from where it stands
            cue['source'] = None
        if hidden_rolls and cue['family'] in ('critical', 'miss'):
            continue
        if cue['family'] == 'condition' and (cue.get('condition') == 'hidden' or (cue.get('target'), cue.get('condition')) in hidden):
            continue
        kept.append(cue)
    return kept


# The renderer draws a zone a little past its radius (engine.ts: clip scaled 1.15); a line's clip runs a sixth of its
# length past each end, one cell wide on each side. The margin covers a whole cell around its centre (> √2 / 2).
DRAWN, OVERRUN, MARGIN = 1.15, 1 / 6, .75
# Zones whose origin is where their caster stands: drawn, they would show an unseen caster (as an arrow would).
ANCHORED = ('line', 'cone', 'emanation')


def footprint(zone, width, height):
    """Cells a zone cue is drawn on, as `engine.ts` `zoneGeometry` places it: a (height, width) boolean mask."""
    import numpy as np
    origin, feet = zone.get('origin'), zone.get('feet_per_cell') or 5
    size = (zone.get('size_feet') or 0) / feet
    direction = zone.get('direction') if isinstance(zone.get('direction'), dict) else {}
    dx, dy = direction.get('x') or 0, direction.get('y') or 0
    norm = float(np.hypot(dx, dy))
    ux, uy = (dx / norm, dy / norm) if norm else (1.0, 0.0)
    ys, xs = np.mgrid[0:height, 0:width]
    px, py = xs + .5 - origin['x'], ys + .5 - origin['y']
    if zone.get('shape') == 'line':
        # Distance of each cell centre to the segment from the origin along the direction.
        along = np.clip(px * ux + py * uy, -size * OVERRUN, size * (1 + OVERRUN))
        half = max((zone.get('width_feet') or feet) / feet / 2, 1)
        return np.hypot(px - along * ux, py - along * uy) <= half + MARGIN
    shift = size / 2 if zone.get('shape') in ('cone', 'cube') else 0
    radius = max(.5, size if zone.get('shape') in ('sphere', 'cylinder', 'emanation') else size / 2)
    return np.hypot(px - ux * shift, py - uy * shift) <= radius * DRAWN + MARGIN


def redrawn(zone, shown):
    """The zone as this screen may draw it, from the cells it sees only (`shown`): its origin and reach never point
    into the unseen part. A line keeps its direction, cut to its seen stretch; any other zone becomes a burst over the
    seen cells. None when nothing of a line is seen."""
    import numpy as np
    feet = zone.get('feet_per_cell') or 5
    if zone.get('shape') == 'line':
        size = (zone.get('size_feet') or 0) / feet
        direction = zone.get('direction') if isinstance(zone.get('direction'), dict) else {}
        dx, dy = direction.get('x') or 0, direction.get('y') or 0
        norm = float(np.hypot(dx, dy))
        ux, uy = (dx / norm, dy / norm) if norm else (1.0, 0.0)
        steps = np.arange(0, size + .125, .25)
        xs = np.floor(zone['origin']['x'] + ux * steps).astype(int)
        ys = np.floor(zone['origin']['y'] + uy * steps).astype(int)
        inside = (xs >= 0) & (ys >= 0) & (xs < shown.shape[1]) & (ys < shown.shape[0])
        seen = steps[inside][shown[ys[inside], xs[inside]]]
        if not seen.size:
            return None
        start, end = float(seen.min()), float(seen.max())
        return dict(zone, origin={'x': zone['origin']['x'] + ux * start, 'y': zone['origin']['y'] + uy * start},
                    size_feet=max(end - start, .5) * feet)
    ys, xs = np.nonzero(shown)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    return {'shape': 'sphere', 'size_feet': float(np.hypot(x1 - x0, y1 - y0)) / 2 / DRAWN * feet, 'width_feet': None,
            'origin': {'x': (x0 + x1) / 2, 'y': (y0 + y1) / 2}, 'direction': None, 'feet_per_cell': feet}


def runs(mask):
    """A cell mask as horizontal runs `[x, y, length]`, row by row."""
    import numpy as np
    found = []
    for y, row in enumerate(mask):
        edges = np.flatnonzero(np.diff(np.concatenate(([0], row.astype(np.int8), [0]))))
        found += [[int(start), y, int(end - start)] for start, end in zip(edges[::2], edges[1::2])]
    return found


def perceived(cues, projected):
    """One screen's plan (EV-11): what its characters perceive, from its projected state (MV-5 to MV-13).

    A cue on a creature out of its sight goes, even a player character it is sent everywhere; an arrow from an unseen
    shooter, or towards an unseen spot, goes; a silhouette shows no condition; a zone is drawn only on the cells it
    sees (`clip`), its geometry redrawn from them, and not at all when it sees none of them; a zone anchored on an
    unseen caster goes. The GM's fog applies too. The GM gets the whole plan."""
    import math
    import numpy as np
    from rpg_table.state import normalize_fog
    from rpg_table.vision import manual
    width, height = projected['map']['width'], projected['map']['height']
    cells = (projected.get('vision') or {}).get('cells')
    seen = (np.frombuffer(cells.encode('ascii'), dtype=np.uint8).reshape(height, width) == ord('2')) if cells \
        else manual(normalize_fog(projected.get('fog')), width, height)
    tokens = {t['id']: t for t in projected['tokens']}

    def sees(ident):
        token = tokens.get(ident)
        size = (token or {}).get('size') or 1
        return token is not None and bool(seen[token['y']:token['y'] + size, token['x']:token['x'] + size].any())

    def spot(point):
        # A point on a cell edge or corner touches every cell around it.
        xs = {math.floor(point['x'] - 1e-6), math.floor(point['x'] + 1e-6)}
        ys = {math.floor(point['y'] - 1e-6), math.floor(point['y'] + 1e-6)}
        return any(0 <= x < width and 0 <= y < height and seen[y, x] for x in xs for y in ys)

    kept = []
    for cue in deepcopy(cues):
        try:
            if cue.get('target') is not None and not sees(cue['target']):
                continue
            if cue['family'] == 'condition' and tokens[cue['target']].get('perception') == 'spotted':
                continue  # a silhouette carries no state (MV-12)
            if cue.get('source') is not None and not sees(cue['source']):
                if cue['family'] in ('projectile', 'ray') and 'zone' not in cue:
                    continue
                if (cue.get('zone') or {}).get('shape') in ANCHORED:
                    continue
                cue['source'] = None
            if cue.get('at') is not None and not spot(cue['at']):
                continue
            if cue.get('zone') is not None:
                area = footprint(cue['zone'], width, height)
                shown = area & seen
                if not shown.any():
                    continue
                if (area & ~seen).any():
                    cue['zone'] = redrawn(cue['zone'], shown)
                    if cue['zone'] is None:
                        continue
                    cue['clip'] = runs(shown)
        except (KeyError, TypeError, ValueError):
            continue  # a malformed cue is never shown rather than shown whole
        kept.append(cue)
    return kept


def screen(event, audience):
    """`fx.played` for one screen that is not the GM's, or None when nothing of it is perceived (EV-13: the client
    never receives what is filtered, not even an empty plan). `audience`: `vision_store.Audience`."""
    from rpg_table.state import project_state
    try:
        current = audience.store.current_state(audience.session_id)
        cues = perceived(event['payload'].get('cues') or [], project_state(current, audience.role, audience.view(current)))
    except Exception:  # noqa: BLE001 - an effect in error is skipped (§7), never shown whole nor the socket closed
        return None
    return dict(event, payload=dict(event['payload'], cues=cues)) if cues else None
