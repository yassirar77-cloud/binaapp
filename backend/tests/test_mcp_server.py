"""The MCP server: a merchant builds and publishes a BinaApp site from Claude.

What these tests hold in place:

* the feature is off unless MCP_ENABLED is set, and never signs tokens with
  the public dev secret in production;
* the OAuth flow a client goes through (register, authorize, sign in on our
  page, exchange the code with PKCE, refresh), and each way it must refuse;
* an MCP token and a BinaApp API token are NOT interchangeable;
* every tool acts as the signed-in merchant and only on their own jobs;
* the tool's request really is what /api/generate/start reads (run against
  the real endpoint, not a fake).
"""

import base64
import hashlib
import os
import secrets
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

os.environ.setdefault("MCP_PUBLIC_URL", "http://localhost")

REDIRECT = "https://claude.ai/api/mcp/auth_callback"
MERCHANT = {"id": "user-1", "email": "kakyah@example.com"}
SIGN_IN = "app.services.supabase_client.supabase_service.sign_in"
# The draft `websites` row a finished generation is saved under.
DRAFT_ROW_ID = "da0afe91-f9ae-4eaa-ae84-ebd5b1118eab"


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------

DRAFT_SITE_ID = "1f9e6b1f-bb83-4913-a6ce-c4abc11c9142"


def _fake_api() -> FastAPI:
    """Stand-ins for the dashboard endpoints the tools call. Each records
    what it was sent and who the Bearer token says is asking."""
    from app.core.security import decode_access_token

    api = FastAPI()
    api.state.calls = []

    def _record(request: Request, body=None):
        token = request.headers.get("authorization", "")[7:]
        claims = decode_access_token(token)  # raises unless it is a real BinaApp token
        api.state.calls.append({
            "path": request.url.path, "method": request.method, "body": body,
            "sub": claims["sub"], "email": claims.get("email"),
            "xff": request.headers.get("x-forwarded-for"),
        })

    @api.get("/api/v1/websites/")
    async def list_sites(request: Request):
        _record(request)
        return [{"id": "site-1", "business_name": "Kedai Kak Yah", "status": "published"}]

    @api.get("/api/v1/websites/{website_id}")
    async def get_site(website_id: str, request: Request):
        _record(request)
        if website_id == DRAFT_SITE_ID:  # as the dashboard endpoint answers for a draft row
            return {"id": website_id, "user_id": "user-1", "business_name": "Kedai Ikan Ujian Jeti",
                    "html_content": "<html>" + "x" * 5000 + "</html>", "status": "draft",
                    "subdomain": f"draft-{website_id}", "full_url": f"https://draft-{website_id}.binaapp.my",
                    "site_domain": "binaapp.my", "published_at": None}
        return {"id": website_id, "user_id": "user-1", "business_name": "Kedai Kak Yah",
                "html_content": "<html>" + "x" * 5000 + "</html>", "status": "published",
                "subdomain": "kedaikakyah", "full_url": "https://kedaikakyah.binaapp.my"}

    @api.post("/api/generate/start")
    async def start(request: Request):
        _record(request, await request.json())
        return {"success": True, "job_id": "job-own-1234", "status": "processing"}

    @api.get("/api/generate/status/{job_id}")
    async def status(job_id: str, request: Request):
        _record(request)
        return {"success": True, "status": "completed", "progress": 100,
                "html": f'<html>draft<div data-website-id="{DRAFT_ROW_ID}"></div></html>',
                "visual_gate": {"passed": True, "summary": "ok"}}

    @api.post("/api/publish")
    async def publish(request: Request):
        body = await request.json()
        _record(request, body)
        if body["subdomain"] == "taken" and not body.get("replace_existing"):
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=409, content={
                "success": False, "error": "subdomain_in_use", "subdomain": "taken",
                "existing_business_name": "Kedai Lama"})
        return {"success": True, "website_id": "site-9", "subdomain": body["subdomain"],
                "url": f"https://{body['subdomain']}.binaapp.my"}

    @api.post("/api/v1/websites/hero-video/prepare")
    async def prepare_video(request: Request):
        body = await request.json()
        _record(request, body)
        if body.get("business_name") == "Tiada Kredit":
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=402, content={"detail": {
                "error": "payment_required", "message": "Kredit tidak mencukupi."}})
        return {"success": True, "job_id": "video-77", "status": "submitted"}

    return api


