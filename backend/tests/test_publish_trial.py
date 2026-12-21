"""
7-day publish trial for Free-plan users (app.services.publish_trial).

- an offered trial lets a Free user publish; the 7 days start at that publish;
- a running trial keeps the site served; an ended or lapsed one does not;
- add-ons are still refused during a trial (they would be useless after it);
- the email is in Bahasa Malaysia and links to the right page.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app.services import plan_features
from app.services import publish_trial as pt

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def offered(**kw):
    return {"user_id": "u", "trial_days": 7, "started_at": None, "ends_at": None,
            "offer_expires_at": _iso(NOW + timedelta(days=30)), **kw}


def started(days_ago: float):
    start = NOW - timedelta(days=days_ago)
    return offered(started_at=_iso(start), ends_at=_iso(start + timedelta(days=7)))


class TestTrialState:
    def test_no_row(self):
        assert pt.trial_state(None, NOW) == "none"
        assert pt.trial_allows_publish(None, NOW) is False

    def test_offered_may_publish(self):
        assert pt.trial_state(offered(), NOW) == "offered"
        assert pt.trial_allows_publish(offered(), NOW) is True

    def test_offer_lapses(self):
        row = offered(offer_expires_at=_iso(NOW - timedelta(minutes=1)))
        assert pt.trial_state(row, NOW) == "lapsed"
        assert pt.trial_allows_publish(row, NOW) is False

    def test_running_and_ended(self):
        assert pt.trial_state(started(3), NOW) == "active"
        assert pt.trial_allows_publish(started(6.9), NOW) is True
        assert pt.trial_state(started(7.01), NOW) == "ended"
        assert pt.trial_allows_publish(started(8), NOW) is False

    def test_started_trial_ignores_offer_expiry(self):
        row = started(2)
        row["offer_expires_at"] = _iso(NOW - timedelta(days=1))
        assert pt.trial_state(row, NOW) == "active"

    def test_summary_days_left(self):
        assert pt.trial_summary(started(2), NOW)["days_left"] == 5
        assert pt.trial_summary(None, NOW)["state"] == "none"


class TestPublishGate:
    @pytest.mark.asyncio
    async def test_paid_plan_does_not_read_trial(self):
        with patch.object(plan_features, "has_paid_publish_plan", AsyncMock(return_value=True)), \
             patch.object(pt, "has_active_publish_trial",
                          AsyncMock(side_effect=AssertionError("trial read for a paid user"))):
            assert await plan_features.can_publish_subdomain("u") is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("trial,expected", [(True, True), (False, False)])
    async def test_free_plan_follows_trial(self, trial, expected):
        with patch.object(plan_features, "has_paid_publish_plan", AsyncMock(return_value=False)), \
             patch.object(pt, "has_active_publish_trial", AsyncMock(return_value=trial)):
            assert await plan_features.can_publish_subdomain("u") is expected

    @pytest.mark.asyncio
    async def test_trial_lookup_error_fails_closed(self):
        with patch.object(pt, "get_publish_trial", AsyncMock(return_value=None)):
            assert await pt.has_active_publish_trial("u") is False

    @pytest.mark.asyncio
    async def test_addons_still_refused_during_trial(self):
        with patch.object(plan_features, "_is_admin_user", AsyncMock(return_value=False)), \
             patch.object(plan_features, "get_plan_features", AsyncMock(return_value={})), \
             patch.object(pt, "has_active_publish_trial", AsyncMock(return_value=True)):
            assert await plan_features.can_publish_subdomain("u") is True
            assert await plan_features.addon_requires_paid_plan("u", "website") is True


class TestStartClock:
    @pytest.mark.asyncio
    async def test_offered_trial_starts_on_publish(self):
        patched = []

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def patch(self, url, headers=None, params=None, json=None):
                patched.append((params, json))

        with patch.object(pt, "get_publish_trial", AsyncMock(return_value=offered())), \
             patch.object(pt.httpx, "AsyncClient", lambda **kw: FakeClient()):
            await pt.start_publish_trial_clock("u")
        assert len(patched) == 1
        params, body = patched[0]
        assert params["started_at"] == "is.null"
        start = datetime.fromisoformat(body["started_at"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(body["ends_at"].replace("Z", "+00:00"))
        assert end - start == timedelta(days=7)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("row", [None, started(1), started(9)])
    async def test_other_states_are_left_alone(self, row):
        with patch.object(pt, "get_publish_trial", AsyncMock(return_value=row)), \
             patch.object(pt.httpx, "AsyncClient",
                          side_effect=AssertionError("trial row written")):
            await pt.start_publish_trial_clock("u")

    @pytest.mark.asyncio
    async def test_never_raises(self):
        with patch.object(pt, "get_publish_trial", AsyncMock(side_effect=RuntimeError("db down"))):
            await pt.start_publish_trial_clock("u")


class TestEmail:
    def test_new_user_goes_to_create(self):
        subject, html, text = pt.build_trial_email("Norizan Abdullah", has_draft=False)
        assert "7 hari" in subject
        assert "Hai Norizan," in html and "Hai Norizan," in text
        assert "/create" in html and "RM5" in html

    def test_user_with_draft_goes_to_projects(self):
        _, html, text = pt.build_trial_email(None, has_draft=True)
        assert "/my-projects" in html and "/my-projects" in text
        assert "Hai," in text

    def test_name_is_escaped(self):
        _, html, _ = pt.build_trial_email("<script>", has_draft=False)
        assert "<script>" not in html


class TestReminderEmail:
    def test_two_days_left(self):
        ends = NOW + timedelta(days=2)
        subject, html, text = pt.build_trial_reminder_email(
            "Norizan Abdullah", ends, "https://norizan.binaapp.my", NOW)
        assert "dalam 2 hari" in subject
        assert "23 Dis 2026" in html and "23 Dis 2026" in text
        assert "norizan.binaapp.my" in html and "/dashboard/billing" in html
        assert "Hai Norizan," in text and "RM5" in text

    def test_last_day_says_tomorrow(self):
        subject, _, _ = pt.build_trial_reminder_email(None, NOW + timedelta(hours=10), None, NOW)
        assert "esok" in subject

    def test_date_is_malaysia_time(self):
        # 20:00 UTC on the 22nd is 04:00 on the 23rd in Malaysia.
        ends = datetime(2026, 12, 22, 20, 0, tzinfo=timezone.utc)
        _, html, _ = pt.build_trial_reminder_email(None, ends, None, NOW)
        assert "23 Dis 2026" in html


class FakeResp:
    def __init__(self, status, data):
        self.status_code, self._data, self.text = status, data, ""

    def json(self):
        return self._data


class ReminderClient:
    """Stands in for httpx.AsyncClient against Supabase REST."""

    def __init__(self, trials):
        self.trials, self.patched, self.queries = trials, [], []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None, params=None):
        self.queries.append((url, params))
        if url.endswith("/publish_trials"):
            return FakeResp(200, self.trials)
        if "/auth/v1/admin/users/" in url:
            return FakeResp(200, {"email": "merchant@example.com"})
        if url.endswith("/profiles"):
            return FakeResp(200, [{"full_name": "Aminah"}])
        if url.endswith("/websites"):
            return FakeResp(200, [{"subdomain": "aminah", "site_domain": None}])
        return FakeResp(404, None)

    async def patch(self, url, headers=None, params=None, json=None):
        self.patched.append((params, json))


class TestSendReminders:
    def _run(self, client, paid=False, sent=True, dry_run=False):
        from app.services import email_service as es_mod
        send = AsyncMock(return_value=sent)
        ctx = [
            patch.object(pt.httpx, "AsyncClient", lambda **kw: client),
            patch.object(plan_features, "has_paid_publish_plan", AsyncMock(return_value=paid)),
            patch.object(es_mod.email_service, "_send_email", send),
            patch.dict("os.environ", {"PUBLISH_TRIAL_REMINDER_DRY_RUN": "true" if dry_run else "false"}),
        ]
        return ctx, send

    async def _go(self, client, **kw):
        ctx, send = self._run(client, **kw)
        with ctx[0], ctx[1], ctx[2], ctx[3]:
            result = await pt.send_trial_ending_reminders(NOW)
        return result, send

    @pytest.mark.asyncio
    async def test_query_selects_started_unreminded_trials_ending_within_two_days(self):
        client = ReminderClient([])
        result, _ = await self._go(client)
        params = client.queries[0][1]
        assert params["started_at"] == "not.is.null"
        assert params["reminder_sent_at"] == "is.null"
        assert "ends_at.gt.2026-12-21T12:00:00Z" in params["and"]
        assert "ends_at.lte.2026-12-23T12:00:00Z" in params["and"]
        assert result["found"] == 0

    @pytest.mark.asyncio
    async def test_sends_once_and_marks(self):
        client = ReminderClient([started(5)])
        result, send = await self._go(client)
        assert result["sent"] == 1
        kwargs = send.await_args.kwargs
        assert kwargs["to_email"] == "merchant@example.com"
        assert "https://aminah.binaapp.my" in kwargs["html_content"]
        assert client.patched and "reminder_sent_at" in client.patched[0][1]

    @pytest.mark.asyncio
    async def test_failed_send_is_not_marked(self):
        client = ReminderClient([started(5)])
        result, _ = await self._go(client, sent=False)
        assert result["failed"] == 1 and not client.patched

    @pytest.mark.asyncio
    async def test_paid_user_skipped_and_marked(self):
        client = ReminderClient([started(5)])
        result, send = await self._go(client, paid=True)
        assert result["skipped_paid"] == 1
        send.assert_not_awaited()
        assert client.patched

    @pytest.mark.asyncio
    async def test_dry_run_sends_and_writes_nothing(self):
        client = ReminderClient([started(5)])
        result, send = await self._go(client, dry_run=True)
        assert result["dry_run"] is True and result["sent"] == 1
        send.assert_not_awaited()
        assert not client.patched
