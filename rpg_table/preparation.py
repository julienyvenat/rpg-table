"""Préparation idempotente d'une table (« prépare-toi », OT-1 à OT-3) et code d'appairage de la TV.

Un seul point fait tout ce qui manque, dans l'ordre : la salle, puis (MJ IA, session en cours, au moins un
personnage présent) la session gm-agents, puis le roster des retardataires. Chaque étape déjà faite est sautée ;
rappeler le point n'a donc aucun effet de bord. Le hub l'appelle au nom de l'hôte ; la table le rappelle seule à la
connexion d'un joueur tant que la préparation n'est pas finie, en réutilisant l'hôte mémorisé (jamais le joueur).
"""
import secrets
from time import time
from typing import Literal
from uuid import UUID, uuid5, NAMESPACE_URL

from sqlalchemy import Column, JSON
from sqlmodel import SQLModel, Field, Session, select

from rpg_table.actions import AgentLink
from rpg_table.errors import TableError
from rpg_table.hub import AuthorizedContext
from rpg_table.schemas import Strict
from rpg_table.console import SeedSettings

# Sans 0/O ni 1/I/L : le code se lit sur un téléphone et se tape à la télécommande.
ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 6


def normalize_code(value):
    code = ''.join(ch for ch in str(value or '').upper() if ch.isalnum())
    if len(code) != CODE_LENGTH or any(ch not in ALPHABET for ch in code):
        raise TableError(422)
    return code


class TablePreparation(SQLModel, table=True):
    session_id: str = Field(primary_key=True)
    campaign_ref: str
    host_sub: str
    lang: str = 'fr'
    tv_code: str = Field(unique=True, index=True)
    status: str = 'pending'
    ai_gm: str = 'waiting_start'
    error_code: str | None = None
    attempt: int = 0
    roster: list = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    updated_at: float = 0


class PrepareCommand(Strict):
    lang: Literal['en', 'fr'] = 'fr'
    # Accepté pour l'interface (toute mutation en porte un) mais inutile : le point est idempotent par nature.
    operation_id: UUID | None = None
    # Réglages choisis dans le hub à la création (H-7) ; appliqués une seule fois, la console garde ensuite la main.
    settings: SeedSettings | None = None


def view(row, table_ready, gm_type, tv_url):
    return {'session_id': row.session_id, 'status': row.status, 'table_ready': table_ready, 'gm_type': gm_type,
        'ai_gm': row.ai_gm, 'error_code': row.error_code, 'tv_code': row.tv_code, 'tv_url': tv_url,
        'roster': list(row.roster), 'updated_at': row.updated_at}


