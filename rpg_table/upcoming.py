"""Panneau « À venir » du MJ (CDC « Accès rapide aux tables », lot 6 : ART-16, ART-17, ART-18).

Le codex dit ce qui est préparé pour la scène en cours et ses suites (`/upcoming`, lot 5) ; la table y ajoute l'état du
panneau : préparé, validé, corrigé, apparu, non utilisé. Le MJ valide ou corrige un élément avant son apparition ; sans
validation il apparaît tel que préparé. Le MJ IA y propose quand un MJ humain est présent.

MJ seul : la liste, les corrections et les notifications (`upcoming.changed`, visibilité `gm`) ne sortent jamais vers un
joueur ni la TV ; un élément n'arrive aux écrans que par `play` ou `launch`, au moment où le MJ le joue. Un codex
indisponible ne bloque rien : le panneau le dit et la partie continue.
"""
from contextlib import suppress
from typing import Literal

from pydantic import Field

from rpg_table.actions import Operation
from rpg_table.errors import TableError
from rpg_table.scenes import SLUG, pick

HIDDEN = ('waiting_text', 'loot', 'merchant')  # ni jouables ni à valider : textes d'attente, butin (inventaire du groupe)
TEXTUAL = ('narration', 'npc_line')  # seuls éléments dont le texte se corrige ici ; l'image et la musique, dans le Studio
HISTORY = 20


class Pick(Operation):
    element_id: str = Field(pattern=rf'^prepared/{SLUG}$', max_length=200)


class Correct(Pick):
    text: str = Field(min_length=1, max_length=4000, strict=True)
    lang: Literal['en', 'fr'] = 'fr'


class Propose(Pick):
    note: str = Field(default='', max_length=300, strict=True)


def state(data):
    return data.get('upcoming') or {'items': {}, 'seen': {}}


def status_of(entry, played, element_id, corrected):
    if element_id in played:
        return 'appeared'
    if entry.get('status') == 'unused':
        return 'unused'
    if corrected:
        return 'corrected'
    return 'validated' if entry.get('status') == 'validated' else 'prepared'


def leave(data, scene_id):
    """Le groupe passe à `scene_id` : ce qui était préparé ailleurs et n'a pas servi devient « non utilisé » (ART-18 : il
    reste dans l'univers, pour une séance suivante). Appelé par `launch` dans sa transaction."""
    up = state(data)
    for owner in [owner for owner in up['seen'] if owner != scene_id]:
        for ident, kind in up['seen'].pop(owner).items():
            if ident not in data['played']:
                up['items'][ident] = up['items'].get(ident, {}) | {'status': 'unused', 'scene_id': owner, 'kind': kind}
    return data | {'upcoming': up}


