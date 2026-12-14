"""Console de l'hôte (H-4 à H-7) : journal du MJ IA, commandes, relève et réglages de la partie.

Plusieurs Claude MJ (YVE-72, CM-19 à CM-21) : l'hôte nomme des MJ assistants (le Claude d'autres MJ de la campagne, qui
aident le principal sans jamais parler à la table) et un ordre de relève. Une relève annoncée (par la vigie quand le
Claude actif ne répond plus, par le MJ IA ou par l'hôte) est affichée sur la table, puis appliquée après
`RELIEF_GRACE_S` si l'hôte ne l'a pas annulée : la main passe au suivant de l'ordre qui peut la prendre.

Un seul journal et un seul jeu de commandes, quel que soit le MJ IA : l'interne (gm-agents, jeton de service) et
Claude MJ (YVE-71, le Claude d'un MJ de la campagne relayé par la passerelle de gm-agents, même jeton de service) passent
par `ai_actor`. L'hôte choisit lequel mène la partie (`ai.driver`, voir `claude_gm.py`). Le journal ne copie rien : il relit les écritures déjà durables de la
table (états, jets, messages privés, tours, résolutions et renvois au MJ) et y ajoute les commandes de l'hôte.

La suspension est appliquée côté serveur, à un seul endroit : toute écriture d'un MJ IA passe par `Hub.authorize`,
qui appelle `Console.gate`. Les tours en file attendent la reprise (`ActionStore.claim_action`).
"""
from copy import deepcopy
from datetime import datetime, timezone
from time import time
from typing import Literal
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL

from pydantic import Field as InputField, StrictBool, StrictInt, model_validator
from sqlalchemy import Column, JSON
from sqlmodel import SQLModel, Field, Session, select

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

RETURN_DELAY_DEFAULT = 15  # PS-16 : « de l'ordre de 15 à 20 minutes de jeu »
RETURN_DELAY_RANGE = (5, 120)
# Messages d'erreur guidés, lot 2 (ME-14) : tour d'un joueur déconnecté mis en pause, puis passé au bout de ce délai.
TURN_PAUSE_DEFAULT = 60
TURN_PAUSE_RANGE = (10, 600)
RELIEF_MAX = 6
ASSISTANTS_MAX = 4


def _grace():
    from rpg_table.claude_gm import bounded_env
    return bounded_env('TABLE_RELIEF_GRACE_S', 30, 0, 600)


# Délai laissé à l'hôte pour annuler ou rediriger un changement de MJ annoncé, avant qu'il ne s'applique (CM-21).
RELIEF_GRACE_S = _grace()


class ConsoleState(SQLModel, table=True):
    """Contrôle du MJ IA, ordre de relève et réglages de la partie ; aucune ligne = valeurs par défaut."""
    session_id: str = Field(primary_key=True)
    data: dict = Field(sa_column=Column(JSON, nullable=False))
    revision: int = 0


class ConsoleReceipt(SQLModel, table=True):
    """Reçu idempotent d'une commande de la console : même opération, même réponse."""
    session_id: str = Field(primary_key=True)
    actor_sub: str = Field(primary_key=True)
    operation_id: str = Field(primary_key=True)
    command_hash: str
    response: dict = Field(sa_column=Column(JSON, nullable=False))


def default_data():
    # driver : MJ IA qui mène quand controller = ai — l'interne (gm-agents) ou le Claude d'un MJ de la campagne (CM-18).
    return {'ai': {'suspended': False, 'controller': 'ai', 'updated_by': None, 'updated_at': None, 'reason': None,
                   'driver': 'internal', 'claude': None},
        'relief': {'order': [], 'pending': None},
        'settings': {'return_delay_minutes': RETURN_DELAY_DEFAULT, 'assistance': {'all': True, 'players': {}},
            'seeded': False}}


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def ai_actor(actor):
    """Le MJ IA agit avec le jeton de service de gm-agents : l'interne comme Claude MJ, relayé par la passerelle (YVE-71)."""
    return isinstance(actor, dict) and actor.get('token_use') == 'service'


def ai_subject(sub):
    return isinstance(sub, str) and sub.startswith('service/')


# ---- commandes ----

class Operation(Strict):
    operation_id: UUID


class Driver(Operation):
    """Quel MJ IA mène la partie : l'interne, ou le Claude d'un MJ de la campagne (CM-18), désigné par son sujet."""
    driver: Literal['internal', 'claude']
    operator: str | None = InputField(default=None, min_length=1, max_length=200, strict=True)

    @model_validator(mode='after')
    def checked(self):
        if (self.driver == 'claude') != (self.operator is not None):
            raise ValueError('Claude names the member whose Claude runs the game; the internal AI GM names nobody')
        return self


class Suspend(Operation):
    reason: str | None = InputField(default=None, max_length=200, strict=True)


class Undo(Operation):
    entry_id: str = InputField(pattern=r'^(state|action|narration)/[0-9a-f-]{36}$')
    expected_version: StrictInt = InputField(ge=1)


class ReliefEntry(Strict):
    """Un MJ de relève : MJ IA interne, Claude d'un membre ou MJ humain (CM-21)."""
    kind: Literal['ai', 'claude', 'human']
    subject: str | None = InputField(default=None, min_length=1, max_length=200, strict=True)

    @model_validator(mode='after')
    def checked(self):
        if (self.kind == 'ai') != (self.subject is None):
            raise ValueError('A member is required for Claude and human GMs, never for the internal AI GM')
        return self


class ReliefOrder(Operation):
    order: list[ReliefEntry] = InputField(max_length=RELIEF_MAX)


class ReliefAnnounce(Operation):
    to: ReliefEntry | None = None


class ReliefDecision(Operation):
    decision: Literal['cancel', 'choose']
    to: ReliefEntry | None = None

    @model_validator(mode='after')
    def checked(self):
        if (self.decision == 'choose') != (self.to is not None):
            raise ValueError('Choose names the new GM; cancel names nobody')
        return self


class Assistants(Operation):
    """MJ assistants (CM-19) : le Claude d'autres MJ de la campagne, désignés par leur sujet ; liste complète à chaque fois."""
    assistants: list[str] = InputField(max_length=ASSISTANTS_MAX)

    @model_validator(mode='after')
    def checked(self):
        if len(set(self.assistants)) != len(self.assistants) or any(
                not isinstance(sub, str) or not 1 <= len(sub) <= 200 for sub in self.assistants):
            raise ValueError('Assistants are distinct member subjects')
        return self


class ProviderSide(Strict):
    """Un fournisseur de la chaîne de l'hôte (hub) : le membre, sa façon et son modèle ; jamais de clé ni de montant."""
    member: str | None = InputField(default=None, max_length=80, strict=True)
    user_id: str = InputField(min_length=1, max_length=200, strict=True)
    provider: Literal['claude_api', 'openrouter', 'claude_subscription']
    model: str | None = InputField(default=None, max_length=120, strict=True)
    model_name: str | None = InputField(default=None, max_length=120, strict=True)


class ProviderRelief(Operation):
    """Relève du fournisseur de la partie annoncée par gm-agents (CDC Fournisseurs d'IA en production, lot 4) : raison,
    fournisseur précédent et suivant (aucun : plus de relève, l'hôte reprend la main)."""
    reason: Literal['cap', 'withdrawn', 'key_refused', 'provider_error', 'host']
    at: str = InputField(min_length=1, max_length=40, strict=True)
    from_provider: ProviderSide | None = None
    to_provider: ProviderSide | None = None


class SettingsUpdate(Operation):
    return_delay_minutes: StrictInt | None = InputField(default=None, ge=RETURN_DELAY_RANGE[0], le=RETURN_DELAY_RANGE[1])
    assistance_all: StrictBool | None = None
    # Exception par joueur (sujet du compte) : true / false, ou null pour revenir au réglage de tous.
    assistance_players: dict[str, StrictBool | None] | None = InputField(default=None, max_length=24)
    turn_pause_seconds: StrictInt | None = InputField(default=None, ge=TURN_PAUSE_RANGE[0], le=TURN_PAUSE_RANGE[1])


class SeedSettings(Strict):
    """Réglages choisis à la création de la partie dans le hub, appliqués une seule fois (PS-17, CM-24)."""
    return_delay_minutes: StrictInt = InputField(default=RETURN_DELAY_DEFAULT, ge=RETURN_DELAY_RANGE[0], le=RETURN_DELAY_RANGE[1])
    assistance_all: StrictBool = True


def digest(kind, command):
    from rpg_table.action_store import digest as hashed
    return hashed({'kind': kind, 'body': command.model_dump(mode='json')})


# ---- vues ----

def entry_label(entry):
    return {'ai': 'MJ IA interne', 'claude': 'Claude', 'human': 'MJ humain'}[entry['kind']]


def settings_view(data):
    settings = data['settings']
    return {'return_delay_minutes': settings['return_delay_minutes'],
        'assistance': {'all': settings['assistance']['all'], 'players': dict(settings['assistance']['players'])},
        'turn_pause_seconds': settings.get('turn_pause_seconds', TURN_PAUSE_DEFAULT)}


def ai_driver(ai):
    """Données d'une console antérieure à YVE-71 : MJ IA interne."""
    return ai.get('driver', 'internal'), ai.get('claude')


def console_view(row_data, revision, *, link_ready=False):
    data = row_data
    driver, claude = ai_driver(data['ai'])
    return {'revision': revision, 'ai': {k: data['ai'][k] for k in ('suspended', 'controller', 'updated_by', 'updated_at', 'reason')}
            | {'driver': driver, 'claude': deepcopy(claude), 'assistants': deepcopy(data['ai'].get('assistants', []))},
        'relief': deepcopy(data['relief']), 'settings': settings_view(data), 'agents_ready': link_ready,
        'undo_turn': bool((data.get('guard') or {}).get('undo'))}


