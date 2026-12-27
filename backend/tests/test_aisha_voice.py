"""Aisha Voice Order: checkout, payment, shop set-up, menu, renewals and reminders."""
import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app.services import aisha_voice as A


# ---------------------------------------------------------------------------
# In-memory stand-ins: the two tables (with PostgREST-style filters) and the voice app
# ---------------------------------------------------------------------------


def _match(row, key, cond):
    if key == "or":                                   # (col.is.null,col.neq.value)
        for part in cond.strip("()").split(","):
            col, op, *rest = part.split(".", 2)
            value = rest[0] if rest else ""
            if op == "is" and value == "null" and row.get(col) is None:
                return True
            if op == "neq" and row.get(col) is not None and str(row.get(col)) != value:
                return True
        return False
    op, _, value = cond.partition(".")
    have = row.get(key)
    if op == "eq":
        return str(have) == value
    if op == "like":
        import fnmatch
        return have is not None and fnmatch.fnmatchcase(str(have), value)
    if op == "in":
        return str(have) in value.strip("()").split(",")
    if op == "lte":
        return have is not None and str(have) <= value
    if op == "gte":
        return have is not None and str(have) >= value
    raise AssertionError(f"filter not supported in the fake: {key}={cond}")


class FakeDb:
    def __init__(self):
        self.tables = {A.SUBS: {}, A.PAYMENTS: {}}

    def _rows(self, table, params):
        skip = {"limit", "order", "select"}
        rows = [r for r in self.tables[table].values()
                if all(_match(r, k, v) for k, v in params.items() if k not in skip)]
        if params.get("order", "").endswith(".desc"):
            rows.sort(key=lambda r: r["created_at"], reverse=True)
        return rows

    async def select(self, table, params):
        return [dict(r) for r in self._rows(table, params)][: int(params.get("limit", 1000))]

    async def insert(self, table, row):
        now = datetime.now(timezone.utc).isoformat()
        base = {"id": str(uuid.uuid4()), "status": "awaiting_payment", "created_at": now}
        if table == A.SUBS:
            base.update({"shop_code": None, "paid_until": None, "menu_items": None,
                         "reminded_early_for": None, "reminded_due_for": None, "updated_at": now})
        else:
            base.update({"paid_at": None, "last_checked_at": None, "toyyibpay_transaction_id": None})
        base.update(row)
        self.tables[table][base["id"]] = base
        return dict(base)

    async def patch(self, table, filters, data):
        rows = self._rows(table, filters)
        for r in rows:
            r.update(data)
        return dict(rows[0]) if rows else None


class FakeVoiceApp:
    """The voice app's /api/admin/shops, as far as BinaApp uses it."""

    def __init__(self):
        self.shops = {}
        self.down = False
        self.calls = []

    async def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if self.down:
            raise A.VoiceAppError("the voice app did not answer")
        if method == "POST":
            for shop in self.shops.values():
                if shop["ref"] == body["ref"]:
                    return dict(shop)
            code = f"shop{len(self.shops) + 1}"
            self.shops[code] = {
                "code": code, "pin": "123456", "name": body["name"], "tables": body["tables"], "ref": body["ref"],
                "paid_until": body.get("paid_until"), "paused": False, "items_count": 0, "active": False,
                "links": {"cashier": f"https://voice/cashier?branch={code}", "qr_sheet": f"https://voice/qr?branch={code}",
                          "apk": "https://voice/download/aisha-cashier.apk",
                          "install": f"https://voice/cashier?branch={code}&install=1"},
            }
            return dict(self.shops[code])
        shop = self.shops[path.rsplit("/", 1)[1]]
        if method == "PUT":
            if "items" in body:
                shop["items_count"] = len(body["items"])
                shop["items"] = body["items"]
            for key in ("paid_until", "paused"):
                if key in body:
                    shop[key] = body[key]
            shop["active"] = bool(shop["items_count"]) and not shop["paused"]
        return dict(shop)


