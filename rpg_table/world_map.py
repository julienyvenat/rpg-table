"""Carte du monde, lot 1 (CDC « Carte du monde et voyages », MO-1 à MO-4, MO-12, MO-16) : la table lit les cartes du codex
(`docs/universe-maps.md`, « Carte du monde et voyages ») et les rend aux écrans, sans changer ce contrat.

Joueurs et télé ne reçoivent que la projection des joueurs de la campagne (`projection=players`) : une terre inconnue ou un
lieu secret n'est jamais relayé, ni son nom, ni son contour, ni sa position ; l'image est celle que le codex voile côté
serveur hors des terres connues. Le MJ voit tout (la télé ouverte avec son compte demande `view=tv`, comme pour les
fichiers de la carte). La table ne garde rien : chaque lecture passe par le codex, les écrans mettent la liste en mémoire.
Murs, lumières et origine d'import ne servent pas la carte du monde et ne sont jamais relayés, même au MJ.

Lot 4 (MO-9, MO-12, MO-13) : le MJ, humain ou MJ IA, note qu'un lieu est entendu ou visité par le groupe. La table le
relaie au codex avec sa délégation `reveal` sur la campagne (accordée par le hub à la préparation de la partie), puis
envoie aux écrans un signal vide `world_map.changed` : chacun relit sa propre projection, rien du lieu n'y circule.
"""
import re
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict

from rpg_table.errors import TableError
from rpg_table.scenes import SLUG

MAPS = 200  # cartes lues d'un coup (limite du codex)
LIST_BYTES = 4 * 1024 * 1024
IMAGE_BYTES = 16 * 1024 * 1024
MIMES = ('image/png', 'image/jpeg', 'image/webp')
SIZES = (512, 1024, 2048)
SHOWN = ('known', 'visited', 'heard')  # états qu'un joueur peut voir ; `secret` n'est jamais relayé


class PlaceKnowledge(BaseModel):
    """Ce que le groupe sait d'un lieu : entendu (nom, emplacement approximatif), visité (position exacte), ou oublié."""
    model_config = ConfigDict(extra='forbid')
    state: Literal['heard', 'visited', 'none']


def text(value, lang):
    if isinstance(value, dict):
        value = value.get(lang) or next((v for v in value.values() if isinstance(v, str)), None)
    return value if isinstance(value, str) else None


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def place_view(place, lang, gm):
    item = {key: number(place.get(key)) for key in ('x', 'y')} | {'name': text(place.get('name'), lang),
                                                                  'state': place.get('state')}
    if place.get('approximate'):
        item['approximate'] = True
    if gm:
        item |= {'location_id': place.get('location_id'), 'known': bool(place.get('known'))}
    return item


def area_view(area, lang, gm):
    item = {'id': area.get('id'), 'name': text(area.get('name'), lang), 'state': area.get('state'),
            'map_id': area.get('map_id')}
    if isinstance(area.get('c'), list):
        item['c'] = [number(v) for v in area['c']]
    for key in ('x', 'y'):
        if key in area:
            item[key] = number(area[key])
    if area.get('approximate'):
        item['approximate'] = True
    if gm:
        item |= {'location_id': area.get('location_id'), 'known': bool(area.get('known'))}
    return item


def map_view(card, lang, gm):
    """Ce que la table relaie d'une carte : une liste blanche de champs, jamais le reste de la réponse du codex."""
    places = [place_view(p, lang, gm) for p in card.get('places') or [] if gm or p.get('state') in SHOWN]
    areas = [area_view(a, lang, gm) for a in card.get('areas') or [] if gm or a.get('state') in SHOWN]
    parent = card.get('parent') if isinstance(card.get('parent'), dict) else None
    return {'id': card['id'], 'name': text(card.get('name'), lang) or '', 'level': card.get('level'),
            'world': bool(card.get('world')), 'width': card.get('width'), 'height': card.get('height'),
            'sha256': card.get('sha256'), 'revision': card.get('revision'),
            'parent': {'map_id': parent.get('map_id'), 'area_id': parent.get('area_id')} if parent else None,
            'places': places, 'areas': areas}


