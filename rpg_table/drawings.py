"""Dessin et pointeur partagé (CDC Dessin et pointeur partagé, lot 0) : pointeur animé, tracé en direct, une couleur par
joueur, dessins éphémères ou épinglés.

- Le pointage (`pointer.show`) et le tracé en cours (`drawing.stroke`) prennent le chemin des gabarits de zone
  (`zone.preview`) : relayés tels quels à la salle, jamais acquittés ni enregistrés, en moins de 150 ms (DP-1, DP-2).
- Un dessin terminé (`drawing.create`) est éphémère par défaut : chaque écran l'efface seul au bout de 8 s, la table le
  garde en mémoire le temps qu'on puisse l'épingler (`drawing.pin`, DP-4). Épinglé, il est enregistré pour la séance et
  revient à la reconnexion (`state.snapshot.drawings`) ; il part à la fin de la partie ou quand la carte change.
- Une couleur par participant, donnée par la table à son premier geste et gardée toute la séance (DP-3), prise dans une
  palette distincte des couleurs de sens de la charte.
- Contrat posé pour les lots suivants : un dessin est `shared` (tout le groupe, la télé comprise, DP-6) ou `private`
  (le MJ seul, il ne quitte jamais l'écran de son auteur, DP-7) ; `state.player_drawing` coupe le dessin des joueurs.
- La télé ne dessine pas, elle montre. Rien de ceci n'entre dans le journal.
- Lot 3 : le MJ IA pointe par REST (`point`, DP-10), le même signal que `pointer.show`, sur un point ou au milieu d'une
  porte ; il lit le plan des joueurs (`plan`, DP-11) : les dessins épinglés partagés, avec leur auteur et leurs cases.
"""
from datetime import datetime, timezone
from math import floor, hypot
from time import monotonic, time
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictFloat, model_validator
from sqlalchemy import JSON, Column, func
from sqlmodel import Field as SQLField, Session, SQLModel, delete, select

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

EPHEMERAL_SECONDS = 8  # DP-4
MAX_POINTS = 200  # main levée ; les flèches, lignes et cercles en ont deux
MAX_PINNED = 100  # par séance
MAX_EPHEMERAL = 100  # encore à l'écran, par séance
# DP-3 : lisibles sur la carte et à ΔE ≥ 20 des couleurs de sens de la charte (or, danger, déplacement, bonus,
# réaction, privé) et entre elles ; au-delà de huit participants, la palette recommence.
PALETTE = ('#ff9a1f', '#3d6bff', '#c8f03c', '#ff86a6', '#f2f2f2', '#c9a27e', '#ff6b3d', '#d0ff8a')
# Live frames sharing the zone templates' path: relayed, never acknowledged nor logged.
LIVE = ('pointer.show', 'drawing.stroke')


class DrawingColor(SQLModel, table=True):
    """DP-3 : la couleur de chaque participant pour la séance."""
    session_id: str = SQLField(primary_key=True)
    actor_sub: str = SQLField(primary_key=True)
    color: str


class PinnedDrawing(SQLModel, table=True):
    """DP-4 : un dessin épinglé, gardé jusqu'à la fin de la séance."""
    drawing_id: str = SQLField(primary_key=True)
    session_id: str = SQLField(index=True)
    created: float
    data: dict = SQLField(sa_column=Column(JSON, nullable=False))


class Point(Strict):
    """Position sur la carte, en cases (fractions comprises), coin haut gauche à (0, 0)."""
    x: StrictFloat = Field(ge=0, le=1000)
    y: StrictFloat = Field(ge=0, le=1000)


class Pointer(Point):
    pass


class Shape(Strict):
    drawing_id: UUID
    shape: Literal['freehand', 'line', 'arrow', 'circle']
    # Une ligne et une flèche : départ et arrivée ; un cercle : centre et un point du bord.
    points: list[Point] = Field(min_length=2, max_length=MAX_POINTS)
    visibility: Literal['shared', 'private'] = 'shared'

    @model_validator(mode='after')
    def two_points(self):
        if self.shape != 'freehand' and len(self.points) != 2:
            raise ValueError('Two points')
        return self


class Stroke(Shape):
    """Tracé en cours : un trait à main levée peut n'avoir encore qu'un point."""
    points: list[Point] = Field(min_length=1, max_length=MAX_POINTS)

    @model_validator(mode='after')
    def two_points(self):
        if self.shape != 'freehand' and len(self.points) > 2:
            raise ValueError('Two points at most')
        return self


class Create(Shape):
    pinned: StrictBool = False


