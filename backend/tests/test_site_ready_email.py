"""
"Laman anda sudah siap" email (app.services.site_ready_email).

The create page says "you can leave, we will email you". These tests pin
that promise and its limits:

- the merchant left (no status poll after the job finished) -> one email;
- the page is still open (it polled after the job finished) -> no email;
- never for a visitor without an account;
- at most one email per job;
- a failing mail server, or anything else going wrong, never fails the job;
- the log line carries neither the address nor the business name;
- main.py records each status poll and calls the hook once, on success only.
"""
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from loguru import logger

from app.services import site_ready_email as sre

USER = "8b0e1f3a-1111-4222-8333-444455556666"
ADDRESS = "siti@example.com"
SHOP = "Kedai Mak Teh"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("SITE_READY_EMAIL_ENABLED", raising=False)
    sre.reset_state()
    yield
    sre.reset_state()


@pytest.fixture
def sender():
    with patch("app.services.email_service.email_service._send_email", new=AsyncMock(return_value=True)) as send:
        yield send


async def _notify(job="job-1", **kw):
    params = dict(job_id=job, user_id=USER, user_email=ADDRESS, business_name=SHOP, language="ms", wait_seconds=0)
    params.update(kw)
    return await sre.notify_site_ready(**params)


class TestWhoGetsTheEmail:
    async def test_left_the_page_gets_one_email(self, sender):
        sre.note_status_poll("job-1")                     # polled while it was building...
        done_at = sre._now() + 0.001                      # ...then the job finished
        assert await _notify(completed_at=done_at) == "sent"
        sender.assert_awaited_once()
        kwargs = sender.await_args.kwargs
        assert kwargs["to_email"] == ADDRESS
        assert SHOP in kwargs["subject"]
        assert "/my-projects" in kwargs["html_content"] and "/my-projects" in kwargs["text_content"]

    async def test_never_polled_at_all_gets_the_email(self, sender):
        assert await _notify() == "sent"
        sender.assert_awaited_once()

    async def test_still_watching_gets_no_email(self, sender):
        done_at = sre._now()
        sre.note_status_poll("job-1")                     # the page saw "completed"
        assert await _notify(completed_at=done_at) == "watching"
        sender.assert_not_awaited()

    async def test_a_poll_during_the_wait_counts_as_watching(self, sender):
        async def poll_soon():
            await asyncio.sleep(0.01)
            sre.note_status_poll("job-1")

        poller = asyncio.create_task(poll_soon())
        assert await _notify(wait_seconds=0.05) == "watching"
        await poller
        sender.assert_not_awaited()

    async def test_another_jobs_poll_does_not_count(self, sender):
        done_at = sre._now()
        sre.note_status_poll("job-2")
        assert await _notify(completed_at=done_at) == "sent"

    @pytest.mark.parametrize("user_id", ["anonymous", "demo-user", "guest", "", None, "u-1", "not-a-uuid"])
    async def test_no_account_no_email(self, sender, user_id):
        assert await _notify(user_id=user_id) == "anonymous"
        sender.assert_not_awaited()

    async def test_one_email_per_job(self, sender):
        assert await _notify() == "sent"
        assert await _notify() == "duplicate"
        assert await _notify() == "duplicate"
        sender.assert_awaited_once()
        assert await _notify(job="job-2") == "sent"
        assert sender.await_count == 2

    async def test_switch_off(self, sender, monkeypatch):
        monkeypatch.setenv("SITE_READY_EMAIL_ENABLED", "false")
        assert await _notify() == "disabled"
        assert sre.schedule_site_ready_email("job-1", USER, ADDRESS) is False
        sender.assert_not_awaited()


class TestAddress:
    async def test_looked_up_when_the_token_had_none(self, sender):
        with patch("app.services.site_ready_email._account_email", new=AsyncMock(return_value=ADDRESS)) as lookup:
            assert await _notify(user_email="") == "sent"
        lookup.assert_awaited_once_with(USER)
        assert sender.await_args.kwargs["to_email"] == ADDRESS

    async def test_no_address_anywhere(self, sender):
        with patch("app.services.site_ready_email._account_email", new=AsyncMock(return_value=None)):
            assert await _notify(user_email=None) == "no_email"
        sender.assert_not_awaited()