class Preparation:
    def __init__(self, agents, tv_url):
        self.agents, self.tv_url = agents, tv_url
        self.hub, self.store, self.client = agents.hub, agents.store, agents.client
        self.console = None

    # ---- persistance ----
    def get(self, session):
        with self.store.lock, Session(self.store.engine) as db:
            return db.get(TablePreparation, session)

    def by_code(self, code):
        with self.store.lock, Session(self.store.engine) as db:
            return db.exec(select(TablePreparation).where(TablePreparation.tv_code == code)).first()

    def reserve(self, session, campaign, host, lang):
        """Crée l'enregistrement (et son code TV) ou mémorise le dernier hôte qui a demandé la préparation."""
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = db.get(TablePreparation, session)
            if row is not None:
                if row.campaign_ref != campaign:
                    raise TableError(409)
                row.host_sub, row.lang = host, lang
            else:
                while True:
                    code = ''.join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
                    if not db.exec(select(TablePreparation).where(TablePreparation.tv_code == code)).first():
                        break
                row = TablePreparation(session_id=session, campaign_ref=campaign, host_sub=host, lang=lang,
                    tv_code=code, updated_at=time())
            db.add(row); db.commit(); db.refresh(row)
            return row

    def save(self, session, **values):
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = db.get(TablePreparation, session)
            for key, value in values.items():
                setattr(row, key, value)
            row.updated_at = time()
            db.add(row); db.commit(); db.refresh(row)
            return row

    def next_attempt(self, session):
        return self.save(session, attempt=self.get(session).attempt + 1).attempt

    def replace_pending_link(self, session, actor_sub, operation, request):
        """Remplace un lien jamais créé en amont (vérifié par lookup) par une nouvelle demande."""
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            old = db.get(AgentLink, session)
            if old is not None:
                if old.status == 'ready':
                    raise TableError(409)
                db.delete(old)
                db.flush()
            from rpg_table.action_store import digest
            row = AgentLink(session_id=session, actor_sub=actor_sub, operation_id=operation,
                command_hash=digest(request), request=request)
            db.add(row); db.commit(); db.refresh(row)
            return row

    # ---- points d'entrée ----
    async def prepare(self, actor, session, command, rid, *, stand_in=False):
        """OT-1/OT-2 : appelé par le hub au nom de l'hôte (ou par le MJ depuis la table). `stand_in` : l'acteur tient
        les boutons de l'hôte absent (ME-16) ; son « Réessayer » rejoue la préparation de l'hôte mémorisé."""
        if actor['token_use'] != 'user':
            raise TableError(403)
        async with self.agents.room(session).lock:
            try:
                context = await self.hub.authorize(actor, session, rid, permission='write', gm=True, running=False)
            except TableError as error:
                row = self.get(session) if error.status == 403 and stand_in else None
                if row is None:
                    raise
                await self.hub.authorize(actor, session, rid, permission='write', running=False)
                result = await self.ensure(session, await self.host_context(session, row, rid), row, rid)
                # Ni code TV ni liste des personnages : réservés au MJ.
                return {key: result.get(key) for key in ('status', 'ai_gm', 'error_code')}
            row = self.reserve(session, context['campaign_ref'], actor['sub'], command.lang)
            self.store.create(session, context['campaign_ref'])
            if command.settings is not None and self.console is not None:
                self.console.seed(session, command.settings)
            return await self.ensure(session, context, row, rid)

    async def status(self, actor, session, rid):
        context = await self.hub.authorize(actor, session, rid, permission='read', gm=True, running=False)
        row = self.get(session)
        if row is None or row.campaign_ref != context['campaign_ref']:
            raise TableError(404)
        return view(row, self.table_ready(session, row.campaign_ref), context['gm_type'], self.tv_url)

    async def resume(self, session, rid, character_ref=None):
        """OT-3 : filet de sécurité à la connexion d'un joueur. Ne fait rien si l'hôte n'a jamais rien demandé,
        ni si la préparation est finie et que le personnage de ce joueur est déjà connu du MJ IA."""
        row = self.get(session)
        if row is None or row.status == 'ready' and (character_ref is None or character_ref in row.roster
                                                      or row.ai_gm == 'not_needed'):
            return None
        async with self.agents.room(session).lock:
            row = self.get(session)
            context = await self.host_context(session, row, rid)
            return await self.ensure(session, context, row, rid)

    async def host_context(self, session, row, rid):
        """Contexte lu avec le jeton machine de la table ; l'hôte mémorisé doit encore être MJ de la campagne."""
        context = await self.hub.request('GET', f'/api/v1/sessions/{session}/context', rid,
            params={'limit': 200, 'offset': 0})
        try:
            if context['campaign_ref'] != row.campaign_ref or context['session']['id'] != 'session/' + session:
                raise TableError(409)
        except (KeyError, TypeError):
            raise TableError(503) from None
        membership = await self.hub.membership(row.host_sub, row.campaign_ref, rid)
        if not membership.active or membership.role != 'gm':
            raise TableError(403)
        return AuthorizedContext(context | {'role': 'gm'}, {})

    def table_ready(self, session, campaign):
        try:
            self.store.snapshot(session, campaign)
            return True
        except TableError as error:
            if error.status != 404:
                raise
            return False

    async def ensure(self, session, context, row, rid):
        # Campagne créée à la volée par le hub (P-2) : pas encore dans les jetons machine en cache.
        for cache in {id(self.hub): self.hub, id(self.agents.sources): self.agents.sources}.values():
            if hasattr(cache, 'forget_without'):
                cache.forget_without(context['campaign_ref'])
        self.store.create(session, context['campaign_ref'])
        running = context['session']['state'] == 'running'
        values = {'error_code': None}
        if context['gm_type'] != 'ai':
            values.update(ai_gm='not_needed', status='ready' if running else 'pending')
        elif not running:
            values.update(ai_gm='waiting_start', status='pending')
        else:
            owners = await self.hub.owners(context, session, rid)
            if not owners:
                values.update(ai_gm='waiting_players', status='pending')
            else:
                try:
                    roster = await self.attach(session, context, row, owners, rid)
                    values.update(ai_gm='connected', status='ready', roster=roster)
                except TableError as error:
                    connected = (link := self.store.agent_link(session)) is not None and link.status == 'ready'
                    values.update(ai_gm='connected' if connected else 'failed', status='pending' if connected else 'failed',
                        error_code='roster_pending' if connected else error.code)
        row = self.save(session, **values)
        notices = getattr(self.agents.rooms, 'memory_notices', None)
        if context['gm_type'] == 'human' and running and notices is not None:
            notices.send(session, context, row.host_sub, rid)  # mémoire relevée dans le journal du hub (MJ humain)
        recaps = getattr(self.agents.rooms, 'recaps', None)
        if values.get('ai_gm') == 'connected' and recaps is not None:
            await recaps.auto(session, context, row.host_sub, rid)  # « Précédemment… » lu d'office (mémoire, lot 2)
        return view(row, True, context['gm_type'], self.tv_url)

    async def attach(self, session, context, row, owners, rid):
        host = row.host_sub
        link = self.store.agent_link(session)
        if link is not None and link.status != 'ready':
            # Réponse peut-être perdue : on retrouve d'abord la session MJ déjà créée, sans nouvelle identité.
            try:
                value = await self.client.request('GET', '/table-sessions/' + session, rid, subject=link.actor_sub)
                self.store.complete_link(session, self.checked(value, session, context))
                link = self.store.agent_link(session)
            except TableError as error:
                if error.status != 404:
                    raise
                link = None  # jamais créée en amont : la demande peut être refaite avec le roster courant
        if link is None:
            operation = str(uuid5(NAMESPACE_URL, f'rpg-table:prepare:{session}:{self.next_attempt(session)}'))
            body = {'table_session_id': session,
                'operation_id': self.agents.control_operation('setup', session, host, operation),
                'subject_sub': host, 'campaign_ref': context['campaign_ref'],
                'universe_ref': context['universe_ref'], 'edition_id': context['edition_id'],
                'character_refs': sorted(owners), 'lang': row.lang}
            link = self.replace_pending_link(session, host, operation, body)
            value = await self.client.request('POST', '/sessions', rid, body=link.request)
            ident = self.checked(value, session, context)
            if set(value.get('character_refs') or ()) != set(owners):
                raise TableError(503)
            self.store.complete_link(session, ident)
            return sorted(owners)
        # Retardataires (P-4) : le MJ IA reçoit le roster courant de la table.
        roster = await self.client.request('GET', f'/sessions/{link.gm_session_id}/roster', rid, subject=host)
        try:
            refs, revision = list(roster['character_refs']), roster['roster_revision']
            if type(revision) is not int or revision < 1:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise TableError(503) from None
        if roster.get('roster_changed') and not set(owners) <= set(refs):
            operation = str(uuid5(NAMESPACE_URL, f'rpg-table:prepare-roster:{session}:{revision}'))
            value = await self.client.request('POST', f'/sessions/{link.gm_session_id}/roster/sync', rid, body={
                'subject_sub': host, 'expected_roster_revision': revision,
                'operation_id': self.agents.control_operation('roster', session, host, operation)})
            try:
                refs = list(value['character_refs'])
            except (KeyError, TypeError):
                raise TableError(503) from None
        return sorted(refs)

    @staticmethod
    def checked(value, session, context):
        try:
            ident = str(UUID(value['id']))
            if value['table_session_id'] != session or any(value[k] != context[k]
                    for k in ('campaign_ref', 'universe_ref', 'edition_id')):
                raise ValueError()
            return ident
        except (KeyError, TypeError, ValueError):
            raise TableError(503) from None
