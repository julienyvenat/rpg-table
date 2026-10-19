"""Règle d'autorisation `permits` propre au service (la vérification des jetons vient de rpg-kit)."""
from __future__ import annotations

from typing import Any


def permits(claims: dict[str, Any] | None, *, action: str, owner_sub: str | None = None,
            campaign_id: str | None = None, public: bool = False) -> bool:
    """Read/write sheet/write game state; call only with verified claims."""
    if action not in ("read", "write", "state"):
        return False
    if public and action == "read" and campaign_id is None:
        return True
    if claims is None:
        return False
    # Service callers never gain human ownership rights; require a narrow scope
    # at the facade AND campaign membership here.
    role = claims["campaigns"].get(campaign_id) if campaign_id else None
    if claims["token_use"] == "service":
        return role == "gm" and action in ("read", "state")
    if owner_sub and claims["sub"] == owner_sub:
        return True
    if role == "gm":
        return action in ("read", "state")
    if role == "player" and public and action == "read":
        return True
    return False
