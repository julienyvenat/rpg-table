"""Explicit human GM command routes; controllers are shared with WebSocket."""
from typing import Literal
from uuid import UUID
from fastapi import Request
from rpg_table.human import Narration, Consultation


def attach_human(app, rooms, actor, query, human):
    @app.post('/api/v1/sessions/{ident}/narrations')
    async def narrate(ident: UUID, body: Narration, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await human.narrate(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/consult/{kind}', status_code=202)
    async def consult(ident: UUID, kind: Literal['arbiter', 'narrator', 'scene'], body: Consultation, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await human.consult(principal, str(ident), kind, body, request.state.request_id)
