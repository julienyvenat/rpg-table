"""Montée de niveau valide d'un magicien, calculée depuis le catalogue RÉEL de rpg-rules (comme creation_choices).

Le contrat de progression est celui de rpg-characters : on construit une demande qu'il accepte (sorts conservés,
nouveaux sorts du grimoire, sous-classe et amélioration de caractéristique aux niveaux prévus), en privilégiant
Boule de feu (puis Nuage puant, zone durable) dès qu'elles sont accessibles.
"""
from uuid import uuid4

PREFERRED = ('spell/fireball', 'spell/stinking-cloud')


def wizard_advance(snapshot, current, level):
    mechanics = snapshot['data']['mechanics']
    domains, entities = mechanics['rules']['progression_choices'], mechanics['entities']
    cls = domains['classes']['class/wizard']
    rule = cls['spells_by_class_level'][str(level)]
    progression = current['data']['progression']
    old = progression['classes']['class/wizard']['spells']
    change = {'class_ref': 'class/wizard', 'choices': {}}
    for key, choice in cls['additional_choices_by_class_level'].get(str(level), {}).items():
        allowed = [ref for ref in choice['options']
                   if (choice.get('subset_of') != 'skill_proficiencies' or ref in progression['skill_proficiencies'])
                   and not (choice.get('exclude_already_expertise') and ref in progression['expertise'])]
        change['choices'][key] = allowed[:choice['count']]
    if level == cls['subclass']['class_level']:
        change['subclass_ref'] = cls['subclass']['options'][0]
    subclass_ref = change.get('subclass_ref') or progression['subclasses'].get('class/wizard')
    if str(level) in cls['feat_grants_by_class_level']:
        ability = 'intelligence' if progression['abilities']['intelligence'] <= 18 else next(
            name for name, value in progression['abilities'].items() if value <= 18)
        change['feat'] = {'ref': 'feat/ability-score-improvement', 'choices': {}, 'spells': {}, 'increases': {ability: 2}}
    spell_list = domains['spell_lists'][rule['list_ref']]
    options = sorted(ref for ref in spell_list if 1 <= entities[ref]['data']['level'] <= rule['maximum_spell_level'])
    book = list(old['spellbook'])
    for ref in [*PREFERRED, *options]:
        if len(book) >= len(old['spellbook']) + rule['spellbook_grants']:
            break
        if ref in options and ref not in book:
            book.append(ref)
    grant = domains['subclasses'].get(subclass_ref, {}).get('spellbook_grants_by_class_level', {}).get(str(level))
    if grant is not None:
        savant = [ref for ref in grant['options'] if ref not in book and ref in options][:grant['count']]
        change['savant_spells'] = savant
        book.extend(savant)
    cantrips = list(old['cantrips']) + [ref for ref in sorted(spell_list) if entities[ref]['data']['level'] == 0
                                        and ref not in old['cantrips']][:rule['cantrips'] - len(old['cantrips'])]
    prepared = list(old['prepared'])
    for ref in [*PREFERRED, *book]:
        if len(prepared) >= rule['prepared']:
            break
        if ref in book and ref not in prepared and ref in options:
            prepared.append(ref)
    change['spells'] = {'cantrips': cantrips, 'prepared': prepared, 'spellbook': book}
    return {'expected_version': current['version'], 'operation_id': str(uuid4()), 'change': change}
