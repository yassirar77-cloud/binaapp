"""Settings for the MCP server, read from the environment at call time so
tests and env flips take effect without a reimport."""

from __future__ import annotations

import os

from app.core.config import settings

DEFAULT_JWT_SECRET = "dev-secret-key-change-in-production"

# Lifetimes (seconds).
TX_TTL = 15 * 60            # the login page stays valid this long
CODE_TTL = 5 * 60           # authorization code
ACCESS_TTL = 60 * 60        # access token
REFRESH_TTL = 90 * 24 * 3600  # refresh token
PREVIEW_TTL = 24 * 3600     # draft preview link
INTERNAL_API_TTL = 5 * 60   # the per-call token used for the in-process API call

SCOPE = "binaapp"


def _flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def enabled() -> bool:
    return _flag("MCP_ENABLED")


def public_url() -> str:
    """The backend's public base URL: the OAuth issuer, and the host the MCP
    endpoint is advertised on. No trailing slash."""
    return (os.getenv("MCP_PUBLIC_URL") or settings.BACKEND_URL or "").strip().rstrip("/")


def mcp_url() -> str:
    return f"{public_url()}/mcp"


def secret_is_safe() -> bool:
    """Tokens are signed with a key derived from JWT_SECRET_KEY. The repo's
    default dev secret is public, so it must never sign tokens in production."""
    if settings.JWT_SECRET_KEY != DEFAULT_JWT_SECRET:
        return True
    return str(settings.ENVIRONMENT).lower() not in ("production", "prod")