class WorldMap:
    def __init__(self, rooms):
        self.rooms = rooms

    async def audience(self, actor, session, view, rid):
        """Contexte de la partie et vue demandée : le MJ voit tout, sauf sur la télé (vue publique) ; joueurs et télé, la
        projection des joueurs."""
        scenes = self.rooms.scenes
        context = await scenes.member(actor, session, rid)
        public = context['role'] != 'gm' or view == 'tv' or actor.get('token_use') == 'tv'
        return context, public

    async def cards(self, actor, session, rid, lang, view, audience=None):
        """Cartes du codex pour l'audience, sans liste blanche : pour la table seulement (voyages, lot 2)."""
        scenes = self.rooms.scenes
        context, public = audience or await self.audience(actor, session, view, rid)
        params = {'campaign_ref': context['campaign_ref'], 'lang': lang, 'limit': MAPS} | ({'projection': 'players'} if public else {})
        page = await scenes.sources.read('codex', '/api/v1/universes/' + scenes.universe(context) + '/maps', rid,
                                         params=params, maximum=LIST_BYTES)
        return [c for c in page.get('items', []) if isinstance(c, dict) and re.fullmatch('map/' + SLUG, str(c.get('id')))] \
            if isinstance(page, dict) and isinstance(page.get('items'), list) else []

    async def listing(self, actor, session, rid, lang, view):
        context, public = await self.audience(actor, session, view, rid)
        cards = await self.cards(actor, session, rid, lang, view, (context, public))
        items = [map_view(card, lang, not public) for card in cards]
        world = next((m['id'] for m in items if m['world']), None)
        return {'items': items, 'world': world}

    async def image(self, actor, session, slug, size, view, rid):
        scenes = self.rooms.scenes
        context, public = await self.audience(actor, session, view, rid)
        params = {'campaign_ref': context['campaign_ref']} | ({'projection': 'players'} if public else {}) \
            | ({'size': size} if size else {})
        token = await scenes.sources._token('codex', rid)
        url = scenes.sources.origins['codex'] + '/api/v1/universes/' + scenes.universe(context) + '/maps/' + slug + '/image'
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False,
                                         transport=scenes.sources.transports.get('codex', scenes.sources.transport)) as client:
                async with client.stream('GET', url, params=params,
                                         headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}) as response:
                    if response.status_code != 200:
                        raise TableError(404 if response.status_code in (403, 404, 422) else 503)
                    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    if mime not in MIMES:
                        raise TableError(503)
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > IMAGE_BYTES:
                            raise TableError(503)
        except httpx.HTTPError:
            raise TableError(503) from None
        if not raw:
            raise TableError(503)
        await scenes.member(actor, session, rid)  # droits relus après le téléchargement
        return bytes(raw), mime

    async def knowledge(self, actor, session, slug, state, rid):
        """Le MJ courant (humain ou MJ IA, table:write) note un lieu entendu, visité ou oublié pour le groupe."""
        from rpg_table.console import ai_actor
        from rpg_table.realtime import Room
        scenes = self.rooms.scenes
        context = await scenes.hub.authorize(actor, session, rid, permission='write', gm=True)
        ai = ai_actor(actor)
        if ai and (context.get('gm_type') != 'ai' or self.rooms.store.ai_control(session).get('controller') == 'human'):
            # Devant un MJ humain, ou quand l'hôte a repris la main, c'est lui qui note ce que sait le groupe.
            raise TableError(409, code='human_gm_present')
        try:
            if ai and state == 'heard' and await self.current(context, slug, rid) == 'visited':
                # Un PNJ reparle d'un lieu déjà traversé : il reste visité. Le MJ humain, lui, choisit ce qu'il note.
                return {'location_id': 'location/' + slug, 'state': 'visited'}
            await scenes.codex_write('PUT', '/place-knowledge/' + slug, context, rid, {'state': state},
                                     scopes=('codex:read', 'codex:reveal'))
        except TableError as error:
            # Lieu absent ou réservé au MJ : dit tel quel. Délégation sans `reveal` (campagne préparée avant ce lot) ou
            # codex en panne : 503, jamais un 403 qui ferait croire au MJ qu'il n'a pas le droit.
            raise TableError(error.status if error.status in (404, 422) else 503) from None
        except httpx.HTTPError:
            raise TableError(503) from None
        await self.rooms.broadcast(self.rooms.rooms.setdefault(session, Room()),
                                   {'v': 1, 'type': 'world_map.changed', 'payload': {}})
        return {'location_id': 'location/' + slug, 'state': state}

    async def current(self, context, slug, rid):
        """État d'un lieu pour le groupe, lu dans la vue MJ des cartes (lieu placé ou zone qui le représente) ; None s'il
        n'est sur aucune carte."""
        scenes = self.rooms.scenes
        page = await scenes.sources.read('codex', '/api/v1/universes/' + scenes.universe(context) + '/maps', rid,
                                         params={'campaign_ref': context['campaign_ref'], 'limit': MAPS}, maximum=LIST_BYTES)
        ref = 'location/' + slug
        for card in page.get('items') or [] if isinstance(page, dict) else []:
            for item in [*(card.get('places') or []), *(card.get('areas') or [])] if isinstance(card, dict) else []:
                if isinstance(item, dict) and item.get('location_id') == ref and item.get('state') in ('visited', 'heard', 'known'):
                    return item['state']
        return None


