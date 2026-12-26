"""Tables aléatoires, lot 3 (CDC « Tables aléatoires », TA-5, TA-10, TA-11, TA-12) : bouton de tirage du MJ.

Le MJ lance une table d'un clic : une table de base de rpg-rules (`rules:random_table/<slug>`) ou une table de l'univers
gardée par le codex (`codex:random-table/<slug>`). La table ne tire rien elle-même : rpg-rules tire (action `roll_table`)
et demande son dé, que la table lance comme tout jet du MJ (dé secret, au journal). Le niveau du groupe vient des fiches
des personnages présents (TA-9). Les lignes dont un thème est sur la ligne d'un joueur (hub) ou retiré du scénario par le
créateur (codex) sont écartées avant le tirage (lot 5, TA-9) ; limites illisibles : rien n'est tiré. Une table vide ou
entièrement filtrée revient au MJ : rien n'est tiré.

MJ seul (TA-11, CDC §7) : la liste, les lignes, les tirages et leurs événements (`random_table.drawn`, visibilité `gm`)
ne sortent jamais vers un joueur ni la TV. Un tirage n'arrive aux écrans que si le MJ le montre (TA-12) : l'événement
public `random_table.shown` ne porte que le nom de la table, la ligne tirée et le dé, pour l'animation de la TV.
"""
import asyncio
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4, uuid5

from pydantic import Field, model_validator
from sqlmodel import Session

from rpg_table.actions import Operation
from rpg_table.errors import TableError
from rpg_table.scenes import SLUG

TABLE = rf'^(rules:random_table|codex:random-table)/{SLUG}$'
DRAW = r'^draw/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
KEPT = 30  # tirages gardés par partie, les plus récents
RECENT = 10  # tirages relus par le panneau du MJ
MAX_STEPS = 7  # une table et 5 renvois au plus (rpg-rules), plus la réponse finale
REFERRALS = ('table_empty', 'table_filtered', 'insufficient_context', 'limits_unavailable')
TEXT = {
    'fr': {'drawn': 'Table « {name} » : {label}', 'shown': 'Le MJ montre un tirage · {name} : {label}',
           'used': 'Tirage utilisé · {name} : {label}'},
    'en': {'drawn': 'Table “{name}”: {label}', 'shown': 'The GM shows a draw · {name}: {label}',
           'used': 'Draw used · {name}: {label}'},
}


class Draw(Operation):
    """Tirer une table (`table`), relancer un tirage (`reroll_of`), ou prendre soi-même une ligne (`table` et `choose`)."""
    table: str | None = Field(default=None, pattern=TABLE, max_length=200)
    choose: str | None = Field(default=None, min_length=1, max_length=60, strict=True)
    reroll_of: str | None = Field(default=None, pattern=DRAW)
    lang: Literal['en', 'fr'] = 'fr'

    @model_validator(mode='after')
    def one_source(self):
        if (self.table is None) == (self.reroll_of is None) or self.choose is not None and self.table is None:
            raise ValueError('Give a table, or the draw to roll again')
        return self


class Mark(Operation):
    draw_id: str = Field(pattern=DRAW)


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def text(value, lang):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get(lang) or next((v for v in value.values() if isinstance(v, str)), '')
    return ''


def shown_view(draw):
    """Ce que la table voit d'un tirage montré : le nom de la table, la ligne et le dé, jamais les autres lignes."""
    first = (draw['steps'] or [{}])[0]
    return {'draw_id': draw['id'], 'name': draw['name'], 'category': draw['category'], 'label': draw['result']['label'],
            'count': draw['result'].get('count'), 'die': first.get('die'), 'lang': draw['lang']}


