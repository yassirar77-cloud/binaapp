"""
Tests for subscription_service.py — tier limits, pricing, billing period, invoice generation.
"""

import pytest
from unittest.mock import patch, AsyncMock, MagicMock


class TestTierConfiguration:
    def test_tier_prices_defined(self):
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        assert service.TIER_PRICES["free"] == 0.00
        assert service.TIER_PRICES["starter"] == 5.00
        assert service.TIER_PRICES["basic"] == 29.00
        assert service.TIER_PRICES["pro"] == 49.00

    def test_addon_prices_defined(self):
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        assert "ai_image" in service.ADDON_PRICES
        assert "website" in service.ADDON_PRICES
        assert all(p > 0 for p in service.ADDON_PRICES.values())

    def test_starter_tier_limits(self):
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        starter = service.TIER_LIMITS["starter"]
        assert starter["websites_limit"] == 1
        assert starter["menu_items_limit"] == 20
        assert starter["riders_limit"] == 0

    def test_basic_tier_has_more_than_starter(self):
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        starter = service.TIER_LIMITS["starter"]
        basic = service.TIER_LIMITS["basic"]
        assert basic["websites_limit"] > starter["websites_limit"]
        assert basic["delivery_zones_limit"] > starter["delivery_zones_limit"]

    def test_pro_tier_unlimited_websites(self):
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        pro = service.TIER_LIMITS["pro"]
        assert pro["websites_limit"] is None  # Unlimited

    def test_pro_tier_has_riders(self):
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        pro = service.TIER_LIMITS["pro"]
        assert pro["riders_limit"] == 10


class TestBillingPeriod:
    def test_current_billing_period_format(self):
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        period = service.get_current_billing_period()
        # Should match YYYY-MM format
        assert len(period) == 7
        assert period[4] == "-"
        year, month = period.split("-")
        assert 2020 <= int(year) <= 2100
        assert 1 <= int(month) <= 12


class TestInvoiceGeneration:
    @pytest.mark.asyncio
    async def test_fallback_invoice_format(self):
        """When RPC is unavailable, fallback generates INV-YYYYMMDD-XXXX."""
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        # Mock httpx to simulate RPC failure
        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=False)
            mock_client.post = AsyncMock(return_value=MagicMock(status_code=500))
            mock_client_cls.return_value = mock_client

            invoice = await service.generate_invoice_number()

        assert invoice.startswith("INV-")
        parts = invoice.split("-")
        assert len(parts) == 3
        assert len(parts[1]) == 8  # YYYYMMDD
        assert len(parts[2]) == 4  # XXXX

    @pytest.mark.asyncio
    async def test_rpc_invoice_when_available(self):
        """When RPC succeeds, use the DB-generated invoice number."""
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        with patch("httpx.AsyncClient") as mock_client_cls:
            mock_resp = MagicMock(status_code=200)
            mock_resp.json.return_value = "INV-20260309-0001"

            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=False)
            mock_client.post = AsyncMock(return_value=mock_resp)
            mock_client_cls.return_value = mock_client

            invoice = await service.generate_invoice_number()

        assert invoice == "INV-20260309-0001"


class TestStarterIsNotBelowFree:
    """A merchant who pays RM5 (Starter) must never get a smaller AI
    allowance than one who pays nothing. Live test, 24 Dec 2026: the plans
    table said Free = 3 heroes + 10 images a month, Starter = 1 + 5."""

    #: What the Free plan is sold with (migration 025, Terms of Service).
    FREE_AI_HEROES = 3
    FREE_AI_IMAGES = 10

    def test_enforced_starter_allowance_is_at_least_free(self):
        from app.services.subscription_service import SubscriptionService

        starter = SubscriptionService.TIER_LIMITS["starter"]
        assert starter["ai_hero_limit"] >= self.FREE_AI_HEROES
        assert starter["ai_images_limit"] >= self.FREE_AI_IMAGES

    @pytest.mark.asyncio
    async def test_free_and_starter_subscribers_get_the_same_enforced_allowance(self):
        from app.services.subscription_service import SubscriptionService

        service = SubscriptionService()
        got = {}
        for tier in ("free", "starter"):
            with patch.object(service, "get_user_subscription", AsyncMock(return_value={"tier": tier})):
                got[tier] = await service.get_user_limits("user-1")
        assert got["starter"]["ai_hero_limit"] >= got["free"]["ai_hero_limit"] >= self.FREE_AI_HEROES
        assert got["starter"]["ai_images_limit"] >= got["free"]["ai_images_limit"] >= self.FREE_AI_IMAGES

    def test_terms_of_service_starter_row_matches_the_enforced_allowance(self):
        from pathlib import Path

        from app.services.subscription_service import SubscriptionService

        starter = SubscriptionService.TIER_LIMITS["starter"]
        legal = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "legal"
        wording = {
            "terms-content-bm.ts": ("{n} imej AI hero / bulan", "{n} imej AI menu / bulan"),
            "terms-content-en.ts": ("{n} AI hero images / month", "{n} AI menu images / month"),
        }
        for name, (hero, images) in wording.items():
            text = (legal / name).read_text(encoding="utf-8")
            block = text.split("tier: 'Starter'", 1)[1].split("tier: 'Basic'", 1)[0]
            assert f"'{hero.format(n=starter['ai_hero_limit'])}'" in block, name
            assert f"'{images.format(n=starter['ai_images_limit'])}'" in block, name


