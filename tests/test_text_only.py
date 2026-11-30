"""Univers sur un système absent de la plateforme (CDC « Créer un univers par chat », lot 8), avec le vrai hub.

Campagne en édition « text-only » : la table n'appelle pas rpg-rules, chaque action devient un renvoi au MJ
(`rules_absent`) et le contexte du navigateur signale les règles absentes avec le système nommé dans le codex."""
import asyncio

from sqlmodel import Session

from rpg_table.errors import TableError
from rpg_table.sources import Sources as RealSources
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_rules_engine import Rules, Sources, resolve, state, table  # noqa: F401 (fixtures)


def text_only(live):
    from rpg_hub.core.campaigns import Campaign
    with Session(live.accounts.engine) as db:
        campaign = db.get(Campaign, live.campaign.id)
        campaign.edition_id = 'text-only'
        db.add(campaign)
        db.commit()


def test_every_action_is_referred_to_the_gm_without_calling_rules(table):
    live, rules, (hero, _) = table
    text_only(live)
    version = state(live)['version']
    before = len(rules.requests)
    sent = resolve(live, {'kind': 'saving_throw', 'ability': 'dex', 'dc': 10, 'rollers': [hero], 'label': 'Esquive'})
    assert sent['outcome'] == 'gm_referral' and sent['rules']['referral'] == {'reason': 'rules_absent', 'rules': []}
    assert len(rules.requests) == before and state(live)['version'] == version  # jamais bloquant, rien d'appliqué
    listed = live.client.get(path(live, 'referrals'), headers=auth(live)).json()
    assert listed['total'] == 1 and listed['items'][0]['reason'] == 'rules_absent' and listed['items'][0]['label'] == 'Esquive'
    assert listed['items'][0]['id'] == sent['referral_id']


class Codex(Sources):
    def __init__(self, rules, universe):
        super().__init__(rules)
        self.universe, self.reads = universe, []

    async def read(self, service, path, rid, *, params=None):
        self.reads.append((service, path, params))
        if self.universe is None:
            raise TableError(503)
        return self.universe

    rules_notice = RealSources.rules_notice


def test_rules_notice_names_the_declared_system():
    asyncio.run(notice())


async def notice():
    sources = Codex(Rules(), {'id': 'universe/pact', 'edition_id': 'text-only', 'rules_system': 'Starfinder'})
    context = {'edition_id': 'text-only', 'universe_ref': 'codex:universe/pact', 'campaign_ref': 'campaign/x'}
    assert await sources.rules_notice(context, 'rid') == {'absent': True, 'system': 'Starfinder'}
    assert sources.reads == [('codex', '/api/v1/universes/pact', {'campaign_ref': 'campaign/x', 'lang': 'fr'})]
    # Codex injoignable : le signalement reste, seul le nom manque.
    sources.universe = None
    assert await sources.rules_notice(context, 'rid') == {'absent': True, 'system': None}
    # Univers avec règles : aucun appel au codex.
    sources.reads.clear()
    assert await sources.rules_notice(context | {'edition_id': 'dnd5e-srd-5.2.1'}, 'rid') == {'absent': False, 'system': None}
    assert sources.reads == []
