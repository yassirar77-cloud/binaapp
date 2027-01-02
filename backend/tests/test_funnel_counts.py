"""
Signup-to-publish funnel (app.services.funnel_counts, /api/v1/funnel/event,
/api/v1/admin/funnel).

- only the eight steps and the Generate outcomes are counted, nothing else;
- the request can carry nothing but the step name, so no form contents or
  personal data can be sent, stored or logged;
- Do-Not-Track, Global Privacy Control and bots are not counted;
- one address cannot inflate the numbers; the address itself is never kept;
- a missing table (migration 079 not applied) never breaks the page;
- the admin view is admin-only and shows counts and conversion per step.
"""
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from loguru import logger

from app.api.admin import funnel as admin_funnel
from app.api.v1.endpoints import funnel as funnel_endpoint
from app.core.admin import require_admin
from app.services import funnel_counts as fc

FAKE_IP = "203.0.113.42"
BROWSER_UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"
EVENTS = [
    "create_viewed", "name_filled", "story_filled", "generate_clicked",
    "preview_ready", "publish_clicked", "payment_started", "payment_success",
]
OUTCOMES = [
    "generate_started", "stop_name", "stop_story", "stop_whatsapp_missing",
    "stop_whatsapp_invalid", "stop_menu", "stop_signed_out", "stop_account_loading",
    "stop_no_plan", "stop_site_limit", "stop_build_cap", "stop_location",
    "stop_questions", "stop_error",
]


@pytest.fixture(autouse=True)
def _fresh_rate_limit():
    fc.reset_rate_limit()
    yield
    fc.reset_rate_limit()


@pytest.fixture
def api():
    app = FastAPI()
    app.include_router(funnel_endpoint.router, prefix="/api/v1")
    app.include_router(admin_funnel.router, prefix="/api/v1")
    return app


def _post(app, body, headers=None, raw=None):
    recorder = AsyncMock(return_value=True)
    with patch("app.api.v1.endpoints.funnel.record_funnel_event", new=recorder):
        client = TestClient(app)
        hdrs = {"user-agent": BROWSER_UA, "x-forwarded-for": FAKE_IP, **(headers or {})}
        if raw is not None:
            resp = client.post("/api/v1/funnel/event", content=raw, headers=hdrs)
        else:
            resp = client.post("/api/v1/funnel/event", json=body, headers=hdrs)
    return resp, recorder


class TestEventList:
    def test_the_eight_steps_in_funnel_order(self):
        assert list(fc.FUNNEL_EVENTS) == EVENTS

    def test_endpoint_and_service_agree_on_the_list(self):
        allowed = funnel_endpoint.FunnelEvent.model_fields["event"].annotation.__args__
        assert list(allowed) == EVENTS + OUTCOMES
        assert list(fc.GENERATE_OUTCOMES) == OUTCOMES

    def test_migration_081_allows_the_steps_and_the_outcomes(self):
        root = Path(__file__).resolve().parents[1] / "migrations"
        names = lambda text: re.findall(r"'([a-z_]+)'", text.split("CHECK (event IN (", 1)[1].split("));", 1)[0])  # noqa: E731
        assert names((root / "081_funnel_generate_outcomes.sql").read_text()) == EVENTS + OUTCOMES
        rollback = (root / "rollbacks" / "081_funnel_generate_outcomes_rollback.sql").read_text()
        assert names(rollback) == EVENTS

    def test_migration_allows_exactly_the_same_events(self):
        sql = (Path(__file__).resolve().parents[1] / "migrations" / "079_funnel_daily_counts.sql").read_text()
        for event in EVENTS:
            assert f"'{event}'" in sql
        assert "ENABLE ROW LEVEL SECURITY" in sql
        # Counts only: no column that could hold a person or their text.
        table = sql.split("CREATE TABLE IF NOT EXISTS public.funnel_daily_counts", 1)[1].split(");", 1)[0]
        for forbidden in ("user_id", "email", "ip", "visitor", "user_agent", "session", "payload", "jsonb"):
            assert forbidden not in table.lower().replace("description", "")


