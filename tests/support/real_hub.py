"""Real hub app/issuer/JWKS/membership/journal on disposable data, no hub patches."""
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlmodel import Session

from rpg_table.api.app import create_app
from rpg_table.config import Settings


class StateReferences:
    """Explicit source double for historical room/state tests; real integration has none."""
    async def validate_state(self, state, context, rid, **kwargs):
        return {}


def world(tmp_path):
    hub_repo = Path(__file__).resolve().parents[3] / 'rpg-hub'
    if not hub_repo.is_dir():
        pytest.skip('Real sibling rpg-hub repository required')
    for package in ('argon2', 'alembic', 'psycopg', 'rpg_kit'):
        pytest.importorskip(package, reason='Install .[integration] and editable sibling rpg-kit for real hub tests')
    sys.path.insert(0, str(hub_repo))
    from rpg_hub.api.app import create_app as create_hub
    from rpg_hub.config import Settings as HubSettings
    from rpg_hub.core.accounts import User, now
    from rpg_hub.core.campaigns import Campaign, Membership
    from rpg_hub.core.sessions import GameSession, SessionParticipant

    origin = 'https://hub.jdr.yvenat.eu'
    hub = create_hub(HubSettings(tmp_path / 'hub', 'sqlite:///' + str(tmp_path / 'hub.sqlite')))
    accounts, issuer = hub.state.accounts, hub.state.issuer
    gm = accounts.bootstrap('gamemaster', 'Correct-Horse-Table-29!')
    _, gm_cookie = accounts.login('gamemaster', 'Correct-Horse-Table-29!', '127.0.0.1')
    issuer.rotate()
    with Session(accounts.engine, expire_on_commit=False) as db:
        alice = User(username='alice', password_hash=accounts.hash_password('Correct-Horse-Alice-29!'))
        bob = User(username='bob', password_hash=alice.password_hash)
        outsider = User(username='outsider', password_hash=alice.password_hash, global_role='admin')
        db.add_all([alice, bob, outsider]); db.commit()
        for user in (alice, bob, outsider): db.refresh(user)
        campaign = Campaign(owner_id=gm.id, names={'en': 'Aria'}, universe_ref='codex:universe/aria', edition_id='dnd5e-srd-5.2.1')
        other_campaign = Campaign(owner_id=gm.id, names={'en': 'Other'}, universe_ref='codex:universe/other', edition_id='dnd5e-srd-5.2.1')
        db.add_all([campaign, other_campaign]); db.commit()
        db.refresh(campaign); db.refresh(other_campaign)
        game = GameSession(campaign_id=campaign.id, names={'en': 'Tonight'}, scheduled_at=now(), state='running')
        other_game = GameSession(campaign_id=other_campaign.id, names={'en': 'Elsewhere'}, scheduled_at=now(), state='running')
        db.add_all([game, other_game]); db.commit(); db.refresh(game); db.refresh(other_game)
        for user, role in ((gm, 'gm'), (alice, 'player'), (bob, 'player')):
            char = 'characters:character/' + str(uuid4()) if role == 'player' else None
            db.add(Membership(campaign_id=campaign.id, user_id=user.id, role=role, character_ref=char))
            db.add(SessionParticipant(session_id=game.id, user_id=user.id, character_ref=char, last_seen=now()))
        db.add(Membership(campaign_id=other_campaign.id, user_id=gm.id, role='gm'))
        db.commit()
    secret = issuer.register_service(gm.id, gm_cookie, 'table',
        {'rpg-hub': ['hub:read', 'hub:membership', 'hub:append']}, {campaign.id: 'gm', other_campaign.id: 'gm'})
    secret_file = tmp_path / 'table.secret'
    secret_file.write_text(secret); secret_file.chmod(0o600)
    settings = Settings(database_url='sqlite:///' + str(tmp_path / 'table.sqlite'), hub_secret_file=secret_file)
    transport = httpx.ASGITransport(app=hub)
    app = create_app(settings, hub_transport=transport, identity_transport=transport, sources=StateReferences())
    cookies = {'gm': gm_cookie}
    for name in ('alice', 'bob', 'outsider'):
        _, cookies[name] = accounts.login(name, 'Correct-Horse-Alice-29!', '127.0.0.1')
    tokens = {name: issuer.user_token(cookie, 'rpg-table')['access_token'] for name, cookie in cookies.items()}
    return SimpleNamespace(hub=hub, app=app, settings=settings, transport=transport, accounts=accounts,
        issuer=issuer, tokens=tokens, cookies=cookies, campaign=campaign, other_campaign=other_campaign,
        session_id=game.id.removeprefix('session/'), other_id=other_game.id.removeprefix('session/'),
        gm=gm, alice=alice, bob=bob, outsider=outsider)