def current_entry(ai):
    """Le MJ qui a la main, sous la forme d'une entrée de l'ordre de relève (None : un MJ humain sans sujet connu)."""
    driver, claude = ai_driver(ai)
    if ai['controller'] == 'human':
        return None
    if driver == 'claude' and claude:
        return {'kind': 'claude', 'subject': claude['operator_sub']}
    return {'kind': 'ai', 'subject': None}


def same(a, b):
    return bool(a and b) and a['kind'] == b['kind'] and a.get('subject') == b.get('subject')


def drop_relief(data):
    """Une décision de l'hôte sur le MJ IA (reprise en main, suspension, reprise, choix du MJ) annule la relève annoncée :
    l'hôte a choisi. Rend vrai s'il y en avait une."""
    if data['relief']['pending'] is None:
        return False
    data['relief']['pending'] = None
    return True


def control_key(ai):
    """Qui a la main : la relève n'est appliquée que si rien n'a changé depuis son annonce."""
    return current_entry(ai), ai['suspended'], ai['controller']


def handover_public(phase, entry=None):
    """« Changement de MJ » sur tous les écrans (CM-21) : la phase et le genre de MJ suivant, sans autre détail."""
    return 'ai.handover', {'phase': phase, 'to': entry['kind'] if entry else None}, 'public'


RELIEF_REASONS = {'cap': 'plafond atteint', 'withdrawn': 'accord retiré', 'key_refused': 'clé refusée ou crédit épuisé',
                  'provider_error': 'erreur du fournisseur', 'host': 'demandée par l’hôte'}


def provider_view(side):
    """Le fournisseur qui fait tourner le MJ IA, sous la forme du contexte du hub (FIP-21) ; aucun montant."""
    return {'mode': side['provider'], 'model': side.get('model'), 'model_name': side.get('model_name'), 'member': side.get('member'),
            'user_id': side['user_id'], 'recipient': 'openrouter' if side['provider'] == 'openrouter' else 'anthropic',
            'accepted': True}


def internal_again(data):
    """Le MJ IA interne reprend la main après un passage de main (hôte ou Claude d'un membre) : gm-agents repart du
    fournisseur principal ; les écrans reviennent au choix du hub. Une relève vers une clé reste affichée."""
    provider = data.get('provider') or {}
    current = provider.get('current')
    if provider.get('relieved') and (current is None or current['mode'] == 'claude_subscription'):
        data.pop('provider')


def provider_label(side):
    if side is None:
        return 'l’hôte reprend la main'
    who = side.get('member') or side['user_id']
    return f'abonnement Claude de {who}' if side['provider'] == 'claude_subscription' else f'clé de {who}'


def relief_summary(payload):
    """Journal de relève de l'hôte (CDC §9) : raison, fournisseur précédent et suivant ; jamais de montant."""
    before = payload.get('from')
    return (f"Relève du fournisseur ({RELIEF_REASONS.get(payload.get('reason'), payload.get('reason'))}) : "
            + (provider_label(before) + ' → ' if before else '') + provider_label(payload.get('to')))


def assistance_enabled(data, subject):
    """CM-24 : réglage du joueur s'il existe, sinon celui de tous."""
    assistance = data['settings']['assistance']
    return assistance['players'].get(subject, assistance['all'])


MODE_NAMES = {'narration': 'Narration', 'exploration': 'Exploration', 'combat': 'Combat'}
STATE_LABELS = {'mode.set': 'Mode', 'notes.update': 'Notes du scénario', 'fog.update': 'Brouillard', 'element.create': 'Élément ajouté',
    'element.update': 'Élément modifié', 'element.delete': 'Élément supprimé', 'token.move': 'Pion déplacé',
    'combat.start': 'Combat lancé', 'combat.next': 'Tour suivant', 'combat.end': 'Combat terminé',
    'combat.end_turn': 'Fin de tour', 'clock.advanced': 'Horloge avancée', 'rules.applied': 'Effets des règles appliqués',
    'rules.turn': 'Fin d’états en début de tour', 'zones.triggered': 'Zone d’effet déclenchée', 'console.undo': 'Action annulée par l’hôte',
    'session.pause': 'Partie en pause', 'session.resume': 'Partie reprise', 'session.end': 'Partie terminée'}
ZONE_STEPS = {'placed': 'posée', 'applied': 'appliquée', 'cancelled': 'annulée', 'revealed': 'révélée', 'ended': 'terminée'}
TURN_LABELS = {'agent.turn.started': 'Tour du MJ IA commencé', 'agent.intent': 'Intention comprise', 'agent.rule.cited': 'Règle citée',
    'agent.effect.proposed': 'Effet proposé', 'agent.effect.applied': 'Effet appliqué', 'agent.effect.rejected': 'Effet refusé',
    'agent.resolution.warning': 'Avertissement de résolution', 'agent.resolution.refused': 'Résolution refusée',
    'agent.narration.corrected': 'Narration corrigée par le MJ IA', 'agent.hidden_roll.narrated': 'Jet caché raconté',
    'agent.narration': 'Narration', 'agent.error': 'Erreur du MJ IA', 'agent.turn.completed': 'Tour du MJ IA terminé',
    'agent.turn.cancelled': 'Tour du MJ IA annulé', 'action.queued': 'Action de joueur en file',
    'action.running': 'Le MJ IA traite l’action', 'action.completed': 'Action traitée', 'action.failed': 'Action en échec',
    'action.cancelled': 'Action annulée', 'action.cancel_requested': 'Annulation demandée', 'action.uncertain': 'Résultat à vérifier',
    'agent.provider.waiting': 'Le fournisseur du MJ IA tarde', 'agent.provider.retrying': 'Nouvel essai auprès du fournisseur du MJ IA'}
COMMAND_LABELS = {'console.suspended': 'MJ IA suspendu', 'console.resumed': 'MJ IA repris', 'console.taken_over': 'L’hôte reprend la main',
    'console.driver': 'MJ IA choisi', 'ai.alert': 'Le MJ IA ne répond plus', 'ai.summary': 'Résumé de session écrit',
    'console.relief': 'Ordre de relève modifié', 'console.relief_announced': 'Changement de MJ annoncé',
    'console.relief_cancelled': 'Changement de MJ annulé', 'console.relief_chosen': 'Autre MJ choisi pour la relève',
    'console.relief_applied': 'Changement de MJ appliqué', 'console.relief_withdrawn': 'Changement de MJ retiré : le MJ actif est revenu',
    'console.relief_failed': 'Relève impossible : personne dans l’ordre ne peut prendre la main',
    'console.assistants': 'MJ assistants choisis', 'console.settings': 'Réglages de la partie modifiés',
    'console.provider_relief': 'Relève du fournisseur du MJ IA', 'console.retried': 'Tour du MJ IA relancé',
    'console.relieved': 'Relève du fournisseur demandée'}
# Garde-fous de table (lot 6, GF-24) : motifs de refus de la relecture d'un tour (codes de gm-agents, jamais un nom).
REVIEW_REASONS = {'npc_dead': 'PNJ mort', 'npc_absent': 'PNJ absent de la scène', 'secret_unrevealed': 'secret pas encore révélé',
    'theme_line': 'thème en ligne', 'theme_veil_described': 'thème voilé décrit'}
REVIEW_VERDICTS = {'rewritten': 'tour réécrit', 'stripped': 'passage retiré', 'late': 'refus tardif, corrigé dans ce tour'}
# A state change whose effects also live outside the table (character sheets) cannot be undone from here.
NOT_UNDOABLE = {'rules.applied', 'zones.triggered', 'console.undo', 'session.pause', 'session.resume', 'session.end'}


def short(text, size=160):
    text = str(text or '').strip()
    return text if len(text) <= size else text[:size - 1] + '…'


def actor_kind(sub, ai_subjects):
    return 'ai' if ai_subject(sub) or sub in ai_subjects else 'human'


