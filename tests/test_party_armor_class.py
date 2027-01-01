"""YVE-537 : la CA d'une fiche de progression arrive dans `combat.armor_class` (rpg-characters) ; le groupe l'affiche."""
import asyncio

from rpg_table.party import character_summary


class Sources:
    def __init__(self, body):
        self.body = body

    async def character(self, ref, context, rid, owners=None):
        return self.body


def summary(body):
    return asyncio.run(character_summary(Sources(body), {}, 'characters:character/a', {}, 'rid', full=False))


def test_progression_sheet_shows_the_armour_class_of_its_combat_parameters():
    assert summary({'name': 'Brunhild', 'derived': {'total_level': 1}, 'combat': {'armor_class': 16}})['ac'] == 16


def test_simple_sheet_keeps_its_derived_armour_class():
    assert summary({'name': 'Liora', 'derived': {'armor_class': 12}, 'combat': {}})['ac'] == 12
    assert summary({'name': 'Liora', 'derived': {}, 'combat': {'armor_class': None}})['ac'] is None
