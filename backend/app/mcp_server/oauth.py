"""OAuth 2.1 authorization server for the MCP endpoint.

An MCP client (Claude) connects a merchant's BinaApp account like this:

1. ``POST /register``: the client registers itself (RFC 7591). Nothing is
   stored: the client id is a signed token carrying its redirect URIs.
2. ``GET /authorize``: handled by the MCP SDK (PKCE and redirect-URI
   checks), which asks ``BinaAppOAuthProvider.authorize`` where to send the
   merchant: our login page.
3. ``GET/POST /mcp/login``: the merchant signs in with their BinaApp email
   and password and approves the connection. We redirect back to the client
   with a single-use authorization code.
4. ``POST /token``: handled by the SDK, which calls the provider to
   exchange the code (or a refresh token) for tokens.

The merchant's password is only ever sent to Supabase Auth, exactly as
``/api/v1/login`` does; the client receives tokens, never credentials.
"""

from __future__ import annotations

import hashlib
import html
from typing import List, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from loguru import logger
from pydantic import ValidationError

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from app.mcp_server import config, tokens
from app.services.generation_access import SlidingWindow, client_ip

MAX_REDIRECT_URIS = 5
MAX_REDIRECT_URI_LENGTH = 300
BLOCKED_REDIRECT_SCHEMES = {"javascript", "data", "file", "vbscript", "about", "blob"}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}

# Sign-in attempts and registrations, in process memory (one uvicorn worker).
_attempts = SlidingWindow()
LOGIN_PER_IP_10MIN = 20
LOGIN_PER_EMAIL_10MIN = 8
REGISTER_PER_IP_HOUR = 30


def reset_rate_limits() -> None:
    """For tests."""
    _attempts.reset()


def _cid(client_id: str) -> str:
    """A short stable fingerprint of a client id, carried in codes and tokens
    in place of the (long) id itself."""
    return hashlib.sha256(client_id.encode()).hexdigest()[:32]


def redirect_uri_allowed(uri: str) -> bool:
    """https anywhere, http only on loopback (desktop clients), or an app's
    own scheme. Never a scheme a browser would execute."""
    if not uri or len(uri) > MAX_REDIRECT_URI_LENGTH:
        return False
    parsed = urlparse(uri)
    scheme = (parsed.scheme or "").lower()
    if not scheme or scheme in BLOCKED_REDIRECT_SCHEMES or parsed.fragment:
        return False
    if scheme == "https":
        return bool(parsed.hostname)
    if scheme == "http":
        return (parsed.hostname or "").lower() in LOOPBACK_HOSTS
    return True


class BinaAppAuthorizationCode(AuthorizationCode):
    email: str = ""
    jti: str = ""


class BinaAppRefreshToken(RefreshToken):
    email: str = ""