class Console:
    def __init__(self, rooms):
        self.rooms, self.store, self.hub = rooms, rooms.store, rooms.hub

    # ---- persistance ----
    def read(self, db, session):
        row = db.get(ConsoleState, session)
        return (deepcopy(row.data), row.revision) if row else (default_data(), 0)

    def data(self, session):
        with self.store.lock, Session(self.store.engine) as db:
            return self.read(db, session)[0]

    def turn_pause_seconds(self, session):
        return self.data(session)['settings'].get('turn_pause_seconds', TURN_PAUSE_DEFAULT)

    def suspended(self, db, session):
        row = db.get(ConsoleState, session)
        return bool(row and row.data['ai']['suspended'])

    def gate(self, actor, session, permission):
        """Écriture d'un MJ IA suspendu ou dont l'hôte a repris la main : 409 avec un code stable."""
        if permission == 'read' or not ai_actor(actor):
            return
        with self.store.lock, Session(self.store.engine) as db:
            if self.suspended(db, session):
                raise TableError(409, code='ai_gm_suspended')

    def apply(self, session, campaign, actor_sub, kind, command, change, event=None):
        """Applique `change(data)` et l'activité du journal dans une seule transaction, une fois par opération."""
        from rpg_table.store import RoomRecord
        operation = str(command.operation_id)
        hashed = digest(kind, command)
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            room = db.get(RoomRecord, session)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            old = db.get(ConsoleReceipt, (session, actor_sub, operation))
            if old:
                if old.command_hash != hashed:
                    raise TableError(409)
                return old.response, None
            if self.store.any_operation_used(db, session, actor_sub, operation):
                raise TableError(409)
            data, revision = self.read(db, session)
            data = change(data)
            row = db.get(ConsoleState, session) or ConsoleState(session_id=session, data=data)
            row.data, row.revision = data, revision + 1
            response = console_view(data, row.revision) | {'operation_id': operation}
            activities = self.activities(db, room, actor_sub, event(data) if event else [])
            db.add_all([row, ConsoleReceipt(session_id=session, actor_sub=actor_sub, operation_id=operation,
                command_hash=hashed, response=response)])
            db.commit()
            from rpg_table.actions import activity_view
            return response, [activity_view(a) for a in activities]

    def activities(self, db, room, actor_sub, events):
        """Un événement (type, payload, visibilité) ou plusieurs : journal de la console et écrans des joueurs."""
        events = [events] if isinstance(events, tuple) else events
        return [self.store._activity(db, room, actor_sub, type_, payload, visibility) for type_, payload, visibility in events]

    def system_apply(self, session, change, event):
        """Changement décidé par la table elle-même (vigie, relève) : pas d'opération ni de reçu. `change` rend None
        quand il n'y a rien à faire ; rien n'est alors écrit."""
        from rpg_table.actions import activity_view
        from rpg_table.store import RoomRecord
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            room = db.get(RoomRecord, session)
            if room is None:
                return None, []
            data, revision = self.read(db, session)
            data = change(data)
            if data is None:
                return None, []
            row = db.get(ConsoleState, session) or ConsoleState(session_id=session, data=data)
            row.data, row.revision = data, revision + 1
            activities = self.activities(db, room, 'service/table', event(data))
            db.add(row); db.commit()
            return data, [activity_view(a) for a in activities]

    def replay(self, session, actor_sub, kind, command):
        """Reçu d'une commande déjà appliquée (même opération, même contenu), sans rien rejouer ; 409 si l'opération
        a servi à autre chose. None : commande nouvelle."""
        operation = str(command.operation_id)
        with self.store.lock, Session(self.store.engine) as db:
            old = db.get(ConsoleReceipt, (session, actor_sub, operation))
            if old:
                if old.command_hash != digest(kind, command):
                    raise TableError(409)
                return old.response
            if self.store.any_operation_used(db, session, actor_sub, operation):
                raise TableError(409)
        return None

    def amend(self, session, actor_sub, command, extra):
        """Complète le reçu avec le résultat des effets de bord (gm-agents prévenu ou non), rendu tel quel au rejeu."""
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = db.get(ConsoleReceipt, (session, actor_sub, str(command.operation_id)))
            row.response = row.response | extra
            db.add(row); db.commit()
            return row.response

    def seed(self, session, settings):
        """Réglages du hub à la création (PS-17, CM-24) : posés une fois, jamais par-dessus ceux de la console."""
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            data, revision = self.read(db, session)
            if data['settings']['seeded']:
                return False
            data['settings'].update(return_delay_minutes=settings.return_delay_minutes, seeded=True)
            data['settings']['assistance']['all'] = settings.assistance_all
            row = db.get(ConsoleState, session) or ConsoleState(session_id=session, data=data)
            row.data, row.revision = data, revision + 1
            db.add(row); db.commit()
            return True

    # ---- autorité ----
    async def host(self, actor, session, rid, *, write=False):
        """H-1 : console réservée à l'hôte, c'est-à-dire un MJ humain de la campagne (jamais un MJ IA, un joueur ou la TV)."""
        if actor.get('token_use') != 'user':
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='write' if write else 'read', gm=True, running=False)
        self.store.snapshot(session, context['campaign_ref'], role='gm')
        return context

    async def host_or_stand_in(self, actor, session, rid):
        """Boutons de l'hôte (ME-5) : l'hôte, ou son remplaçant pendant son absence (ME-15, ME-16). Le remplaçant
        n'obtient ni la vue omnisciente ni les autres commandes de la console."""
        try:
            return await self.host(actor, session, rid, write=True), False
        except TableError as error:
            if error.status != 403 or actor.get('token_use') != 'user' or self.rooms.stand_in(session) != actor['sub']:
                raise
        context = await self.hub.authorize(actor, session, rid, permission='write', running=False)
        self.store.snapshot(session, context['campaign_ref'])
        return context, True

    def link_ready(self, session):
        link = self.store.agent_link(session)
        return bool(link and link.status == 'ready')

    async def view(self, actor, session, rid):
        await self.host(actor, session, rid)
        data, revision = self.state(session)
        return console_view(data, revision, link_ready=self.link_ready(session))

    def state(self, session):
        with self.store.lock, Session(self.store.engine) as db:
            return self.read(db, session)

    async def settings(self, actor, session, rid):
        """Réglages lus par le MJ (humain ou IA) : délai de retour au scénario et aide du joueur (consommés par YVE-79, YVE-72)."""
        context = await self.hub.authorize(actor, session, rid, permission='read', gm=True, running=False)
        self.store.snapshot(session, context['campaign_ref'], role='gm')
        data = self.data(session)
        players = [p['user_id'] for p in context.get('participants', []) if p.get('role') == 'player' and p.get('user_id')]
        return settings_view(data) | {'effective': {sub: assistance_enabled(data, sub) for sub in players}}

    # ---- commandes du MJ IA (H-5) ----
    async def broadcast(self, session, events):
        from rpg_table.realtime import Room
        for event in events if isinstance(events, list) else [events]:
            if event:
                await self.rooms.broadcast(self.rooms.rooms.setdefault(session, Room()), event)

    async def ai_command(self, actor, session, command, rid, *, action):
        context = await self.host(actor, session, rid, write=True)
        if context['gm_type'] != 'ai':
            raise TableError(409, code='human_gm_session')
        agents = self.rooms.agents
        link = self.store.agent_link(session)
        old = self.replay(session, actor['sub'], 'ai.' + action, command)
        if old is not None:
            return old  # a retried command never cancels turns nor calls gm-agents again
        if action == 'resume' and link and link.status == 'ready':
            # Reprise : gm-agents d'abord, sinon un tour serait refusé juste après la reprise annoncée.
            await agents.client.request('POST', f'/sessions/{link.gm_session_id}/resume', rid,
                body={'subject_sub': actor['sub'], 'operation_id': agents.control_operation('ai-resume', session, actor['sub'], command.operation_id)})
            context = await self.host(actor, session, rid, write=True)
        stamp = now()
        dropped = []

        def change(data):
            ai = data['ai']
            dropped.append(drop_relief(data))
            if action == 'resume':
                # resumed_at : les actions restées en file pendant la pause ne comptent leur attente qu'à partir d'ici.
                ai.update(suspended=False, controller='ai', reason=None, resumed_at=time())
                if ai_driver(ai)[0] == 'internal':  # le Claude d'un membre qui menait garde la main
                    internal_again(data)
            else:
                ai.update(suspended=True, controller='human' if action == 'take_over' else ai['controller'],
                    reason=getattr(command, 'reason', None))
            ai.update(updated_by=actor['sub'], updated_at=stamp)
            return data

        type_ = {'suspend': 'console.suspended', 'resume': 'console.resumed', 'take_over': 'console.taken_over'}[action]
        def event(data):
            # Public : les joueurs voient que le MJ IA est en pause ou que l'hôte a repris la main, rien d'autre.
            events = [(type_, public_control(data['ai']), 'public')]
            if dropped[-1]:
                events += [('console.relief_cancelled', {'pending': None}, 'gm'), handover_public('cancelled')]
            return events
        response, activity = self.apply(session, context['campaign_ref'], actor['sub'], 'ai.' + action, command, change, event)
        await self.broadcast(session, activity)
        synced = bool(link and link.status == 'ready')
        if action != 'resume':
            synced = await self.stop_turns(actor, session, command, rid, link)
        # La table fait foi (garde et file) ; gm-agents est prévenu en plus, l'hôte voit s'il l'a été.
        return self.amend(session, actor['sub'], command, {'agents_synced': synced})

    async def provider_relief(self, actor, session, command, rid):
        """Relève du fournisseur de la partie (lot 4, FIP-17 à FIP-19), annoncée par gm-agents seul : tous les écrans
        l'apprennent sans montant ni raison (« Le MJ IA continue avec la clé de Léa ») ; le journal de l'hôte garde la
        raison et le fournisseur précédent. Sans relève, l'hôte reprend la main ; vers l'abonnement Claude d'un MJ de la
        campagne, son Claude mène (sinon l'hôte). Jamais d'erreur technique montrée aux joueurs."""
        if not ai_actor(actor) or actor.get('sub') != 'service/gm-agents':
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='write', gm=True, running=False)
        self.store.snapshot(session, context['campaign_ref'], role='gm')
        if context['gm_type'] != 'ai':
            raise TableError(409, code='human_gm_session')
        to = command.to_provider.model_dump(mode='json') if command.to_provider else None
        before = command.from_provider.model_dump(mode='json') if command.from_provider else None
        outcome = 'human' if to is None else 'key' if to['provider'] != 'claude_subscription' else (
            'claude' if (await self.members(context, session, rid)).get(to['user_id']) == 'gm' else 'human')
        stamp = now()

        def change(data):
            ai = data['ai']
            data['provider'] = {'relieved': True, 'current': provider_view(to) if outcome != 'human' else None}
            if outcome == 'key':
                return data
            drop_relief(data)
            if outcome == 'claude':
                ai.update(driver='claude', claude={'operator_sub': to['user_id'], 'since': stamp, 'by': 'provider_relief'},
                          suspended=False, controller='ai', reason=None)
                ai['assistants'] = [a for a in ai.get('assistants', []) if a['operator_sub'] != to['user_id']]
            else:
                ai.update(suspended=True, controller='human', reason='provider_relief')
            ai.update(updated_by=actor['sub'], updated_at=stamp)
            return data

        def event(data):
            public = {'outcome': outcome}
            if outcome != 'human':
                view = provider_view(to)
                public |= {key: view[key] for key in ('member', 'mode', 'model', 'model_name', 'recipient')}
            events = [('console.provider_relief', {'at': command.at, 'reason': command.reason, 'from': before, 'to': to,
                                                   'outcome': outcome}, 'gm'),
                      ('ai.provider_relief', public, 'public')]
            if outcome == 'human':
                events += [('console.taken_over', public_control(data['ai']), 'public'), handover_public('applied', {'kind': 'human'})]
            elif outcome == 'claude':
                events += [('console.driver', public_control(data['ai']), 'public'), handover_public('applied', {'kind': 'claude'})]
            return events
        response, activity = self.apply(session, context['campaign_ref'], actor['sub'], 'ai.provider_relief', command,
                                        change, event)
        await self.broadcast(session, activity)
        claude = getattr(self.rooms, 'claude', None)
        if activity and outcome == 'claude' and claude is not None:
            await claude.release(session)
        return response

    async def driver_command(self, actor, session, command, rid):
        """Choisir le MJ IA : l'interne, ou le Claude d'un MJ de la campagne (CM-18 ; la passerelle n'accepte que le profil MJ).

        Les actions que Claude avait prises sans y répondre reviennent en file pour le MJ IA suivant (jamais de blocage,
        CM-15) ; les joueurs sont informés que leurs messages passent par le compte Claude d'un membre (§15, 25/11)."""
        context = await self.host(actor, session, rid, write=True)
        if context['gm_type'] != 'ai':
            raise TableError(409, code='human_gm_session')
        if command.driver == 'claude':
            members = await self.members(context, session, rid)
            if members.get(command.operator) != 'gm':
                raise TableError(422, code='claude_operator_not_gm')
        old = self.replay(session, actor['sub'], 'ai.driver', command)
        if old is not None:
            return old
        stamp = now()
        dropped = []

        def change(data):
            ai = data['ai']
            dropped.append(drop_relief(data))
            ai['driver'] = command.driver
            if command.driver == 'internal':
                internal_again(data)
            ai['claude'] = {'operator_sub': command.operator, 'since': stamp, 'by': actor['sub']} if command.driver == 'claude' else None
            # Une seule voix narrative (CM-19) : le nouveau principal n'est plus assistant.
            ai['assistants'] = [a for a in ai.get('assistants', []) if a['operator_sub'] != command.operator]
            ai.update(updated_by=actor['sub'], updated_at=stamp)
            return data
        response, activity = self.apply(session, context['campaign_ref'], actor['sub'], 'ai.driver', command, change,
            lambda data: [('console.driver', public_control(data['ai']), 'public')]
            + ([('console.relief_cancelled', {'pending': None}, 'gm'), handover_public('cancelled')] if dropped[-1] else []))
        await self.broadcast(session, activity)
        claude = getattr(self.rooms, 'claude', None)
        if claude is not None:
            await claude.release(session)
        return response

    async def assistants_command(self, actor, session, command, rid):
        """MJ assistants (CM-19) : le Claude d'autres MJ de la campagne joue des PNJ, gère des monstres ou surveille les
        règles en proposant au principal ; il ne parle jamais à la table (la table le refuse) et le principal garde le
        dernier mot."""
        context = await self.host(actor, session, rid, write=True)
        if context['gm_type'] != 'ai':
            raise TableError(409, code='human_gm_session')
        if command.assistants:
            members = await self.members(context, session, rid)
            if any(members.get(sub) != 'gm' for sub in command.assistants):
                raise TableError(422, code='claude_operator_not_gm')
        old = self.replay(session, actor['sub'], 'ai.assistants', command)
        if old is not None:
            return old
        stamp = now()

        def change(data):
            ai = data['ai']
            driver, claude = ai_driver(ai)
            if driver == 'claude' and claude and claude['operator_sub'] in command.assistants:
                raise TableError(422, code='claude_assistant_is_principal')
            kept = {a['operator_sub']: a for a in ai.get('assistants', [])}
            ai['assistants'] = [kept.get(sub) or {'operator_sub': sub, 'since': stamp, 'by': actor['sub']}
                                for sub in command.assistants]
            return data
        response, activity = self.apply(session, context['campaign_ref'], actor['sub'], 'ai.assistants', command, change,
            lambda data: ('console.assistants', {'assistants': [a['operator_sub'] for a in data['ai']['assistants']]}, 'gm'))
        await self.broadcast(session, activity)
        claude = getattr(self.rooms, 'claude', None)
        if claude is not None:
            claude.signal(session).set()  # un assistant retiré l'apprend à son appel d'attente en cours
        return response

    # ---- MJ IA muet (Messages d'erreur guidés, lot 1, ME-5 et ME-11) ----
    async def ai_retry(self, actor, session, command, rid):
        """« Réessayer » : le dernier tour de joueur, échoué, coupé par le délai ou encore en cours (MJ IA muet), est
        rejoué tel quel ; un tour en cours est d'abord annulé. Les joueurs n'ont pas ce bouton (H-1)."""
        context = await self.host(actor, session, rid, write=True)
        if context['gm_type'] != 'ai':
            raise TableError(409, code='human_gm_session')
        old = self.replay(session, actor['sub'], 'ai.retry', command)
        if old is not None:
            return old
        target = self.retry_target(session)
        if target is None:
            raise TableError(409, code='nothing_to_retry')
        refusal = self.store.replay_refusal(target)
        if refusal:
            raise TableError(409, code=refusal)
        return await self.replay_turn(actor, session, context, command, rid, 'ai.retry', target, True, {})

    async def ai_relieve(self, actor, session, command, rid):
        """« Passer à la relève » : gm-agents relève tout de suite le fournisseur de la partie (annoncé à tous comme
        toute relève), puis le tour est rejoué avec le suivant, s'il peut l'être sans rien appliquer deux fois. Plus de
        relève : gm-agents a passé la main à l'hôte (FIP-19), le tour en cours est arrêté et rien n'est rejoué. 409
        `relief_unavailable` sans chaîne de fournisseurs (fournisseur du serveur)."""
        context = await self.host(actor, session, rid, write=True)
        if context['gm_type'] != 'ai':
            raise TableError(409, code='human_gm_session')
        old = self.replay(session, actor['sub'], 'ai.relieve', command)
        if old is not None:
            return old
        link = self.store.agent_link(session)
        if not link or link.status != 'ready':
            raise TableError(409, code='relief_unavailable')
        target = self.retry_target(session)
        # Une relève par tour visé, quel que soit le MJ ou le clic : un second clic sauterait un fournisseur de la chaîne.
        operation = (str(uuid5(NAMESPACE_URL, f'rpg-table:ai-relieve-turn:{session}:{target.id}')) if target is not None
                     else self.rooms.agents.control_operation('ai-relieve', session, actor['sub'], command.operation_id))
        try:
            reply = await self.rooms.agents.client.request('POST', f'/sessions/{link.gm_session_id}/provider-relief', rid,
                body={'subject_sub': actor['sub'], 'operation_id': operation})
        except TableError as error:
            # gm-agents ne refuse cette demande (409) que pour une partie sans chaîne de fournisseurs.
            raise TableError(409, code='relief_unavailable') if error.status == 409 else error
        outcome = 'key' if reply.get('outcome') == 'key' else 'human'
        refusal = self.store.replay_refusal(target) if outcome == 'key' and target is not None else None
        if refusal:
            # Le tour a déjà changé la table : ni coupé ni rejoué. En cours, il finit avec le fournisseur suivant ;
            # échoué, l'hôte le termine en MJ humain (message guidé `refusal`).
            return await self.replay_turn(actor, session, context, command, rid, 'ai.relieve', None, False,
                                          {'outcome': outcome, 'refusal': refusal})
        return await self.replay_turn(actor, session, context, command, rid, 'ai.relieve', target, outcome == 'key',
                                      {'outcome': outcome})

    def retry_target(self, session):
        if self.suspended_now(session):
            raise TableError(409, code='ai_gm_suspended')
        return self.store.retry_target(session)

    def suspended_now(self, session):
        with self.store.lock, Session(self.store.engine) as db:
            return self.suspended(db, session)

    async def replay_turn(self, actor, session, context, command, rid, kind, target, again, extra):
        """Arrête le tour `target` s'il tourne encore, le remet en file si `again`, puis écrit le reçu et le journal de
        l'hôte. Les effets de bord passent avant le reçu : rejouée après un échec, la commande les refait (la copie du
        tour a une opération dérivée, donc unique)."""
        from contextlib import suppress
        from rpg_table.actions import Operation as ActionOperation
        retried = None
        if target is not None and target.status == 'running':
            operation = uuid5(NAMESPACE_URL, f'rpg-table:console-retry-stop:{session}:{command.operation_id}')
            with suppress(TableError):
                await self.rooms.agents.cancel(actor, session, target.id, ActionOperation(operation_id=operation), rid)
        if target is not None and again:
            row, event = self.store.requeue_action(session, target.id)
            await self.broadcast(session, event)
            retried = 'action/' + row.id
            self.rooms.agents.origins[row.id] = rid  # page santé (ME-6) : le tour relancé garde l'identifiant de la requête
        type_ = 'console.retried' if kind == 'ai.retry' else 'console.relieved'
        payload = extra | {'action_id': 'action/' + target.id if target else None, 'retried': retried}
        response, activity = self.apply(session, context['campaign_ref'], actor['sub'], kind, command, lambda data: data,
                                        lambda data: (type_, payload, 'gm'))
        await self.broadcast(session, activity)
        return self.amend(session, actor['sub'], command, extra | {'retried': retried})

    async def stop_turns(self, actor, session, command, rid, link):
        """Suspendre arrête le tour en cours (annulation demandée) ; les actions en file attendent la reprise."""
        from contextlib import suppress
        from rpg_table.actions import AgentAction, Operation as ActionOperation
        agents = self.rooms.agents
        with self.store.lock, Session(self.store.engine) as db:
            running = db.exec(select(AgentAction).where(AgentAction.session_id == session, AgentAction.kind == 'action',
                AgentAction.status.in_(['running', 'uncertain']), AgentAction.cancel_requested == False)).all()  # noqa: E712
        for row in running:
            operation = uuid5(NAMESPACE_URL, f'rpg-table:console-stop:{session}:{command.operation_id}:{row.id}')
            with suppress(TableError):
                await agents.cancel(actor, session, row.id, ActionOperation(operation_id=operation), rid)
        if not link or link.status != 'ready':
            return False
        try:
            await agents.client.request('POST', f'/sessions/{link.gm_session_id}/suspend', rid,
                body={'subject_sub': actor['sub'], 'operation_id': agents.control_operation('ai-suspend', session, actor['sub'], command.operation_id)})
            return True
        except TableError:
            return False

    async def undo(self, actor, session, command, rid):
        """« Annuler une action » : un tour du MJ IA en file ou en cours est annulé ; son dernier changement de la table est
        défait en rétablissant l'état précédent. Rien n'est défait par-dessus un changement plus récent."""
        context = await self.host(actor, session, rid, write=True)
        kind, ident = command.entry_id.split('/')
        if kind == 'action':
            from rpg_table.actions import Operation as ActionOperation
            action = self.store.get_action(session, ident)
            if action.kind != 'action':
                raise TableError(409, code='undo_unavailable')
            if action.status not in ('queued', 'running', 'uncertain'):
                raise TableError(409, code='undo_unavailable')
            return await self.rooms.agents.cancel(actor, session, ident, ActionOperation(operation_id=command.operation_id), rid)
        if kind == 'narration':
            return await self.retract(actor, session, context, ident, command)
        return await self.undo_state(actor, session, context, ident, command, rid)

    async def retract(self, actor, session, context, ident, command):
        """Retirer une narration du MJ IA (CM-13) : elle disparaît des écrans et n'est plus lue ; le journal la garde, barrée."""
        from rpg_table.actions import Activity, AgentControl, activity_view
        from rpg_table.realtime import Room
        from rpg_table.store import RoomRecord
        operation = str(command.operation_id)
        hashed = digest('console.retract', command)
        async with self.rooms.rooms.setdefault(session, Room()).lock:
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                old = db.get(AgentControl, (session, actor['sub'], operation))
                if old:
                    if old.command_hash != hashed or old.response is None:
                        raise TableError(409)
                    return old.response
                if self.store.any_operation_used(db, session, actor['sub'], operation):
                    raise TableError(409)
                target = db.get(Activity, ident)
                if target is None or target.session_id != session or target.type != 'narration.published':
                    raise TableError(404)
                if not ai_subject(target.actor_sub) or (target.payload or {}).get('retracted'):
                    raise TableError(409, code='undo_unavailable')
                target.payload = dict(target.payload, retracted=True)
                room = db.get(RoomRecord, session)
                event = self.store._activity(db, room, actor['sub'], 'narration.retracted', {'event_id': ident}, 'public')
                response = {'operation_id': operation, 'event_id': event.id, 'retracted': ident, 'seq': event.seq}
                db.add_all([target, AgentControl(session_id=session, actor_sub=actor['sub'], operation_id=operation,
                                                 command_hash=hashed, response=response)])
                db.commit()
                view = activity_view(event)
            await self.rooms.broadcast(self.rooms.rooms.setdefault(session, Room()), view)
        return response

    async def undo_state(self, actor, session, context, ident, command, rid):
        from rpg_table.realtime import Room
        from rpg_table.state import State
        from rpg_table.store import StateEvent
        room = self.rooms.rooms.setdefault(session, Room())
        async with room.lock:
            old = self.store.state_operation(session, context['campaign_ref'], actor['sub'], command, action='console.undo')
            if old:
                return receipt(old)
            with self.store.lock, Session(self.store.engine) as db:
                target = db.get(StateEvent, ident)
                if target is None or target.session_id != session:
                    raise TableError(404)
                change = (target.payload.get('change') or {}).get('type')
                if not ai_subject(target.actor_sub) or change in NOT_UNDOABLE:
                    raise TableError(409, code='undo_unavailable')
                later = db.exec(select(StateEvent).where(StateEvent.session_id == session, StateEvent.seq > target.seq)).first()
                if later is not None:
                    raise TableError(409, code='undo_superseded')
                previous = db.exec(select(StateEvent).where(StateEvent.session_id == session, StateEvent.seq < target.seq)
                    .order_by(StateEvent.seq.desc())).first()
                source = deepcopy(previous.payload['state']) if previous else State().model_dump(mode='json')
            for token in source['tokens']:
                token.pop('owner_sub', None)
            restored = State.model_validate(source)
            context = await self.host(actor, session, rid, write=True)
            owners = await self.hub.owners(context, session, rid)
            event, created = self.store.update_state(session, context['campaign_ref'], actor['sub'], command, owners,
                action='console.undo', transform=lambda state: restored,
                change={'type': 'console.undo', 'undone': 'state/' + ident, 'undone_change': change})
            if created:
                await self.rooms.broadcast(room, event)
        return receipt(event)

    # ---- relève (H-6) ----
    async def members(self, context, session, rid):
        page, offset, result = context, 0, {}
        while True:
            for p in page['participants']:
                if p.get('user_id'):
                    result[p['user_id']] = p.get('role')
            offset += len(page['participants'])
            if offset >= page['total'] or not page['participants']:
                return result
            page = await self.hub.request('GET', f'/api/v1/sessions/{session}/context', rid, params={'limit': 200, 'offset': offset})

    async def check_entries(self, context, session, entries, rid):
        members = await self.members(context, session, rid)
        seen = set()
        for entry in entries:
            key = (entry.kind, entry.subject)
            if key in seen:
                raise TableError(422)
            seen.add(key)
            if entry.subject is not None and entry.subject not in members:
                raise TableError(422)

    async def relief_order(self, actor, session, command, rid):
        context = await self.host(actor, session, rid, write=True)
        await self.check_entries(context, session, command.order, rid)
        order = [entry.model_dump(mode='json') for entry in command.order]

        def change(data):
            data['relief']['order'] = order
            pending = data['relief']['pending']
            if pending and pending['to'] not in order and not pending.get('chosen'):
                data['relief']['pending'] = None
            return data
        response, activity = self.apply(session, context['campaign_ref'], actor['sub'], 'relief.order', command, change,
            lambda data: ('console.relief', {'order': order}, 'gm'))
        await self.broadcast(session, activity)
        return response

    async def relief_announce(self, actor, session, command, rid):
        """Point d'appui de la relève automatique (YVE-72) : le MJ suivant est annoncé ; l'hôte peut annuler ou choisir."""
        standing = False
        if ai_actor(actor):
            # Écriture du MJ IA : la garde s'applique (un MJ IA suspendu n'annonce rien).
            context = await self.hub.authorize(actor, session, rid, permission='write', gm=True, running=False)
            self.store.snapshot(session, context['campaign_ref'], role='gm')
        else:
            context, standing = await self.host_or_stand_in(actor, session, rid)
            if standing and command.to is not None:
                # Le remplaçant suit l'ordre fixé par l'hôte : il ne choisit pas le MJ suivant (ni lui-même).
                raise TableError(403)
        if command.to is not None:
            await self.check_entries(context, session, [command.to], rid)
        stamp = now()

        def change(data):
            if data['relief']['pending'] is not None:
                # Une relève déjà annoncée (et peut-être redirigée par l'hôte) n'est jamais écrasée par une nouvelle annonce.
                raise TableError(409, code='relief_pending')
            target = command.to.model_dump(mode='json') if command.to else (data['relief']['order'] or [None])[0]
            if target is None:
                raise TableError(409, code='relief_order_empty')
            data['relief']['pending'] = {'to': target, 'announced_by': actor['sub'], 'announced_at': stamp, 'chosen': False,
                                         'auto': False, 'apply_at': time() + RELIEF_GRACE_S}
            return data
        response, activity = self.apply(session, context['campaign_ref'], actor['sub'], 'relief.announce', command, change,
            lambda data: [('console.relief_announced', {'pending': data['relief']['pending']}, 'gm'),
                          handover_public('announced', data['relief']['pending']['to'])])
        await self.broadcast(session, activity)
        if standing:
            # Pas l'état de la console (ordre, réglages, opérateurs) pour un remplaçant : seulement ce qu'il a fait.
            pending = response['relief']['pending']
            return {'relief': {'pending': {'to': pending['to'], 'announced_at': pending['announced_at']}}}
        return response

    async def relief_decision(self, actor, session, command, rid):
        context = await self.host(actor, session, rid, write=True)
        if command.to is not None:
            await self.check_entries(context, session, [command.to], rid)
        stamp = now()

        def change(data):
            pending = data['relief']['pending']
            if pending is None:
                raise TableError(409, code='relief_not_pending')
            if command.decision == 'cancel':
                data['relief']['pending'] = None
            else:
                data['relief']['pending'] = pending | {'to': command.to.model_dump(mode='json'), 'chosen': True,
                    'chosen_by': actor['sub'], 'chosen_at': stamp}
            return data
        kind = 'console.relief_cancelled' if command.decision == 'cancel' else 'console.relief_chosen'
        response, activity = self.apply(session, context['campaign_ref'], actor['sub'], 'relief.decision', command, change,
            lambda data: [(kind, {'pending': data['relief']['pending']}, 'gm'),
                          handover_public('cancelled') if command.decision == 'cancel'
                          else handover_public('announced', data['relief']['pending']['to'])])
        await self.broadcast(session, activity)
        return response

    # ---- relève automatique annoncée (CM-15, CM-21, YVE-72) ----
    def successor(self, data, session, start=None):
        """Le suivant de l'ordre après `start` (par défaut après le MJ qui a la main ; s'il n'est pas dans l'ordre, le
        premier). Le MJ actif est sauté, et le MJ IA interne tant qu'il n'est pas relié à la table."""
        order = data['relief']['order']
        current = current_entry(data['ai'])
        anchor = start or current
        index = next((i for i, entry in enumerate(order) if same(entry, anchor)), None)
        for entry in order[0 if index is None else index + 1:]:
            if same(entry, current) or entry['kind'] == 'ai' and not self.link_ready(session):
                continue
            return entry
        return None

    async def auto_relief(self, session, operator, at):
        """La vigie a déclaré le Claude actif injoignable : le suivant de l'ordre est annoncé, sur la table aussi. Sans ordre
        (ou au bout de l'ordre), rien : l'alerte reste à l'hôte, qui reprend la main ou choisit un autre MJ."""
        stamp = now()

        def change(data):
            driver, claude = ai_driver(data['ai'])
            if data['relief']['pending'] is not None or driver != 'claude' or (claude or {}).get('operator_sub') != operator:
                return None
            target = self.successor(data, session)
            if target is None:
                return None
            data['relief']['pending'] = {'to': target, 'announced_by': 'service/table', 'announced_at': stamp, 'chosen': False,
                                         'auto': True, 'apply_at': at + RELIEF_GRACE_S, 'from': current_entry(data['ai'])}
            return data
        _, events = self.system_apply(session, change, lambda data: [
            ('console.relief_announced', {'pending': data['relief']['pending']}, 'gm'),
            handover_public('announced', data['relief']['pending']['to'])])
        await self.broadcast(session, events)
        return bool(events)

    async def withdraw_auto(self, session, operator):
        """Le Claude déclaré injoignable rappelle avant le changement : la relève automatique (non choisie par l'hôte) est
        retirée. Une relève annoncée ou redirigée par l'hôte reste la sienne."""
        def change(data):
            pending = data['relief']['pending']
            if not pending or not pending.get('auto') or pending.get('chosen') \
                    or not same(pending.get('from'), {'kind': 'claude', 'subject': operator}):
                return None
            data['relief']['pending'] = None
            return data
        _, events = self.system_apply(session, change, lambda data: [
            ('console.relief_withdrawn', {'operator_sub': operator}, 'gm'), handover_public('cancelled')])
        await self.broadcast(session, events)

    async def eligible(self, session, campaign, entry, data):
        """Peut-il prendre la main maintenant ? Le Claude d'un membre encore MJ de la campagne, le MJ IA interne relié,
        ou un MJ humain (membre de la session, vérifié à l'enregistrement de l'ordre)."""
        if same(entry, current_entry(data['ai'])):
            return False
        if entry['kind'] == 'ai':
            return self.link_ready(session)
        if entry['kind'] == 'claude':
            try:
                membership = await self.hub.membership(entry['subject'], campaign, str(uuid4()))
            except TableError:
                return False
            return bool(membership.active and membership.role == 'gm')
        return True

    async def apply_due(self, at=None):
        """La vigie applique les relèves annoncées dont le délai laissé à l'hôte est écoulé."""
        at = time() if at is None else at
        with self.store.lock, Session(self.store.engine) as db:
            due = [row.session_id for row in db.exec(select(ConsoleState)).all()
                   if (row.data.get('relief') or {}).get('pending') and row.data['relief']['pending'].get('apply_at', at + 1) <= at]
        applied = []
        for session in due:
            if await self.handover(session, at):
                applied.append(session)
        return applied

    async def handover(self, session, at):
        """Changement de MJ (CM-21) : la main passe au MJ annoncé ou, s'il ne peut plus la prendre, au suivant de l'ordre.
        Le MJ qui reprend repart du résumé et de l'état courant (CM-10) ; les actions remises au Claude précédent lui sont
        redonnées (ou closes si un MJ humain reprend la main), jamais appliquées deux fois."""
        from rpg_table.store import RoomRecord
        with self.store.lock, Session(self.store.engine) as db:
            room = db.get(RoomRecord, session)
            campaign = room.campaign_ref if room else None
        data = snapshot = self.data(session)
        pending = data['relief']['pending']
        if campaign is None or not pending or pending.get('apply_at', at + 1) > at:
            return False
        target, candidate = None, pending['to']
        while candidate is not None:
            if await self.eligible(session, campaign, candidate, data):
                target = candidate
                break
            candidate = self.successor(data, session, start=candidate)
        stamp = now()

        def change(data):
            if data['relief']['pending'] != pending:
                return None  # l'hôte a annulé ou redirigé entre-temps
            if control_key(data['ai']) != control_key(snapshot['ai']):
                # Le MJ qui a la main a changé depuis la lecture (hors des commandes de l'hôte) : relève périmée.
                data['relief']['pending'] = None
                data['relief']['last'] = {'to': None, 'from': current_entry(data['ai']), 'at': stamp, 'stale': True}
                return data
            data['relief']['pending'] = None
            ai, previous = data['ai'], current_entry(data['ai'])
            data['relief']['last'] = {'to': target, 'from': previous, 'at': stamp, 'auto': bool(pending.get('auto'))}
            if target is None:
                return data
            if target['kind'] == 'claude':
                ai.update(driver='claude', claude={'operator_sub': target['subject'], 'since': stamp, 'by': 'relief'},
                          suspended=False, controller='ai', reason=None)
                ai['assistants'] = [a for a in ai.get('assistants', []) if a['operator_sub'] != target['subject']]
            elif target['kind'] == 'ai':
                ai.update(driver='internal', claude=None, suspended=False, controller='ai', reason=None)
                internal_again(data)
            else:
                ai.update(suspended=True, controller='human', reason='relief')
            ai.update(updated_by='service/table', updated_at=stamp)
            return data

        def events(data):
            if data['relief'].get('last', {}).get('stale'):
                return [('console.relief_cancelled', {'pending': None}, 'gm'), handover_public('cancelled')]
            if target is None:
                return [('console.relief_failed', {'last': data['relief']['last']}, 'gm'), handover_public('cancelled')]
            public = 'console.taken_over' if target['kind'] == 'human' else 'console.driver'
            return [('console.relief_applied', {'last': data['relief']['last']}, 'gm'),
                    (public, public_control(data['ai']), 'public'), handover_public('applied', target)]
        changed, views = self.system_apply(session, change, events)
        if changed is None or changed['relief']['last'].get('stale'):
            await self.broadcast(session, views)
            return False
        await self.broadcast(session, views)
        claude = getattr(self.rooms, 'claude', None)
        if target is not None and claude is not None:
            await claude.release(session, requeue=target['kind'] != 'human')
        return target is not None

    # ---- réglages (H-7) ----
    async def update_settings(self, actor, session, command, rid):
        context = await self.host(actor, session, rid, write=True)
        players = command.assistance_players or {}
        if players:
            members = await self.members(context, session, rid)
            if any(members.get(sub) != 'player' for sub in players):
                raise TableError(422)
        if (command.return_delay_minutes is None and command.assistance_all is None and not players
                and command.turn_pause_seconds is None):
            raise TableError(422)

        def change(data):
            settings = data['settings']
            if command.return_delay_minutes is not None:
                settings['return_delay_minutes'] = command.return_delay_minutes
            if command.assistance_all is not None:
                settings['assistance']['all'] = command.assistance_all
            if command.turn_pause_seconds is not None:
                settings['turn_pause_seconds'] = command.turn_pause_seconds
            for sub, value in players.items():
                if value is None:
                    settings['assistance']['players'].pop(sub, None)
                else:
                    settings['assistance']['players'][sub] = value
            settings['seeded'] = True
            return data
        response, activity = self.apply(session, context['campaign_ref'], actor['sub'], 'settings', command, change,
            lambda data: ('console.settings', {'settings': settings_view(data)}, 'gm'))
        await self.broadcast(session, activity)
        return response

    # ---- journal (H-4) ----
    async def journal(self, actor, session, rid, limit=50):
        await self.host(actor, session, rid)
        return {'items': self.entries(session, limit), 'limit': limit}

    def entries(self, session, limit=50):
        from rpg_table.actions import Activity, AgentAction
        from rpg_table.rules import RulesReferral, RulesResolution
        from rpg_table.store import StateEvent, RollRecord, ChatEvent
        items = []
        with self.store.lock, Session(self.store.engine) as db:
            states = db.exec(select(StateEvent).where(StateEvent.session_id == session)
                .order_by(StateEvent.seq.desc()).limit(limit * 3)).all()
            latest = states[0].id if states else None
            undone = set()
            for row in states:
                change = row.payload.get('change') or {}
                if change.get('type') == 'console.undo':
                    undone.add(change.get('undone'))
            for row in states:
                change = row.payload.get('change') or {}
                type_ = change.get('type')
                ai = ai_subject(row.actor_sub)
                if type_ == 'turn.undone':  # « Annuler le dernier tour » (GF-14) : l'hôte seul
                    lost = len((change.get('receipt') or {}).get('unrestored') or [])
                    items.append(self.safety_item(row, 'host', 'turn.undone', 'Dernier tour annulé par l’hôte'
                        + (f' · {lost} fiche(s) non restaurée(s)' if lost else ''), {'receipt': change.get('receipt')}, 'state/'))
                    continue
                # Les changements du MJ IA, et les interventions de l'hôte sur ces changements (mode forcé, annulation).
                if not ai and type_ not in ('mode.set', 'console.undo'):
                    continue
                summary = STATE_LABELS.get(type_, 'État de la table modifié')
                if type_ == 'mode.set':
                    summary = f"Mode : {MODE_NAMES.get(change.get('mode'), change.get('mode'))}" + ('' if ai else ' (forcé par l’hôte)')
                elif type_ == 'clock.advanced':
                    summary += f" de {change.get('seconds', 0)} s"
                ident = 'state/' + row.id
                undoable = ai and row.id == latest and type_ not in NOT_UNDOABLE and ident not in undone
                items.append({'id': ident, 'seq': row.seq, 'at': row.created_at, 'actor_sub': row.actor_sub,
                    'actor': 'ai' if ai else 'host', 'kind': 'command' if type_ == 'console.undo' else 'state',
                    'type': type_ or 'state.updated', 'summary': summary, 'hidden': False, 'detail': {'change': change},
                    'undone': ident in undone, 'undo_target': ident if undoable else None,
                    'undoable': undoable})
            rolls = db.exec(select(RollRecord).where(RollRecord.session_id == session)
                .order_by(RollRecord.seq.desc()).limit(limit)).all()
            for row in rolls:
                if not ai_subject(row.actor_sub) and row.visibility != 'gm':
                    continue
                hidden = row.visibility == 'gm'
                reason = short(row.payload.get('reason') or '', 80)
                items.append({'id': 'roll/' + row.id, 'seq': row.seq, 'at': row.created_at, 'actor_sub': row.actor_sub,
                    'actor': actor_kind(row.actor_sub, ()), 'kind': 'roll', 'type': 'roll.hidden' if hidden else 'roll.public',
                    'summary': ('Jet caché' if hidden else 'Jet') + f" {row.payload.get('expression', '')} = {row.payload.get('total')}"
                        + (f' · {reason}' if reason else ''),
                    'hidden': hidden, 'detail': {k: row.payload.get(k) for k in ('expression', 'total', 'rolls', 'reason', 'visibility')},
                    'undone': False, 'undoable': False, 'undo_target': None})
            chats = db.exec(select(ChatEvent).where(ChatEvent.session_id == session)
                .order_by(ChatEvent.seq.desc()).limit(limit * 2)).all()
            for row in chats:
                if not ai_subject(row.actor_sub):
                    continue
                items.append({'id': 'chat/' + row.id, 'seq': row.seq, 'at': row.created_at, 'actor_sub': row.actor_sub,
                    'actor': 'ai', 'kind': 'message', 'type': 'chat.private' if row.recipient else 'chat.public',
                    'summary': ('Message privé : ' if row.recipient else 'Message : ') + short(row.text),
                    'hidden': bool(row.recipient), 'detail': {'to': row.recipient, 'text': short(row.text, 2000)},
                    'undone': False, 'undoable': False, 'undo_target': None})
            activities = db.exec(select(Activity).where(Activity.session_id == session)
                .order_by(Activity.seq.desc()).limit(limit * 3)).all()
            actions = {}
            retracted = {(row.payload or {}).get('event_id') for row in activities if row.type == 'narration.retracted'}
            for row in activities:
                if row.type == 'x_card.played':
                    # Carte X (GF-10) : anonyme pour tous, hôte compris ; l'activité est déjà sous l'identité de la table.
                    items.append(self.safety_item(row, 'anonymous', 'x_card.played', 'Carte X jouée (anonyme)', {}))
                    continue
                if row.type == 'narration.retracted' and self.by_correction(db, row):
                    items.append(self.safety_item(row, 'ai', 'narration.replaced', 'Narration remplacée par la correction',
                                                  {'event_id': row.payload.get('event_id')}))
                    continue
                if row.type in ('narration.published', 'ai.summary', 'ai.alert', 'ai.tool', 'ai.note', 'narration.retracted'):
                    if row.type == 'narration.published' and not ai_subject(row.actor_sub):
                        continue  # narration d'un MJ humain : la sienne, hors du journal du MJ IA
                    items.append(self.claude_entry(row, retracted))
                    continue
                if not row.type.startswith(('agent.', 'action.', 'console.')):
                    continue
                action_id = (row.payload.get('action_id') or '').removeprefix('action/') if isinstance(row.payload, dict) else ''
                if action_id:
                    if action_id not in actions:
                        actions[action_id] = db.get(AgentAction, action_id)
                    action = actions[action_id]
                    if action is None or action.kind != 'action':
                        continue  # consultations privées du MJ humain : hors du journal du MJ IA
                    safety = self.guard_entry(row, action)
                    if safety is not None:
                        items.append(safety)
                        continue
                command = row.type.startswith('console.')
                summary = COMMAND_LABELS.get(row.type) if command else TURN_LABELS.get(row.type, row.type)
                data = row.payload.get('data') if isinstance(row.payload.get('data'), dict) else {}
                if row.type == 'agent.narration' and data.get('text'):
                    summary += ' : ' + short(data['text'])
                elif row.type.startswith('action.') and row.payload.get('text'):
                    summary += ' : ' + short(row.payload['text'], 120)
                elif row.type == 'agent.error':
                    summary += f" ({data.get('code', 'erreur')})"
                elif row.type == 'console.provider_relief':
                    summary = relief_summary(row.payload)
                undoable = False
                if row.type.startswith('action.') and action_id and actions.get(action_id) is not None:
                    current = actions[action_id]
                    undoable = row.type in ('action.queued', 'action.running') and current.status in ('queued', 'running', 'uncertain') \
                        and not current.cancel_requested
                items.append({'id': 'activity/' + row.id, 'seq': row.seq, 'undo_target': 'action/' + action_id if undoable else None,
                    'at': row.created_at, 'actor_sub': row.actor_sub,
                    'actor': 'ai' if row.type.startswith('agent.') or ai_subject(row.actor_sub) else 'host' if command else 'player',
                    'kind': 'command' if command else 'turn', 'type': row.type, 'summary': summary,
                    'hidden': row.visibility == 'gm', 'detail': row.payload, 'undone': False, 'undoable': undoable})
            from rpg_table.hidden_rolls import HiddenRoll, journal_text
            asked = db.exec(select(HiddenRoll).where(HiddenRoll.session_id == session, HiddenRoll.author_kind == 'ai')
                .order_by(HiddenRoll.created_at.desc()).limit(limit)).all()
            for row in asked:
                # Jets demandés ou secrets du MJ IA (YVE-71, CM-12) : la demande, son statut et l'issue, au MJ seulement.
                step = 'secret' if row.kind == 'secret' else 'requested'
                summary = journal_text(row, step) + {'requested': ' · attend le joueur', 'rolled': ' · issue à narrer',
                    'resolved': ' · issue narrée', 'revealed': ' · révélé', 'cancelled': ' · annulé'}.get(row.status, '')
                items.append({'id': 'hidden-roll/' + row.id, 'seq': None, 'at': row.created_at, 'actor_sub': row.author_sub,
                    'actor': 'ai', 'kind': 'roll', 'type': 'hidden_roll.' + row.kind, 'summary': summary, 'hidden': True,
                    'detail': {k: getattr(row, k) for k in ('kind', 'status', 'label', 'expression', 'difficulty', 'outcome',
                                                            'character_ref', 'reason')},
                    'undone': row.status == 'cancelled', 'undoable': False, 'undo_target': None})
            resolutions = db.exec(select(RulesResolution).where(RulesResolution.session_id == session)
                .order_by(RulesResolution.created_at.desc()).limit(limit)).all()
            for row in resolutions:
                if not ai_subject(row.actor_sub):
                    continue
                result = row.result if isinstance(row.result, dict) else {}
                applied = result.get('applied') or []
                items.append({'id': 'resolution/' + row.id, 'seq': None, 'at': row.created_at, 'actor_sub': row.actor_sub,
                    'actor': 'ai', 'kind': 'rules', 'type': 'rules.resolved',
                    'summary': f"Règles : {result.get('outcome', 'résolu')}" + (f' · {len(applied)} effet(s) appliqué(s)' if applied else ''),
                    'hidden': False, 'detail': {k: result.get(k) for k in ('outcome', 'applied', 'unapplied', 'referral_id')},
                    'undone': False, 'undoable': False, 'undo_target': None})
            from rpg_table.zones import ZonePlacement
            zones = db.exec(select(ZonePlacement).where(ZonePlacement.session_id == session)
                .order_by(ZonePlacement.created_at.desc()).limit(limit)).all()
            for row in zones:
                # Zones et pièges du MJ IA, Claude compris (CM-12, YVE-73) : une entrée par geste (posée, appliquée ou annulée,
                # révélée, terminée), à sa date ; au MJ seulement.
                if not ai_subject(row.actor_sub):
                    continue
                durable = row.durable or {}
                revealed = durable.get('revealed') if isinstance(durable.get('revealed'), dict) else None
                secret = durable.get('visibility') == 'hidden' or revealed is not None
                name = (row.label or row.spell or (row.template or {}).get('shape') or 'zone') + (' (cachée)' if secret else '')
                steps = [('placed', row.created_at)]
                if row.status in ('applied', 'cancelled') and row.decided_at:
                    steps.append((row.status, row.decided_at))
                if revealed and revealed.get('at'):
                    steps.append(('revealed', revealed['at']))
                if row.status == 'ended' and durable.get('ended_at'):
                    steps.append(('ended', durable['ended_at']))
                for step, at in steps:
                    items.append({'id': f'zone/{row.id}#{step}', 'seq': None, 'at': at, 'actor_sub': row.actor_sub, 'actor': 'ai',
                        'kind': 'state', 'type': 'zone.' + step, 'summary': f'Zone d’effet {ZONE_STEPS[step]} : {name}',
                        'hidden': secret and step != 'revealed',
                        'detail': {'zone_id': 'zone/' + row.id, 'label': row.label, 'spell': row.spell, 'status': row.status,
                                   'visibility': durable.get('visibility'), 'targets': row.targets},
                        'undone': False, 'undoable': False, 'undo_target': None})
            referrals = db.exec(select(RulesReferral).where(RulesReferral.session_id == session)
                .order_by(RulesReferral.seq.desc()).limit(limit)).all()
            for row in referrals:
                status = {'open': 'à trancher', 'decided': 'tranché', 'dismissed': 'écarté'}.get(row.status, row.status)
                items.append({'id': 'referral/' + row.id, 'seq': None, 'at': row.created_at, 'actor_sub': row.actor_sub,
                    'actor': actor_kind(row.actor_sub, ()), 'kind': 'referral', 'type': 'rules.referral',
                    'summary': f"Renvoyé au MJ : {row.label or row.action_kind} ({status})", 'hidden': True,
                    'detail': {'reason': row.reason, 'status': row.status, 'decision': row.decision, 'subject': row.subject},
                    'undone': False, 'undoable': False, 'undo_target': None})
        items.sort(key=lambda item: (item['at'], item['seq'] or 0), reverse=True)
        return items[:limit]

    @staticmethod
    def safety_item(row, actor, type_, summary, detail, prefix='activity/'):
        """Entrée « Garde-fous » (lot 6, GF-24). `anonymous` : aucun sujet, même pour l'hôte (carte X, GF-10)."""
        return {'id': prefix + row.id,
                'seq': row.seq, 'at': row.created_at, 'actor_sub': None if actor == 'anonymous' else row.actor_sub,
                'actor': actor, 'kind': 'safety', 'type': type_, 'summary': summary, 'hidden': False, 'detail': detail,
                'undone': False, 'undoable': False, 'undo_target': None}

    @staticmethod
    def by_correction(db, row):
        """Narration du MJ IA interne retirée par une correction (marquée `by`, ou d'avant cette marque : la narration
        retirée est une trame `agent.narration`) ; l'hôte, lui, retire une `narration.published`."""
        from rpg_table.actions import Activity
        payload = row.payload or {}
        if payload.get('by') == 'correction':
            return True
        target = db.get(Activity, payload.get('event_id')) if isinstance(payload.get('event_id'), str) else None
        return target is not None and target.type == 'agent.narration'

    def guard_entry(self, row, action):
        """Corrections (avec leur auteur, visible de l'hôte), leur issue, et refus de la relecture d'un tour."""
        trigger = (action.payload or {}).get('trigger')
        data = row.payload.get('data') if isinstance(row.payload.get('data'), dict) else {}
        if row.type == 'action.queued' and trigger == 'correction':
            return self.safety_item(row, 'player', 'correction.requested',
                                    'Correction demandée : ' + short(action.payload.get('text'), 300), {'text': action.payload.get('text')})
        if row.type == 'action.queued' and trigger == 'correction_forced':
            return self.safety_item(row, 'host', 'correction.forced', 'Correction appliquée quand même par l’hôte : '
                                    + short(action.payload.get('text'), 300), {'text': action.payload.get('text')})
        if row.type == 'agent.correction.applied':
            return self.safety_item(row, 'ai', 'correction.applied', 'Correction appliquée par le MJ IA', data)
        if row.type == 'agent.correction.refused':
            return self.safety_item(row, 'ai', 'correction.refused',
                                    'Correction refusée par le MJ IA : ' + short(data.get('reason'), 300), data)
        if row.type == 'agent.resolution.warning' and data.get('code') == 'turn_review':
            reasons = ', '.join(REVIEW_REASONS.get(code, code) for code in data.get('reasons') or [])
            return self.safety_item(row, 'ai', 'review.refused', 'Relecture : '
                                    + REVIEW_VERDICTS.get(data.get('verdict'), 'tour repris') + (f' ({reasons})' if reasons else ''),
                                    {k: data.get(k) for k in ('verdict', 'stage', 'reasons')})
        return None

    @staticmethod
    def claude_entry(row, retracted):
        """Narrations, résumé et alerte du MJ IA mené par Claude (YVE-71) ; une narration se retire tant qu'elle est là."""
        payload = row.payload or {}
        if row.type == 'narration.published':
            who = payload.get('speaker')
            summary = ('Narration de Claude' if payload.get('by') == 'claude' else 'Narration du MJ IA') \
                + (f' ({who})' if who else '') + ' : ' + short(payload.get('text'))
            undone = row.id in retracted
            return {'id': 'activity/' + row.id, 'seq': row.seq, 'at': row.created_at, 'actor_sub': row.actor_sub, 'actor': 'ai',
                    'kind': 'turn', 'type': row.type, 'summary': summary, 'hidden': False,
                    'detail': {k: payload.get(k) for k in ('text', 'speaker', 'in_reply_to', 'operator_sub', 'lang')},
                    'undone': undone, 'undoable': not undone, 'undo_target': None if undone else 'narration/' + row.id}
        if row.type == 'ai.alert':
            summary = f"{COMMAND_LABELS['ai.alert']} depuis {payload.get('silent_s', 0)} s : reprenez la main ou choisissez un autre MJ"
        elif row.type == 'ai.tool':
            summary = f"Claude consulte : {payload.get('tool', '').removeprefix('gm_')}" + \
                (f" ({short(payload.get('arguments'), 80)})" if payload.get('arguments') else '') + \
                ('' if payload.get('code') in (None, 'ok') else f" — refusé ({payload.get('code')})")
        elif row.type == 'ai.summary':
            summary = COMMAND_LABELS['ai.summary'] + ' : ' + short(payload.get('text'))
        elif row.type == 'ai.note':
            # Note entre Claude MJ (CM-19) : proposition d'un assistant au principal, ou consigne du principal.
            who = 'de l’assistant' if payload.get('role') == 'assistant' else 'du MJ principal'
            summary = f"Note {who}" + (f" ({payload['speaker']})" if payload.get('speaker') else '') + ' : ' + short(payload.get('text'))
        else:
            summary = 'Narration retirée par l’hôte'
        actor = 'host' if row.type == 'narration.retracted' else 'ai'
        return {'id': 'activity/' + row.id, 'seq': row.seq, 'at': row.created_at, 'actor_sub': row.actor_sub, 'actor': actor,
                'kind': 'command' if actor == 'host' or row.type == 'ai.alert' else 'turn', 'type': row.type, 'summary': summary,
                'hidden': row.visibility == 'gm', 'detail': payload, 'undone': False, 'undoable': False, 'undo_target': None}