class RandomTables:
    def __init__(self, scenes):
        self.scenes = scenes

    @property
    def store(self):
        return self.scenes.store

    @property
    def sources(self):
        return self.scenes.sources

    def room(self, session):
        from rpg_table.realtime import Room
        rooms = self.scenes.rooms
        return rooms.rooms.setdefault(session, Room())

    async def emit(self, session, event):
        await self.scenes.rooms.broadcast(self.room(session), {'v': 1} | event)

    # ---- lecture : tables connues de la partie ----
    async def base_tables(self, context, rid, lang):
        body = await self.sources.read('rules', f"/api/v1/editions/{context['edition_id']}/resolution/random-tables", rid,
                                       params={'lang': lang})
        return [{'id': 'rules:' + t['id'], 'name': text(t.get('name'), lang), 'category': t.get('category'),
                 'origin': 'rules', 'status': t.get('status'), 'rows': t.get('rows')}
                for t in (body.get('data') or {}).get('tables') or [] if isinstance(t, dict) and isinstance(t.get('id'), str)]

    async def universe_tables(self, context, rid, lang):
        page = await self.scenes.codex('/random-tables', context, rid, lang=lang, limit=200)
        return [{'id': 'codex:' + t['id'], 'name': text(t.get('name'), lang) or t['id'], 'category': t.get('category'),
                 'origin': t.get('origin'), 'status': t.get('status'), 'rows': len(t.get('rows') or [])}
                for t in page.get('items') or [] if isinstance(t, dict) and isinstance(t.get('id'), str)]

    async def party(self, context, session, rid):
        """Niveau du groupe (TA-9) : moyenne des niveaux connus des personnages de la partie, et leur nombre."""
        from rpg_table.party import character_summary
        owners = await self.scenes.hub.owners(context, session, rid)
        found = await asyncio.gather(*(character_summary(self.sources, context, ref, owners, rid, full=False)
                                       for ref in sorted(owners)[:12]))
        levels = [c['level'] for c in found if type(c.get('level')) is int and 1 <= c['level'] <= 20]
        if not levels:
            return None
        return {'level': max(1, min(20, round(sum(levels) / len(levels)))), 'size': min(12, len(owners))}  # Party.size ≤ 12

    async def lines(self, context, rid):
        """Thèmes jamais tirés (TA-9), comme pour le MJ IA (rpg-gm-agents `safety.line_themes`) : ceux sur la ligne d'un
        joueur, plus ceux que le créateur a retirés du scénario. Une limite illisible lève ; un scénario illisible
        n'écarte rien de plus. Les thèmes ne sont ni gardés, ni journalisés."""
        async def removed():
            scenario = self.scenes.scenario(context)
            if not scenario:
                return []
            try:
                found = await self.scenes.codex('/entities/' + scenario, context, rid)
            except TableError:
                return []
            declared = (found.get('data') or {}).get('sensitive_themes') if isinstance(found, dict) else None
            return [t['theme'] for t in declared or [] if isinstance(t, dict) and t.get('treatment') == 'removed'
                    and isinstance(t.get('theme'), str) and 0 < len(t['theme']) <= 64]
        lines, themes = await asyncio.gather(self.scenes.hub.lines(context['campaign_ref'], rid), removed())
        return list(dict.fromkeys(lines + themes))[:30]

    def draws(self, session):
        return self.scenes.read(session).get('random_draws') or []

    async def listing(self, actor, session, rid, lang='fr'):
        context = await self.scenes.gm(actor, session, rid)
        tables, unavailable = [], []
        for source, read in (('rules', self.base_tables), ('codex', self.universe_tables)):
            try:
                tables += await read(context, rid, lang)
            except TableError:
                unavailable.append(source)
        try:
            party = await self.party(context, session, rid)
        except TableError:
            party = None
        return {'tables': tables, 'party': party, 'unavailable': unavailable,
                'draws': list(reversed(self.draws(session)))[:RECENT]}

    async def rows(self, actor, session, table, rid, lang='fr'):
        """Lignes de la première table, pour que le MJ en choisisse une lui-même (TA-10)."""
        context = await self.scenes.gm(actor, session, rid)
        source, ident = table.split(':', 1)
        if source == 'rules':
            body = await self.sources.read('rules', f"/api/v1/editions/{context['edition_id']}/resolution/random-tables/"
                                           + ident, rid, params={'lang': lang})
            found = body.get('data') or {}
        else:
            found = await self.scenes.codex('/random-tables/' + ident.split('/')[-1], context, rid)
        return {'table': table, 'name': text(found.get('name'), lang),
                'rows': [{'id': r['id'], 'label': text(r.get('label'), lang) or r.get('ref') or r.get('table') or r['id']}
                         for r in found.get('rows') or [] if isinstance(r, dict) and isinstance(r.get('id'), str)]}

    # ---- tirage (TA-5, TA-10) ----
    async def action(self, context, table, rid):
        if table.startswith('rules:'):
            return {'kind': 'roll_table', 'table': table.removeprefix('rules:')}
        found = await self.scenes.codex('/random-tables/' + table.split('/')[-1] + '/rules-context', context, rid)
        if not isinstance(found.get('table'), dict):
            raise TableError(503)
        return {'kind': 'roll_table', 'table': found['table'], 'tables': found.get('tables') or []}

    async def resolve(self, context, actor, session, command, request, rid):
        """Allers-retours avec rpg-rules ; chaque dé demandé est un jet secret du MJ, tiré et gardé par la table."""
        from rpg_table.dice import RollCommand
        from rpg_table.rules import TEXT_ONLY
        edition = context['edition_id']
        if edition == TEXT_ONLY:
            return {'outcome': 'gm_referral', 'referral': {'reason': 'rules_absent'}}
        for step in range(MAX_STEPS):
            try:
                body = await self.sources.read('rules', f'/api/v1/editions/{edition}/resolve', rid,
                                               params={'lang': command.lang}, body=request, maximum=1048576)
            except TableError as error:
                reason = 'invalid_request' if error.status == 422 else 'rules_unavailable'
                return {'outcome': 'gm_referral', 'referral': {'reason': reason}}
            data = body.get('data') if isinstance(body, dict) else None
            if not isinstance(data, dict) or data.get('outcome') != 'roll_required':
                return data if isinstance(data, dict) else {'outcome': 'gm_referral', 'referral': {'reason': 'rules_unavailable'}}
            entered = []
            for roll in data.get('rolls') or []:
                faces = (roll.get('dice') or {}).get('faces') if isinstance(roll, dict) else None
                if type(faces) is not int or not 1 <= faces <= 1000 or not isinstance(roll.get('id'), str):
                    return {'outcome': 'gm_referral', 'referral': {'reason': 'dice_not_supported'}}
                if faces == 1:  # une seule ligne reste après les filtres : rien à lancer
                    entered.append({'id': roll['id'], 'dice': [1]})
                    continue
                receipt = RollCommand(operation_id=uuid5(command.operation_id, f'{step}:{roll["id"]}'),
                                      expression=f'1d{faces}', visibility='gm', lang=command.lang,
                                      reason=('Table · ' + roll['id'])[:200])
                rolled, _ = self.store.roll(session, context['campaign_ref'], actor['sub'], receipt)
                entered.append({'id': roll['id'], 'dice': rolled['payload']['dice']})
            request = request | {'rolls': list(request.get('rolls') or []) + entered}
        return {'outcome': 'gm_referral', 'referral': {'reason': 'rules_unavailable'}}

    async def draw(self, actor, session, command, rid):
        context = await self.scenes.gm(actor, session, rid, write=True)
        operation = str(command.operation_id)

        def replayed():
            return next((old for old in self.draws(session) if old['operation_id'] == operation and old['actor_sub'] == actor['sub']), None)
        if old := replayed():
            return {'draw': old, 'referral': None}
        # Lectures du codex, du hub et des fiches hors du verrou de la partie : une source lente ne fige pas la table.
        table, reroll = command.table, None
        if command.reroll_of:
            reroll = next((d for d in self.draws(session) if d['id'] == command.reroll_of), None)
            if reroll is None:
                raise TableError(404)
            table = reroll['table']
        # Indépendantes, elles partent ensemble : l'une après l'autre, le tirage dépassait la seconde du CDC § 7 (YVE-377).
        lines, action, party = await asyncio.gather(self.lines(context, rid), self.action(context, table, rid),
                                                    self.party(context, session, rid), return_exceptions=True)
        if isinstance(lines, TableError):
            return {'draw': None, 'referral': {'reason': 'limits_unavailable', 'table': table, 'missing': None}}
        if isinstance(party, TableError):
            party = None  # sans niveau, rpg-rules demande le contexte au MJ s'il en a besoin
        for found in (lines, action, party):
            if isinstance(found, BaseException):
                raise found
        if lines:
            action['lines'] = lines
        if party:
            action['party'] = party
        if command.choose:
            action['choose'] = command.choose
        if reroll and reroll.get('request_digest'):
            action['reroll_of'] = reroll['request_digest']
        request = {'context': {'phase': 'out_of_combat', 'creatures': [{'id': 'table'}]}, 'action': action}
        async with self.room(session).lock:
            if old := replayed():
                return {'draw': old, 'referral': None}
            data = await self.resolve(context, actor, session, command, request, rid)
            if data.get('outcome') != 'effects':
                referral = data.get('referral') or {}
                reason = referral.get('reason') if isinstance(referral.get('reason'), str) else 'rules_unavailable'
                return {'draw': None, 'referral': {'reason': reason, 'table': table,
                                                   'missing': referral.get('missing') if reason == 'insufficient_context' else None}}
            outcome = next((e for e in data.get('effects') or [] if isinstance(e, dict) and e.get('brick') == 'outcome.table_roll'), None)
            if outcome is None or not isinstance(outcome.get('result'), dict):
                return {'draw': None, 'referral': {'reason': 'rules_unavailable', 'table': table, 'missing': None}}
            draw = {'id': 'draw/' + str(uuid4()), 'operation_id': operation, 'actor_sub': actor['sub'], 'table': table,
                    'name': outcome.get('name') or table, 'category': outcome.get('category'),
                    'mode': outcome.get('mode') or 'roll', 'reroll_of': reroll['id'] if reroll else None,
                    'result': {key: outcome['result'].get(key) for key in ('row', 'label', 'ref', 'count', 'xp')
                               if outcome['result'].get(key) is not None},
                    'steps': [{'name': s.get('name'), 'die': s.get('die'), 'row': (s.get('row') or {}).get('label'),
                               'eligible': s.get('eligible'), 'filtered': len(s.get('filtered') or [])}
                              for s in outcome.get('steps') or [] if isinstance(s, dict)],
                    'context': outcome.get('context'), 'request_digest': data.get('request_digest'),
                    'proposed': any(n.get('code') == 'rule_not_validated' for n in data.get('notes') or [] if isinstance(n, dict)),
                    'used': False, 'shown': False, 'lang': command.lang, 'created_at': now()}
            draw['result'].setdefault('label', draw['result'].get('ref') or draw['result'].get('row') or '')
            self.scenes.write(session, lambda data: data | {'random_draws': (data.get('random_draws') or [])[-(KEPT - 1):] + [draw]})
            self.journal(session, draw, 'drawn', 'gm')
        await self.emit(session, {'type': 'random_table.drawn', 'visibility': 'gm', 'payload': draw})
        return {'draw': draw, 'referral': None}

    # ---- le MJ s'en sert ou le montre (TA-5, TA-12) ----
    def change(self, session, draw_id, field):
        """Marque le tirage ; `None` s'il l'était déjà (une commande rejouée ne republie rien)."""
        found = {}

        def apply(data):
            draws = data.get('random_draws') or []
            for draw in draws:
                if draw['id'] == draw_id:
                    found['draw'], found['new'] = draw, not draw[field]
                    draw[field] = True
            return data | {'random_draws': draws}
        self.scenes.write(session, apply)
        if 'draw' not in found:
            raise TableError(404)
        return found['draw'], found['new']

    async def use(self, actor, session, command, rid):
        await self.scenes.gm(actor, session, rid, write=True)
        draw, new = self.change(session, command.draw_id, 'used')
        if new:
            self.journal(session, draw, 'used', 'gm')
            await self.emit(session, {'type': 'random_table.drawn', 'visibility': 'gm', 'payload': draw})
        return {'draw': draw}

    async def show(self, actor, session, command, rid):
        await self.scenes.gm(actor, session, rid, write=True)
        draw, new = self.change(session, command.draw_id, 'shown')
        if new:
            self.journal(session, draw, 'shown', 'public', shown_view(draw))
            await self.emit(session, {'type': 'random_table.drawn', 'visibility': 'gm', 'payload': draw})
            await self.emit(session, {'type': 'random_table.shown', 'payload': shown_view(draw)})
        return {'draw': draw}

    def journal(self, session, draw, kind, visibility, data=None):
        """Chaque tirage au journal de la partie (TA-8) : MJ seul, sauf un tirage montré."""
        from rpg_table.store import JournalDelivery
        words = TEXT.get(draw['lang'], TEXT['fr'])
        ident = str(uuid4())
        entry = {'event_id': ident, 'type': 'effect', 'visibility': visibility,  # types du journal du hub : message, narration, roll, effect
                 'text': words[kind].format(name=draw['name'], label=draw['result']['label'])[:2000],
                 'data': (data if data is not None else draw) | {'kind': 'random_table', 'action': kind,
                                                                 'source_ref': 'table:table/' + session}}
        with self.store.lock, Session(self.store.engine) as db:
            db.add(JournalDelivery(event_id=ident, session_id=session, entry=entry))
            db.commit()


