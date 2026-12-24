"""The support inbox: no customer email is lost, and a mail outage is noticed.

Production logs (21-24 Dec 2026) show the poller failing with "The read
operation timed out", "socket error: EOF" and "Connection refused" from the
mail server. Reading the code showed the larger problem behind it: every
email was marked read the moment it was FETCHED, before anything was done
with it, so a timeout, a restart or an AI error after the fetch left a
customer's email read and unanswered, and nobody was told.

These tests run the real poller and scheduler against a fake IMAP server.
All people and addresses are made up.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from loguru import logger

from app.core import scheduler as sched_mod
from app.services import email_polling_service as eps
from app.services import ops_alerts

SEEN, STARRED = "\\Seen", "\\Flagged"
#: conftest replaces ops_alerts._deliver in every test; this is the real one.
REAL_DELIVER = ops_alerts._deliver
CUSTOMER = "Nurul Contoh <nurul.contoh@example.test>"
SUBJECT = "Laman saya tidak boleh dibuka sejak pagi"


# ---------------------------------------------------------------------------
# A fake IMAP server
# ---------------------------------------------------------------------------

class FakeInbox:
    """The mailbox as the server holds it: messages and their flags."""

    def __init__(self):
        self.messages = {}
        self.connect_errors = []   # raised, in order, by the next connections
        self.flag_errors = []      # raised, in order, by the next flag commands
        self.fetch_dies_after = None  # raise a timeout after yielding this many
        self.connections = 0
        self.timeouts = []
        self.criteria = []

    def add(self, uid, sender=CUSTOMER, subject=SUBJECT, text="Tolong bantu saya.", html=None, flags=()):
        self.messages[str(uid)] = SimpleNamespace(
            uid=str(uid), from_=sender, subject=subject, text=text, html=html,
            date=f"2026-12-24 10:{int(uid) % 60:02d}:00", flags=set(flags),
        )

    def flags(self, uid):
        return self.messages[str(uid)].flags

    def unread(self):
        return sorted(u for u, m in self.messages.items() if SEEN not in m.flags)

    def mailbox_class(self):
        inbox = self

        class FakeMailBox:
            def __init__(self, host, port, timeout=None):
                inbox.connections += 1
                inbox.timeouts.append(timeout)
                if inbox.connect_errors:
                    raise inbox.connect_errors.pop(0)
                self.folder = SimpleNamespace(set=lambda name: None, status=lambda name: {"MESSAGES": 0, "UNSEEN": 0})

            def login(self, user, password):
                return self

            def logout(self):
                return None

            def fetch(self, criteria="ALL", limit=None, reverse=False, mark_seen=True, **_):
                crit = str(criteria)
                inbox.criteria.append(crit)
                found = [
                    m for m in inbox.messages.values()
                    if not ("UNSEEN" in crit and SEEN in m.flags)
                    and not ("UNFLAGGED" in crit and STARRED in m.flags)
                ]
                found.sort(key=lambda m: int(m.uid), reverse=reverse)
                for n, m in enumerate(found[:limit]):
                    if inbox.fetch_dies_after is not None and n >= inbox.fetch_dies_after:
                        raise TimeoutError("The read operation timed out")
                    if mark_seen:  # what a real server does on BODY[] without PEEK
                        m.flags.add(SEEN)
                    yield SimpleNamespace(uid=m.uid, from_=m.from_, subject=m.subject, text=m.text,
                                          html=m.html, date=m.date, flags=tuple(m.flags))

            def flag(self, uid_list, flag_set, value):
                if inbox.flag_errors:
                    raise inbox.flag_errors.pop(0)
                for name in ([flag_set] if isinstance(flag_set, str) else flag_set):
                    (inbox.flags(uid_list).add if value else inbox.flags(uid_list).discard)(name)

        return FakeMailBox


class FakeAI:
    """Stands in for ai_email_support.process_incoming_email. Each call
    takes the next scripted result; the last one repeats."""

    REPLIED = {"success": True, "thread_id": "t-1", "ai_response_sent": True, "escalated": False}
    ESCALATED = {"success": True, "thread_id": "t-1", "ai_response_sent": True, "escalated": True}
    FAILED = {"success": False, "thread_id": None, "ai_response_sent": False, "escalated": False,
              "error": "AI service unavailable"}
    SILENT = {"success": True, "thread_id": "t-1", "ai_response_sent": False, "escalated": False}

    def __init__(self, *script):
        self.script = list(script) or [self.REPLIED]
        self.calls = []
        self.after_call = None

    async def process_incoming_email(self, **kwargs):
        self.calls.append(kwargs)
        result = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if self.after_call:
            self.after_call()
        if isinstance(result, Exception):
            raise result
        return dict(result)

    def replies_sent(self):
        return len(self.calls)


@pytest.fixture
def inbox(monkeypatch):
    box = FakeInbox()
    monkeypatch.setattr(eps, "MailBox", box.mailbox_class(), raising=False)
    monkeypatch.setattr(eps, "IMAP_TOOLS_AVAILABLE", True)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)  # no real waiting between reconnects
    return box


def _service(monkeypatch, ai):
    svc = eps.EmailPollingService()
    svc.enabled, svc.email, svc.password = True, "support@example.test", "not-a-real-password"
    svc.imap_server, svc.imap_port = "imap.example.test", 993
    svc._min_email_interval_seconds = 0
    monkeypatch.setattr(eps.ai_email_support, "process_incoming_email", ai.process_incoming_email)
    return svc


def _poll(svc):
    async def run():
        result = await svc.poll_inbox()
        await asyncio.sleep(0)  # let a background alert be handed over
        return result
    return asyncio.run(run())


# ---------------------------------------------------------------------------
# No email is lost
# ---------------------------------------------------------------------------

def test_an_answered_email_is_marked_read_and_answered_once(inbox, monkeypatch):
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)

    first = _poll(svc)
    _poll(svc)
    _poll(svc)

    assert first["success"] and first["emails_processed"] == 1 and first["emails_left_unread"] == 0
    assert SEEN in inbox.flags(101) and STARRED not in inbox.flags(101)
    assert len(ai.calls) == 1
    assert ai.calls[0]["sender_email"] == "nurul.contoh@example.test"


def test_an_email_the_ai_could_not_process_stays_unread_and_is_retried(inbox, monkeypatch):
    """The bug: it was already marked read by the fetch, so it was never
    looked at again."""
    ai = FakeAI(FakeAI.FAILED, FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)

    first = _poll(svc)
    assert inbox.unread() == ["101"], "a failed email must stay unread in the inbox"
    assert first["emails_left_unread"] == 1 and first["emails_processed"] == 0
    assert first["errors"] and first["errors"][0]["uid"] == "101"

    second = _poll(svc)
    assert second["emails_processed"] == 1
    assert SEEN in inbox.flags(101)
    assert len(ai.calls) == 2


def test_a_timeout_in_the_middle_of_the_fetch_marks_nothing_read(inbox, monkeypatch):
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    for uid in (101, 102, 103):
        inbox.add(uid)
    inbox.fetch_dies_after = 2  # two messages come through, then the socket times out

    failed = _poll(svc)
    assert failed["success"] is False and "timed out" in failed["error"]
    assert inbox.unread() == ["101", "102", "103"], "nothing may be marked read by a fetch that failed"
    assert ai.calls == []

    inbox.fetch_dies_after = None
    ok = _poll(svc)
    assert ok["success"] and ok["emails_processed"] == 3 and inbox.unread() == []
    assert len(ai.calls) == 3


def test_a_restart_after_the_fetch_loses_nothing(inbox, monkeypatch):
    """Fetched, then the process dies before anything is processed: a new
    process must still find the email unread."""
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)
    assert [m["uid"] for m in svc._fetch_unseen_emails_sync()] == ["101"]

    restarted = _service(monkeypatch, ai)
    assert _poll(restarted)["emails_processed"] == 1
    assert len(ai.calls) == 1 and SEEN in inbox.flags(101)


def test_when_the_inbox_cannot_be_marked_the_customer_is_not_answered_twice(inbox, monkeypatch):
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)
    inbox.flag_errors = [TimeoutError("The read operation timed out")]

    _poll(svc)
    assert inbox.unread() == ["101"]  # replied, but the mark did not reach the server

    second = _poll(svc)
    assert len(ai.calls) == 1, "the email is recognised and only the mark is retried"
    assert SEEN in inbox.flags(101) and second["errors"] == []
    _poll(svc)
    assert len(ai.calls) == 1


def test_an_escalated_email_stays_unread_and_starred_for_the_admin(inbox, monkeypatch):
    ai = FakeAI(FakeAI.ESCALATED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)

    first = _poll(svc)
    assert first["emails_escalated"] == 1
    assert SEEN not in inbox.flags(101) and STARRED in inbox.flags(101)
    assert "ESCALATED" in inbox.flags(101)

    _poll(svc)
    _poll(_service(monkeypatch, ai))  # and after a restart
    assert len(ai.calls) == 1, "a starred email is waiting for a person, not for the AI"
    assert SEEN not in inbox.flags(101)
    assert "UNFLAGGED" in inbox.criteria[-1] and "UNSEEN" in inbox.criteria[-1]


def test_an_email_nobody_answered_is_kept_for_a_person_and_the_operator_is_told(
        inbox, monkeypatch, _no_ops_alert_delivery):
    """The AI was unavailable or the reply could not be sent. This used to
    be marked read with no reply and no escalation."""
    ai = FakeAI(FakeAI.SILENT)
    svc = _service(monkeypatch, ai)
    inbox.add(101)

    result = _poll(svc)
    _poll(svc)

    assert result["emails_need_human"] == 1
    assert SEEN not in inbox.flags(101) and STARRED in inbox.flags(101)
    assert len(ai.calls) == 1
    kinds = [kind for kind, _, _ in _no_ops_alert_delivery]
    assert kinds == ["support_email_stuck"]
    text = _no_ops_alert_delivery[0][1]
    assert "UID 101" in text and "no reply was sent" in text
    assert "n***@example.test" in text
    assert "nurul.contoh" not in text and SUBJECT not in text and "Merchant:" not in text


def test_an_email_with_no_text_goes_to_a_person_instead_of_being_marked_read(
        inbox, monkeypatch, _no_ops_alert_delivery):
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    inbox.add(101, text="", html=None)  # a photo of a receipt, nothing typed

    _poll(svc)

    assert ai.calls == []
    assert SEEN not in inbox.flags(101) and STARRED in inbox.flags(101)
    assert [kind for kind, _, _ in _no_ops_alert_delivery] == ["support_email_stuck"]
    assert "no text" in _no_ops_alert_delivery[0][1]


def test_an_email_that_keeps_failing_is_handed_to_a_person_after_three_tries(
        inbox, monkeypatch, _no_ops_alert_delivery):
    ai = FakeAI(FakeAI.FAILED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)

    _poll(svc)
    _poll(svc)
    assert STARRED not in inbox.flags(101) and _no_ops_alert_delivery == []
    third = _poll(svc)
    _poll(svc)
    _poll(svc)

    assert len(ai.calls) == eps.MAX_EMAIL_ATTEMPTS == 3
    assert third["emails_need_human"] == 1
    assert SEEN not in inbox.flags(101) and STARRED in inbox.flags(101)
    assert [kind for kind, _, _ in _no_ops_alert_delivery] == ["support_email_stuck"]
    assert "failed 3 times" in _no_ops_alert_delivery[0][1]


def test_a_failure_after_the_reply_went_out_is_not_retried(inbox, monkeypatch, _no_ops_alert_delivery):
    """The reply was sent, then saving it failed. Trying again would answer
    the customer a second time."""
    ai = FakeAI({"success": False, "thread_id": "t-1", "ai_response_sent": True, "escalated": False,
                 "error": "database write failed"})
    svc = _service(monkeypatch, ai)
    inbox.add(101)

    _poll(svc)
    _poll(svc)

    assert len(ai.calls) == 1
    assert STARRED in inbox.flags(101)
    assert "a reply was sent" in _no_ops_alert_delivery[0][1]


def test_our_own_and_noreply_emails_are_marked_read_without_a_reply(inbox, monkeypatch):
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    inbox.add(101, sender="support@example.test")
    inbox.add(102, sender="Mailer <no-reply@example.test>")

    _poll(svc)

    assert ai.calls == [] and inbox.unread() == []


def test_a_slow_batch_leaves_the_rest_unread_for_the_next_poll(inbox, monkeypatch):
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    for uid in (101, 102, 103):
        inbox.add(uid)
    # The first email uses up the poll's time budget.
    ai.after_call = lambda: monkeypatch.setattr(eps, "POLL_SOFT_BUDGET_SECONDS", -1)

    slow = _poll(svc)
    assert slow["success"] and slow["emails_processed"] == 1 and slow["emails_left_unread"] == 2
    assert inbox.unread() == ["101", "102"]  # newest first: 103 was answered and marked

    ai.after_call = None
    monkeypatch.setattr(eps, "POLL_SOFT_BUDGET_SECONDS", 110)
    assert _poll(svc)["emails_processed"] == 2
    assert inbox.unread() == [] and len(ai.calls) == 3


# ---------------------------------------------------------------------------
# Timeouts and reconnecting
# ---------------------------------------------------------------------------

def test_a_dropped_connection_is_retried_inside_the_same_poll(inbox, monkeypatch):
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)
    inbox.connect_errors = [TimeoutError("The read operation timed out"), ConnectionRefusedError(111, "Connection refused")]

    result = _poll(svc)

    assert result["success"] and result["emails_processed"] == 1
    assert inbox.connections == 4  # 2 failed + 1 for the fetch, 1 to mark
    assert set(inbox.timeouts) == {eps.IMAP_TIMEOUT} and eps.IMAP_TIMEOUT == 30  # every socket has a timeout


def test_three_failed_connections_fail_the_poll_and_touch_nothing(inbox, monkeypatch):
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)
    inbox.connect_errors = [OSError("socket error: EOF")] * 3

    result = _poll(svc)

    assert result["success"] is False and "EOF" in result["error"]
    assert inbox.connections == eps.IMAP_CONNECT_ATTEMPTS == 3
    assert inbox.unread() == ["101"] and ai.calls == []
    assert _poll(svc)["emails_processed"] == 1  # the next poll picks it up


def test_marking_reconnects_too(inbox, monkeypatch):
    ai = FakeAI(FakeAI.REPLIED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)
    _poll_fetch = svc._fetch_unseen_emails_sync

    def fetch_then_break_the_server():
        emails = _poll_fetch()
        inbox.connect_errors = [OSError("socket error: EOF"), OSError("socket error: EOF")]
        return emails
    monkeypatch.setattr(svc, "_fetch_unseen_emails_sync", fetch_then_break_the_server)

    _poll(svc)

    assert SEEN in inbox.flags(101)


def test_poll_logs_carry_no_sender_address_or_subject(inbox, monkeypatch):
    ai = FakeAI(FakeAI.REPLIED, FakeAI.FAILED)
    svc = _service(monkeypatch, ai)
    inbox.add(101)
    inbox.add(102)
    lines = []
    sink = logger.add(lambda m: lines.append(m.record["message"]), level="DEBUG")
    try:
        _poll(svc)
    finally:
        logger.remove(sink)
    log = "\n".join(lines)

    assert "UID 101" in log and "n***@example.test" in log
    assert "nurul.contoh" not in log and "Nurul" not in log and SUBJECT not in log


# ---------------------------------------------------------------------------
# Backoff and the outage alert (the scheduler)
# ---------------------------------------------------------------------------

def test_backoff_grows_and_is_capped():
    wait = lambda n: sched_mod.poll_backoff_seconds(n, 120, jitter=1.0)  # noqa: E731
    assert [wait(n) for n in (0, 1, 2, 3, 4, 5, 9)] == [0, 0, 240, 480, 900, 900, 900]
    for _ in range(50):
        assert 216 <= sched_mod.poll_backoff_seconds(2, 120) <= 264  # +/-10% jitter


class _Poller:
    """Stands in for email_polling_service.poll_inbox."""

    def __init__(self, monkeypatch):
        self.outcomes, self.polls = [], 0
        monkeypatch.setattr(eps.email_polling_service, "poll_inbox", self.poll_inbox)

    async def poll_inbox(self):
        self.polls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if outcome == "ok":
            return {"success": True, "emails_processed": 0}
        if outcome == "hang":
            await asyncio.sleep(5)
        if outcome == "raise":
            raise OSError("command: LOGIN => socket error: EOF")
        return {"success": False, "error": "The read operation timed out"}


def _run_job(scheduler, times=1, wait_out_backoff=True):
    async def run():
        for _ in range(times):
            if wait_out_backoff:
                scheduler._backoff_until = 0.0  # as if the backoff time has passed
            await scheduler._poll_job()
        await asyncio.sleep(0)
    asyncio.run(run())


@pytest.fixture
def scheduler(monkeypatch):
    monkeypatch.setattr(sched_mod.settings, "EMAIL_POLLING_INTERVAL_SECONDS", 120)
    monkeypatch.delenv("SUPPORT_INBOX_ALERT_AFTER_FAILURES", raising=False)
    return sched_mod.EmailPollingScheduler()


def test_scheduled_polls_are_skipped_while_backing_off_and_resume_after(scheduler, monkeypatch):
    poller = _Poller(monkeypatch)
    poller.outcomes = ["fail", "fail"]

    _run_job(scheduler, wait_out_backoff=False)
    assert scheduler.get_status()["backoff_seconds_remaining"] == 0  # one failure: the next scheduled poll goes ahead
    _run_job(scheduler, wait_out_backoff=False)
    assert poller.polls == 2 and scheduler._consecutive_failures == 2
    assert 200 <= scheduler.get_status()["backoff_seconds_remaining"] <= 265

    _run_job(scheduler, times=3, wait_out_backoff=False)
    assert poller.polls == 2, "no connection is attempted during the backoff"

    _run_job(scheduler)  # backoff over; this poll works
    assert poller.polls == 3 and scheduler._consecutive_failures == 0
    assert scheduler.get_status()["backoff_seconds_remaining"] == 0


def test_the_operator_is_alerted_once_after_repeated_failures_and_told_when_it_recovers(
        scheduler, monkeypatch, _no_ops_alert_delivery):
    poller = _Poller(monkeypatch)
    poller.outcomes = ["fail", "raise", "fail"]

    _run_job(scheduler, times=3)
    assert _no_ops_alert_delivery == [], "three failures in a row are not yet an outage"

    poller.outcomes = ["fail", "fail", "raise", "fail"]
    _run_job(scheduler, times=4)
    kinds = [kind for kind, _, _ in _no_ops_alert_delivery]
    assert kinds == ["support_inbox_down"], "one alert for one outage, not one per failed poll"
    text = _no_ops_alert_delivery[0][1]
    assert "4 polls in a row failed" in text and "The read operation timed out" in text
    assert "Merchant:" not in text and "Website:" not in text
    assert scheduler.get_status()["outage_alert_sent"] is True

    _run_job(scheduler)  # works again
    kinds = [kind for kind, _, _ in _no_ops_alert_delivery]
    assert kinds == ["support_inbox_down", "support_inbox_recovered"]
    assert "after 7 failed polls" in _no_ops_alert_delivery[1][1]
    assert scheduler._consecutive_failures == 0 and scheduler.get_status()["outage_alert_sent"] is False

    poller.outcomes = ["fail"]
    _run_job(scheduler, times=2)  # one blip later: no alert, no "recovered"
    assert len(_no_ops_alert_delivery) == 2


def test_a_long_outage_is_repeated_after_six_hours_not_before(scheduler, monkeypatch, _no_ops_alert_delivery):
    poller = _Poller(monkeypatch)
    poller.outcomes = ["fail"] * 6
    _run_job(scheduler, times=5)
    assert len(_no_ops_alert_delivery) == 1

    scheduler._outage_alerted_at -= sched_mod.INBOX_ALERT_REPEAT_SECONDS + 1
    _run_job(scheduler)
    assert [kind for kind, _, _ in _no_ops_alert_delivery] == ["support_inbox_down"] * 2


def test_a_poll_that_hangs_counts_as_a_failure(scheduler, monkeypatch):
    poller = _Poller(monkeypatch)
    poller.outcomes = ["hang"]
    monkeypatch.setattr(sched_mod, "POLL_TIMEOUT_SECONDS", 0.05)

    _run_job(scheduler)

    assert scheduler._consecutive_failures == 1
    assert eps.email_polling_service.is_running is False


def test_the_alert_threshold_can_be_set_from_the_environment(scheduler, monkeypatch, _no_ops_alert_delivery):
    monkeypatch.setenv("SUPPORT_INBOX_ALERT_AFTER_FAILURES", "2")
    poller = _Poller(monkeypatch)
    poller.outcomes = ["fail", "fail"]

    _run_job(scheduler, times=2)

    assert [kind for kind, _, _ in _no_ops_alert_delivery] == ["support_inbox_down"]
    monkeypatch.setenv("SUPPORT_INBOX_ALERT_AFTER_FAILURES", "not a number")
    assert sched_mod.inbox_alert_after_failures() == 4


def test_a_manual_poll_ignores_the_backoff_and_a_working_one_ends_it(scheduler, monkeypatch):
    poller = _Poller(monkeypatch)
    poller.outcomes = ["fail", "fail", "fail"]
    _run_job(scheduler, times=3)
    assert scheduler.get_status()["backoff_seconds_remaining"] > 0

    result = asyncio.run(scheduler.trigger_now())

    assert result["success"] and poller.polls == 4
    assert scheduler._consecutive_failures == 0 and scheduler.get_status()["backoff_seconds_remaining"] == 0


def test_inbox_alerts_do_not_pretend_to_be_about_a_merchant():
    text = ops_alerts.format_alert("support_inbox_down", reason="4 polls in a row failed", details={"What to do": "Check the mailbox"})
    assert text.splitlines()[0].startswith("BinaApp") and "Support inbox cannot be read" in text
    assert "Merchant:" not in text and "Website:" not in text
    assert "Reason: 4 polls in a row failed" in text and "What to do: Check the mailbox" in text
    merchant = ops_alerts.format_alert("gate_failed", business_name="Kedai Contoh", reason="x")
    assert "Merchant: Kedai Contoh" in merchant  # build alerts are unchanged


# ---------------------------------------------------------------------------
# The alert must reach someone (Telegram is not set up in production today)
# ---------------------------------------------------------------------------

def _deliver(monkeypatch, kind, telegram_ok, admin="owner@example.test"):
    """Run ops_alerts' real delivery with the outside world faked."""
    from app.core.config import settings
    from app.services.email_service import email_service

    emails = []

    async def fake_telegram(text, client=None):
        return telegram_ok

    async def fake_send_email(**kwargs):
        emails.append(kwargs)
        return True

    monkeypatch.setattr(ops_alerts, "_record_event", lambda row: None)
    monkeypatch.setattr(ops_alerts, "send_telegram", fake_telegram)
    monkeypatch.setattr(email_service, "_send_email", fake_send_email)
    monkeypatch.setattr(settings, "ADMIN_EMAIL", admin)
    monkeypatch.setattr(settings, "SUPPORT_EMAIL", "support@example.test")
    text = ops_alerts.format_alert(kind, reason="4 polls in a row failed over about 14 minutes")
    asyncio.run(REAL_DELIVER(kind, text, {"kind": kind}))
    return emails, text


def test_without_telegram_an_inbox_alert_is_emailed_to_the_admin(monkeypatch):
    emails, text = _deliver(monkeypatch, "support_inbox_down", telegram_ok=False)

    assert len(emails) == 1
    assert emails[0]["to_email"] == "owner@example.test"
    assert emails[0]["subject"] == "[BinaApp alert] Support inbox cannot be read: customer emails are waiting"
    assert emails[0]["text_content"] == text and "4 polls in a row failed" in emails[0]["html_content"]


def test_with_telegram_working_no_email_is_sent(monkeypatch):
    emails, _ = _deliver(monkeypatch, "support_inbox_down", telegram_ok=True)
    assert emails == []


def test_build_alerts_are_not_emailed(monkeypatch):
    emails, _ = _deliver(monkeypatch, "gate_failed", telegram_ok=False)
    assert emails == []  # unchanged: Telegram or the log only


def test_an_alert_is_never_emailed_into_the_support_inbox_itself(monkeypatch):
    emails, _ = _deliver(monkeypatch, "support_email_stuck", telegram_ok=False, admin="Support@Example.test")
    assert emails == []  # the poller would try to answer it