def public_control(ai):
    """Ce que tous les écrans savent du MJ IA : pause, qui a la main, et si Claude d'un membre mène la partie."""
    driver, claude = ai_driver(ai)
    control = {'suspended': ai['suspended'], 'controller': ai['controller']}
    if driver == 'claude':
        control |= {'driver': 'claude', 'operator': claude['operator_sub'] if claude else None}
    return control


def receipt(event):
    return {'operation_id': event['payload']['operation_id'], 'event_id': event['event_id'],
        'version': event['payload']['version'], 'seq': event['seq']}


def attach_console(app, rooms, actor, query, console):
    from fastapi import Query, Request

    def path(ident):
        return f'/api/v1/sessions/{{ident}}/console{ident}'

    async def write(request, method, *args):
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await method(principal, *args, request.state.request_id)

    @app.get(path(''))
    async def console_state(ident: UUID, request: Request):
        query(request, set())
        return await console.view(await actor(request), str(ident), request.state.request_id)

    @app.get(path('/journal'))
    async def console_journal(ident: UUID, request: Request, limit: int = Query(50, ge=1, le=200)):
        """H-4 : chaque action du MJ IA, chaque jet caché et les effets renvoyés au MJ, du plus récent au plus ancien."""
        query(request, {'limit'})
        return await console.journal(await actor(request), str(ident), request.state.request_id, limit)

    @app.post(path('/ai/suspend'))
    async def console_suspend(ident: UUID, body: Suspend, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await console.ai_command(principal, str(ident), body, request.state.request_id, action='suspend')

    @app.post(path('/ai/resume'))
    async def console_resume(ident: UUID, body: Operation, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await console.ai_command(principal, str(ident), body, request.state.request_id, action='resume')

    @app.post(path('/ai/take-over'))
    async def console_take_over(ident: UUID, body: Operation, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await console.ai_command(principal, str(ident), body, request.state.request_id, action='take_over')

    @app.post(path('/ai/retry'))
    async def console_retry(ident: UUID, body: Operation, request: Request):
        """Messages d'erreur guidés, lot 1 (ME-5) : « Réessayer » le dernier tour du MJ IA, échoué ou muet."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await console.ai_retry(principal, str(ident), body, request.state.request_id)

    @app.post(path('/ai/relieve'))
    async def console_relieve(ident: UUID, body: Operation, request: Request):
        """Messages d'erreur guidés, lot 1 (ME-5) : « Passer à la relève » du fournisseur, puis rejouer le tour."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await console.ai_relieve(principal, str(ident), body, request.state.request_id)

    @app.post(path('/ai/provider-relief'))
    async def console_provider_relief(ident: UUID, body: ProviderRelief, request: Request):
        """Lot 4 : relève du fournisseur de la partie, annoncée par gm-agents (outil MCP report_provider_relief)."""
        query(request, set())
        return await write(request, console.provider_relief, str(ident), body)

    @app.post(path('/ai/driver'))
    async def console_driver(ident: UUID, body: Driver, request: Request):
        query(request, set())
        return await write(request, console.driver_command, str(ident), body)

    @app.post(path('/ai/assistants'))
    async def console_assistants(ident: UUID, body: Assistants, request: Request):
        query(request, set())
        return await write(request, console.assistants_command, str(ident), body)

    @app.post(path('/undo'))
    async def console_undo(ident: UUID, body: Undo, request: Request):
        query(request, set())
        return await write(request, console.undo, str(ident), body)

    @app.post(path('/undo-turn'))
    async def console_undo_turn(ident: UUID, body: Operation, request: Request):
        """« Annuler le dernier tour » (garde-fous GF-14, GF-15) : réservé à l'hôte, un seul tour."""
        query(request, set())
        return await write(request, rooms.guard.undo_turn, str(ident), body)

    @app.post(path('/corrections/{action}/force'))
    async def console_force_correction(ident: UUID, action: UUID, body: Operation, request: Request):
        """L'hôte tranche (GF-13) : une correction refusée par le MJ IA s'applique quand même."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.guard.force(principal, str(ident), str(action), body, request.state.request_id)

    @app.put(path('/relief'))
    async def console_relief(ident: UUID, body: ReliefOrder, request: Request):
        query(request, set())
        return await write(request, console.relief_order, str(ident), body)

    @app.post(path('/relief/announce'))
    async def console_relief_announce(ident: UUID, body: ReliefAnnounce, request: Request):
        query(request, set())
        return await write(request, console.relief_announce, str(ident), body)

    @app.post(path('/relief/decision'))
    async def console_relief_decision(ident: UUID, body: ReliefDecision, request: Request):
        query(request, set())
        return await write(request, console.relief_decision, str(ident), body)

    @app.get(path('/settings'))
    async def console_settings(ident: UUID, request: Request):
        query(request, set())
        return await console.settings(await actor(request), str(ident), request.state.request_id)

    @app.patch(path('/settings'))
    async def console_settings_update(ident: UUID, body: SettingsUpdate, request: Request):
        query(request, set())
        return await write(request, console.update_settings, str(ident), body)