JOBS = {
    "job-own-1234": {
        "job_id": "job-own-1234", "user_id": "user-1", "status": "completed",
        "html": "<html><body>Kedai Kak Yah draft</body></html>", "description": "Nasi lemak",
        "input_payload": {
            "business_name": "Kedai Kak Yah", "description": "Nasi lemak sedap di Shah Alam",
            "business_type": "food", "language": "ms", "address": "12 Jalan Plumbum, Shah Alam",
            "features": {"whatsapp": True},
            "menu_items": [{"name": "Nasi Lemak", "price": "RM5.50", "category": "Nasi"}],
        },
    },
    "job-other-5678": {
        "job_id": "job-other-5678", "user_id": "someone-else", "status": "completed",
        "html": "<html>NOT YOURS</html>", "input_payload": {"business_name": "Rahsia"},
    },
    "job-running-999": {"job_id": "job-running-999", "user_id": "user-1", "status": "processing", "html": None},
    # Generated with the address the merchant chose.
    "job-addr-4321": {
        "job_id": "job-addr-4321", "user_id": "user-1", "status": "completed",
        "html": "<html><body>Maison Dahlia Couture draft</body></html>",
        "input_payload": {"business_name": "Maison Dahlia Couture", "requested_subdomain": "maisondahlia"},
    },
}


@pytest.fixture
def mcp(monkeypatch):
    """A fresh app with the MCP server mounted, its tools pointed at the
    fake API, and a signed-in client helper."""
    monkeypatch.setenv("MCP_ENABLED", "true")
    from app.mcp_server import backend, install, oauth, server, tokens

    oauth.reset_rate_limits()
    tokens.used_codes.reset()

    app = FastAPI()
    assert install(app) is True
    api = _fake_api()
    backend.bind(api)

    async def _load_job(job_id):
        return JOBS.get(job_id)

    monkeypatch.setattr(server, "load_job", _load_job)

    with TestClient(app, follow_redirects=False) as http:
        yield Harness(http, api)


