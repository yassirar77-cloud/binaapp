"""The plan / usage / lock lookups on the hot paths: one shared connection,
no row read twice, and no website HTML downloaded to count websites.

Production, 25 Dec 2026: GET /subscription/usage 0.5-1.5 s (ten round trips
one after another, each on a new TLS connection), GET /me up to 8.9 s (every
website row, HTML included, read to produce a number)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.core import http_pool
from app.services.subscription_service import subscription_service
from app.services.supabase_client import supabase_service

USER = "11111111-1111-1111-1111-111111111111"


class _Response:
    def __init__(self, payload, status_code=200, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}
        self.text = ""

    def json(self):
        return self._payload


class _Client:
    """Stands in for the shared client: answers by table, records calls."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, headers=None, params=None):
        table = url.rsplit("/", 1)[1]
        self.calls.append((table, dict(params or {}), dict(headers or {})))
        return self.answers.get(table, _Response([]))


class TestSharedClient:
    def test_same_client_is_handed_out_again(self):
        async def run():
            async with http_pool.pooled_client() as first:
                pass
            async with http_pool.pooled_client() as second:
                pass
            assert first is second
            assert not first.is_closed, "leaving the block must not close the shared client"
            assert first.timeout.connect == 5.0 and first.timeout.read == 5.0
            await http_pool.aclose_pool()
            assert first.is_closed

        asyncio.run(run())

    def test_a_new_event_loop_gets_a_new_client(self):
        async def grab():
            async with http_pool.pooled_client() as client:
                return client

        first = asyncio.run(grab())
        second = asyncio.run(grab())
        assert first is not second


class TestUsageReadsEachThingOnce:
    @pytest.mark.asyncio
    async def test_actual_counts_read_websites_once_then_three_counts(self):
        client = _Client({
            "websites": _Response([{"id": "w1"}, {"id": "w2"}], headers={"content-range": "0-1/2"}),
            "menu_items": _Response([], headers={"content-range": "0-6/7"}),
            "delivery_zones": _Response([], headers={"content-range": "*/0"}),
            "riders": _Response([], headers={"content-range": "0-2/3"}),
        })
        with patch("app.services.subscription_service.pooled_client", lambda: client):
            counts = await subscription_service.get_actual_resource_counts(USER)

        assert counts == {
            "websites_count": 2, "menu_items_count": 7,
            "delivery_zones_count": 0, "riders_count": 3,
        }
        tables = [c[0] for c in client.calls]
        assert tables.count("websites") == 1
        assert sorted(tables[1:]) == ["delivery_zones", "menu_items", "riders"]
        for table, params, _ in client.calls[1:]:
            assert params["website_id"] == "in.(w1,w2)"

    @pytest.mark.asyncio
    async def test_one_failed_count_does_not_lose_the_others(self):
        class _OneFails(_Client):
            async def get(self, url, headers=None, params=None):
                if url.endswith("/riders"):
                    raise RuntimeError("timeout")
                return await super().get(url, headers=headers, params=params)

        client = _OneFails({
            "websites": _Response([{"id": "w1"}], headers={"content-range": "0-0/1"}),
            "menu_items": _Response([], headers={"content-range": "0-3/4"}),
        })
        with patch("app.services.subscription_service.pooled_client", lambda: client):
            counts = await subscription_service.get_actual_resource_counts(USER)
        assert counts["websites_count"] == 1
        assert counts["menu_items_count"] == 4
        assert counts["riders_count"] == 0

    @pytest.mark.asyncio
    async def test_usage_with_limits_reads_the_subscription_row_once(self):
        svc = subscription_service
        row = {"tier": "pro", "status": "active", "end_date": None}
        read = AsyncMock(return_value=row)
        with (
            patch.object(svc, "get_user_subscription", read),
            patch.object(svc, "get_or_create_usage_tracking", AsyncMock(return_value={"riders_count": 2})),
            patch.object(svc, "get_available_addon_credits", AsyncMock(return_value={})),
            patch.object(svc, "get_website_slot_purchases",
                         AsyncMock(return_value={"purchased": 0, "available": 0, "rows": []})),
        ):
            data = await svc.get_usage_with_limits(USER)
        assert read.await_count == 1
        assert data["plan"]["name"] == "pro"
        assert data["usage"]["riders"] == {
            "used": 2, "limit": 10, "percentage": 20, "unlimited": False, "addon_credits": 0,
        }
        assert data["usage"]["websites"]["unlimited"] is True

    @pytest.mark.asyncio
    async def test_check_limit_reads_the_subscription_row_once(self):
        svc = subscription_service
        read = AsyncMock(return_value=None)  # no subscription: starter limits
        with (
            patch.object(svc, "_is_admin", AsyncMock(return_value=False)),
            patch.object(svc, "get_user_subscription", read),
            patch.object(svc, "get_or_create_usage_tracking", AsyncMock(return_value={"menu_items_count": 20})),
        ):
            result = await svc.check_limit(USER, "add_menu_item")
        assert read.await_count == 1
        assert result["allowed"] is False and result["limit"] == 20

    @pytest.mark.asyncio
    async def test_no_subscription_is_not_mistaken_for_not_read(self):
        """None is a real answer ("has no subscription") and must not trigger
        a second read inside get_user_limits / get_subscription_status."""
        svc = subscription_service
        read = AsyncMock(side_effect=AssertionError("subscription read again"))
        with patch.object(svc, "get_user_subscription", read):
            limits = await svc.get_user_limits(USER, subscription=None)
            status = await svc.get_subscription_status(USER, subscription=None)
        assert limits == svc.TIER_LIMITS["starter"]
        assert status["plan_name"] == "starter" and status["is_expired"] is False

    @pytest.mark.asyncio
    async def test_expired_subscription_still_blocks(self):
        svc = subscription_service
        row = {"tier": "pro", "status": "active", "end_date": "2020-01-01T00:00:00+00:00"}
        with (
            patch.object(svc, "_is_admin", AsyncMock(return_value=False)),
            patch.object(svc, "get_user_subscription", AsyncMock(return_value=row)),
            patch.object(svc, "get_or_create_usage_tracking", AsyncMock(return_value={})),
        ):
            result = await svc.check_limit(USER, "create_website")
        assert result["allowed"] is False and result["requires_renewal"] is True