@pytest.fixture
def world(monkeypatch):
    db, voice = FakeDb(), FakeVoiceApp()
    mails = []

    async def send(sub, subject, html_body):
        mails.append((sub["email"], subject, html_body))
        return True

    monkeypatch.setenv("AISHA_VOICE_URL", "https://voice")
    monkeypatch.setenv("AISHA_ADMIN_KEY", "key")
    monkeypatch.setattr(A.settings, "TOYYIBPAY_SECRET_KEY", "s", raising=False)
    monkeypatch.setattr(A.settings, "TOYYIBPAY_CATEGORY_CODE", "c", raising=False)
    monkeypatch.setattr(A.settings, "FRONTEND_URL", "https://binaapp.my", raising=False)
    bills = iter(f"bill{i}" for i in range(1, 100))

    async def create_bill(sub, plan, amount, renewal):
        code = next(bills)
        return {"success": True, "bill_code": code, "payment_url": f"https://pay/{code}"}

    with patch.object(A, "_select", new=db.select), patch.object(A, "_insert", new=db.insert), \
            patch.object(A, "_select_strict", new=db.select), \
            patch.object(A, "_patch", new=db.patch), patch.object(A, "_voice", new=voice), \
            patch.object(A, "_send", new=send), patch.object(A, "_tell_owner", new=AsyncMock()), \
            patch.object(A, "_create_bill", new=create_bill):
        yield type("World", (), {"db": db, "voice": voice, "mails": mails})


def run(coro):
    return asyncio.run(coro)


async def _checkout(plan="monthly"):
    out = await A.create_checkout("Warung Mak Teh", 12, "Puan Teh", "teh@example.com", "0123456789", plan)
    token = out["setup_url"].rsplit("/", 1)[1]
    return out, token


async def _settle():
    """Let fire-and-forget tasks (the note to the admin inbox) finish."""
    await asyncio.sleep(0)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_prices_from_env(monkeypatch):
    assert A.price_rm("monthly") == 99.0 and A.price_rm("yearly") == 990.0
    monkeypatch.setenv("AISHA_PRICE_MONTHLY_RM", "129")
    monkeypatch.setenv("AISHA_PRICE_YEARLY_RM", "abc")
    assert A.price_rm("monthly") == 129.0 and A.price_rm("yearly") == 990.0


def test_checkout_closed_until_everything_is_configured(monkeypatch):
    monkeypatch.setattr(A.settings, "TOYYIBPAY_SECRET_KEY", "s", raising=False)
    monkeypatch.setattr(A.settings, "TOYYIBPAY_CATEGORY_CODE", "c", raising=False)
    monkeypatch.delenv("AISHA_VOICE_URL", raising=False)
    monkeypatch.setenv("AISHA_ADMIN_KEY", "key")
    assert not A.checkout_open() and not A.plans_public()["available"]
    monkeypatch.setenv("AISHA_VOICE_URL", "https://voice/")
    assert A.checkout_open() and A.voice_url() == "https://voice"


def test_period_arithmetic():
    assert A.add_period(date(2027, 1, 31), "monthly") == date(2027, 2, 28)
    assert A.add_period(date(2026, 12, 26), "monthly") == date(2027, 1, 26)
    assert A.add_period(date(2028, 2, 29), "yearly") == date(2029, 2, 28)
    today = date(2027, 3, 10)
    assert A.next_paid_until(None, "monthly", today) == date(2027, 4, 10)
    assert A.next_paid_until("2027-03-20", "monthly", today) == date(2027, 4, 20)      # paid early: nothing lost
    assert A.next_paid_until("2027-02-01", "monthly", today) == date(2027, 4, 10)      # paid late: starts today


def test_categories_for_the_voice_app():
    assert A.category_for("Teh Tarik") == "drink"
    assert A.category_for("Nasi Goreng Ayam") == "rice"
    assert A.category_for("Mee Goreng Mamak") == "noodle"
    assert A.category_for("Roti Canai Telur") == "bread"
    assert A.category_for("Ayam Goreng Berempah") == "lauk"
    assert A.category_for("Sup Ayam") == "lauk"                    # not a drink although "air"-like words are near
    assert A.category_for("Cendol", "Minuman") == "drink"          # the board's heading decides
    assert A.category_for("Kek Coklat") == "other"


