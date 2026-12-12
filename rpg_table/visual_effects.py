"""Combat visual effects (CDC « Effets visuels de combat », lot 2 : EV-3 to EV-6, EV-13).

The table turns the events of a resolved action (rpg-rules `events[]`, lot 1) into a short plan of cues, with the
family and theme the codex associates with each element (EV-8, lot 1), as modified in the Studio and in the universe's
style (EV-9, EV-10, lot 4). The plan is computed after the resolution
(EV-6), filtered here for players and per screen by the room's projection (EV-13); browsers only draw it.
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
            cue('aura' if family == 'aura' else 'zone_burst', LAND, look, zone=zone, quake=True)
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
            cue['source'] = None
        if hidden_rolls and cue['family'] in ('critical', 'miss'):
            continue
        if cue['family'] == 'condition' and (cue.get('condition') == 'hidden' or (cue.get('target'), cue.get('condition')) in hidden):
            continue
        kept.append(cue)
    return kept
