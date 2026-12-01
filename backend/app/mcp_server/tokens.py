"""Signed, stateless tokens for the MCP OAuth flow.

Everything the flow hands out (client ids, the login transaction, the
authorization code, access and refresh tokens, preview links) is a JWT
signed with a key DERIVED from JWT_SECRET_KEY, never the key itself:

- an MCP token is not a BinaApp API token. It cannot be replayed against
  /api/v1/* or refreshed through /api/v1/refresh; it only reaches the
  tools this server exposes.
- no new database table is needed, so the feature deploys without a
  migration.

The trade-off of stateless tokens is revocation: a single token cannot be
withdrawn. Setting ``MCP_TOKEN_GENERATION`` to a new value invalidates
every outstanding MCP token at once (everyone reconnects).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from typing import Any, Dict, Optional

from jose import JWTError, jwt

from app.core.config import settings
from app.mcp_server import config

ALGORITHM = "HS256"

CLIENT = "mcp-client"
TX = "mcp-tx"
CODE = "mcp-code"
ACCESS = "mcp-access"
REFRESH = "mcp-refresh"
PREVIEW = "mcp-preview"


def _key() -> str:
    generation = os.getenv("MCP_TOKEN_GENERATION", "1")
    return hmac.new(
        settings.JWT_SECRET_KEY.encode(),
        f"binaapp-mcp-v1:{generation}".encode(),
        hashlib.sha256,
    ).hexdigest()


def sign(typ: str, claims: Dict[str, Any], ttl: Optional[int]) -> str:
    now = int(time.time())
    payload = {**claims, "typ": typ, "iat": now, "jti": secrets.token_urlsafe(16)}
    if ttl is not None:
        payload["exp"] = now + ttl
    return jwt.encode(payload, _key(), algorithm=ALGORITHM)


def verify(typ: str, token: str) -> Optional[Dict[str, Any]]:
    """The claims when the token is ours, of this type and unexpired."""
    if not token or len(token) > 8192:
        return None
    try:
        payload = jwt.decode(token, _key(), algorithms=[ALGORITHM], options={"verify_aud": False})
    except JWTError:
        return None
    if payload.get("typ") != typ:
        return None
    return payload


def client_secret_for(client_id: str) -> str:
    """A confidential client's secret, recomputed from its id (nothing is stored)."""
    return hmac.new(_key().encode(), f"client-secret:{client_id}".encode(), hashlib.sha256).hexdigest()


def internal_api_token(user_id: str, email: str) -> str:
    """A short-lived ordinary BinaApp token for one in-process API call on
    the merchant's behalf. Never leaves the server."""
    from datetime import timedelta

    from app.core.security import create_access_token

    return create_access_token(
        data={"sub": user_id, "email": email, "via": "mcp"},
        expires_delta=timedelta(seconds=config.INTERNAL_API_TTL),
    )


class UsedCodes:
    """Authorization codes are single use. The codes themselves are
    stateless, so the ones already redeemed are remembered here until they
    expire. Process memory: Render runs one uvicorn worker (see
    services/generation_access.py); PKCE covers the gap a restart leaves."""

    def __init__(self) -> None:
        self._seen: Dict[str, float] = {}

    def redeem(self, jti: str, expires_at: float) -> bool:
        """True the first time a code is redeemed, False on a replay."""
        now = time.time()
        for key in [k for k, exp in self._seen.items() if exp < now]:
            self._seen.pop(key, None)
        if jti in self._seen:
            return False
        self._seen[jti] = expires_at
        return True

    def reset(self) -> None:
        self._seen.clear()


used_codes = UsedCodes()