class TestEndpoint:
    @pytest.mark.parametrize("event", EVENTS + OUTCOMES)
    def test_known_event_is_counted(self, api, event):
        resp, recorder = _post(api, {"event": event})
        assert resp.status_code == 204
        assert resp.content == b""
        recorder.assert_awaited_once_with(event)

    def test_sets_no_cookie(self, api):
        resp, _ = _post(api, {"event": "create_viewed"})
        assert "set-cookie" not in {k.lower() for k in resp.headers}

    def test_text_plain_beacon_is_accepted(self, api):
        resp, recorder = _post(api, None, headers={"content-type": "text/plain;charset=UTF-8"},
                               raw='{"event":"preview_ready"}')
        assert resp.status_code == 204
        recorder.assert_awaited_once_with("preview_ready")

    @pytest.mark.parametrize("body", [
        {"event": "signup"},
        {"event": ""},
        {"event": None},
        {"event": 3},
        {"event": ["create_viewed"]},
        {},
        {"event": "CREATE_VIEWED"},
        {"event": "create_viewed "},
    ])
    def test_unknown_event_is_refused(self, api, body):
        resp, recorder = _post(api, body)
        assert resp.status_code == 422
        recorder.assert_not_awaited()

    @pytest.mark.parametrize("extra", [
        {"user_id": "8b0e1f3a-0000-4000-8000-000000000001"},
        {"email": "siti@example.com"},
        {"business_name": "Kedai Mak Teh"},
        {"story": "Kami jual nasi lemak di Shah Alam"},
        {"whatsapp": "0123456789"},
        {"value": 1},
        {"meta": {"x": 1}},
    ])
    def test_any_extra_field_is_refused(self, api, extra):
        resp, recorder = _post(api, {"event": "story_filled", **extra})
        assert resp.status_code == 422
        recorder.assert_not_awaited()
        # The refusal never repeats what was sent.
        for value in extra.values():
            assert str(value) not in resp.text

    @pytest.mark.parametrize("raw", ["", "not json", "[]", '"create_viewed"', "null", '{"event":'])
    def test_malformed_body_is_refused(self, api, raw):
        resp, recorder = _post(api, None, raw=raw)
        assert resp.status_code == 422
        recorder.assert_not_awaited()

    def test_oversized_body_is_refused_before_parsing(self, api):
        raw = '{"event":"create_viewed","x":"' + "a" * 5000 + '"}'
        resp, recorder = _post(api, None, raw=raw)
        assert resp.status_code == 422
        recorder.assert_not_awaited()

    @pytest.mark.parametrize("header", ["dnt", "sec-gpc"])
    def test_do_not_track_is_not_counted(self, api, header):
        resp, recorder = _post(api, {"event": "create_viewed"}, headers={header: "1"})
        assert resp.status_code == 204
        recorder.assert_not_awaited()

    def test_bots_are_not_counted(self, api):
        resp, recorder = _post(api, {"event": "create_viewed"}, headers={"user-agent": "Googlebot/2.1"})
        assert resp.status_code == 204
        recorder.assert_not_awaited()

    def test_one_address_cannot_flood(self, api):
        recorder = AsyncMock(return_value=True)
        with patch("app.api.v1.endpoints.funnel.record_funnel_event", new=recorder):
            client = TestClient(api)
            hdrs = {"user-agent": BROWSER_UA, "x-forwarded-for": FAKE_IP}
            codes = [client.post("/api/v1/funnel/event", json={"event": "create_viewed"}, headers=hdrs).status_code
                     for _ in range(fc.RATE_LIMIT_EVENTS + 5)]
            other = client.post("/api/v1/funnel/event", json={"event": "create_viewed"},
                                headers={**hdrs, "x-forwarded-for": "198.51.100.7"})
        assert codes[:fc.RATE_LIMIT_EVENTS] == [204] * fc.RATE_LIMIT_EVENTS
        assert codes[fc.RATE_LIMIT_EVENTS:] == [429] * 5
        assert recorder.await_count == fc.RATE_LIMIT_EVENTS + 1
        assert other.status_code == 204

    def test_route_is_mounted_on_the_real_app(self, client):
        with patch("app.api.v1.endpoints.funnel.record_funnel_event", new=AsyncMock(return_value=True)) as recorder:
            resp = client.post("/api/v1/funnel/event", json={"event": "generate_clicked"},
                               headers={"user-agent": BROWSER_UA})
        assert resp.status_code == 204
        recorder.assert_awaited_once_with("generate_clicked")