def test_clean_menu_keeps_only_complete_rows():
    rows = [
        {"name": "  Nasi   Lemak ", "price": "RM 5,50"},
        {"name": "Teh O", "price": 2},
        {"name": "teh o", "price": 3},                 # the same name again
        {"name": "Tiada Harga", "price": ""},
        {"name": "", "price": 4},
        {"name": "Percuma", "price": 0},
        "not a row",
    ]
    assert A.clean_menu(rows) == [
        {"name": "Nasi Lemak", "price": 5.5, "category": "rice"},
        {"name": "Teh O", "price": 2.0, "category": "drink"},
    ]


def test_phone_cleaning():
    assert A.clean_phone("+60 12-345 6789") == "0123456789"
    assert A.clean_phone("12345") is None


# ---------------------------------------------------------------------------
# The flow
# ---------------------------------------------------------------------------


def test_checkout_makes_a_subscription_and_a_bill(world):
    out, token = run(_checkout())
    assert out["payment_url"] == "https://pay/bill1" and out["setup_url"] == f"https://binaapp.my/aisha/setup/{token}"
    sub = run(A.get_by_token(token))
    assert sub["status"] == "awaiting_payment" and sub["table_count"] == 12 and not sub["shop_code"]
    assert not world.voice.calls and not world.mails          # nothing is made before the money arrives


def test_paid_bill_makes_the_shop_and_sends_the_setup_link(world):
    async def go():
        _, token = await _checkout()
        assert await A.handle_paid_bill("bill1", "TP1") is True
        await _settle()
        return await A.get_by_token(token), token
    sub, token = run(go())
    assert sub["status"] == "awaiting_menu" and sub["shop_code"] == "shop1"
    assert sub["paid_until"] == A.add_period(A.today_myt(), "monthly").isoformat()
    shop = world.voice.shops["shop1"]
    assert shop["name"] == "Warung Mak Teh" and shop["tables"] == 12 and shop["ref"] == sub["id"]
    assert shop["paid_until"] == sub["paid_until"]
    (to, subject, body), = world.mails
    assert to == "teh@example.com" and "hantar menu" in subject and f"/aisha/setup/{token}" in body


def test_unknown_bill_is_left_for_the_other_handlers(world):
    assert run(A.handle_paid_bill("someone-elses-bill")) is False


def test_callback_twice_pays_once(world):
    async def go():
        _, token = await _checkout()
        await A.handle_paid_bill("bill1", "TP1")
        await A.handle_paid_bill("bill1", "TP1")
        await _settle()
        return await A.get_by_token(token)
    sub = run(go())
    assert sub["paid_until"] == A.add_period(A.today_myt(), "monthly").isoformat()      # one month, not two
    assert len(world.voice.shops) == 1 and len(world.mails) == 1


def test_voice_app_away_at_payment_is_finished_by_the_sweep(world):
    async def go():
        _, token = await _checkout()
        world.voice.down = True
        await A.handle_paid_bill("bill1")
        waiting = await A.get_by_token(token)
        world.voice.down = False
        done = await A.finish_pending()
        await _settle()
        return waiting, await A.get_by_token(token), done
    waiting, sub, done = run(go())
    assert waiting["status"] == "paid" and not waiting["shop_code"] and waiting["paid_until"]     # the payment is never lost
    assert done == 1 and sub["status"] == "awaiting_menu" and sub["shop_code"] == "shop1"
    assert len(world.mails) == 1


