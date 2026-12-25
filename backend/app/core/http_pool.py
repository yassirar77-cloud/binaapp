"""One shared HTTP client for the short Supabase lookups made on hot paths.

The plan gate, the website lock check and the usage/limit endpoints each
made several small REST calls and opened a new ``httpx.AsyncClient`` for
every one: a fresh TCP + TLS handshake per call, on every page view of a
merchant's site and several times per dashboard load. The lookups
themselves take a few milliseconds; the handshakes were most of the wait.

``pooled_client()`` keeps the call shape those modules already had
(``async with ... as client:``) and hands back one long-lived client, so
connections are reused. Nothing is cached: every call still reads the
database, so a lock or a plan change shows on the next request as before.

The timeout is httpx's default (5 seconds), the same as the per-call
clients this replaces.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

import httpx

_TIMEOUT_SECONDS = 5.0

_client: Optional[httpx.AsyncClient] = None
_client_loop: Optional[asyncio.AbstractEventLoop] = None


def _get_client() -> httpx.AsyncClient:
    """The shared client, (re)created when missing, closed, or made on
    another event loop (a script or test that calls asyncio.run() more than
    once must not reuse connections bound to a loop that is gone)."""
    global _client, _client_loop
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _client is None or _client.is_closed or _client_loop is not loop:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(_TIMEOUT_SECONDS))
        _client_loop = loop
    return _client


@asynccontextmanager
async def pooled_client() -> AsyncIterator[httpx.AsyncClient]:
    """Yield the shared client. Leaving the block does not close it."""
    yield _get_client()


async def aclose_pool() -> None:
    """Close the shared client (application shutdown)."""
    global _client, _client_loop
    client, _client, _client_loop = _client, None, None
    if client is not None and not client.is_closed:
        await client.aclose()