class TestRateLimit:
    def test_window_slides(self):
        for i in range(fc.RATE_LIMIT_EVENTS):
            assert fc.allow_event(FAKE_IP, now=1000.0 + i * 0.1)
        assert not fc.allow_event(FAKE_IP, now=1010.0)
        assert fc.allow_event(FAKE_IP, now=1000.0 + fc.RATE_LIMIT_WINDOW_SECONDS + 5)

    def test_the_address_is_not_kept(self):
        fc.allow_event(FAKE_IP, now=1.0)
        assert FAKE_IP not in repr(fc._recent)
        assert all(len(key) == 24 for key in fc._recent)

    def test_memory_is_bounded(self):
        with patch.object(fc, "_MAX_TRACKED_KEYS", 50):
            for i in range(200):
                fc.allow_event(f"10.0.{i // 250}.{i % 250}", now=float(i))
            assert len(fc._recent) <= 51


class _FakeResponse:
    def __init__(self, status_code=204, body=None):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


def _fake_client(captured, response):
    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            captured.update(url=url, payload=json)
            if isinstance(response, Exception):
                raise response
            return response

        async def get(self, url, params=None, headers=None):
            captured.update(url=url, params=params)
            if isinstance(response, Exception):
                raise response
            return response

    return FakeClient


class TestRecord:
    async def test_writes_day_and_event_only(self):
        captured = {}
        with patch("app.services.funnel_counts.httpx.AsyncClient", _fake_client(captured, _FakeResponse(204))):
            assert await fc.record_funnel_event("generate_clicked", day="2026-12-24") is True
        assert captured["url"].endswith("/rest/v1/rpc/increment_funnel_count")
        assert captured["payload"] == {"p_day": "2026-12-24", "p_event": "generate_clicked"}

    async def test_unknown_event_is_never_written(self):
        captured = {}
        with patch("app.services.funnel_counts.httpx.AsyncClient", _fake_client(captured, _FakeResponse(204))):
            assert await fc.record_funnel_event("Kedai Mak Teh 0123456789") is False
        assert captured == {}

    @pytest.mark.parametrize("failure", [_FakeResponse(404), _FakeResponse(500), RuntimeError("boom https://x/?secret=1")])
    async def test_missing_table_or_outage_fails_soft_without_details(self, failure):
        messages = []
        sink = logger.add(lambda m: messages.append(str(m)), level="DEBUG")
        try:
            with patch("app.services.funnel_counts.httpx.AsyncClient", _fake_client({}, failure)):
                assert await fc.record_funnel_event("create_viewed") is False
        finally:
            logger.remove(sink)
        log = "\n".join(messages)
        assert "[funnel]" in log
        assert "secret" not in log and "boom" not in log


class TestSummary:
    ROWS = [
        {"day": "2026-12-24", "event": "create_viewed", "count": 10},
        {"day": "2026-12-24", "event": "name_filled", "count": 6},
        {"day": "2026-12-24", "event": "story_filled", "count": 5},
        {"day": "2026-12-24", "event": "generate_clicked", "count": 2},
        {"day": "2026-12-24", "event": "preview_ready", "count": 1},
        {"day": "2026-12-20", "event": "create_viewed", "count": 10},
        {"day": "2026-12-20", "event": "generate_clicked", "count": 3},
        {"day": "2026-12-01", "event": "create_viewed", "count": 30},
        {"day": "2026-11-01", "event": "create_viewed", "count": 999},   # older than 30 days
        {"day": "2026-12-24", "event": "made_up", "count": 50},          # not a step
        {"day": "garbage", "event": "create_viewed", "count": 50},
        {"day": "2026-12-25", "event": "create_viewed", "count": 50},     # the future
    ]

    def _steps(self, summary, window):
        return {s["event"]: s for s in summary["windows"][window]["steps"]}

    def test_seven_and_thirty_day_totals(self):
        s = fc.summarize_funnel(self.ROWS, days=30, today="2026-12-24")
        assert s["events"] == EVENTS
        assert self._steps(s, "7")["create_viewed"]["count"] == 20
        assert self._steps(s, "7")["generate_clicked"]["count"] == 5
        assert self._steps(s, "30")["create_viewed"]["count"] == 50
        assert self._steps(s, "30")["payment_success"]["count"] == 0

    def test_conversion_between_steps(self):
        steps = self._steps(fc.summarize_funnel(self.ROWS, days=30, today="2026-12-24"), "7")
        assert steps["create_viewed"]["from_previous_pct"] is None
        assert steps["name_filled"]["from_previous_pct"] == 30.0      # 6 of 20
        assert steps["story_filled"]["from_previous_pct"] == 83.3     # 5 of 6
        assert steps["generate_clicked"]["from_previous_pct"] == 100.0
        assert steps["generate_clicked"]["from_first_pct"] == 25.0    # 5 of 20
        assert steps["preview_ready"]["from_previous_pct"] == 20.0
        assert steps["publish_clicked"]["from_previous_pct"] == 0.0   # 0 of 1
        # Nothing reached the step before: unknown, not 0%.
        assert steps["payment_started"]["from_previous_pct"] is None

    def test_per_day_rows_newest_first_with_every_step(self):
        s = fc.summarize_funnel(self.ROWS, days=7, today="2026-12-24")
        assert [d["day"] for d in s["days"]] == [
            "2026-12-24", "2026-12-23", "2026-12-22", "2026-12-21", "2026-12-20", "2026-12-19", "2026-12-18",
        ]
        assert s["days"][0]["counts"]["create_viewed"] == 10
        assert s["days"][1]["counts"] == {e: 0 for e in EVENTS}
        assert s["days"][4]["counts"]["generate_clicked"] == 3

    def test_generate_outcomes_sit_beside_the_steps_not_among_them(self):
        rows = self.ROWS + [
            {"day": "2026-12-24", "event": "stop_menu", "count": 4},
            {"day": "2026-12-10", "event": "stop_menu", "count": 2},
            {"day": "2026-12-24", "event": "generate_started", "count": 1},
        ]
        s = fc.summarize_funnel(rows, days=30, today="2026-12-24")
        counts = {w: {o["event"]: o["count"] for o in s["windows"][w]["generate_outcomes"]} for w in ("7", "30")}
        assert list(counts["7"]) == OUTCOMES
        assert (counts["7"]["stop_menu"], counts["30"]["stop_menu"]) == (4, 6)
        assert counts["7"]["generate_started"] == 1
        # The step table is what it was without them.
        plain = fc.summarize_funnel(self.ROWS, days=30, today="2026-12-24")
        assert s["windows"]["7"]["steps"] == plain["windows"]["7"]["steps"]
        assert s["days"] == plain["days"]

    def test_empty(self):
        s = fc.summarize_funnel([], days=7, today="2026-12-24")
        assert all(step["count"] == 0 and step["from_previous_pct"] is None for step in s["windows"]["30"]["steps"])
        assert len(s["days"]) == 7