class BinaAppOAuthProvider:
    """The provider the MCP SDK's /authorize and /token handlers call."""

    # -- clients ---------------------------------------------------------

    async def get_client(self, client_id: str) -> Optional[OAuthClientInformationFull]:
        claims = tokens.verify(tokens.CLIENT, client_id)
        if not claims:
            return None
        method = claims.get("method") or "none"
        return OAuthClientInformationFull(
            client_id=client_id,
            client_secret=None if method == "none" else tokens.client_secret_for(client_id),
            client_secret_expires_at=None if method == "none" else 0,
            client_id_issued_at=claims.get("iat"),
            redirect_uris=claims.get("uris") or [],
            client_name=claims.get("name"),
            token_endpoint_auth_method=method,
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            scope=config.SCOPE,
        )

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        # Registration is served by our own /register route (below).
        raise NotImplementedError

    # -- authorization ---------------------------------------------------

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        tx = tokens.sign(
            tokens.TX,
            {
                "cid": _cid(client.client_id),
                "name": (client.client_name or "")[:100],
                "uri": str(params.redirect_uri),
                "explicit": params.redirect_uri_provided_explicitly,
                "state": params.state,
                "challenge": params.code_challenge,
                "scopes": params.scopes or [config.SCOPE],
                "resource": params.resource,
            },
            config.TX_TTL,
        )
        return f"{config.public_url()}/mcp/login?tx={tx}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> Optional[BinaAppAuthorizationCode]:
        claims = tokens.verify(tokens.CODE, authorization_code)
        if not claims or claims.get("cid") != _cid(client.client_id):
            return None
        return BinaAppAuthorizationCode(
            code=authorization_code,
            scopes=claims.get("scopes") or [config.SCOPE],
            expires_at=float(claims["exp"]),
            client_id=client.client_id,
            code_challenge=claims["challenge"],
            redirect_uri=claims["uri"],
            redirect_uri_provided_explicitly=bool(claims.get("explicit", True)),
            resource=claims.get("resource"),
            subject=claims["sub"],
            email=claims.get("email") or "",
            jti=claims["jti"],
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: BinaAppAuthorizationCode
    ) -> OAuthToken:
        if not tokens.used_codes.redeem(authorization_code.jti, authorization_code.expires_at):
            logger.warning(f"🔌 MCP authorization code replayed for user={authorization_code.subject}")
            raise TokenError("invalid_grant", "authorization code has already been used")
        logger.info(f"🔌 MCP connected: user={authorization_code.subject} client={client.client_name!r}")
        return self._issue(
            cid=_cid(client.client_id),
            user_id=authorization_code.subject or "",
            email=authorization_code.email,
            scopes=authorization_code.scopes,
            resource=authorization_code.resource,
        )

    # -- tokens ----------------------------------------------------------

    def _issue(self, *, cid: str, user_id: str, email: str, scopes: List[str], resource: Optional[str]) -> OAuthToken:
        base = {"sub": user_id, "email": email, "cid": cid, "scopes": scopes, "resource": resource,
                "iss": config.public_url()}
        return OAuthToken(
            access_token=tokens.sign(tokens.ACCESS, base, config.ACCESS_TTL),
            token_type="Bearer",
            expires_in=config.ACCESS_TTL,
            refresh_token=tokens.sign(tokens.REFRESH, base, config.REFRESH_TTL),
            scope=" ".join(scopes),
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> Optional[BinaAppRefreshToken]:
        claims = tokens.verify(tokens.REFRESH, refresh_token)
        if not claims or claims.get("cid") != _cid(client.client_id):
            return None
        return BinaAppRefreshToken(
            token=refresh_token,
            client_id=client.client_id,
            scopes=claims.get("scopes") or [config.SCOPE],
            expires_at=int(claims["exp"]),
            resource=claims.get("resource"),
            subject=claims["sub"],
            email=claims.get("email") or "",
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: BinaAppRefreshToken, scopes: List[str]
    ) -> OAuthToken:
        return self._issue(
            cid=_cid(client.client_id),
            user_id=refresh_token.subject or "",
            email=refresh_token.email,
            scopes=scopes or refresh_token.scopes,
            resource=refresh_token.resource,
        )

    async def load_access_token(self, token: str) -> Optional[AccessToken]:
        claims = tokens.verify(tokens.ACCESS, token)
        if not claims or not claims.get("sub"):
            return None
        return AccessToken(
            token=token,
            client_id=claims.get("cid") or "",
            scopes=claims.get("scopes") or [config.SCOPE],
            expires_at=int(claims["exp"]),
            resource=claims.get("resource"),
            subject=claims["sub"],
            claims={"email": claims.get("email") or "", "iss": claims.get("iss")},
        )

    async def revoke_token(self, token) -> None:
        # Stateless tokens: see tokens.py (MCP_TOKEN_GENERATION).
        return None


provider = BinaAppOAuthProvider()


# ---------------------------------------------------------------------------
# Routes served by FastAPI: registration and the login page
# ---------------------------------------------------------------------------

router = APIRouter()


def _registration_error(code: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code, "error_description": description})