class TestMigration077:
    """The prepared (not applied) migration: only the starter row moves, only
    upward, and a second run changes nothing. Run here on SQLite with
    GREATEST and NOW supplied, since the statement is otherwise plain SQL."""

    COLUMNS = "plan_name, price, websites_limit, ai_hero_limit, ai_images_limit"

    def _db(self, rows):
        import sqlite3

        conn = sqlite3.connect(":memory:", isolation_level=None)
        conn.execute("ATTACH DATABASE ':memory:' AS public")
        conn.create_function("GREATEST", 2, max)
        conn.create_function("NOW", 0, lambda: "now")
        conn.execute(
            "CREATE TABLE public.subscription_plans (plan_name TEXT PRIMARY KEY, price REAL, websites_limit INTEGER, "
            "ai_hero_limit INTEGER, ai_images_limit INTEGER, updated_at TEXT)"
        )
        conn.executemany(f"INSERT INTO public.subscription_plans ({self.COLUMNS}) VALUES (?, ?, ?, ?, ?)", rows)
        return conn

    def _sql(self):
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "migrations" / "077_starter_ai_limits_match_free.sql"
        return path.read_text(encoding="utf-8")

    def _rows(self, conn):
        return conn.execute(f"SELECT {self.COLUMNS} FROM public.subscription_plans ORDER BY price, plan_name").fetchall()

    PRODUCTION = [
        ("free", 0.0, 1, 3, 10),
        ("starter", 5.0, 1, 1, 5),
        ("basic", 29.0, 5, 10, 30),
        ("pro", 49.0, None, None, None),
    ]

    def test_raises_only_the_starter_row_and_is_idempotent(self):
        conn = self._db(self.PRODUCTION)
        conn.executescript(self._sql())
        expected = [
            ("free", 0.0, 1, 3, 10),
            ("starter", 5.0, 1, 3, 10),
            ("basic", 29.0, 5, 10, 30),
            ("pro", 49.0, None, None, None),
        ]
        assert self._rows(conn) == expected
        stamped = conn.execute("SELECT plan_name FROM public.subscription_plans WHERE updated_at IS NOT NULL").fetchall()
        assert stamped == [("starter",)]
        conn.execute("UPDATE public.subscription_plans SET updated_at = NULL")
        conn.executescript(self._sql())
        assert self._rows(conn) == expected
        assert conn.execute("SELECT COUNT(*) FROM public.subscription_plans WHERE updated_at IS NOT NULL").fetchone() == (0,)

    def test_never_lowers_a_starter_plan_that_is_already_higher_or_unlimited(self):
        conn = self._db([("free", 0.0, 1, 3, 10), ("starter", 5.0, 1, 8, None)])
        conn.executescript(self._sql())
        assert self._rows(conn) == [("free", 0.0, 1, 3, 10), ("starter", 5.0, 1, 8, None)]

    def test_touches_nothing_but_the_two_ai_columns_of_starter(self):
        sql = "\n".join(line for line in self._sql().splitlines() if not line.strip().startswith("--"))
        assert sql.count("UPDATE ") == 1 and "DELETE" not in sql.upper() and "INSERT" not in sql.upper()
        assert "s.plan_name = 'starter'" in sql and "f.plan_name = 'free'" in sql
        for column in ("price", "websites_limit", "menu_items_limit", "features", "is_active"):
            assert column not in sql
