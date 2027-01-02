"""Free Hari Raya cards (raya.mysyg.com): make, view, close, video, delete."""
import asyncio
import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints import raya as A
from app.api.v1.endpoints import wishes as E
from app.middleware.wish_pages import wish_middleware
from app.services import raya_cards as R
from app.services import wishes as W

UTC = timezone.utc


class FakeRest:
    """supabase_service for the wishes table: the PostgREST filters the
    code really sends are applied, so the guards are tested, not assumed."""

    url, headers = "https://db", {}

    def __init__(self):
        self.rows = []

    def _client(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @staticmethod
    def _test(row, col, rule):
        value = row.get(col)
        op, _, want = rule.partition(".")
        if op == "is":
            return value is None
        if op == "in":
            return str(value) in want.strip("()").split(",")
        if value is None:
            return False
        if op == "lt":
            return str(value) < want
        got = str(value)
        if isinstance(value, (int, float)):
            value, want = float(value), float(want)
            return value == want if op == "eq" else value != want
        return got == want if op == "eq" else got != want

    def _match(self, params):
        rules = {k: v for k, v in (params or {}).items() if k not in ("select", "limit", "order")}
        return [r for r in self.rows if all(self._test(r, k, v) for k, v in rules.items())]

    @staticmethod
    def _resp(code, data):
        return SimpleNamespace(status_code=code, json=lambda: data, text=json.dumps(data))

    async def get(self, _url, headers=None, params=None):
        return self._resp(200, [dict(r) for r in self._match(params)[: int(params.get("limit", 1000))]])

    async def post(self, _url, headers=None, json=None):
        if any(r["slug"] == json["slug"] for r in self.rows):
            return self._resp(409, {"message": "duplicate"})
        now = datetime.now(UTC).isoformat()
        row = {"id": str(uuid.uuid4()), "created_at": now, "updated_at": now, "view_count": 0,
               "heart_count": 0, "video_attempts": 0, "bill_code": None, "paid_at": None,
               "last_polled_at": None, "video_url": None, "package": "ringkas", **json}
        self.rows.append(row)
        return self._resp(201, [dict(row)])

    async def patch(self, _url, headers=None, params=None, json=None):
        found = self._match(params)
        for row in found:
            row.update(json)
        return self._resp(200, [dict(r) for r in found])

    async def delete(self, _url, headers=None, params=None):
        for row in self._match(params):
            self.rows.remove(row)
        return self._resp(204, [])


PHOTO_URL = "https://res.cloudinary.com/x/image/upload/v1/mysyg/wishes/ali-abc-1.jpg"


@pytest.fixture
def db(monkeypatch):
    fake = FakeRest()
    monkeypatch.setattr(W, "supabase_service", fake)
    monkeypatch.setattr(R, "supabase_service", fake)
    monkeypatch.setenv("RAYA_SEASON_END", "2099-01-01")
    monkeypatch.delenv("RAYA_DAILY_LIMIT", raising=False)
    monkeypatch.setattr(E, "_upload_photo_sync", lambda data, public_id: PHOTO_URL)
    R._today.update(day=None, count=0)
    E._public_hits.clear()
    with patch("app.services.image_moderation_service.moderate_uploaded_image",
               new=AsyncMock(return_value={"allowed": True})):
        yield fake


@pytest.fixture
def web(db):
    app = FastAPI()
    app.middleware("http")(wish_middleware)
    app.include_router(A.router, prefix="/api/v1")
    app.include_router(E.router, prefix="/api/v1")
    return TestClient(app, base_url="http://raya.mysyg.com", follow_redirects=False)


FORM = {"slug": "keluarga-ali", "name": "Ali sekeluarga", "message": "Selamat Hari Raya, maaf zahir dan batin."}
PHOTO = [("photos", ("a.jpg", b"\xff\xd8 jpeg", "image/jpeg"))]


def make(web, files=None, **over):
    resp = web.post("/api/v1/raya", data={**FORM, **({"consent": "true"} if files else {}), **over}, files=files)
    if resp.status_code != 200:
        return resp
    out = resp.json()
    return out["id"], out["manage_url"].split("?t=")[1]


def visit(web, slug, path="/"):
    return web.get(f"http://{slug}.mysyg.com{path}")


def test_a_card_needs_only_a_name_and_a_greeting(web, db):
    card_id, token = make(web)
    row = db.rows[0]
    assert (row["package"], row["status"], row["amount_rm"]) == ("raya", "ready", 0)
    assert row["payer_email"] == "" and row["payer_phone"] == ""
    assert row["edit_token_hash"] == W.hash_token(token)
    page = visit(web, "keluarga-ali")
    assert page.status_code == 200
    assert "Selamat Hari Raya daripada Ali sekeluarga" in page.text
    assert "https://raya.mysyg.com/raya.png" in page.text
    assert "Ada kejutan untuk" not in page.text  # not the gift-box page


def test_no_video_is_ever_started_for_a_free_card(web, db):
    with patch.object(W, "start_video", new=AsyncMock()) as start:
        card_id, token = make(web, files=PHOTO)
        visit(web, "keluarga-ali")
        assert web.get(f"/api/v1/raya/{card_id}?t={token}").json()["video"] == "none"
    start.assert_not_awaited()


def test_photo_is_the_link_preview(web, db):
    make(web, files=PHOTO)
    assert "/image/upload/c_fill,g_auto,w_1200,h_630,q_auto/v1/mysyg/wishes/ali-abc-1.jpg" in visit(web, "keluarga-ali").text


def test_photos_need_consent_and_are_checked(web, db):
    assert web.post("/api/v1/raya", data=FORM, files=PHOTO).status_code == 400
    with patch("app.services.image_moderation_service.moderate_uploaded_image",
               new=AsyncMock(return_value={"allowed": False, "message": "tidak"})):
        assert make(web, files=PHOTO).status_code == 400
    assert db.rows == []


@pytest.mark.parametrize("message", [
    "Tekan sini untuk duit raya https://x.y", "Layari maybank2u.com sekarang", "Hubungi 012-345 6789 segera",
    "Akaun saya 1234 5678 9012", "www.contoh dot", "Selamat Hari Raya bodoh",
])
def test_links_numbers_and_abuse_are_refused(web, message):
    assert make(web, message=message).status_code == 400


@pytest.mark.parametrize("message", R.IDEAS + [
    "Maaf zahir batin. My family and I miss you. 10.3.2027 kita jumpa!", "Rumah kami buka 9 pagi hingga 10 malam, 1 dan 2 Syawal.",
])
def test_ordinary_greetings_pass(message):
    assert R.text_problem(message) is None


def test_names_that_imitate_a_bank_are_refused_but_people_are_not():
    for slug in ("maybank2u", "my-cimb", "tebus-hadiah", "bank-negara", "raya", "buat", "ab"):
        assert R.name_problem(slug), slug
    for slug in ("keluarga-ali", "hasilah", "embank", "polisah", "raya-tok-wan"):
        assert R.name_problem(slug) is None, slug


def test_a_taken_name_is_reported(web, db):
    make(web)
    assert make(web).status_code == 409
    assert web.get("/api/v1/raya/check-name?slug=keluarga-ali").json()["available"] is False
    assert web.get("/api/v1/raya/check-name?slug=kak-long").json()["available"] is True


def test_what_the_sender_typed_cannot_break_the_page(web, db):
    make(web, name='"><script>x</script>__CARD_JSON__', message="</script><script>alert(1)</script>")
    body = visit(web, "keluarga-ali").text
    assert "<script>x" not in body and "<script>alert" not in body
    card = json.loads(re.search(r'id="card" type="application/json">(.*?)</script>', body, re.S).group(1))
    assert card["message"] == "</script><script>alert(1)</script>"
    assert card["name"].endswith("__CARD_JSON__")


def test_pages_are_filled_in(web):
    for body in (web.get("/").text, web.get(f"/k/{uuid.uuid4()}").text):
        assert not re.search(r"__[A-Z_]+__", body) and 'id="ketupat"' in body
    assert web.get("/raya.png").content[:4] == b"\x89PNG"
    assert web.get("/lain").status_code == 302


def test_limits(web, monkeypatch):
    monkeypatch.setenv("RAYA_DAILY_LIMIT", "1")
    make(web)
    assert make(web, slug="lain-kali").status_code == 429
    monkeypatch.setenv("RAYA_DAILY_LIMIT", "1000")
    codes = [make(web, slug="lain-kali", message="abcde") for _ in range(A._CREATE_LIMIT + 1)]
    assert codes[-1].status_code in (409, 429)


def test_salam_counts(web, db):
    make(web)
    assert web.post("/api/v1/raya/card/keluarga-ali/salam").json() == {"salam": 1}
    assert web.post("/api/v1/raya/card/tiada/salam").status_code == 404


# --- closing -----------------------------------------------------------------


def test_closing_date():
    assert R.season_end() >= date(2027, 4, 10)
    early = {"package": "raya", "created_at": "2027-01-05T02:00:00+00:00"}
    on_the_day = {"package": "raya", "created_at": "2027-03-10T02:00:00+00:00"}
    with patch.object(R, "season_end", return_value=date(2027, 4, 10)):
        assert R.closes_at(early).date() == date(2027, 4, 10)  # never before Raya is over
        assert R.closes_at(on_the_day).date() == date(2027, 5, 9)  # two months
        assert not R.is_closed(on_the_day, datetime(2027, 5, 9, 15, tzinfo=UTC))
        assert R.is_closed(on_the_day, datetime(2027, 5, 9, 17, tzinfo=UTC))
        assert not R.is_closed({**on_the_day, "paid_at": "x"}, datetime(2030, 1, 1, tzinfo=UTC))
        assert not R.is_closed({**on_the_day, "package": "ringkas"}, datetime(2030, 1, 1, tzinfo=UTC))


def test_a_closed_card_shows_nothing_it_held(web, db, monkeypatch):
    make(web)
    monkeypatch.setenv("RAYA_SEASON_END", "2020-01-01")
    db.rows[0]["created_at"] = (datetime.now(UTC) - timedelta(days=70)).isoformat()
    page = visit(web, "keluarga-ali")
    assert page.status_code == 410 and "Ali" not in page.text
    assert web.post("/api/v1/raya/card/keluarga-ali/salam").status_code == 404
    assert web.get("/api/v1/wishes/public/keluarga-ali").status_code == 404


def test_the_offer_ends(web, monkeypatch):
    monkeypatch.setenv("RAYA_SEASON_END", "2020-01-01")
    assert make(web).status_code == 410
    assert web.get("/").headers["location"] == "https://buat.mysyg.com/"


def test_purge_deletes_only_long_closed_unpaid_cards(web, db, monkeypatch):
    def add(slug, days, **over):
        db.rows.append({"id": slug, "slug": slug, "package": "raya", "paid_at": None, "photo_urls": [PHOTO_URL],
                        "created_at": (datetime.now(UTC) - timedelta(days=days)).isoformat(), **over})
    add("lama", 95)
    add("baru-tutup", 70)
    add("berbayar", 95, paid_at="2026-01-01")
    add("kejutan", 400, package="ringkas")
    with patch.object(R, "_destroy_photos_sync") as destroy:
        assert asyncio.run(R.purge_closed()) == 0  # in season: nothing
        monkeypatch.setenv("RAYA_SEASON_END", "2020-01-01")
        assert asyncio.run(R.purge_closed()) == 1
    destroy.assert_called_once_with([PHOTO_URL])
    assert {r["slug"] for r in db.rows} == {"baru-tutup", "berbayar", "kejutan"}


# --- the sender's page -------------------------------------------------------


def test_only_the_sender_can_see_or_delete(web, db):
    card_id, token = make(web, files=PHOTO)
    assert web.get(f"/api/v1/raya/{card_id}?t=salah").status_code == 404
    assert web.post(f"/api/v1/raya/{card_id}/delete?t=salah").status_code == 404
    with patch("cloudinary.uploader.destroy") as destroy:
        assert web.post(f"/api/v1/raya/{card_id}/delete?t={token}").json() == {"ok": True}
    assert destroy.call_args.args == ("mysyg/wishes/ali-abc-1",)
    assert db.rows == [] and visit(web, "keluarga-ali").status_code == 404


def test_delete_keeps_the_card_if_its_photos_cannot_be_removed(web, db):
    card_id, token = make(web, files=PHOTO)
    with patch("cloudinary.uploader.destroy", side_effect=RuntimeError("down")):
        assert web.post(f"/api/v1/raya/{card_id}/delete?t={token}").status_code == 503
    assert len(db.rows) == 1


def test_video_is_billed_once_and_the_card_stays_open(web, db):
    card_id, token = make(web, files=PHOTO)
    bill = AsyncMock(return_value={"success": True, "bill_code": "B1", "payment_url": "https://pay/B1"})
    ask = {"email": "ali@contoh.my", "phone": "012-345 6789"}
    with patch.object(W, "create_bill", new=bill), patch.object(W, "payment_page_url", side_effect=lambda c: c and f"https://pay/{c}"), \
            patch.object(W, "bill_is_paid", new=AsyncMock(return_value=(False, None))):
        for _ in range(2):
            assert web.post(f"/api/v1/raya/{card_id}/video?t={token}", json=ask).json() == {"payment_url": "https://pay/B1"}
        assert web.get(f"/api/v1/raya/{card_id}?t={token}").json()["video"] == "unpaid"
    bill.assert_awaited_once()
    assert bill.call_args.args[0]["amount_rm"] == W.package_price_rm(W.PACKAGE_BASE)
    assert bill.call_args.kwargs["return_url"].startswith(f"https://raya.mysyg.com/k/{card_id}?t=")
    assert visit(web, "keluarga-ali").status_code == 200

    with patch.object(W, "_safe_advance", new=AsyncMock()) as go:
        assert asyncio.run(W.handle_paid_bill("B1", "TP")) is True
        assert db.rows[0]["status"] == "paid" and db.rows[0]["amount_rm"] == W.package_price_rm(W.PACKAGE_BASE)
        assert go.call_count == 1
        # The clip is done; a repeated callback must not make (and pay for) another.
        db.rows[0].update(status="ready", video_url="https://cdn/v.mp4")
        assert asyncio.run(W.handle_paid_bill("B1", "TP")) is True
        assert db.rows[0]["status"] == "ready" and go.call_count == 1
    assert "https://cdn/v.mp4" in visit(web, "keluarga-ali").text


def test_a_lost_callback_is_caught_by_the_senders_page(web, db):
    card_id, token = make(web, files=PHOTO)
    db.rows[0]["bill_code"] = "B1"
    with patch.object(W, "bill_is_paid", new=AsyncMock(return_value=(True, "INV"))), \
            patch.object(W, "start_video", new=AsyncMock(side_effect=lambda row: {**row, "status": "generating"})):
        assert web.get(f"/api/v1/raya/{card_id}?t={token}").json()["video"] == "making"
    assert db.rows[0]["toyyibpay_transaction_id"] == "INV"


def test_video_needs_a_photo_and_contact(web):
    card_id, token = make(web)
    assert web.post(f"/api/v1/raya/{card_id}/video?t={token}", json={}).status_code == 400
    card_id, token = make(web, files=PHOTO, slug="ada-gambar")
    assert web.post(f"/api/v1/raya/{card_id}/video?t={token}", json={"email": "x"}).status_code == 400


def test_free_cards_do_not_use_up_the_free_videos(web, db, monkeypatch):
    monkeypatch.setenv("WISH_FREE_PROMO_LIMIT", "30")
    monkeypatch.delenv("WISH_FREE_EMAILS", raising=False)
    make(web)
    assert asyncio.run(W.promo_left()) == 30