class Harness:
    def __init__(self, http: TestClient, api: FastAPI) -> None:
        self.http = http
        self.api = api
        self._access = None

    @property
    def calls(self):
        return self.api.state.calls

    # -- OAuth steps --

    def register(self, **overrides):
        body = {"redirect_uris": [REDIRECT], "client_name": "Claude", "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}
        body.update(overrides)
        return self.http.post("/register", json=body)

    @staticmethod
    def pkce():
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return verifier, challenge

    def begin(self, client_id, challenge, state="st-1"):
        resp = self.http.get("/authorize", params={
            "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
            "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        })
        assert resp.status_code == 302, resp.text
        location = resp.headers["location"]
        assert urlparse(location).path == "/mcp/login"
        return parse_qs(urlparse(location).query)["tx"][0]

    def sign_in(self, tx, user=MERCHANT, password="betul"):
        result = {"user": user} if user else None
        with patch(SIGN_IN, new=AsyncMock(return_value=result)) as mocked:
            resp = self.http.post("/mcp/login", data={"tx": tx, "email": "KakYah@Example.com", "password": password})
        return resp, mocked

    def exchange(self, client_id, code, verifier, **extra):
        return self.http.post("/token", data={
            "grant_type": "authorization_code", "code": code, "client_id": client_id,
            "redirect_uri": REDIRECT, "code_verifier": verifier, **extra,
        })

    def connect(self, user=MERCHANT):
        """The whole flow; returns the token response body."""
        client_id = self.register().json()["client_id"]
        verifier, challenge = self.pkce()
        resp, _ = self.sign_in(self.begin(client_id, challenge), user=user)
        assert resp.status_code == 302, resp.text
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        tokens_ = self.exchange(client_id, code, verifier)
        assert tokens_.status_code == 200, tokens_.text
        return {**tokens_.json(), "client_id": client_id}

    # -- MCP --

    def rpc(self, method, params=None, token=None, headers=None):
        if token is None:
            if self._access is None:
                self._access = self.connect()["access_token"]
            token = self._access
        return self.http.post(
            "/mcp",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                     **(headers or {})},
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        )

    def tool(self, name, arguments=None, **kwargs):
        resp = self.rpc("tools/call", {"name": name, "arguments": arguments or {}}, **kwargs)
        assert resp.status_code == 200, resp.text
        result = resp.json()["result"]
        assert not result.get("isError"), result
        return result["structuredContent"]["result"]


# ---------------------------------------------------------------------------
# Off by default
# ---------------------------------------------------------------------------

class TestFlag:

    def test_disabled_mounts_nothing(self, monkeypatch):
        monkeypatch.delenv("MCP_ENABLED", raising=False)
        from app.mcp_server import install

        app = FastAPI()
        assert install(app) is False
        with TestClient(app) as http:
            assert http.post("/mcp", json={}).status_code == 404
            assert http.post("/register", json={}).status_code == 404
            assert http.get("/.well-known/oauth-authorization-server").status_code == 404

    def test_refuses_the_dev_secret_in_production(self, monkeypatch):
        monkeypatch.setenv("MCP_ENABLED", "true")
        from app.core.config import settings
        from app.mcp_server import config, install

        monkeypatch.setattr(settings, "JWT_SECRET_KEY", config.DEFAULT_JWT_SECRET)
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        assert install(FastAPI()) is False

    def test_main_app_is_unchanged_when_disabled(self, client):
        """The suite imports app.main with the flag unset."""
        assert client.post("/mcp", json={}).status_code in (404, 405)
        assert client.get("/mcp/login").status_code in (404, 405)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

class TestDiscovery:

    def test_unauthenticated_call_points_at_the_metadata(self, mcp):
        resp = mcp.http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert resp.status_code == 401
        assert "/.well-known/oauth-protected-resource/mcp" in resp.headers["www-authenticate"]

    def test_metadata_documents(self, mcp):
        resource = mcp.http.get("/.well-known/oauth-protected-resource/mcp").json()
        assert resource["resource"].endswith("/mcp")
        assert resource["authorization_servers"]
        server = mcp.http.get("/.well-known/oauth-authorization-server").json()
        for key in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
            assert server[key].startswith(server["issuer"].rstrip("/"))
        assert server["code_challenge_methods_supported"] == ["S256"]

    def test_bare_well_known_paths_answer_too(self, mcp):
        assert mcp.http.get("/.well-known/oauth-protected-resource").json()["resource"].endswith("/mcp")
        assert "token_endpoint" in mcp.http.get("/.well-known/oauth-authorization-server/mcp").json()


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

class TestRegistration:

    def test_public_client(self, mcp):
        resp = mcp.register()
        assert resp.status_code == 201
        body = resp.json()
        assert body["redirect_uris"] == [REDIRECT]
        assert body["token_endpoint_auth_method"] == "none"
        assert "client_secret" not in body

    def test_confidential_client_secret_is_checked(self, mcp):
        body = mcp.register(token_endpoint_auth_method="client_secret_post").json()
        assert body["client_secret"]
        verifier, challenge = mcp.pkce()
        resp, _ = mcp.sign_in(mcp.begin(body["client_id"], challenge))
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        assert mcp.exchange(body["client_id"], code, verifier, client_secret="wrong").status_code == 401
        assert mcp.exchange(body["client_id"], code, verifier, client_secret=body["client_secret"]).status_code == 200

    @pytest.mark.parametrize("uri", [
        "javascript:alert(1)",
        "data:text/html,hi",
        "http://evil.example.com/callback",
        "https://ok.example.com/cb#fragment",
        "not a url",
    ])
    def test_bad_redirect_uris_are_refused(self, mcp, uri):
        resp = mcp.register(redirect_uris=[uri])
        assert resp.status_code == 400, resp.text

    @pytest.mark.parametrize("uri", ["http://localhost:53124/callback", "http://127.0.0.1:8123/cb", "cursor://mcp/callback"])
    def test_loopback_and_app_scheme_redirects_are_accepted(self, mcp, uri):
        assert mcp.register(redirect_uris=[uri]).status_code == 201

    def test_forged_client_id_is_unknown(self, mcp):
        resp = mcp.http.get("/authorize", params={
            "response_type": "code", "client_id": "made-up", "redirect_uri": REDIRECT,
            "code_challenge": "x" * 43, "code_challenge_method": "S256",
        })
        assert resp.status_code == 400
        assert "location" not in resp.headers

    def test_authorize_refuses_an_unregistered_redirect(self, mcp):
        client_id = mcp.register().json()["client_id"]
        resp = mcp.http.get("/authorize", params={
            "response_type": "code", "client_id": client_id, "redirect_uri": "https://evil.example.com/cb",
            "code_challenge": "x" * 43, "code_challenge_method": "S256",
        })
        assert resp.status_code == 400
        assert "location" not in resp.headers


# ---------------------------------------------------------------------------
# Sign-in and the token exchange
# ---------------------------------------------------------------------------

class TestSignIn:

    def test_login_page_names_the_app_and_where_it_returns(self, mcp):
        client_id = mcp.register(client_name="<b>Claude</b>").json()["client_id"]
        _, challenge = mcp.pkce()
        page = mcp.http.get("/mcp/login", params={"tx": mcp.begin(client_id, challenge)})
        assert page.status_code == 200
        assert "&lt;b&gt;Claude&lt;/b&gt;" in page.text and "<b>Claude</b>" not in page.text
        assert "claude.ai" in page.text
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]

    def test_expired_or_forged_transaction(self, mcp):
        assert mcp.http.get("/mcp/login", params={"tx": "nope"}).status_code == 400
        resp, mocked = mcp.sign_in("nope")
        assert resp.status_code == 400
        mocked.assert_not_called()

    def test_wrong_password_stays_on_the_page(self, mcp):
        client_id = mcp.register().json()["client_id"]
        _, challenge = mcp.pkce()
        resp, _ = mcp.sign_in(mcp.begin(client_id, challenge), user=None)
        assert resp.status_code == 401
        assert "location" not in resp.headers
        assert "kata laluan tidak sah" in resp.text

    def test_password_goes_to_supabase_and_nowhere_else(self, mcp):
        client_id = mcp.register().json()["client_id"]
        _, challenge = mcp.pkce()
        resp, mocked = mcp.sign_in(mcp.begin(client_id, challenge), password="rahsia-123")
        mocked.assert_awaited_once_with(email="kakyah@example.com", password="rahsia-123")
        assert "rahsia-123" not in resp.headers["location"]

    def test_repeated_failures_are_rate_limited(self, mcp):
        from app.mcp_server import oauth

        client_id = mcp.register().json()["client_id"]
        _, challenge = mcp.pkce()
        tx = mcp.begin(client_id, challenge)
        for _ in range(oauth.LOGIN_PER_EMAIL_10MIN):
            assert mcp.sign_in(tx, user=None)[0].status_code == 401
        resp, mocked = mcp.sign_in(tx)  # even the right password now waits
        assert resp.status_code == 429
        mocked.assert_not_called()

    def test_success_returns_code_and_state_to_the_client(self, mcp):
        client_id = mcp.register().json()["client_id"]
        _, challenge = mcp.pkce()
        resp, _ = mcp.sign_in(mcp.begin(client_id, challenge, state="abc 123"))
        assert resp.status_code == 302
        target = urlparse(resp.headers["location"])
        assert f"{target.scheme}://{target.netloc}{target.path}" == REDIRECT
        query = parse_qs(target.query)
        assert query["state"] == ["abc 123"] and query["code"]


class TestTokenExchange:

    def _code(self, mcp, client_id=None):
        client_id = client_id or mcp.register().json()["client_id"]
        verifier, challenge = mcp.pkce()
        resp, _ = mcp.sign_in(mcp.begin(client_id, challenge))
        return client_id, parse_qs(urlparse(resp.headers["location"]).query)["code"][0], verifier

    def test_code_is_single_use(self, mcp):
        client_id, code, verifier = self._code(mcp)
        assert mcp.exchange(client_id, code, verifier).status_code == 200
        replay = mcp.exchange(client_id, code, verifier)
        assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"

    def test_wrong_pkce_verifier(self, mcp):
        client_id, code, _ = self._code(mcp)
        resp = mcp.exchange(client_id, code, secrets.token_urlsafe(48))
        assert resp.status_code == 400 and resp.json()["error"] == "invalid_grant"

    def test_code_belongs_to_the_client_it_was_issued_to(self, mcp):
        _, code, verifier = self._code(mcp)
        other = mcp.register(client_name="Other").json()["client_id"]
        assert mcp.exchange(other, code, verifier).status_code == 400

    def test_refresh_gives_working_tokens(self, mcp):
        first = mcp.connect()
        resp = mcp.http.post("/token", data={
            "grant_type": "refresh_token", "refresh_token": first["refresh_token"], "client_id": first["client_id"],
        })
        assert resp.status_code == 200
        assert mcp.rpc("tools/list", token=resp.json()["access_token"]).status_code == 200

    def test_refresh_token_is_bound_to_its_client(self, mcp):
        first = mcp.connect()
        other = mcp.register(client_name="Other").json()["client_id"]
        resp = mcp.http.post("/token", data={
            "grant_type": "refresh_token", "refresh_token": first["refresh_token"], "client_id": other,
        })
        assert resp.status_code == 400

    def test_a_refresh_token_is_not_an_access_token(self, mcp):
        assert mcp.rpc("tools/list", token=mcp.connect()["refresh_token"]).status_code == 401


# ---------------------------------------------------------------------------
# Tokens stay in their own lane
# ---------------------------------------------------------------------------

class TestTokenSeparation:

    def test_binaapp_api_token_is_not_an_mcp_token(self, mcp):
        from app.core.security import create_access_token

        api_token = create_access_token({"sub": "user-1", "email": "kakyah@example.com"})
        assert mcp.rpc("tools/list", token=api_token).status_code == 401

    def test_mcp_tokens_are_not_binaapp_api_tokens(self, mcp):
        from fastapi import HTTPException

        from app.core.security import decode_access_token, decode_token_for_refresh

        issued = mcp.connect()
        for token in (issued["access_token"], issued["refresh_token"], issued["client_id"]):
            with pytest.raises(HTTPException):
                decode_access_token(token)
            assert decode_token_for_refresh(token) is None

    def test_rotating_the_generation_disconnects_everyone(self, mcp, monkeypatch):
        token = mcp.connect()["access_token"]
        assert mcp.rpc("tools/list", token=token).status_code == 200
        monkeypatch.setenv("MCP_TOKEN_GENERATION", "2")
        assert mcp.rpc("tools/list", token=token).status_code == 401


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

class TestTools:

    def test_tool_list(self, mcp):
        tools = {t["name"]: t for t in mcp.rpc("tools/list").json()["result"]["tools"]}
        assert set(tools) == {
            "get_account", "list_websites", "get_website", "check_subdomain", "review_brief",
            "start_website_generation", "get_generation_status", "publish_website", "update_whatsapp_number",
        }
        assert tools["list_websites"]["annotations"]["readOnlyHint"] is True
        assert tools["publish_website"]["annotations"]["destructiveHint"] is True
        assert "ctx" not in tools["publish_website"]["inputSchema"]["properties"]

    def test_calls_act_as_the_signed_in_merchant(self, mcp):
        result = mcp.tool("list_websites", headers={"X-Forwarded-For": "203.0.113.7"})
        assert result["ok"] and result["websites"][0]["id"] == "site-1"
        call = mcp.calls[-1]
        assert (call["sub"], call["email"]) == ("user-1", "kakyah@example.com")
        assert call["xff"] == "203.0.113.7"

    def test_get_website_leaves_the_html_out(self, mcp):
        site = mcp.tool("get_website", {"website_id": "site-1"})["website"]
        assert site["has_html"] is True
        assert "html_content" not in site and "user_id" not in site

    def test_get_website_gives_a_draft_no_address(self, mcp):
        # Live, 25 Dec 2026: a draft came back with
        # full_url "https://draft-<id>.binaapp.my", which answers 404. A
        # draft is not public; "draft-<id>" is only the row's placeholder.
        site = mcp.tool("get_website", {"website_id": DRAFT_SITE_ID})["website"]
        assert site["status"] == "draft"
        assert site["full_url"] is None and site["subdomain"] is None
        assert "draft-" not in str({k: v for k, v in site.items() if k != "publish_page_url"})
        assert site["publish_page_url"] == f"https://www.binaapp.my/my-projects?publish={DRAFT_SITE_ID}"

    def test_get_website_keeps_a_live_site_s_address(self, mcp):
        site = mcp.tool("get_website", {"website_id": "site-1"})["website"]
        assert site["full_url"] == "https://kedaikakyah.binaapp.my" and site["subdomain"] == "kedaikakyah"
        assert "publish_page_url" not in site

    def test_start_generation_sends_the_create_page_body(self, mcp):
        result = mcp.tool("start_website_generation", {
            "business_name": "Kedai Kak Yah",
            "description": "Nasi lemak sedap di Shah Alam sejak 1998.",
            "business_type": "food",
            "whatsapp_number": "60123456789",
            "address": "12 Jalan Plumbum, Shah Alam",
            "menu_items": [{"name": "Nasi Lemak", "price": "5.50"}, {"name": "Teh Tarik"}],
            "design_brief": "hangat, kampung",
            "social_media": {"instagram": "@kakyah"},
            "subdomain": "Kedai-KakYah",
        })
        assert result == {
            "ok": True, "job_id": "job-own-1234", "status": "processing", "already_running": False,
            "next": result["next"],
        }
        body = mcp.calls[-1]["body"]
        assert body["business_name"] == "Kedai Kak Yah"
        assert body["description"] == body["business_description"]
        assert body["menu_items"] == [{"name": "Nasi Lemak", "price": "5.50"}, {"name": "Teh Tarik"}]
        assert body["image_choice"] == "ai"
        assert body["features"]["whatsapp"] is True and body["features"]["googleMap"] is True
        assert body["features"]["deliverySystem"] is False
        assert body["social_media"] == {"instagram": "@kakyah"}
        # The address the merchant chose goes with the draft.
        assert body["requested_subdomain"] == "kedai-kakyah"
        # Who is asking is the token's business, never the body's.
        assert "user_id" not in body and "email" not in body

    def test_no_hero_video_unless_asked(self, mcp):
        mcp.tool("start_website_generation", {
            "business_name": "Kedai Kak Yah", "description": "Nasi lemak sedap di Shah Alam sejak 1998.",
        })
        assert [c["path"] for c in mcp.calls] == ["/api/generate/start"]
        assert mcp.calls[-1]["body"]["hero_video"] is False
        assert mcp.calls[-1]["body"]["requested_subdomain"] is None

    def test_hero_video_is_prepared_and_carried_to_publish(self, mcp):
        result = mcp.tool("start_website_generation", {
            "business_name": "Kopi Senja Cafe", "description": "Kafe santai di Seksyen 7, Shah Alam.",
            "business_type": "food", "hero_video": True,
        })
        assert [c["path"] for c in mcp.calls] == ["/api/v1/websites/hero-video/prepare", "/api/generate/start"]
        assert mcp.calls[0]["body"]["business_name"] == "Kopi Senja Cafe"
        start = mcp.calls[1]["body"]
        assert start["hero_video"] is True and start["hero_video_job_id"] == "video-77"
        assert result["hero_video"]["status"] == "preparing"
        assert result["hero_video"]["video_job_id"] == "video-77"

        JOBS["job-own-1234"]["input_payload"]["hero_video_job_id"] = "video-77"
        try:
            mcp.tool("publish_website", {"job_id": "job-own-1234", "subdomain": "kopisenja"})
        finally:
            JOBS["job-own-1234"]["input_payload"].pop("hero_video_job_id", None)
        assert mcp.calls[-1]["body"]["hero_video_job_id"] == "video-77"

    def test_hero_video_refusal_still_builds_the_page(self, mcp):
        result = mcp.tool("start_website_generation", {
            "business_name": "Tiada Kredit", "description": "Kafe santai di Seksyen 7, Shah Alam.",
            "hero_video": True,
        })
        assert result["ok"] is True and result["job_id"] == "job-own-1234"
        assert result["hero_video"]["status"] == "not_started"
        assert result["hero_video"]["error"] == "payment_required"
        assert mcp.calls[-1]["body"]["hero_video_job_id"] is None

    def test_arguments_are_validated_before_anything_is_called(self, mcp):
        resp = mcp.rpc("tools/call", {"name": "start_website_generation",
                                      "arguments": {"business_name": "K", "description": "pendek"}})
        assert resp.json()["result"]["isError"] is True
        assert mcp.calls == []

    def test_status_of_a_finished_job_carries_a_preview_link_not_the_html(self, mcp):
        result = mcp.tool("get_generation_status", {"job_id": "job-own-1234", "wait_seconds": 0})
        assert result["status"] == "completed"
        assert "html" not in result
        assert result["quality_check"] == {"passed": True, "summary": "ok"}
        preview = urlparse(result["preview_url"])
        page = mcp.http.get(f"{preview.path}?{preview.query}")
        assert page.status_code == 200
        assert "Kedai Kak Yah draft" in page.text
        assert page.headers["content-security-policy"].startswith("sandbox")

    def test_finished_job_offers_its_own_address_and_a_page_to_publish_on(self, mcp):
        """Drafts built from Claude were only ever offered someone else's
        live subdomain to replace. The status names the draft's own."""
        result = mcp.tool("get_generation_status", {"job_id": "job-addr-4321", "wait_seconds": 0})
        assert result["suggested_subdomain"] == "maisondahlia"
        assert result["website_id"] == DRAFT_ROW_ID
        assert result["publish_page_url"] == f"https://www.binaapp.my/my-projects?publish={DRAFT_ROW_ID}"
        assert "https://maisondahlia.binaapp.my" in result["next"]
        # No address was chosen for this one: none is invented.
        plain = mcp.tool("get_generation_status", {"job_id": "job-own-1234", "wait_seconds": 0})
        assert "suggested_subdomain" not in plain and "check_subdomain" in plain["next"]

    def test_publish_uses_the_address_chosen_at_generation(self, mcp):
        result = mcp.tool("publish_website", {"job_id": "job-addr-4321"})
        assert result["ok"] and result["url"] == "https://maisondahlia.binaapp.my"
        assert mcp.calls[-1]["body"]["subdomain"] == "maisondahlia"
        assert mcp.calls[-1]["body"]["replace_existing"] is False
        # An address given at publish wins.
        mcp.tool("publish_website", {"job_id": "job-addr-4321", "subdomain": "dahlia-couture"})
        assert mcp.calls[-1]["body"]["subdomain"] == "dahlia-couture"

    def test_publish_without_any_address_asks_for_one(self, mcp):
        result = mcp.tool("publish_website", {"job_id": "job-own-1234"})
        assert result["ok"] is False and result["error"] == "subdomain_required"
        assert mcp.calls == []

    def test_preview_link_is_for_one_job_only(self, mcp):
        result = mcp.tool("get_generation_status", {"job_id": "job-own-1234", "wait_seconds": 0})
        query = urlparse(result["preview_url"]).query
        assert mcp.http.get(f"/mcp/preview/job-other-5678?{query}").status_code == 404
        assert mcp.http.get("/mcp/preview/job-own-1234?t=forged").status_code == 404
        assert mcp.http.get("/mcp/preview/job-own-1234").status_code == 404

    @pytest.mark.parametrize("job_id", ["job-other-5678", "job-missing-0000", "../../etc/passwd"])
    def test_someone_elses_job_reads_as_missing(self, mcp, job_id):
        for name, args in (("get_generation_status", {"job_id": job_id, "wait_seconds": 0}),
                           ("publish_website", {"job_id": job_id, "subdomain": "kakyah"})):
            result = mcp.tool(name, args)
            assert result["ok"] is False and result["error"] == "job_not_found"
        assert mcp.calls == []

    def test_publish_sends_the_jobs_own_page_and_brief(self, mcp):
        result = mcp.tool("publish_website", {"job_id": "job-own-1234", "subdomain": "Kedai-KakYah"})
        assert result["ok"] and result["url"] == "https://kedai-kakyah.binaapp.my"
        body = mcp.calls[-1]["body"]
        assert body["html_content"] == JOBS["job-own-1234"]["html"]
        assert body["subdomain"] == "kedai-kakyah"
        assert body["business_name"] == "Kedai Kak Yah"
        assert body["business_type"] == "food"
        assert body["address"] == "12 Jalan Plumbum, Shah Alam"
        assert body["menu_items"] == [{"name": "Nasi Lemak", "image_url": None, "price": 5.5, "category": "Nasi"}]
        assert body["replace_existing"] is False

    def test_publish_never_replaces_a_live_site_unasked(self, mcp):
        refused = mcp.tool("publish_website", {"job_id": "job-own-1234", "subdomain": "taken"})
        assert refused["ok"] is False and refused["error"] == "subdomain_in_use"
        assert refused["existing_business_name"] == "Kedai Lama"
        assert "replace_existing" in refused["hint"]
        agreed = mcp.tool("publish_website", {"job_id": "job-own-1234", "subdomain": "taken", "replace_existing": True})
        assert agreed["ok"] is True

    def test_publish_waits_for_a_finished_job(self, mcp):
        result = mcp.tool("publish_website", {"job_id": "job-running-999", "subdomain": "kakyah"})
        assert result["ok"] is False and result["error"] == "not_ready"
        assert mcp.calls == []


# ---------------------------------------------------------------------------
# Contract with the real generation endpoint
# ---------------------------------------------------------------------------

def _quota_client():
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {"content-range": "0-0/0"}
    resp.json.return_value = [{"plan_id": "plan-pro", "subscription_plans": {"websites_limit": 10, "plan_name": "Pro"}}]
    quota = MagicMock()
    quota.__aenter__ = AsyncMock(return_value=quota)
    quota.__aexit__ = AsyncMock(return_value=False)
    quota.get = AsyncMock(return_value=resp)
    return quota


class TestAgainstTheRealEndpoint:

    def test_tool_arguments_reach_the_generation_task(self, mcp):
        """The same tool call, but through the real /api/generate/start: the
        merchant is the token's subject and the items arrive with prices."""
        from app.main import app as real_app
        from app.mcp_server import backend

        backend.bind(real_app)
        captured = {}

        def _fake_task(*args, **kwargs):
            captured["args"] = args
            captured.update(kwargs)

            async def _noop():
                return None

            return _noop()

        with (
            patch("app.main.supabase", None),
            patch("app.main.run_generation_task", _fake_task),
            patch("app.main.httpx.AsyncClient", return_value=_quota_client()),
            patch("app.main.sub_service.check_limit", new=AsyncMock(return_value={"allowed": True})),
            patch("app.main.sub_service._is_admin", new=AsyncMock(return_value=False)),
        ):
            result = mcp.tool("start_website_generation", {
                "business_name": "Nadira Hair Studio",
                "description": "Salon rambut dan spa kepala untuk wanita di Shah Alam. Booking melalui WhatsApp.",
                "business_type": "salon",
                "whatsapp_number": "60123456789",
                "menu_items": [{"name": "Balayage", "price": "380"}, {"name": "Korean Perm", "price": "450"}],
                "design_style": "elegant",
                "color_mode": "dark",
                "images": "none",
                "subdomain": "nadirahairstudio",
            })

        assert result["ok"] is True, result
        assert result["job_id"]
        assert "user-1" in captured["args"] and "kakyah@example.com" in captured["args"]
        assert captured["menu_items"] == [
            {"name": "Balayage", "price": "RM380.00"}, {"name": "Korean Perm", "price": "RM450.00"},
        ]
        assert captured["business_type"] == "salon"
        assert captured["design_style"] == "elegant"
        assert captured["color_mode"] == "dark"
        assert captured["image_choice"] == "none"
        assert captured["requested_subdomain"] == "nadirahairstudio"
        assert "Nadira Hair Studio" in captured["args"]

    def test_real_endpoint_refusals_come_back_readable(self, mcp):
        from app.main import app as real_app
        from app.mcp_server import backend

        backend.bind(real_app)
        with patch("app.main.supabase", None):
            result = mcp.tool("start_website_generation", {
                "business_name": "Kedai Kak Yah",
                "description": "Nasi lemak sedap di Shah Alam sejak 1998.",
                "menu_items": [{"name": "Nasi Lemak", "price": "lima ringgit"}],
            })
        assert result["ok"] is False
        assert result["error"] == "invalid_price"
        assert "Nasi Lemak" in result["message"]