class TestNeverFailsTheJob:
    async def test_sender_returns_false(self):
        with patch("app.services.email_service.email_service._send_email", new=AsyncMock(return_value=False)):
            assert await _notify() == "failed"

    async def test_sender_raises(self):
        with patch("app.services.email_service.email_service._send_email",
                   new=AsyncMock(side_effect=RuntimeError("smtp down"))):
            assert await _notify() == "failed"

    async def test_lookup_raises(self):
        with patch("app.services.site_ready_email.httpx.AsyncClient", side_effect=RuntimeError("no network")):
            assert await _notify(user_email="") == "no_email"

    async def test_schedule_returns_at_once_and_swallows_everything(self, sender):
        with patch("app.services.site_ready_email.GRACE_SECONDS", 0), \
             patch("app.services.site_ready_email.notify_site_ready", new=AsyncMock(side_effect=RuntimeError("boom"))):
            assert sre.schedule_site_ready_email("job-1", USER, ADDRESS, SHOP, "ms") is True
            await asyncio.sleep(0.01)                     # the task's own failure stays in the task

    def test_schedule_without_a_running_loop_does_not_raise(self):
        assert sre.schedule_site_ready_email("job-1", USER, ADDRESS, SHOP, "ms") is False

    async def test_schedule_sends_in_the_background(self, sender):
        real = sre.notify_site_ready

        async def no_wait(**kw):
            return await real(**{**kw, "wait_seconds": 0})

        with patch("app.services.site_ready_email.notify_site_ready", new=no_wait):
            assert sre.schedule_site_ready_email("job-1", USER, ADDRESS, SHOP, "ms") is True
            sender.assert_not_awaited()                   # the job is not held up
            await asyncio.sleep(0.01)
        sender.assert_awaited_once()

    def test_note_status_poll_never_raises(self):
        sre.note_status_poll("")
        sre.note_status_poll(None)                        # type: ignore[arg-type]
        with patch.object(sre, "_MAX_TRACKED_JOBS", 10):
            for i in range(50):
                sre.note_status_poll(f"job-{i}")
            assert len(sre._last_poll) <= 10
            assert sre.polled_since("job-49", 0)


class TestPrivacy:
    async def test_log_has_no_address_and_no_shop_name(self, sender):
        messages = []
        sink = logger.add(lambda m: messages.append(str(m)), level="DEBUG")
        try:
            await _notify(job="aaaaaaaa-1111")
            done = sre._now()
            sre.note_status_poll("bbbbbbbb-2222")
            await _notify(job="bbbbbbbb-2222", completed_at=done)
            with patch("app.services.site_ready_email._account_email", new=AsyncMock(return_value=None)):
                await _notify(job="cccccccc-3333", user_email="")
        finally:
            logger.remove(sink)
        log = "\n".join(messages)
        assert "[site_ready]" in log
        assert ADDRESS not in log and "siti" not in log and SHOP not in log and USER not in log


class TestEmailText:
    def test_malay_by_default(self):
        subject, html, text = sre.build_site_ready_email(SHOP, "ms")
        assert subject == "Laman web Kedai Mak Teh sudah siap"
        assert "sudah siap dibina" in html and "Projek Saya" in html
        assert "Lihat laman web saya" in text
        for english in ("Your website", "My Projects", "ready"):
            assert english not in html

    def test_english_when_the_site_is_english(self):
        subject, html, text = sre.build_site_ready_email(SHOP, "en")
        assert subject == "Your website for Kedai Mak Teh is ready"
        assert "My Projects" in html and "See my website" in text
        assert "sudah siap" not in html

    def test_no_name(self):
        assert sre.build_site_ready_email("", "ms")[0] == "Laman web anda sudah siap"
        assert sre.build_site_ready_email(None, "en")[0] == "Your website is ready"

    def test_name_is_escaped_in_html(self):
        _, html, text = sre.build_site_ready_email('<script>alert(1)</script> & Co', "ms")
        assert "<script>" not in html and "&lt;script&gt;" in html
        assert "<script>alert(1)</script> & Co" in text

    def test_promises_no_speed(self):
        for lang in ("ms", "en"):
            blob = " ".join(sre.build_site_ready_email(SHOP, lang)).lower()
            assert "60 saat" not in blob and "60 seconds" not in blob and "saat" not in blob

    def test_link_goes_to_the_live_site_host(self):
        with patch.object(sre.settings, "FRONTEND_URL", "http://localhost:3000"):
            assert "https://www.binaapp.my/my-projects" in sre.build_site_ready_email(SHOP)[1]
        with patch.object(sre.settings, "FRONTEND_URL", "https://staging.binaapp.my/"):
            assert "https://staging.binaapp.my/my-projects" in sre.build_site_ready_email(SHOP)[1]


class TestWiredIntoMain:
    SRC = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text()

    def test_status_endpoint_records_the_poll(self):
        start = self.SRC.index('@app.get("/api/generate/status/{job_id}")')
        body = self.SRC[start:start + 1500]
        assert "note_status_poll(job_id)" in body

    def test_hook_is_called_once_and_only_on_success(self):
        assert self.SRC.count("schedule_site_ready_email(") == 1
        runner = self.SRC[self.SRC.index("async def run_generation_task("):]
        runner = runner[:runner.index("def _auth_required_response")]
        hook = runner.index("schedule_site_ready_email(")
        assert runner.index('"status": "completed"') < hook      # after the job is marked done
        assert hook < runner.index("TASK FAILED")                  # never from the failure branch

    def test_status_poll_through_the_real_endpoint(self, client):
        with patch("app.main.get_job_from_supabase", new=AsyncMock(return_value=None)):
            before = sre._now()
            assert client.get("/api/generate/status/job-xyz").status_code == 404
        assert sre.polled_since("job-xyz", before)