def test_menu_goes_live_and_the_owner_gets_code_pin_app_and_qr(world):
    async def go():
        _, token = await _checkout()
        await A.handle_paid_bill("bill1")
        sub = await A.get_by_token(token)
        bad = await A.save_menu(sub, [{"name": "x", "price": ""}])
        ok = await A.save_menu(sub, [{"name": "Nasi Lemak", "price": "5.50"}, {"name": "Teh Tarik", "price": 2.5}])
        await _settle()
        return bad, ok, await A.get_by_token(token)
    bad, ok, sub = run(go())
    assert not bad["ok"] and ok == {"ok": True, "count": 2}
    assert sub["status"] == "live" and [i["name"] for i in sub["menu_items"]] == ["Nasi Lemak", "Teh Tarik"]
    assert world.voice.shops["shop1"]["items"] == [
        {"name": "Nasi Lemak", "price": 5.5, "category": "rice"}, {"name": "Teh Tarik", "price": 2.5, "category": "drink"}]
    to, subject, body = world.mails[-1]
    assert "sudah sedia" in subject
    for needed in ("shop1", "123456", "aisha-cashier.apk", "qr?branch=shop1", "cashier?branch=shop1&amp;install=1",
                   "Aisha Cashier"):
        assert needed in body
    assert "khulafa" not in body.lower()            # a subscriber's e-mail says nothing of Khulafa


def test_changing_the_menu_later_sends_no_second_welcome(world):
    async def go():
        _, token = await _checkout()
        await A.handle_paid_bill("bill1")
        await A.save_menu(await A.get_by_token(token), [{"name": "Nasi Lemak", "price": 5}])
        before = len(world.mails)
        again = await A.save_menu(await A.get_by_token(token), [{"name": "Nasi Lemak", "price": 6}, {"name": "Kopi O", "price": 2}])
        return before, again, await A.get_by_token(token)
    before, again, sub = run(go())
    assert again["ok"] and len(world.mails) == before
    assert [i["price"] for i in sub["menu_items"]] == [6.0, 2.0]


def test_menu_before_payment_is_refused(world):
    async def go():
        _, token = await _checkout()
        return await A.save_menu(await A.get_by_token(token), [{"name": "Nasi Lemak", "price": 5}])
    assert not run(go())["ok"] and not world.voice.calls


def test_menu_is_not_marked_live_when_the_voice_app_is_away(world):
    async def go():
        _, token = await _checkout()
        await A.handle_paid_bill("bill1")
        world.voice.down = True
        out = await A.save_menu(await A.get_by_token(token), [{"name": "Nasi Lemak", "price": 5}])
        return out, await A.get_by_token(token)
    out, sub = run(go())
    assert not out["ok"] and sub["status"] == "awaiting_menu" and len(world.mails) == 1


def test_renewal_adds_a_period_and_reaches_the_voice_app(world):
    async def go():
        _, token = await _checkout()
        await A.handle_paid_bill("bill1")
        sub = await A.get_by_token(token)
        await A.save_menu(sub, [{"name": "Nasi Lemak", "price": 5}])
        first = sub["paid_until"]
        bill = await A.create_renewal(await A.get_by_token(token), "yearly")
        await A.handle_paid_bill(bill["bill_code"])
        return first, await A.get_by_token(token)
    first, sub = run(go())
    assert sub["paid_until"] == A.add_period(date.fromisoformat(first), "yearly").isoformat()
    assert sub["plan"] == "yearly" and sub["status"] == "live"
    assert world.voice.shops["shop1"]["paid_until"] == sub["paid_until"] and len(world.voice.shops) == 1
    assert "disambung" in world.mails[-1][1]


def test_lost_callback_is_recovered_from_toyyibpay(world):
    async def go():
        _, token = await _checkout()
        gateway = type("G", (), {"get_bill_transactions": staticmethod(
            lambda code: {"success": True, "transactions": [{"billpaymentStatus": "1", "billpaymentInvoiceNo": "TP9"}]})})
        with patch("app.services.toyyibpay_service.toyyibpay_service", gateway):
            status = await A.status_for(await A.get_by_token(token))
        await _settle()
        return status
    status = run(go())
    assert status["status"] == "awaiting_menu" and status["paid_until"]
    assert world.db.tables[A.PAYMENTS] and all(p["status"] == "paid" for p in world.db.tables[A.PAYMENTS].values())


