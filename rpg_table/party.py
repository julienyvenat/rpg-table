"""Bounded party summary read from the authoritative services, projected per audience.

Hit points are public at the table (TV banner). Sheet details (slots, resources,
inventory, spells) go to the character's owner and the GM only. NPC statistics,
including those of hidden tokens, go to the GM only.
"""
import asyncio

from rpg_table.errors import TableError

MAX_CHARACTERS = 12
MAX_NPCS = 30
NPC_STATS = ('hit_points', 'hp', 'armor_class', 'ac', 'speed', 'initiative', 'challenge_rating', 'type', 'size')


def number(value):
    return value if type(value) is int else None


def hit_points(body):
    state, derived = body.get('state') or {}, body.get('derived') or {}
    maximum = number(derived.get('hit_points')) if number(derived.get('hit_points')) is not None else number(derived.get('hp_max'))
    return {'current': number(state.get('hp_current')), 'max': maximum, 'temp': number(state.get('hp_temporary')) or 0}


def detail(body):
    state, derived, combat = body.get('state') or {}, body.get('derived') or {}, body.get('combat') or {}
    slots, maximum = state.get('spell_slots'), derived.get('spell_slots')
    spells = []
    classes = ((body.get('data') or {}).get('progression') or {}).get('classes') or {}
    for value in classes.values() if isinstance(classes, dict) else ():
        known = (value or {}).get('spells') or {}
        for key in ('cantrips', 'prepared'):
            spells.extend(ref for ref in known.get(key) or [] if isinstance(ref, str))
    return {
        'spell_slots': [{'level': index + 1, 'remaining': number(left), 'max': number(top)}
            for index, (left, top) in enumerate(zip(slots or [], maximum or [])) if number(top)],
        'class_resources': {k: v for k, v in (state.get('class_resources') or {}).items() if type(v) is int},
        'hit_dice': {k: v for k, v in (state.get('hit_dice') or {}).items() if type(v) is int},
        'inventory': [{'ref': item.get('ref'), 'quantity': number(item.get('quantity')) or 1, 'equipped': item.get('equipped') is True}
            for item in (state.get('inventory') or [])[:100] if isinstance(item, dict) and isinstance(item.get('ref'), str)],
        'spells': spells[:100],
        'initiative_bonus': number(combat.get('initiative_bonus')),
        'spell_attack': number(derived.get('spell_attack')),
        'spell_save_dc': number(derived.get('spell_save_dc')),
    }


async def character_summary(sources, context, ref, owners, rid, *, full):
    try:
        body = await sources.character(ref, context, rid, owners=owners)
    except TableError as error:
        if error.status in (401, 403):
            raise
        return {'ref': ref, 'unavailable': True}
    derived, combat, state = body.get('derived') or {}, body.get('combat') or {}, body.get('state') or {}
    result = {'ref': ref, 'name': body.get('name') if isinstance(body.get('name'), str) else None,
        'owner_sub': owners.get(ref), 'hp': hit_points(body),
        # Progression sheets carry their armour class in `combat` (rpg-characters, YVE-537), simple sheets in `derived`.
        'ac': number(combat['armor_class'] if combat.get('armor_class') is not None else derived.get('armor_class')),
        'speed_ft': combat.get('walk_speed_ft') if type(combat.get('walk_speed_ft')) in (int, float) else None,
        'conditions': [c for c in state.get('conditions') or [] if isinstance(c, str)][:20],
        'level': number(derived.get('total_level'))}  # rpg-characters : niveau total, toutes classes
    if full:
        result['detail'] = detail(body)
    return result


async def npc_summary(sources, context, token, rid):
    try:
        body = await sources.npc(token['source_ref'], context, rid, resolve_rules=True)
    except TableError as error:
        if error.status in (401, 403):
            raise
        return {'token_id': token['id'], 'ref': token['source_ref'], 'unavailable': True}
    resolved = (body.get('resolved_rules') or {}).get('data') or {}
    return {'token_id': token['id'], 'ref': token['source_ref'], 'visibility': token['visibility'],
        'name': token['name'], 'stats': {k: resolved[k] for k in NPC_STATS if k in resolved}}


async def party_summary(sources, hub, context, session_id, snapshot, role, subject, rid):
    owners = await hub.owners(context, session_id, rid)
    refs = sorted(owners)[:MAX_CHARACTERS]
    characters = await asyncio.gather(*(character_summary(sources, context, ref, owners, rid,
        full=role == 'gm' or subject is not None and owners.get(ref) == subject) for ref in refs))
    result = {'characters': list(characters), 'npcs': []}
    if role == 'gm':
        tokens = [t for t in snapshot['tokens'] if t['source_ref'].startswith('codex:npc/')][:MAX_NPCS]
        result['npcs'] = list(await asyncio.gather(*(npc_summary(sources, context, t, rid) for t in tokens)))
    return result