def attach_random_tables(app, rooms, actor, query, scenes):
    from typing import Literal as L
    from fastapi import Query, Request
    tables = rooms.random_tables = RandomTables(scenes)

    def path(suffix):
        return '/api/v1/sessions/{ident}/random-tables' + suffix

    @app.get(path(''))
    async def random_tables_list(ident: UUID, request: Request, lang: L['en', 'fr'] = 'fr'):
        query(request, {'lang'})
        return await tables.listing(await actor(request), str(ident), request.state.request_id, lang)

    @app.get(path('/rows'))
    async def random_table_rows(ident: UUID, request: Request, table: str = Query(pattern=TABLE, max_length=200),
                                lang: L['en', 'fr'] = 'fr'):
        query(request, {'table', 'lang'})
        return await tables.rows(await actor(request), str(ident), table, request.state.request_id, lang)

    for name, model, method in (('draws', Draw, tables.draw), ('use', Mark, tables.use), ('show', Mark, tables.show)):
        def route(model=model, method=method):
            async def handler(ident: UUID, body: model, request: Request):
                query(request, set())
                principal = await actor(request)
                rooms.rate(principal['sub'])
                return await method(principal, str(ident), body, request.state.request_id)
            return handler
        app.post(path('/' + name))(route())
    return tables