def attach_world_map(app, rooms, actor, query):
    world = WorldMap(rooms)

    @app.get('/api/v1/sessions/{ident}/world-map')
    async def world_map(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'fr', view: Literal['default', 'tv'] = 'default'):
        """Cartes que l'audience peut voir (monde, régions, lieux), avec lieux et zones : la mappemonde et sa navigation."""
        query(request, {'lang', 'view'})
        return await world.listing(await actor(request), str(ident), request.state.request_id, lang, view)

    @app.get('/api/v1/sessions/{ident}/world-map/{map_slug}/image')
    async def world_map_image(ident: UUID, map_slug: str, request: Request, size: int | None = None,
                              view: Literal['default', 'tv'] = 'default'):
        query(request, {'size', 'view'})
        if not re.fullmatch(SLUG, map_slug) or size is not None and size not in SIZES:
            raise TableError(422)
        raw, mime = await world.image(await actor(request), str(ident), map_slug, size, view, request.state.request_id)
        return Response(raw, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.put('/api/v1/sessions/{ident}/world-map/places/{location_slug}')
    async def place_knowledge(ident: UUID, location_slug: str, body: PlaceKnowledge, request: Request):
        """MJ courant : lieu entendu (un PNJ en parle), visité (le groupe le traverse) ou oublié (MO-12)."""
        query(request, set())
        if not re.fullmatch(SLUG, location_slug):
            raise TableError(422)
        return await world.knowledge(await actor(request), str(ident), location_slug, body.state, request.state.request_id)

    from rpg_table.travel import Travel, TravelCommand
    travel = Travel(rooms)
    rooms.travel = travel

    @app.get('/api/v1/sessions/{ident}/travel')
    async def travel_get(ident: UUID, request: Request):
        """Voyage de la campagne (CDC Carte du monde, lot 2) : position du groupe, trajet passé, itinéraire, échelles."""
        query(request, set())
        return await travel.get(await actor(request), str(ident), request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/travel')
    async def travel_command(ident: UUID, body: TravelCommand, request: Request):
        """Proposer un itinéraire (joueur ou MJ) ; le MJ seul pose le groupe, règle l'échelle, valide, refuse, arrête et
        avance d'un jour."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await travel.command(principal, str(ident), body, request.state.request_id)