class Upcoming:
    def __init__(self, scenes):
        self.scenes = scenes

    async def notify(self, session):
        from rpg_table.realtime import Room
        await self.scenes.rooms.broadcast(self.scenes.rooms.rooms.setdefault(session, Room()),
                                          {'v': 1, 'type': 'upcoming.changed', 'visibility': 'gm', 'payload': {}})

    async def listing(self, actor, session, rid, lang='fr'):
        context = await self.scenes.gm(actor, session, rid)
        data = self.scenes.read(session)
        up, current = state(data), data['scene_id']
        played = set(data['played'])
        history = [{'id': ident, 'scene_id': entry.get('scene_id'), 'kind': entry.get('kind'), 'status': 'unused'}
                   for ident, entry in up['items'].items() if entry.get('status') == 'unused' and ident not in played][-HISTORY:]
        if not current:
            return {'scene_id': None, 'items': [], 'history': history, 'unavailable': False}
        try:
            found = await self.scenes.codex('/upcoming', context, rid, scene_id=current, depth=1)
            scenes = [s for s in found.get('scenes') or [] if isinstance(s, dict) and isinstance(s.get('id'), str)]
        except TableError:
            return {'scene_id': current, 'items': [], 'history': history, 'unavailable': True}
        texts, titles = {}, {}
        for scene in scenes:
            with suppress(TableError):
                texts.update({e['id']: e for e in await self.scenes.elements(context, scene['id'], rid, fresh=True)})
        with suppress(TableError):
            titles = await self.scenes.entities(context, rid, 'scene', lang)
        items, seen = [], {}
        for scene in scenes:
            for element in scene.get('prepared') or []:
                if not isinstance(element, dict) or not isinstance(element.get('id'), str) or element.get('kind') in HIDDEN:
                    continue
                ident, kind = element['id'], element.get('kind')
                entry = up['items'].get(ident, {})
                status = status_of(entry, played, ident, bool(element.get('corrected')))
                seen.setdefault(scene['id'], {})[ident] = kind
                items.append({
                    'id': ident, 'scene_id': scene['id'], 'scene_title': pick((titles.get(scene['id']) or {}).get('name'), lang) or scene['id'],
                    'distance': scene.get('distance', 0), 'kind': kind, 'key': element.get('key'), 'npc_id': element.get('npc_id'),
                    'ready': bool(element.get('ready')), 'improvised': bool(element.get('improvised')),
                    'media': len(element.get('media') or []), 'status': status,
                    'text': pick((texts.get(ident) or {}).get('text'), lang)[:600] if kind in TEXTUAL else '',
                    'can_correct': kind in TEXTUAL and status not in ('appeared', 'unused'),
                    'proposed_by': entry.get('proposed_by'), 'note': entry.get('note')})
        if seen != up['seen']:
            self.scenes.write(session, lambda data: data | {'upcoming': state(data) | {'seen': seen}})
        return {'scene_id': current, 'items': items, 'history': history, 'unavailable': False}

    def known(self, session, element_id):
        """Seul un élément vu dans la liste du MJ se valide, se corrige ou se propose : jamais un identifiant au hasard."""
        for owner, elements in state(self.scenes.read(session))['seen'].items():
            if element_id in elements:
                return owner, elements[element_id]
        raise TableError(404)

    def mark(self, session, element_id, **fields):
        def change(data):
            up = state(data)
            up['items'][element_id] = up['items'].get(element_id, {}) | fields
            return data | {'upcoming': up}
        self.scenes.write(session, change)

    async def validate(self, actor, session, command, rid):
        await self.scenes.gm(actor, session, rid, write=True)
        self.known(session, command.element_id)
        self.mark(session, command.element_id, status='validated')
        await self.notify(session)
        return {'operation_id': str(command.operation_id), 'element_id': command.element_id, 'status': 'validated'}

    async def correct(self, actor, session, command, rid):
        context = await self.scenes.gm(actor, session, rid, write=True)
        owner, kind = self.known(session, command.element_id)
        if kind not in TEXTUAL:
            raise TableError(422)
        if command.element_id in self.scenes.read(session)['played']:
            raise TableError(409)
        path = '/prepared/' + command.element_id.removeprefix('prepared/')
        element = await self.scenes.codex(path, context, rid)
        text = element.get('text') if isinstance(element.get('text'), dict) else {}
        revision = element.get('revision')
        if type(revision) is not int or revision < 1:
            raise TableError(503)
        await self.scenes.codex_write('PATCH', path, context, rid, {'expected_revision': revision, 'text': text | {command.lang: command.text}})
        for key in [key for key in self.scenes.decks if key[2] == owner]:
            self.scenes.decks.pop(key)  # la scène jouée relit le texte corrigé, pas la copie gardée 5 minutes
        self.mark(session, command.element_id, status='validated')
        await self.notify(session)
        return {'operation_id': str(command.operation_id), 'element_id': command.element_id, 'status': 'corrected'}

    async def propose(self, actor, session, command, rid):
        """Le MJ IA signale au MJ humain ce qu'il voudrait voir apparaître ; rien n'est joué, rien n'est validé."""
        context = await self.scenes.gm(actor, session, rid, write=True)
        if actor.get('token_use') == 'user':
            raise TableError(403)
        if context.get('gm_type') == 'ai':
            raise TableError(409, code='no_human_gm')
        await self.listing(actor, session, rid)  # le MJ IA propose avant que le MJ humain ouvre le panneau : on relit
        self.known(session, command.element_id)
        self.mark(session, command.element_id, proposed_by='ai_gm', note=command.note)
        await self.notify(session)
        return {'operation_id': str(command.operation_id), 'element_id': command.element_id, 'proposed_by': 'ai_gm'}


def attach_upcoming(app, rooms, actor, query, upcoming):
    from typing import Literal as L
    from uuid import UUID
    from fastapi import Request

    def path(suffix):
        return '/api/v1/sessions/{ident}/scenes/upcoming' + suffix

    @app.get(path(''))
    async def upcoming_list(ident: UUID, request: Request, lang: L['en', 'fr'] = 'fr'):
        query(request, {'lang'})
        return await upcoming.listing(await actor(request), str(ident), request.state.request_id, lang)

    for name, model, method in (('validate', Pick, upcoming.validate), ('correct', Correct, upcoming.correct),
                                ('propose', Propose, upcoming.propose)):
        def route(model=model, method=method):
            async def handler(ident: UUID, body: model, request: Request):
                query(request, set())
                principal = await actor(request)
                rooms.rate(principal['sub'])
                return await method(principal, str(ident), body, request.state.request_id)
            return handler
        app.post(path('/' + name))(route())
