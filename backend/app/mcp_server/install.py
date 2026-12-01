"""Mount the MCP server on the main FastAPI app.

``install(app)`` is a no-op unless ``MCP_ENABLED`` is on. When it is, the
app gains:

    POST /mcp                                      the MCP endpoint (Streamable HTTP)
    GET  /.well-known/oauth-protected-resource/mcp resource metadata (RFC 9728)
    GET  /.well-known/oauth-authorization-server   authorization server metadata (RFC 8414)
    POST /register                                 dynamic client registration
    GET  /authorize, POST /token                   the OAuth flow
    GET/POST /mcp/login                            BinaApp sign-in + consent page
    GET  /mcp/preview/{job_id}                     a merchant's draft, by signed link

The SDK builds one Starlette app holding /mcp, /authorize, /token and the
metadata documents behind its own auth middleware. It is not mounted at "/"
(that would swallow the main app's 404s and 405s); each of its paths is
routed to it explicitly instead.
"""

from __future__ import annotations

from contextlib import AsyncExitStack
from typing import Any

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from loguru import logger
from starlette.routing import Route

from app.mcp_server import config

SDK_PATHS = (
    "/mcp",
    "/authorize",
    "/token",
    "/.well-known/oauth-authorization-server",
    "/.well-known/oauth-protected-resource/mcp",
)
# Clients that look for the metadata at the bare well-known path.
SDK_ALIASES = {
    "/.well-known/oauth-protected-resource": "/.well-known/oauth-protected-resource/mcp",
    "/.well-known/oauth-authorization-server/mcp": "/.well-known/oauth-authorization-server",
}


class _Forward:
    """An ASGI endpoint that hands the request to the SDK app, optionally
    under another path."""

    def __init__(self, target: Any, path: str | None = None) -> None:
        self.target = target
        self.path = path

    async def __call__(self, scope, receive, send) -> None:
        if self.path is not None:
            scope = {**scope, "path": self.path, "raw_path": self.path.encode()}
        await self.target(scope, receive, send)


def install(app: FastAPI) -> bool:
    """Returns True when the MCP server was mounted."""
    if not config.enabled():
        logger.info("🔌 MCP server disabled (set MCP_ENABLED=true to enable)")
        return False
    if not config.secret_is_safe():
        logger.error("🔌 MCP server NOT enabled: JWT_SECRET_KEY is the default dev secret in production")
        return False
    try:
        from app.mcp_server import backend, oauth, server, tokens
    except Exception as err:
        logger.error(f"🔌 MCP server NOT enabled: {type(err).__name__}: {err}")
        return False

    sdk_app = server.build_http_app()
    backend.bind(app)

    # Registration and the login page are ours; they go in before the
    # forwards so /register never reaches the SDK's (stateful) handler.
    app.include_router(oauth.router)

    @app.get("/mcp/preview/{job_id}", include_in_schema=False)
    async def preview_draft(job_id: str, t: str = ""):
        """A generated draft, for the merchant to look at before publishing.
        The link is signed for one job and one merchant and expires."""
        claims = tokens.verify(tokens.PREVIEW, t)
        job = None
        if claims and claims.get("job") == job_id:
            job = await server.load_job(job_id)
        if not job or str(job.get("user_id") or "") != claims.get("sub") or not job.get("html"):
            return HTMLResponse(
                "<!doctype html><meta charset=utf-8><title>BinaApp</title>"
                "<p style='font-family:system-ui;padding:24px'>Pautan pratonton ini tidak sah atau sudah tamat "
                "tempoh. / This preview link is invalid or has expired.</p>",
                status_code=404,
            )
        return HTMLResponse(
            job["html"],
            headers={
                # The draft is merchant-controlled HTML served from the API's
                # origin: the sandbox gives it an origin of its own.
                "Content-Security-Policy": "sandbox allow-scripts allow-popups allow-forms",
                "X-Robots-Tag": "noindex, nofollow",
                "Cache-Control": "private, no-store",
                "Referrer-Policy": "no-referrer",
            },
        )

    for path in SDK_PATHS:
        app.router.routes.append(Route(path, endpoint=_Forward(sdk_app)))
    for alias, target in SDK_ALIASES.items():
        app.router.routes.append(Route(alias, endpoint=_Forward(sdk_app, target)))

    # The SDK's session manager needs its task group running for the life
    # of the process; a routed (not mounted) app gets no lifespan of its own.
    stack = AsyncExitStack()

    async def _start() -> None:
        await stack.enter_async_context(server.mcp.session_manager.run())
        logger.info(f"🔌 MCP server ready at {config.mcp_url()}")

    async def _stop() -> None:
        await stack.aclose()

    app.router.on_startup.append(_start)
    app.router.on_shutdown.append(_stop)
    return True