@router.post("/register", include_in_schema=False)
async def register_client(request: Request):
    """Dynamic client registration (RFC 7591), stateless."""
    ip = client_ip(request.headers, request.client.host if request.client else None)
    ok, retry = _attempts.check(f"register:{ip}", 3600, REGISTER_PER_IP_HOUR)
    if not ok:
        return JSONResponse(status_code=429, content={"error": "too_many_requests"},
                            headers={"Retry-After": str(retry)})
    body = await request.body()
    if len(body) > 16_384:
        return _registration_error("invalid_client_metadata", "registration request too large")
    try:
        metadata = OAuthClientMetadata.model_validate_json(body)
    except ValidationError:
        return _registration_error("invalid_client_metadata", "invalid client metadata")

    uris = [str(u) for u in (metadata.redirect_uris or [])]
    if not uris or len(uris) > MAX_REDIRECT_URIS or not all(redirect_uri_allowed(u) for u in uris):
        return _registration_error(
            "invalid_redirect_uri",
            "redirect_uris must be https URLs, http://localhost URLs or app-scheme URLs "
            f"(at most {MAX_REDIRECT_URIS})",
        )
    if "authorization_code" not in metadata.grant_types:
        return _registration_error("invalid_client_metadata", "grant_types must include 'authorization_code'")
    if "code" not in metadata.response_types:
        return _registration_error("invalid_client_metadata", "response_types must include 'code'")
    method = metadata.token_endpoint_auth_method or "none"
    if method not in ("none", "client_secret_post", "client_secret_basic"):
        return _registration_error(
            "invalid_client_metadata", f"token_endpoint_auth_method '{method}' is not supported"
        )

    _attempts.record(f"register:{ip}")
    client_id = tokens.sign(
        tokens.CLIENT,
        {"uris": uris, "name": (metadata.client_name or "")[:100], "method": method},
        ttl=None,
    )
    client = await provider.get_client(client_id)
    return JSONResponse(
        status_code=201,
        content=client.model_dump(mode="json", exclude_none=True),
        headers={"Cache-Control": "no-store"},
    )


def _page(body: str, status: int = 200) -> HTMLResponse:
    document = f"""<!DOCTYPE html>
<html lang="ms">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Sambung BinaApp</title>
<style>
  :root {{ color-scheme: light; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 16px;
         font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
         background: #f4f5f7; color: #16181d; }}
  main {{ width: 100%; max-width: 400px; background: #fff; border-radius: 14px; padding: 28px 24px;
          box-shadow: 0 1px 3px rgba(16,24,40,.08), 0 8px 24px rgba(16,24,40,.06); }}
  .brand {{ font-weight: 700; font-size: 20px; letter-spacing: -.01em; }}
  h1 {{ font-size: 18px; margin: 18px 0 6px; }}
  p {{ margin: 0 0 12px; font-size: 14px; line-height: 1.5; color: #4a5160; }}
  .box {{ background: #f4f5f7; border-radius: 10px; padding: 12px 14px; margin: 14px 0; font-size: 13px;
          color: #2c313c; overflow-wrap: anywhere; }}
  .box b {{ display: block; font-size: 14px; }}
  ul {{ margin: 6px 0 0; padding-left: 18px; }}
  label {{ display: block; font-size: 13px; font-weight: 600; margin: 12px 0 4px; }}
  input {{ width: 100%; padding: 11px 12px; font-size: 16px; border: 1px solid #cfd4dc; border-radius: 9px; }}
  input:focus {{ outline: 2px solid #2563eb; outline-offset: 1px; border-color: #2563eb; }}
  button {{ width: 100%; margin-top: 18px; padding: 12px; font-size: 15px; font-weight: 600; color: #fff;
            background: #2563eb; border: 0; border-radius: 9px; cursor: pointer; }}
  button:hover {{ background: #1d4ed8; }}
  .error {{ background: #fef2f2; color: #b42318; border-radius: 9px; padding: 10px 12px; font-size: 13px;
            margin-top: 12px; }}
  .fine {{ font-size: 12px; color: #6b7280; margin-top: 14px; }}
</style>
</head>
<body><main>
<div class="brand">BinaApp</div>
{body}
</main></body>
</html>"""
    return HTMLResponse(
        document,
        status_code=status,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            # No form-action directive: after sign-in the form's response
            # redirects to the client's callback, which may be an app scheme.
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                       "frame-ancestors 'none'; base-uri 'none'",
        },
    )


def _expired_page() -> HTMLResponse:
    return _page(
        "<h1>Sesi tamat tempoh</h1>"
        "<p>Pautan log masuk ini tidak sah atau sudah tamat tempoh. Sila kembali ke Claude dan "
        "sambung BinaApp sekali lagi.</p>"
        "<p>This sign-in link is invalid or has expired. Go back to Claude and connect BinaApp again.</p>",
        status=400,
    )