class TestAdminEndpoint:
    def test_requires_a_signed_in_admin(self, api):
        resp = TestClient(api).get("/api/v1/admin/funnel")
        assert resp.status_code in (401, 403)

    def test_non_admin_is_refused(self, client, auth_headers):
        with patch("app.services.subscription_service.subscription_service._is_admin", new=AsyncMock(return_value=False)), \
             patch("app.api.admin.funnel.fetch_funnel_rows", new=AsyncMock(return_value=[])) as fetch:
            resp = client.get("/api/v1/admin/funnel", headers=auth_headers)
        assert resp.status_code == 403
        fetch.assert_not_awaited()

    def test_admin_gets_counts_and_conversion(self, api):
        api.dependency_overrides[require_admin] = lambda: {"sub": "admin"}
        with patch("app.api.admin.funnel.fetch_funnel_rows", new=AsyncMock(return_value=TestSummary.ROWS)) as fetch:
            resp = TestClient(api).get("/api/v1/admin/funnel?days=7")
        assert resp.status_code == 200
        data = resp.json()
        assert data["available"] is True
        assert data["events"] == EVENTS
        assert len(data["days"]) == 7
        assert set(data["windows"]) == {"7", "30"}
        # Thirty days are read even when seven are listed, for the 30-day total.
        fetch.assert_awaited_once_with(30)

    def test_table_missing_is_reported_not_raised(self, api):
        api.dependency_overrides[require_admin] = lambda: {"sub": "admin"}
        with patch("app.api.admin.funnel.fetch_funnel_rows", new=AsyncMock(return_value=None)):
            resp = TestClient(api).get("/api/v1/admin/funnel")
        assert resp.status_code == 200
        assert resp.json()["available"] is False

    async def test_read_fails_soft(self):
        with patch("app.services.funnel_counts.httpx.AsyncClient", _fake_client({}, _FakeResponse(404))):
            assert await fc.fetch_funnel_rows(30) is None
        captured = {}
        rows = [{"day": "2026-12-24", "event": "create_viewed", "count": 1}]
        with patch("app.services.funnel_counts.httpx.AsyncClient", _fake_client(captured, _FakeResponse(200, rows))):
            assert await fc.fetch_funnel_rows(7, today="2026-12-24") == rows
        assert captured["params"]["day"] == "gte.2026-12-18"
        assert captured["params"]["select"] == "day,event,count"