def test_status_shows_code_and_pin_only_when_live(world):
    async def go():
        _, token = await _checkout()
        gateway = type("G", (), {"get_bill_transactions": staticmethod(lambda code: {"success": True, "transactions": []})})
        with patch("app.services.toyyibpay_service.toyyibpay_service", gateway):
            unpaid = await A.status_for(await A.get_by_token(token))
            await A.handle_paid_bill("bill1")
            waiting = await A.status_for(await A.get_by_token(token))
            await A.save_menu(await A.get_by_token(token), [{"name": "Nasi Lemak", "price": 5}])
            live = await A.status_for(await A.get_by_token(token))
        return unpaid, waiting, live
    unpaid, waiting, live = run(go())
    assert unpaid["status"] == "awaiting_payment" and "shop" not in unpaid and "shop" not in waiting
    assert live["shop"]["code"] == "shop1" and live["shop"]["pin"] == "123456" and live["items"]


def test_reminders_once_before_and_once_on_the_day(world):
    async def go():
        _, token = await _checkout()
        await A.handle_paid_bill("bill1")
        sub = await A.get_by_token(token)
        until = date.fromisoformat(sub["paid_until"])
        start = len(world.mails)
        counts = [
            await A.send_reminders(until - timedelta(days=10)),      # too early
            await A.send_reminders(until - timedelta(days=4)),       # the early reminder
            await A.send_reminders(until - timedelta(days=3)),       # not again
            await A.send_reminders(until),                           # the day itself
            await A.send_reminders(until + timedelta(days=1)),       # not again
        ]
        return counts, world.mails[start:], token
    counts, mails, token = run(go())
    assert counts == [0, 1, 0, 1, 0]
    assert "hampir tamat" in mails[0][1] and "tamat hari ini" in mails[1][1]
    assert f"/aisha/setup/{token}?renew=1" in mails[0][2]


def test_reminders_start_again_after_a_renewal(world):
    async def go():
        _, token = await _checkout()
        await A.handle_paid_bill("bill1")
        sub = await A.get_by_token(token)
        until = date.fromisoformat(sub["paid_until"])
        await A.send_reminders(until - timedelta(days=2))
        bill = await A.create_renewal(sub)
        await A.handle_paid_bill(bill["bill_code"])
        renewed = date.fromisoformat((await A.get_by_token(token))["paid_until"])
        return await A.send_reminders(until), await A.send_reminders(renewed - timedelta(days=1))
    assert run(go()) == (0, 1)


def test_token_shape_is_checked_before_the_database(world):
    assert run(A.get_by_token("../../etc")) is None and run(A.get_by_token("")) is None


# ---------------------------------------------------------------------------
# The HTTP layer
# ---------------------------------------------------------------------------


@pytest.fixture
def client(world):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import aisha

    aisha._hits.clear()
    app = FastAPI()
    app.include_router(aisha.router, prefix="/api/v1")
    return TestClient(app)


GOOD = {"restaurant_name": "Warung Mak Teh", "table_count": 12, "owner_name": "Puan Teh",
        "email": "Teh@Example.com", "phone": "012-345 6789", "plan": "monthly", "consent": True}


def test_http_checkout_validates(client):
    for change in ({"email": "nope"}, {"phone": "12"}, {"table_count": 0}, {"table_count": 500},
                   {"plan": "weekly"}, {"consent": False}, {"restaurant_name": " "}):
        assert client.post("/api/v1/aisha/checkout", json={**GOOD, **change}).status_code == 400, change
    r = client.post("/api/v1/aisha/checkout", json=GOOD)
    assert r.status_code == 200 and r.json()["payment_url"] == "https://pay/bill1"


def test_http_checkout_closed_when_not_configured(client, monkeypatch):
    monkeypatch.delenv("AISHA_ADMIN_KEY")
    assert client.post("/api/v1/aisha/checkout", json=GOOD).status_code == 503
    assert client.get("/api/v1/aisha/plans").json()["available"] is False


def test_http_checkout_is_paced_per_address(client):
    codes = [client.post("/api/v1/aisha/checkout", json=GOOD).status_code for _ in range(8)]
    assert codes[:6] == [200] * 6 and codes[6:] == [429, 429]


def test_http_setup_needs_a_real_token(client):
    assert client.get("/api/v1/aisha/setup/" + "x" * 40).status_code == 404
    assert client.post("/api/v1/aisha/setup/" + "x" * 40 + "/menu", json={"items": []}).status_code == 404