class GmPointer(Strict):
    """DP-10 : le MJ (le MJ IA surtout) pointe un point de la carte ou le milieu d'un mur, d'une porte."""
    x: StrictFloat | None = Field(default=None, ge=0, le=1000)
    y: StrictFloat | None = Field(default=None, ge=0, le=1000)
    wall_id: str | None = Field(default=None, pattern=r'^[a-z0-9][a-z0-9-]{0,39}$')

    @model_validator(mode='after')
    def one_target(self):
        if (self.wall_id is None) == (self.x is None or self.y is None) or (self.x is None) != (self.y is None):
            raise ValueError('A point or a wall')
        return self


class Ref(Strict):
    drawing_id: UUID


def map_key(state):
    from rpg_table.measures import map_key as key
    return key(state.get('map'))


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


class Drawings:
    """Dessins éphémères en mémoire ({séance: {drawing_id: (échéance, dessin, carte)}}), épinglés et couleurs en base."""

    def __init__(self, rooms):
        self.rooms = rooms
        self.recent = {}
        self.authors = {}  # (séance, drawing_id) -> auteur de son premier tracé : un autre ne le reprend pas
        self.maps = {}  # séance -> carte vue au dernier changement d'état (`follow`)
        self.colors = {}  # (séance, participant) -> couleur : lue en base une fois, puis à chaque image depuis la mémoire

    @property
    def store(self):
        return self.rooms.store

    # Droits ---------------------------------------------------------------------------------------------------

    def allowed(self, peer, session_id, points, visibility='shared'):
        """La télé montre et ne dessine pas ; un joueur ne dessine qu'en partagé, et pas quand le MJ a coupé le dessin.
        Tous les points sont sur la carte."""
        if peer.actor.get('token_use') == 'tv' or peer.view == 'tv':
            raise TableError(403)
        state = self.store.current_state(session_id)
        if peer.role != 'gm':
            if visibility == 'private':
                raise TableError(403)
            if not state.get('player_drawing', True):
                raise TableError(403, code='drawing_disabled')
        map_ = state.get('map') or {}
        if any(p.x > map_.get('width', 0) or p.y > map_.get('height', 0) for p in points):
            raise TableError(422)
        if peer.role != 'gm' and points:
            self.assert_seen(peer, session_id, state, points)
        return state

    def assert_seen(self, peer, session_id, state, points):
        """DP-8 : un joueur ne pointe ni ne dessine sur une zone cachée, c'est-à-dire dans le brouillard du MJ ou hors de ce
        que voient ou se rappellent ses personnages (murs). Un seul point caché refuse le tout, et le refus est le même
        pour une case vide ou occupée : rien ne trahit ce qui s'y trouve. Le MJ n'est pas limité."""
        from rpg_table.state import cell_fogged, normalize_fog
        fog, grid = normalize_fog(state.get('fog')), state['map']
        cells = {(min(int(p.x), grid['width'] - 1), min(int(p.y), grid['height'] - 1)) for p in points}
        if any(cell_fogged(fog, x, y) for x, y in cells):
            raise TableError(403, code='hidden_area')
        view = self.store.vision_view(state, peer.campaign, 'player', peer.actor['sub'], remember=False)
        if view is not None and 'visible' in view:  # no walls: only the GM's fog hides anything
            known = view['visible'] | view['explored']
            if any(not known[y, x] for x, y in cells):
                raise TableError(403, code='hidden_area')

    def claim(self, session_id, ident, sub):
        """Un dessin reste à celui qui l'a commencé, comme un gabarit de zone (`Zones.claim`)."""
        owner = self.authors.get((session_id, ident))
        if owner is not None and owner != sub:
            raise TableError(403)
        if len(self.authors) > 4096:
            self.authors.clear()
        self.authors[session_id, ident] = sub

    def color(self, session_id, sub):
        if (session_id, sub) in self.colors:
            return self.colors[session_id, sub]
        with self.store.lock, Session(self.store.engine) as db:
            found = db.get(DrawingColor, (session_id, sub))
            if found is None:
                self.store.transaction(db)
                taken = db.exec(select(func.count()).select_from(DrawingColor).where(DrawingColor.session_id == session_id)).one()
                found = DrawingColor(session_id=session_id, actor_sub=sub, color=PALETTE[taken % len(PALETTE)])
                db.add(found)
                db.commit()
                db.refresh(found)
            if len(self.colors) > 4096:
                self.colors.clear()
            self.colors[session_id, sub] = found.color
            return found.color

    async def announce(self, session_id, event):
        from rpg_table.realtime import Room
        await self.rooms.broadcast(self.rooms.rooms.setdefault(session_id, Room()), event)

    @staticmethod
    def event(kind, drawing, **extra):
        """Un dessin privé ne va qu'aux écrans de son auteur (`state.audience_event`)."""
        event = {'v': 1, 'type': kind, 'payload': drawing, **extra}
        if drawing.get('visibility') == 'private':
            event['private_to'] = drawing['author_sub']
        return event

    # Images en direct (DP-1, DP-2) --------------------------------------------------------------------------------

    async def live(self, peer, session_id, kind, payload):
        sub = peer.actor['sub']
        self.store.assert_running(session_id)
        if kind == 'pointer.show':
            pointer = Pointer.model_validate(payload)
            self.allowed(peer, session_id, [pointer])
            await self.announce(session_id, {'v': 1, 'type': 'pointer.shown', 'transient': True, 'payload': {
                'author_sub': sub, 'color': self.color(session_id, sub), 'x': pointer.x, 'y': pointer.y}})
            return
        stroke = Stroke.model_validate(payload)
        self.allowed(peer, session_id, stroke.points, stroke.visibility)
        self.claim(session_id, str(stroke.drawing_id), sub)
        await self.announce(session_id, self.event('drawing.stroke', {
            'drawing_id': str(stroke.drawing_id), 'author_sub': sub, 'color': self.color(session_id, sub),
            'shape': stroke.shape, 'points': [p.model_dump() for p in stroke.points], 'visibility': stroke.visibility},
            transient=True))

    async def point(self, actor, session_id, rid, body):
        """DP-10 : le MJ pointe par REST, le MJ IA surtout (même signal animé que `pointer.show`, chez tous). Une porte
        secrète pas encore trouvée n'existe pas : la pointer la dévoilerait."""
        from rpg_table.doors import cells_of, known
        context = await self.rooms.hub.authorize(actor, session_id, rid, gm=True)
        self.rooms.rate_preview(actor['sub'])
        self.store.assert_running(session_id)
        state = self.store.current_state(session_id)
        map_ = state.get('map') or {}
        x, y = body.x, body.y
        if body.wall_id is not None:
            wall = self.store.door_of(context['campaign_ref'], state, body.wall_id)
            if wall is None or wall.get('kind') == 'door' and not known(wall):
                raise TableError(404)
            x0, y0, x1, y1 = cells_of(wall, map_['width'], map_['height'])
            x, y = round((x0 + x1) / 2, 2), round((y0 + y1) / 2, 2)
        if x > map_.get('width', 0) or y > map_.get('height', 0):
            raise TableError(422)
        sub = actor['sub']
        shown = {'author_sub': sub, 'color': self.color(session_id, sub), 'x': x, 'y': y}
        await self.announce(session_id, {'v': 1, 'type': 'pointer.shown', 'transient': True, 'payload': shown})
        return shown

    async def plan(self, actor, session_id, rid):
        """DP-11 : les dessins épinglés du groupe, pour que le MJ IA comprenne le plan des joueurs : leur auteur (rôle,
        personnage, nom de son pion), leur forme et leurs cases. Jamais un éphémère, jamais un dessin privé."""
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', gm=True, running=False)
        state = self.store.current_state(session_id)
        map_ = state.get('map') or {}
        names = {t.get('source_ref'): t.get('name') for t in state.get('tokens', [])}
        items, drawings = [], self.pinned(session_id)
        people = await self.rooms.hub.members(context['campaign_ref'], rid) if drawings else {}
        for drawing in drawings:
            person = people.get(drawing['author_sub'], {})
            role = person.get('role')  # None: no longer a member of the campaign
            character = person.get('character_ref') if role == 'player' else None
            cells = []
            for p in drawing['points']:
                cell = [min(floor(p['x']), max(map_.get('width', 1) - 1, 0)), min(floor(p['y']), max(map_.get('height', 1) - 1, 0))]
                if not cells or cells[-1] != cell:
                    cells.append(cell)
            item = drawing | {'cells': cells, 'author': {'sub': drawing['author_sub'], 'role': role,
                                                          'character_ref': character, 'name': names.get(character)}}
            if drawing['shape'] == 'circle':
                (a, b) = drawing['points']
                item['radius'] = round(hypot(b['x'] - a['x'], b['y'] - a['y']), 1)
            items.append(item)
        return items

    # Dessins terminés (DP-4) --------------------------------------------------------------------------------------

    async def command(self, peer, session_id, kind, payload):
        self.store.assert_running(session_id)
        if kind == 'drawing.create':
            return await self.create(peer, session_id, Create.model_validate(payload))
        if kind == 'drawing.clear':
            Strict.model_validate(payload)
            return await self.clear(peer, session_id)
        ident = str(Ref.model_validate(payload).drawing_id)
        if kind == 'drawing.pin':
            return await self.pin(peer, session_id, ident)
        if kind == 'drawing.delete':
            return await self.delete(peer, session_id, ident)
        if kind == 'drawing.show':
            return await self.show(peer, session_id, ident)
        raise TableError(400)

    def visible(self, drawing, sub):
        return drawing['visibility'] == 'shared' or drawing['author_sub'] == sub

    def fresh(self, session_id):
        """Les éphémères encore à l'écran ; les autres sont oubliés."""
        recent = self.recent.get(session_id, {})
        for key in [k for k, (until, _, _) in recent.items() if until <= monotonic()]:
            del recent[key]
        return recent

    async def create(self, peer, session_id, command):
        sub = peer.actor['sub']
        state = self.allowed(peer, session_id, command.points, command.visibility)
        ident = str(command.drawing_id)
        self.claim(session_id, ident, sub)
        if ident in self.fresh(session_id) or self.pinned_row(ident) is not None:
            raise TableError(409)
        key = map_key(state)
        drawing = {'drawing_id': ident, 'session_id': session_id, 'author_sub': sub, 'color': self.color(session_id, sub),
                   'shape': command.shape, 'points': [p.model_dump() for p in command.points], 'pinned': command.pinned,
                   'visibility': command.visibility, 'created_at': now()}
        if command.pinned:
            self.keep(session_id, drawing, key)
            await self.announce(session_id, self.event('drawing.pinned', drawing))
            return drawing
        if session_id not in self.recent and len(self.recent) > 256:
            self.recent.pop(next(iter(self.recent)))  # bounded memory: the oldest games lose their ephemeral drawings
        recent = self.recent.setdefault(session_id, self.fresh(session_id))
        if len(recent) >= MAX_EPHEMERAL:
            raise TableError(429)
        recent[ident] = (monotonic() + EPHEMERAL_SECONDS, drawing, key)
        drawing = drawing | {'expires_in_ms': EPHEMERAL_SECONDS * 1000}
        await self.announce(session_id, self.event('drawing.created', drawing))
        return drawing

    async def pin(self, peer, session_id, ident):
        """N'importe quel participant épingle un dessin qu'il voit encore (le groupe valide le plan) ; l'auteur reste."""
        key = map_key(self.allowed(peer, session_id, []))
        found = self.fresh(session_id).get(ident)
        # A drawing of the previous map is gone with it, even within its 8 seconds.
        if found is None or found[2] != key or not self.visible(found[1], peer.actor['sub']):
            raise TableError(409, code='drawing_not_found')
        drawing = found[1] | {'pinned': True}
        self.keep(session_id, drawing, key)
        del self.recent[session_id][ident]
        await self.announce(session_id, self.event('drawing.pinned', drawing))
        return drawing

    async def delete(self, peer, session_id, ident):
        """Son auteur ou le MJ retire un dessin épinglé."""
        if peer.actor.get('token_use') == 'tv' or peer.view == 'tv':
            raise TableError(403)
        row = self.pinned_row(ident)
        if row is None or row.session_id != session_id or not self.visible(row.data, peer.actor['sub']):
            raise TableError(409, code='drawing_not_found')
        if row.data['author_sub'] != peer.actor['sub'] and peer.role != 'gm':
            raise TableError(403)
        with self.store.lock, Session(self.store.engine) as db:
            db.exec(delete(PinnedDrawing).where(PinnedDrawing.drawing_id == ident))
            db.commit()
        await self.announce(session_id, self.event('drawing.deleted', {'drawing_id': ident},
                                                   **({'private_to': row.data['author_sub']} if row.data['visibility'] == 'private' else {})))
        return {'drawing_id': ident}

    # Contrôle du MJ (lot 1, DP-7, DP-9) ---------------------------------------------------------------------------

    @staticmethod
    def gm(peer):
        if peer.role != 'gm' or peer.actor.get('token_use') == 'tv' or peer.view == 'tv':
            raise TableError(403)

    async def show(self, peer, session_id, ident):
        """DP-7 : le MJ montre au groupe un de ses dessins privés ; éphémère, il reste 8 s de plus chez chacun."""
        self.gm(peer)
        sub = peer.actor['sub']
        key = map_key(self.store.current_state(session_id))
        found = self.fresh(session_id).get(ident)
        if found is not None and found[2] == key and found[1]['visibility'] == 'private' and found[1]['author_sub'] == sub:
            drawing = found[1] | {'visibility': 'shared'}
            self.recent[session_id][ident] = (monotonic() + EPHEMERAL_SECONDS, drawing, key)
            drawing = drawing | {'expires_in_ms': EPHEMERAL_SECONDS * 1000}
            await self.announce(session_id, self.event('drawing.created', drawing))
            return drawing
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(PinnedDrawing, ident)
            # A pinned drawing of the previous map leaves with it, even before `follow` removes it.
            if (row is None or row.session_id != session_id or row.data['visibility'] != 'private'
                    or row.data['author_sub'] != sub or row.data.get('map') != key):
                raise TableError(409, code='drawing_not_found')
            row.data = row.data | {'visibility': 'shared'}
            db.add(row)
            db.commit()
            drawing = {k: v for k, v in row.data.items() if k != 'map'}
        await self.announce(session_id, self.event('drawing.pinned', drawing))
        return drawing

    async def clear(self, peer, session_id):
        """DP-9 : le MJ efface tous les dessins de la séance d'un geste, de chaque écran."""
        self.gm(peer)
        with self.store.lock, Session(self.store.engine) as db:
            db.exec(delete(PinnedDrawing).where(PinnedDrawing.session_id == session_id))
            db.commit()
        self.recent.pop(session_id, None)
        await self.announce(session_id, {'v': 1, 'type': 'drawings.cleared', 'payload': {}})
        return {}

    # Épinglés ---------------------------------------------------------------------------------------------------

    def pinned_row(self, ident):
        with self.store.lock, Session(self.store.engine) as db:
            return db.get(PinnedDrawing, ident)

    def keep(self, session_id, drawing, key):
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            count = db.exec(select(func.count()).select_from(PinnedDrawing).where(PinnedDrawing.session_id == session_id)).one()
            if count >= MAX_PINNED:
                raise TableError(409, code='drawings_full')
            db.add(PinnedDrawing(drawing_id=drawing['drawing_id'], session_id=session_id, created=time(),
                                 data=drawing | {'map': key}))
            db.commit()

    def pinned(self, session_id, sub=None):
        """Les épinglés que voit un écran : ceux du groupe, et les dessins privés de son auteur (None : la télé)."""
        with self.store.lock, Session(self.store.engine) as db:
            rows = db.exec(select(PinnedDrawing).where(PinnedDrawing.session_id == session_id)
                           .order_by(PinnedDrawing.created)).all()
            return [{k: v for k, v in row.data.items() if k != 'map'} for row in rows if self.visible(row.data, sub)]

    async def list(self, actor, session_id, rid, view='default'):
        """REST : ce que montrerait la carte de l'appelant ; la télé (ou `view=tv`) ne reçoit que les dessins partagés."""
        from rpg_table.auth import scope
        await self.rooms.hub.authorize(actor, session_id, rid, permission='read')
        scope(actor, 'read')
        tv = actor.get('token_use') == 'tv' or view == 'tv'
        return self.pinned(session_id, None if tv else actor['sub'])

    async def follow(self, session_id, payload):
        """Après chaque changement d'état : fin de partie, tous les dessins partent ; autre carte, ceux de l'ancienne.
        Un jeton qui bouge ne coûte rien : la base n'est relue que si la carte a changé (ou au premier état vu)."""
        ended = (payload.get('change') or {}).get('type') == 'session.end'
        key = map_key(payload.get('state') or {})
        if not ended and self.maps.get(session_id) == key:
            return
        if len(self.maps) > 1024:
            self.maps.clear()
        self.maps[session_id] = key
        with self.store.lock, Session(self.store.engine) as db:
            rows = db.exec(select(PinnedDrawing).where(PinnedDrawing.session_id == session_id)).all()
            gone = [row for row in rows if ended or row.data.get('map') != key]
            for row in gone:
                db.delete(row)
            if ended:
                db.exec(delete(DrawingColor).where(DrawingColor.session_id == session_id))
            db.commit()
        recent = self.fresh(session_id)
        stale = [ident for ident, (_, _, drawn_on) in recent.items() if ended or drawn_on != key]
        for ident in stale:
            del recent[ident]
        if ended:
            self.colors = {k: v for k, v in self.colors.items() if k[0] != session_id}
            self.authors = {k: v for k, v in self.authors.items() if k[0] != session_id}
            self.recent.pop(session_id, None)
            self.maps.pop(session_id, None)
        if gone or stale:
            await self.announce(session_id, {'v': 1, 'type': 'drawings.cleared', 'payload': {}})
