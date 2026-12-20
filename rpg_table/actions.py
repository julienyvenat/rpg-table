"""Persistent action commands. Client DTOs never accept actor identity or upstream URLs."""
from typing import Literal
from uuid import UUID

from pydantic import Field as InputField, StrictInt
from sqlalchemy import Column, JSON, UniqueConstraint
from sqlmodel import SQLModel, Field

from rpg_table.schemas import Strict


class Operation(Strict):
    operation_id: UUID


class AgentSetup(Operation):
    lang: Literal['en', 'fr'] = 'en'


class RosterSync(Operation):
    expected_roster_revision: StrictInt = InputField(ge=1)


class ActionCommand(Operation):
    text: str = InputField(min_length=1, max_length=2000, strict=True)
    character_ref: str = InputField(pattern=r'^characters:character/[0-9a-f-]{36}$')
    lang: Literal['en', 'fr'] = 'en'


class HiddenRollTurn(ActionCommand):
    """Server-made AI GM turn: the player rolled a roll the AI GM asked for, the AI GM narrates its outcome (IA-3).

    Never accepted from a client (players submit ActionCommand)."""
    trigger: Literal['hidden_roll'] = 'hidden_roll'


class RangeRequestTurn(ActionCommand):
    """Server-made AI GM turn: a player asks for a range exception, the AI GM decides it by the rules (CDC Mesure des
    distances, MD-14) with the MCP tool `decide_range_request`. Never accepted from a client."""
    trigger: Literal['range_request'] = 'range_request'
    range_request_id: str = InputField(pattern=r'^range-request/[0-9a-f-]{36}$')


class TravelRouteTurn(ActionCommand):
    """Server-made AI GM turn: a player proposes a travel route, the AI GM validates or refuses it (CDC Carte du monde,
    MO-7) with the MCP tool `decide_route`. Never accepted from a client."""
    trigger: Literal['travel_route'] = 'travel_route'
    route_id: str = InputField(pattern=r'^route/[0-9a-f-]{36}$')


class AgentLink(SQLModel, table=True):
    session_id: str = Field(primary_key=True)
    actor_sub: str
    operation_id: str
    command_hash: str
    request: dict = Field(sa_column=Column(JSON, nullable=False))
    gm_session_id: str | None = None
    status: str = 'pending'


class AgentControl(SQLModel, table=True):
    session_id: str = Field(primary_key=True)
    actor_sub: str = Field(primary_key=True)
    operation_id: str = Field(primary_key=True)
    command_hash: str
    response: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))


class AgentAction(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'actor_sub', 'operation_id'),)
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    actor_sub: str
    operation_id: str
    command_hash: str
    actor: dict = Field(sa_column=Column(JSON, nullable=False))
    payload: dict = Field(sa_column=Column(JSON, nullable=False))
    kind: str = 'action'
    visibility: str = 'public'
    status: str = 'queued'
    seq: int
    created_at: float
    started_at: float | None = None
    gm_turn_id: str | None = None
    last_upstream_seq: int = 0
    cancel_requested: bool = False
    cancel_actor_sub: str | None = None
    error_code: str | None = None


class Activity(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'seq'), UniqueConstraint('action_id', 'upstream_seq'))
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    seq: int
    actor_sub: str
    operation_id: str
    type: str
    visibility: str = 'public'
    payload: dict = Field(sa_column=Column(JSON, nullable=False))
    action_id: str | None = None
    upstream_seq: int | None = None
    created_at: str


class AgentCancellation(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'actor_sub', 'operation_id'),)
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    actor_sub: str
    operation_id: str
    command_hash: str
    receipt: dict = Field(sa_column=Column(JSON, nullable=False))


def action_view(action):
    return {'action_id': 'action/' + action.id, 'operation_id': action.operation_id,
        'actor_sub': action.actor_sub, 'character_ref': action.payload.get('character_ref'),
        'text': action.payload.get('text', ''), 'status': action.status,
        'cancel_requested': action.cancel_requested, 'error_code': action.error_code,
        'gm_turn_id': action.gm_turn_id, 'last_upstream_seq': action.last_upstream_seq,
        'created_at': action.created_at, 'kind': action.kind}


def activity_view(row, role='gm', vision=None):
    from rpg_table.state import project_event
    return project_event({'v': 1, 'type': row.type, 'event_id': row.id, 'seq': row.seq,
        'visibility': row.visibility, 'created_at': row.created_at, 'payload': row.payload}, role, vision=vision)