def test_http_menu_and_photo(client, world):
    token = client.post("/api/v1/aisha/checkout", json=GOOD).json()["setup_url"].rsplit("/", 1)[1]
    photo = {"photo": ("menu.jpg", b"\xff\xd8\xff fake", "image/jpeg")}
    assert client.post(f"/api/v1/aisha/setup/{token}/read-menu", files=photo).status_code == 409      # not paid yet
    run(A.handle_paid_bill("bill1"))
    read = AsyncMock(return_value={"available": True, "is_menu": True, "items": [{"name": "Nasi Lemak", "price": "5.50", "category": ""}]})
    with patch.object(A, "read_menu_photo", new=read):
        r = client.post(f"/api/v1/aisha/setup/{token}/read-menu", files=photo)
        assert r.status_code == 200 and r.json()["items"][0]["name"] == "Nasi Lemak"
        assert client.post(f"/api/v1/aisha/setup/{token}/read-menu",
                           files={"photo": ("menu.pdf", b"%PDF", "application/pdf")}).status_code == 400
    assert client.post(f"/api/v1/aisha/setup/{token}/menu", json={"items": [{"name": "x", "price": None}]}).status_code == 400
    r = client.post(f"/api/v1/aisha/setup/{token}/menu", json={"items": [{"name": "Nasi Lemak", "price": "5.50", "category": ""}]})
    assert r.status_code == 200 and r.json()["count"] == 1
    r = client.post(f"/api/v1/aisha/setup/{token}/renew", json={})
    assert r.status_code == 200 and r.json()["payment_url"].startswith("https://pay/")


def test_http_lost_link_is_sent_again_only_to_its_owner(client, world):
    token = client.post("/api/v1/aisha/checkout", json=GOOD).json()["setup_url"].rsplit("/", 1)[1]
    assert client.post("/api/v1/aisha/resend-link", json={"email": "teh@example.com"}).json() == {"ok": True}
    assert not world.mails                                           # not paid yet: there is nothing to manage
    run(A.handle_paid_bill("bill1"))
    before = len(world.mails)
    assert client.post("/api/v1/aisha/resend-link", json={"email": "TEH@example.com "}).json() == {"ok": True}
    assert client.post("/api/v1/aisha/resend-link", json={"email": "someone@else.com"}).json() == {"ok": True}
    new = world.mails[before:]
    assert len(new) == 1 and new[0][0] == "teh@example.com" and f"/aisha/setup/{token}" in new[0][2]
    assert client.post("/api/v1/aisha/resend-link", json={"email": "nope"}).status_code == 400


# ---------------------------------------------------------------------------
# The free first month
# ---------------------------------------------------------------------------


async def _trial(n=1, **over):
    args = {"restaurant_name": f"Kedai {n}", "table_count": 8, "owner_name": "Puan Teh",
            "email": f"owner{n}@example.com", "phone": f"01234567{n:02d}", **over}
    return await A.create_trial(**args)


def test_free_month_goes_live_without_a_bill(world):
    async def go():
        out = await _trial()
        await _settle()
        token = out["setup_url"].rsplit("/", 1)[1]
        return await A.get_by_token(token)

    sub = run(go())
    assert sub["status"] == "awaiting_menu" and sub["shop_code"] == "shop1" and sub["plan"] == "monthly"
    assert sub["paid_until"] == A.add_period(A.today_myt(), "monthly").isoformat()
    payment, = world.db.tables[A.PAYMENTS].values()
    assert payment["status"] == "paid" and float(payment["amount_rm"]) == 0
    assert payment["bill_code"].startswith("FREE-")
    (to, subject, body), = world.mails
    assert to == "owner1@example.com" and subject.startswith("Percubaan percuma bermula")
    assert "Bayaran untuk" not in body and "tiada caj automatik" in body