def _login_page(tx: str, claims: dict, *, error: str = "", email: str = "", status: int = 200) -> HTMLResponse:
    name = html.escape(claims.get("name") or "Aplikasi MCP")
    target = urlparse(claims.get("uri") or "")
    destination = html.escape(target.netloc or f"{target.scheme}:")
    error_html = f'<div class="error" role="alert">{html.escape(error)}</div>' if error else ""
    return _page(
        f"""<h1>Sambungkan akaun BinaApp anda</h1>
<p>Log masuk untuk membenarkan aplikasi ini menggunakan akaun BinaApp anda.<br>
Sign in to let this app use your BinaApp account.</p>
<div class="box"><b>{name}</b>akan dihantar ke / returns to: {destination}
<ul>
<li>Lihat akaun, pelan dan website anda</li>
<li>Jana dan terbitkan website bagi pihak anda (menggunakan kuota pelan anda)</li>
<li>Kemas kini nombor WhatsApp website anda</li>
</ul></div>
{error_html}
<form method="post" action="/mcp/login" autocomplete="on">
<input type="hidden" name="tx" value="{html.escape(tx)}">
<label for="email">E-mel</label>
<input id="email" name="email" type="email" required autofocus autocomplete="username" value="{html.escape(email)}">
<label for="password">Kata laluan</label>
<input id="password" name="password" type="password" required autocomplete="current-password">
<button type="submit">Log masuk &amp; benarkan</button>
</form>
<p class="fine">Hanya teruskan jika anda sendiri yang memulakan sambungan ini. Kata laluan anda tidak
dikongsi dengan aplikasi tersebut. / Only continue if you started this connection yourself. Your
password is never shared with the app.</p>""",
        status=status,
    )


@router.get("/mcp/login", include_in_schema=False)
async def login_form(tx: str = ""):
    claims = tokens.verify(tokens.TX, tx)
    if not claims:
        return _expired_page()
    return _login_page(tx, claims)


@router.post("/mcp/login", include_in_schema=False)
async def login_submit(
    request: Request,
    tx: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
):
    claims = tokens.verify(tokens.TX, tx)
    if not claims:
        return _expired_page()

    email = email.strip().lower()[:254]
    ip = client_ip(request.headers, request.client.host if request.client else None)
    for key, cap in ((f"login-ip:{ip}", LOGIN_PER_IP_10MIN), (f"login-email:{email}", LOGIN_PER_EMAIL_10MIN)):
        ok, _retry = _attempts.check(key, 600, cap)
        if not ok:
            logger.warning(f"🔌 MCP login rate limited ({key.split(':')[0]})")
            return _login_page(
                tx, claims, email=email, status=429,
                error="Terlalu banyak cubaan. Sila cuba lagi dalam beberapa minit. / Too many attempts, try again in a few minutes.",
            )
    _attempts.record(f"login-ip:{ip}")
    _attempts.record(f"login-email:{email}")

    from app.services.supabase_client import supabase_service

    user = None
    if email and password:
        result = await supabase_service.sign_in(email=email, password=password)
        user = (result or {}).get("user")
    if not user or not user.get("id"):
        return _login_page(
            tx, claims, email=email, status=401,
            error="E-mel atau kata laluan tidak sah. / Wrong email or password.",
        )

    code = tokens.sign(
        tokens.CODE,
        {
            "sub": user["id"],
            "email": user.get("email") or email,
            "cid": claims["cid"],
            "uri": claims["uri"],
            "explicit": claims.get("explicit", True),
            "challenge": claims["challenge"],
            "scopes": claims.get("scopes") or [config.SCOPE],
            "resource": claims.get("resource"),
        },
        config.CODE_TTL,
    )
    logger.info(f"🔌 MCP login approved: user={user['id']} client={claims.get('name')!r}")
    return RedirectResponse(
        construct_redirect_uri(claims["uri"], code=code, state=claims.get("state")),
        status_code=302,
        headers={"Cache-Control": "no-store"},
    )

