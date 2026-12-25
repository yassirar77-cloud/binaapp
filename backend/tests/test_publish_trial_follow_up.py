"""
The "we fixed it" follow-up for people who signed up and built nothing.

17-20 Dec 2026: seventeen people signed up, all confirmed their email, and
none started a build. On 22 Dec each was offered the 7-day publish trial by
email; none used it. The create page they were sent to was seven sections
long with a Generate button that stayed grey without a word of why; it was
rebuilt on 24 Dec. The owner asked to tell them it is fixed and that their
free site still stands. The admin tool could only send the first offer,
and refused anyone it had already emailed.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app.api.admin import publish_trial as admin
from app.services import publish_trial as pt

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def offer(emailed_days_ago=3.0, **kw):
    row = {"user_id": "u1", "trial_days": 7, "started_at": None, "ends_at": None,
           "offer_expires_at": _iso(NOW + timedelta(days=27)),
           "emailed_at": None if emailed_days_ago is None else _iso(NOW - timedelta(days=emailed_days_ago))}
    row.update(kw)
    return row


def running():
    start = NOW - timedelta(days=1)
    return offer(started_at=_iso(start), ends_at=_iso(start + timedelta(days=7)))


def ended():
    start = NOW - timedelta(days=9)
    return offer(started_at=_iso(start), ends_at=_iso(start + timedelta(days=7)))


# --- who may get it ---------------------------------------------------------------

def test_an_unused_offer_emailed_days_ago_may_get_the_follow_up():
    assert pt.follow_up_allowed(offer(3), NOW) is True


def test_not_again_right_after_an_email():
    assert pt.follow_up_allowed(offer(0.5), NOW) is False
    assert pt.follow_up_allowed(offer(1.9), NOW) is False
    assert pt.follow_up_allowed(offer(2), NOW) is True


def test_an_offer_never_emailed_may_get_it():
    assert pt.follow_up_allowed(offer(None), NOW) is True


def test_a_lapsed_offer_may_get_it_and_is_renewed_by_the_send():
    assert pt.follow_up_allowed(offer(40, offer_expires_at=_iso(NOW - timedelta(days=1))), NOW) is True


@pytest.mark.parametrize("row", [None, running(), ended()])
def test_no_offer_or_a_trial_already_used_is_left_alone(row):
    assert pt.follow_up_allowed(row, NOW) is False


# --- what it says -------------------------------------------------------------------

def test_the_email_says_sorry_fixed_and_free():
    subject, html, text = pt.build_fixed_email("Norizan Abdullah", False, 7, NOW + timedelta(days=30))
    assert "Maaf" in subject and "sudah baiki" in subject
    for body in (html, text):
        assert "Hai Norizan," in body
        assert "masalah teknikal" in body
        assert "Kami sudah baiki" in body
        assert "satu laman web percuma" in body
        assert "7 hari tanpa bayaran" in body
        assert "/create" in body
        assert "RM5/bulan" in body
        assert "sah hingga 24 Jan 2027" in body  # 30 days after 25 Dec, Malaysia time


def test_the_days_and_the_date_are_the_offer_s_own():
    _, html, text = pt.build_fixed_email(None, False, 30, datetime(2027, 2, 1, 3, 0, tzinfo=timezone.utc))
    assert "30 hari tanpa bayaran" in html and "30 hari bermula" in text
    assert "7 hari" not in html and "7 hari" not in text
    assert "sah hingga 1 Feb 2027" in html
    assert "Hai," in text


def test_no_date_is_printed_when_there_is_none():
    _, html, text = pt.build_fixed_email("Ali", False)
    assert "sah hingga" not in html and "sah hingga" not in text
    assert "7 hari tanpa bayaran" in html


def test_someone_with_a_draft_is_sent_to_their_projects():
    _, html, text = pt.build_fixed_email("Ali", True, 7, NOW)
    assert "/my-projects" in html and "/my-projects" in text and "/create" not in html
    assert "Draf laman web anda masih ada" in text


def test_it_makes_no_promise_the_product_does_not_keep():
    _, html, text = pt.build_fixed_email("Ali", False, 7, NOW)
    for body in (html.lower(), text.lower()):
        assert "saat" not in body and "minit" not in body  # no build time
        assert "delivery" not in body and "penghantaran" not in body
        assert "selamanya" not in body


def test_the_name_is_escaped():
    _, html, _ = pt.build_fixed_email("<script>alert(1)</script>", False, 7, NOW)
    assert "<script>" not in html


# --- the admin send -------------------------------------------------------------------

class _Resp:
    def __init__(self, data):
        self.status_code = 200
        self._data = data

    def json(self):
        return self._data


class _Client:
    """Stands in for httpx.AsyncClient in the admin module: profiles and sites."""

    def __init__(self, sites):
        self._sites = sites

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kwargs):
        if url.endswith("/profiles"):
            return _Resp([{"id": "u1", "full_name": "Norizan Abdullah"}])
        if url.endswith("/websites"):
            return _Resp(self._sites)
        raise AssertionError(f"unexpected read: {url}")


def _send(row, kind="fixed", sites=(), paid=False, renewed=None, resend=False):
    sent = AsyncMock(return_value=True)
    renew = AsyncMock(return_value=renewed or row)
    marked = AsyncMock()
    with patch.object(admin.httpx, "AsyncClient", lambda **kw: _Client(list(sites))), \
         patch.object(admin, "has_paid_publish_plan", AsyncMock(return_value=paid)), \
         patch.object(admin, "_auth_email", AsyncMock(return_value="norizan@example.com")), \
         patch.object(admin.pt, "grant_publish_trial", AsyncMock(return_value=row)), \
         patch.object(admin.pt, "renew_publish_trial_offer", renew), \
         patch.object(admin.pt, "mark_trial_emailed", marked), \
         patch.object(admin.pt, "_now", lambda: NOW), \
         patch.object(admin.email_service, "_send_email", sent):
        body = admin.SendRequest(user_ids=["u1"], kind=kind, resend=resend)
        out = asyncio.run(admin.send_trial_emails(body, admin={"sub": "admin-1"}))
    return out["results"][0]["result"], sent, renew, marked


def test_the_follow_up_goes_to_someone_already_emailed_the_offer():
    renewed = offer(3, offer_expires_at=_iso(NOW + timedelta(days=30)))
    result, sent, renew, marked = _send(offer(3), renewed=renewed)
    assert result == "sent"
    renew.assert_awaited_once_with("u1")
    marked.assert_awaited_once_with("u1")
    mail = sent.await_args.kwargs
    assert mail["to_email"] == "norizan@example.com"
    assert "sudah baiki" in mail["subject"]
    assert "Hai Norizan," in mail["html_content"]
    assert "sah hingga 24 Jan 2027" in mail["text_content"]  # the renewed date, not the old one


def test_the_first_offer_email_is_still_refused_a_second_time():
    result, sent, renew, _ = _send(offer(3), kind="offer")
    assert result == "skipped_already_emailed"
    sent.assert_not_awaited()
    renew.assert_not_awaited()


def test_the_follow_up_is_not_sent_twice_in_a_row():
    result, sent, renew, _ = _send(offer(0.1))
    assert result == "skipped_recently_emailed"
    sent.assert_not_awaited()
    renew.assert_not_awaited()


@pytest.mark.parametrize("row, expected", [(running(), "skipped_active"), (ended(), "skipped_ended")])
def test_the_follow_up_leaves_a_used_trial_alone(row, expected):
    result, sent, renew, _ = _send(row)
    assert result == expected
    sent.assert_not_awaited()
    renew.assert_not_awaited()


def test_the_follow_up_is_not_sent_to_someone_whose_site_is_live():
    result, sent, _, _ = _send(offer(3), sites=[{"user_id": "u1", "status": "published"}])
    assert result == "skipped_has_site"
    sent.assert_not_awaited()


def test_someone_who_has_paid_gets_neither_email():
    for kind in ("offer", "fixed"):
        result, sent, _, _ = _send(offer(3), kind=kind, paid=True)
        assert result == "skipped_paid"
        sent.assert_not_awaited()


def test_someone_with_a_draft_gets_the_projects_link():
    _, sent, _, _ = _send(offer(3), sites=[{"user_id": "u1", "status": "pending_payment"}])
    assert "/my-projects" in sent.await_args.kwargs["text_content"]


def test_the_preview_shows_the_follow_up():
    out = asyncio.run(admin.email_preview(has_draft=False, name="Aminah", kind="fixed", days=7, _admin={}))
    assert "sudah baiki" in out["subject"] and "Hai Aminah," in out["html"]
    assert "7 hari tanpa bayaran" in out["html"]
    first = asyncio.run(admin.email_preview(has_draft=False, name="Aminah", kind="offer", days=7, _admin={}))
    assert "Hadiah" in first["subject"]


def test_the_preview_shows_the_days_the_people_will_read():
    out = asyncio.run(admin.email_preview(has_draft=False, name="Aminah", kind="fixed", days=30, _admin={}))
    assert "30 hari tanpa bayaran" in out["html"] and "7 hari" not in out["html"]


def test_an_offer_of_thirty_days_is_emailed_as_thirty_days():
    row = offer(3, trial_days=30)
    _, sent, _, _ = _send(row, renewed=row)
    mail = sent.await_args.kwargs
    assert "30 hari tanpa bayaran" in mail["html_content"] and "30 hari tanpa bayaran" in mail["text_content"]
    assert "7 hari" not in mail["text_content"]