def test_free_month_stops_at_the_limit(world, monkeypatch):
    monkeypatch.setenv("AISHA_FREE_TRIALS", "2")

    async def go():
        seen = [(await A.trial_offer())["left"]]
        results = []
        for n in (1, 2, 3):
            results.append(await _trial(n))
            seen.append((await A.trial_offer())["left"])
        return seen, results

    seen, results = run(go())
    assert seen == [2, 1, 0, 0]
    assert "setup_url" in results[0] and "setup_url" in results[1] and results[2] == {"error": "none_left"}
    assert len(world.db.tables[A.SUBS]) == 2


def test_two_sign_ups_at_once_cannot_share_the_last_free_month(world, monkeypatch):
    monkeypatch.setenv("AISHA_FREE_TRIALS", "1")

    async def go():
        return await asyncio.gather(_trial(1), _trial(2))

    results = run(go())
    assert sorted("setup_url" in r for r in results) == [False, True]


def test_no_second_free_month_for_the_same_email_or_phone(world):
    async def go():
        await _trial(1)
        same_email = await _trial(2, email="owner1@example.com")
        same_phone = await _trial(3, phone="0123456701")
        return same_email, same_phone

    assert run(go()) == ({"error": "had_before"}, {"error": "had_before"})


def test_no_free_month_when_the_count_cannot_be_read(world, monkeypatch):
    async def broken(table, params):
        return None

    monkeypatch.setattr(A, "_select_strict", broken)
    assert run(A.trial_offer())["left"] == 0
    assert run(_trial()) == {"error": "none_left"}
    assert not world.db.tables[A.SUBS]


def test_offer_off_when_the_limit_is_zero(world, monkeypatch):
    monkeypatch.setenv("AISHA_FREE_TRIALS", "0")
    assert run(A.trial_offer()) == {"total": 0, "left": 0, "months": 1}
    assert run(_trial()) == {"error": "none_left"}


def test_paying_after_the_free_month_adds_a_month_and_ends_the_trial(world):
    async def go():
        out = await _trial()
        token = out["setup_url"].rsplit("/", 1)[1]
        sub = await A.get_by_token(token)
        assert await A.is_trial(sub)
        await A.create_renewal(sub)
        await A.handle_paid_bill("bill1")
        sub = await A.get_by_token(token)
        return sub, await A.is_trial(sub)

    sub, trial = run(go())
    assert trial is False
    assert sub["paid_until"] == A.add_period(A.add_period(A.today_myt(), "monthly"), "monthly").isoformat()


def test_a_paid_sale_still_gets_the_payment_e_mail(world):
    async def go():
        await _checkout()
        await A.handle_paid_bill("bill1")
        await _settle()

    run(go())
    assert world.mails[0][1].startswith("Bayaran diterima")


def test_http_plans_show_how_many_free_months_are_left(client, world, monkeypatch):
    monkeypatch.setenv("AISHA_FREE_TRIALS", "3")
    assert client.get("/api/v1/aisha/plans").json()["free_trial"] == {"total": 3, "left": 3, "months": 1}


def test_http_free_sign_up(client, world, monkeypatch):
    monkeypatch.setenv("AISHA_FREE_TRIALS", "1")
    res = client.post("/api/v1/aisha/checkout", json={**GOOD, "trial": True})
    assert res.status_code == 200 and res.json()["free"] is True and "payment_url" not in res.json()
    assert "/aisha/setup/" in res.json()["setup_url"]
    again = client.post("/api/v1/aisha/checkout", json={**GOOD, "email": "b@example.com", "phone": "0111111111", "trial": True})
    assert again.status_code == 409 and "habis" in again.json()["detail"]
    # without the flag the same form is an ordinary paid checkout
    paid = client.post("/api/v1/aisha/checkout", json={**GOOD, "email": "c@example.com", "phone": "0122222222"})
    assert paid.status_code == 200 and paid.json()["payment_url"]


def test_http_free_sign_up_is_paced_per_address(client, world):
    codes = [client.post("/api/v1/aisha/checkout",
                         json={**GOOD, "email": f"p{i}@example.com", "phone": f"01333333{i:02d}", "trial": True}).status_code
             for i in range(4)]
    assert codes == [200, 200, 200, 429]