class TestWebsiteCountWithoutTheRows:
    @pytest.mark.asyncio
    async def test_count_comes_from_the_header_and_asks_for_no_html(self):
        client = _Client({"websites": _Response([{"id": "w1"}], status_code=206,
                                                headers={"content-range": "0-0/292"})})
        with patch.object(supabase_service, "_client", lambda: client):
            assert await supabase_service.count_user_websites(USER) == 292
        (_, params, headers), = client.calls
        assert params == {"user_id": f"eq.{USER}", "select": "id", "limit": "1"}
        assert headers["Prefer"] == "count=exact"

    @pytest.mark.asyncio
    async def test_without_a_count_header_the_ids_are_counted(self):
        client = _Client({"websites": _Response([{"id": "w1"}])})
        ids = AsyncMock(return_value=[{"id": "a"}, {"id": "b"}, {"id": "c"}])
        with patch.object(supabase_service, "_client", lambda: client), \
             patch.object(supabase_service, "get_user_websites", ids):
            assert await supabase_service.count_user_websites(USER) == 3
        ids.assert_awaited_once_with(USER, columns="id")

    @pytest.mark.asyncio
    async def test_me_does_not_read_website_rows(self):
        from app.api.v1.endpoints import auth

        user = type("U", (), {"email": "a@example.com", "user_metadata": {"full_name": "A"}})()
        rows = AsyncMock(side_effect=AssertionError("website rows read for a count"))
        with (
            patch.object(auth.supabase_service, "get_user", AsyncMock(return_value=user)),
            patch.object(auth.supabase_service, "get_user_subscription", AsyncMock(return_value={"tier": "pro"})),
            patch.object(auth.supabase_service, "count_user_websites", AsyncMock(return_value=292)),
            patch.object(auth.supabase_service, "is_email_verified", AsyncMock(return_value=True)),
            patch.object(auth.supabase_service, "get_user_websites", rows),
        ):
            data = await auth.get_current_user_info(current_user={"sub": USER})
        assert data == {
            "id": USER, "email": "a@example.com", "full_name": "A",
            "subscription_tier": "pro", "websites_count": 292, "email_verified": True,
        }


class TestServingLookupsUseTheSharedClient:
    """The page-view path: lock check and plan gate must not open a
    connection of their own per call."""

    @pytest.mark.asyncio
    async def test_lock_and_plan_lookups_go_through_the_pool(self):
        from app.services import plan_features, publish_trial, website_lock_checker as lock

        client = _Client({
            "website_lock_status": _Response([]),
            "subscriptions": _Response([{"status": "active", "tier": "pro",
                                         "subscription_plans": {"plan_name": "pro",
                                                                "features": {"can_publish_subdomain": True}}}]),
            "users": _Response([{"role": "user"}]),
        })
        boom = AssertionError("a per-call httpx.AsyncClient was opened")
        with (
            patch.object(lock, "pooled_client", lambda: client),
            patch.object(plan_features, "pooled_client", lambda: client),
            patch.object(publish_trial, "pooled_client", lambda: client),
            patch("httpx.AsyncClient", side_effect=boom),
        ):
            locked, allowed = await asyncio.gather(
                lock.is_website_locked("site-1", owner_id=USER),
                plan_features.can_publish_subdomain(USER),
            )
        assert locked is False
        assert allowed is True
        assert {c[0] for c in client.calls} == {"website_lock_status", "subscriptions", "users"}
