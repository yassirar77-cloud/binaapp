"""In-process calls to BinaApp's own HTTP API on the merchant's behalf.

Every tool goes through the same endpoints the dashboard uses, so plan
limits, rate limits, ownership checks, the email-verification gate and the
publish guards all apply to a site built from Claude exactly as they do to
one built on binaapp.my. Nothing is re-implemented here.

The call never leaves the process (httpx's ASGI transport) and carries a
short-lived ordinary BinaApp token minted for this one call.

``AsyncClient`` is imported by name on purpose: several tests patch
``httpx.AsyncClient`` to fake Supabase, and this client must stay real.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from httpx import ASGITransport, AsyncClient
from loguru import logger

from app.mcp_server import tokens
from app.services.generation_access import client_ip

_app: Any = None


def bind(app: Any) -> None:
    global _app
    _app = app


class Caller:
    """The merchant a tool call acts for, and the address they came from."""

    def __init__(self, user_id: str, email: str, ip: Optional[str] = None) -> None:
        self.user_id = user_id
        self.email = email
        self.ip = ip

    @classmethod
    def from_request(cls, user_id: str, email: str, headers: Optional[Mapping[str, str]]) -> "Caller":
        ip = client_ip(headers, None) if headers else "unknown"
        return cls(user_id, email, None if ip == "unknown" else ip)


class ApiResult:
    def __init__(self, status: int, data: Any) -> None:
        self.status = status
        self.data = data

    @property
    def ok(self) -> bool:
        if not 200 <= self.status < 300:
            return False
        return not (isinstance(self.data, dict) and self.data.get("success") is False)

    def failure(self) -> Dict[str, Any]:
        """A compact, model-readable account of what the API refused."""
        data = self.data if isinstance(self.data, dict) else {}
        detail = data.get("detail")
        if isinstance(detail, dict):
            data = {**data, **detail}
            detail = None
        out: Dict[str, Any] = {"ok": False, "http_status": self.status}
        error = data.get("error")
        message = data.get("message") or data.get("message_en") or (detail if isinstance(detail, str) else None)
        if error:
            out["error"] = error
        if message:
            out["message"] = message
        if not error and not message:
            out["message"] = str(self.data)[:300] if self.data else "Request failed"
        for key in ("current_usage", "limit", "total_allowed", "plan", "required_plan", "retry_after",
                    "location_conflicts", "field", "subdomain", "existing_business_name", "can_buy_addon"):
            if data.get(key) is not None:
                out[key] = data[key]
        return out


async def call(
    caller: Caller,
    method: str,
    path: str,
    *,
    json: Any = None,
    params: Optional[Dict[str, Any]] = None,
    timeout: float = 120.0,
) -> ApiResult:
    if _app is None:
        raise RuntimeError("MCP backend client is not bound to the app")
    headers = {"Authorization": f"Bearer {tokens.internal_api_token(caller.user_id, caller.email)}"}
    if caller.ip:
        # The generation rate limit is also per client address; without this
        # every MCP user would share the loopback address.
        headers["X-Forwarded-For"] = caller.ip
    transport = ASGITransport(app=_app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://binaapp.internal", timeout=timeout) as client:
            response = await client.request(method, path, json=json, params=params, headers=headers)
    except Exception as err:
        logger.error(f"🔌 MCP internal call {method} {path} failed: {type(err).__name__}: {err}")
        return ApiResult(502, {"error": "internal_error", "message": "BinaApp could not complete the request. Try again."})
    try:
        data = response.json()
    except Exception:
        data = {"message": response.text[:300]}
    return ApiResult(response.status_code, data)
