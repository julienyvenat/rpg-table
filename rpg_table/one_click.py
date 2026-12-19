"""Jets en un clic, lot 1 : jets de la fiche et mode de dés mémorisé (JU-1, JU-6, JU-9).

- Les boutons de la fiche viennent de rpg-characters (`roll-options`) : la table relaie ceux d'un personnage à son
  joueur, ou au MJ ; personne d'autre. Fiche injoignable : liste vide signalée, la partie continue.
- Le mode de dés (`server` : dés de la table, `manual` : vrais dés) se règle pour la campagne par le MJ ; chaque joueur
  peut le changer pour lui. Le choix est gardé au serveur, donc retrouvé sur n'importe quel appareil.
- La défense de la cible (CA) d'une attaque ne part jamais vers un joueur : `hide_defense` la retire de ce qu'il reçoit.
"""
from datetime import datetime, timezone
from typing import Literal

from pydantic import Field
from sqlmodel import Field as SQLField, Session, SQLModel

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

CAMPAIGN = ''  # sujet du réglage de la campagne ; sinon, le sujet du joueur
DEFAULT = 'server'


class DiceModeSetting(SQLModel, table=True):
    campaign_ref: str = SQLField(primary_key=True)
    subject: str = SQLField(primary_key=True)
    mode: str
    updated_at: datetime


class DiceModeUpdate(Strict):
    scope: Literal['campaign', 'me']
    # `null` pour un joueur : revenir au mode de la campagne.
    mode: Literal['server', 'manual'] | None = Field(default=...)


def hide_defense(value):
    """Copie sans la valeur des CA (`target: {kind: ac, value}`) : un joueur sait seulement s'il touche."""
    if isinstance(value, dict):
        if value.get('kind') == 'ac' and 'value' in value:
            return {k: v for k, v in value.items() if k != 'value'}
        return {k: hide_defense(v) for k, v in value.items()}
    if isinstance(value, list):
        return [hide_defense(v) for v in value]
    return value


def hide_creature_hit_points(result, state):
    """A player's copy of a resolution without the hit points of a creature that is not a character: they stay with
    the GM, as in the state the players receive. `result` is already the player's own copy."""
    characters = {t['id'] for t in state['tokens'] if t['source_ref'].startswith('characters:')}
    for effect in [*((result.get('rules') or {}).get('effects') or []), *(result.get('unapplied') or [])]:
        if isinstance(effect, dict) and effect.get('brick') in ('outcome.damage', 'outcome.healing') \
                and effect.get('creature') not in characters:
            effect.pop('hit_points', None)
    return result


class OneClick:
    def __init__(self, rooms):
        self.rooms = rooms

    async def context(self, actor, session_id, rid):
        if actor.get('token_use') == 'tv':
            raise TableError(403)
        return await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)

    def modes(self, campaign, sub):
        with Session(self.rooms.store.engine) as db:
            own = db.get(DiceModeSetting, (campaign, sub))
            shared = db.get(DiceModeSetting, (campaign, CAMPAIGN))
        campaign_mode = shared.mode if shared else DEFAULT
        mine = own.mode if own else None
        return {'campaign': campaign_mode, 'mine': mine, 'effective': mine or campaign_mode}

    async def dice_mode(self, actor, session_id, rid):
        context = await self.context(actor, session_id, rid)
        return self.modes(context['campaign_ref'], actor['sub'])

    async def set_dice_mode(self, actor, session_id, body, rid):
        context = await self.context(actor, session_id, rid)
        campaign = context['campaign_ref']
        if body.scope == 'campaign' and (context['role'] != 'gm' or body.mode is None):
            raise TableError(403 if context['role'] != 'gm' else 422)
        subject = CAMPAIGN if body.scope == 'campaign' else actor['sub']
        with Session(self.rooms.store.engine) as db:
            row = db.get(DiceModeSetting, (campaign, subject))
            if body.mode is None:
                if row:
                    db.delete(row)
            elif row:
                row.mode, row.updated_at = body.mode, datetime.now(timezone.utc)
                db.add(row)
            else:
                db.add(DiceModeSetting(campaign_ref=campaign, subject=subject, mode=body.mode,
                                       updated_at=datetime.now(timezone.utc)))
            db.commit()
        return self.modes(campaign, actor['sub'])

    async def roll_options(self, actor, session_id, token, lang, rid):
        ranges = self.rooms.ranges
        context, current, _ = await ranges.sight(actor, session_id, rid, permission='read')
        # Ownership first: a player learns nothing about a token that is not theirs (hidden or missing alike).
        await ranges.own(actor, session_id, context, current, token, rid)
        mine = next((t for t in current['tokens'] if t['id'] == token), None)
        if mine is None or not mine['source_ref'].startswith('characters:character/'):
            raise TableError(422)
        ident = mine['source_ref'].removeprefix('characters:character/')
        try:
            options = await self.rooms.sources.read('characters', f'/api/v1/characters/{ident}/roll-options', rid,
                                                    params={'lang': lang})
        except TableError:
            return {'available': False, 'token': token, 'checks': [], 'attacks': []}
        return {'available': True, 'token': token, **options}
