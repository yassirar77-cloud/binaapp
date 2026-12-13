"""Customers, riders and restaurants each reach only what is theirs.

Customers have no account. What a phone number or an order reference
alone may do is therefore limited, and every other role has to be proven:

  1. A phone number alone returns no saved details and no order list; the
     browser that placed the order can get its own details back.
  2. New orders get references that cannot be worked out from each other;
     older counted references keep their progress view but lose contact
     and address details once the order is no longer fresh.
  3. Looking up many different references from one address is slowed
     down; following one order is not.
  4. Only the restaurant that owns a conversation can close it or act as
     the restaurant in it; riders need their own login; customers keep
     chatting without one.
  5. A rider's position is updated by that rider, for an order assigned
     to that rider.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import chat as chat_ep
from app.api.v1.endpoints import customers as customers_ep
from app.api.v1.endpoints import delivery as delivery_ep
from app.core import scoped_access
from app.core.rate_limit import DistinctLimit
from app.core.security import create_access_token
from app.core.supabase import get_supabase_client
from app.main import app
from app.services import chat_roles, order_refs

WEBSITE_ID = "33333333-3333-3333-3333-333333333333"
OTHER_WEBSITE_ID = "44444444-4444-4444-4444-444444444444"
OWNER_ID = "owner-user-1"
OTHER_OWNER_ID = "owner-user-2"
ITEM_ID = "55555555-5555-5555-5555-555555555555"
RIDER_ID = "66666666-6666-6666-6666-666666666666"
OTHER_RIDER_ID = "77777777-7777-7777-7777-777777777777"
CONVERSATION_ID = "88888888-8888-8888-8888-888888888888"
ORDER_ID = "99999999-9999-9999-9999-999999999999"
PHONE = "0123456789"
NAME = "Aisyah"
ADDRESS = "12 Jalan Mawar, Shah Alam"


# ---------------------------------------------------------------------------
# In-memory database
# ---------------------------------------------------------------------------

class _Not:
    def __init__(self, query):
        self.query = query

    def in_(self, col, vals):
        self.query.filters.append(lambda r, c=col, v=tuple(vals): r.get(c) not in v)
        return self.query


class _Query:
    def __init__(self, db, table):
        self.db, self.table = db, table
        self.op, self.payload = "select", None
        self.filters, self._limit, self._single, self._order = [], None, False, None

    @property
    def not_(self):
        return _Not(self)

    def select(self, *a, **k):
        return self

    def insert(self, payload, **k):
        self.op, self.payload = "insert", payload
        return self

    def update(self, payload, **k):
        self.op, self.payload = "update", payload
        return self

    def eq(self, col, val):
        self.filters.append(lambda r, c=col, v=val: r.get(c) == v)
        return self

    def neq(self, col, val):
        self.filters.append(lambda r, c=col, v=val: r.get(c) != v)
        return self

    def in_(self, col, vals):
        self.filters.append(lambda r, c=col, v=tuple(vals): r.get(c) in v)
        return self

    def order(self, col, desc=False, **k):
        self._order = (col, desc)
        return self

    def limit(self, n):
        self._limit = n
        return self

    def single(self):
        self._single = True
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            payloads = self.payload if isinstance(self.payload, list) else [self.payload]
            out = []
            for payload in payloads:
                row = dict(payload)
                row.setdefault("id", str(uuid.uuid4()))
                row.setdefault("created_at", datetime.now(timezone.utc).isoformat())
                if self.table == "delivery_orders":
                    # What the database trigger does when no reference is given.
                    row.setdefault("order_number", f"BNA-20260101-{len(rows) + 1:04d}")
                    for key in ("customer_email", "delivery_notes", "payment_reference", "confirmed_at",
                                "preparing_at", "ready_at", "picked_up_at", "delivered_at", "completed_at",
                                "cancelled_at", "rider_id", "actual_delivery_time"):
                        row.setdefault(key, None)
                rows.append(row)
                out.append(dict(row))
            return SimpleNamespace(data=out, count=len(out))
        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            for row in matched:
                row.update(self.payload)
        if self._order:
            col, desc = self._order
            matched = sorted(matched, key=lambda r: (r.get(col) is None, r.get(col)), reverse=desc)
        if self._limit is not None:
            matched = matched[: self._limit]
        if self._single:
            return SimpleNamespace(data=dict(matched[0]) if matched else None, count=len(matched))
        return SimpleNamespace(data=[dict(r) for r in matched], count=len(matched))


class _Rpc:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return SimpleNamespace(data=self.data)


class Db:
    def __init__(self):
        self.tables = {
            "websites": [
                {"id": WEBSITE_ID, "user_id": OWNER_ID, "business_name": "Kedai Ali", "subdomain": "kedaiali"},
                {"id": OTHER_WEBSITE_ID, "user_id": OTHER_OWNER_ID, "business_name": "Lain", "subdomain": "lain"},
            ],
            "menu_items": [{"id": ITEM_ID, "website_id": WEBSITE_ID, "name": "Nasi Lemak", "price": 10.0,
                            "is_available": True}],
            "chat_conversations": [
                {"id": CONVERSATION_ID, "website_id": WEBSITE_ID, "order_id": ORDER_ID,
                 "customer_phone": PHONE, "status": "active"},
            ],
            "riders": [{"id": RIDER_ID, "website_id": WEBSITE_ID, "name": "Hafiz", "phone": "0190000000",
                        "vehicle_type": "motorcycle", "vehicle_plate": "BKX 1234"}],
            "profiles": [],
        }

    def table(self, name):
        return _Query(self, name)

    def rpc(self, name, params):
        if name == "find_zone_for_point":
            return _Rpc([{"id": "zone-1", "fee_cents": 500, "min_order_cents": 0, "estimated_delivery_min": 30}])
        return _Rpc(None)

    # seeding ---------------------------------------------------------------
    def add_order(self, number, *, age_hours=0.0, status="pending", **overrides):
        row = {
            "id": str(uuid.uuid4()), "order_number": number, "website_id": WEBSITE_ID, "status": status,
            "created_at": (datetime.now(timezone.utc) - timedelta(hours=age_hours)).isoformat(),
            "confirmed_at": None, "customer_name": NAME, "customer_phone": PHONE,
            "customer_email": "aisyah@example.my", "delivery_address": ADDRESS,
            "delivery_latitude": 3.07, "delivery_longitude": 101.5, "delivery_notes": "pagar biru",
            "total_amount": 35.0, "subtotal": 30.0, "delivery_fee": 5.0, "payment_method": "cod",
            "rider_id": RIDER_ID, "estimated_delivery_time": 30,
        }
        row.update(overrides)
        self.tables.setdefault("delivery_orders", []).append(row)
        return row

    def add_customer(self, phone=PHONE, name=NAME, address=ADDRESS, website_id=WEBSITE_ID):
        row = {"id": str(uuid.uuid4()), "website_id": website_id, "phone": phone, "name": name, "address": address}
        self.tables.setdefault("website_customers", []).append(row)
        return row

    def messages(self):
        return self.tables.get("chat_messages", [])


def _bearer(**claims):
    return {"Authorization": f"Bearer {create_access_token(data=claims)}"}


OWNER = _bearer(sub=OWNER_ID, email="owner@example.my")
OTHER_OWNER = _bearer(sub=OTHER_OWNER_ID, email="other@example.my")
RIDER = _bearer(sub=RIDER_ID, role="rider", website_id=WEBSITE_ID)
OTHER_RIDER = _bearer(sub=OTHER_RIDER_ID, role="rider", website_id=OTHER_WEBSITE_ID)


def _customer_proof(phone=PHONE, name=NAME, address=ADDRESS, website_id=WEBSITE_ID):
    return {"Authorization": f"Customer {scoped_access.issue_customer_proof(website_id, phone, name, address)}"}


@pytest.fixture
def db(monkeypatch):
    import app.main as main_module

    fake = Db()
    app.dependency_overrides[get_supabase_client] = lambda: fake
    monkeypatch.setattr(chat_ep, "get_supabase", lambda: fake)
    monkeypatch.setattr(main_module, "supabase", fake)
    for name in ("notify_owner_new_order", "notify_customer_order_placed", "notify_customer_status_update"):
        monkeypatch.setattr(delivery_ep, name, lambda *a, **k: True)
    for limit in (customers_ep.lookup_limit, customers_ep.lookup_daily_limit,
                  customers_ep.lookup_address_limit, customers_ep.lookup_address_daily_limit,
                  delivery_ep.order_lookup_limit, delivery_ep.order_lookup_daily_limit,
                  delivery_ep.order_unknown_limit, delivery_ep.order_unknown_daily_limit,
                  delivery_ep.order_lookup_address_limit, delivery_ep.order_lookup_address_daily_limit,
                  chat_ep.chat_message_limit, chat_ep.chat_message_daily_limit,
                  chat_ep.chat_message_address_limit, chat_ep.chat_message_address_daily_limit):
        limit.reset()
    yield fake
    app.dependency_overrides.pop(get_supabase_client, None)


@pytest.fixture
def api(db):
    return TestClient(app)


# Many customers can reach us from one address (a mobile carrier, the
# restaurant's Wi-Fi). These requests arrive through the platform's proxy
# and all carry the same caller address.
PROXY_PEER = ("10.20.30.40", 51000)
SHARED_ADDRESS = {"cf-connecting-ip": "203.0.113.77"}
OTHER_ADDRESS = {"cf-connecting-ip": "198.51.100.23"}


@pytest.fixture
def shared(db):
    return TestClient(app, client=PROXY_PEER, headers=SHARED_ADDRESS)


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------

class TestCustomerProof:
    def test_round_trip(self):
        token = scoped_access.issue_customer_proof(WEBSITE_ID, "+60 12-345 6789", NAME, ADDRESS)
        proof = scoped_access.read_customer_proof(token, WEBSITE_ID.upper(), "60123456789")
        assert proof is not None
        assert proof.matches("  aisyah ", "12 Jalan Mawar,  Shah Alam")
        assert not proof.matches(NAME, "99 Jalan Lain")
        assert not proof.matches("Orang Lain", ADDRESS)

    @pytest.mark.parametrize("spelling", ["0123456789", "+60123456789", "60123456789", "012-345 6789"])
    def test_one_phone_number_however_it_is_written(self, spelling):
        token = scoped_access.issue_customer_proof(WEBSITE_ID, "+60 12-345 6789", NAME, ADDRESS)
        assert scoped_access.read_customer_proof(token, WEBSITE_ID, spelling) is not None
        assert scoped_access.canonical_phone(spelling) == "60123456789"
        assert set(scoped_access.phone_spellings(spelling)) == {"0123456789", "60123456789", "+60123456789"}

    def test_is_bound_to_the_restaurant_and_the_phone(self):
        token = scoped_access.issue_customer_proof(WEBSITE_ID, PHONE, NAME, ADDRESS)
        assert scoped_access.read_customer_proof(token, OTHER_WEBSITE_ID, PHONE) is None
        assert scoped_access.read_customer_proof(token, WEBSITE_ID, "0198765432") is None

    def test_expires(self):
        token = scoped_access.issue_customer_proof(WEBSITE_ID, PHONE, NAME, ADDRESS, now=1_000_000)
        just_before = 1_000_000 + scoped_access.CUSTOMER_PROOF_DAYS * 86400 - 1
        assert scoped_access.read_customer_proof(token, WEBSITE_ID, PHONE, now=just_before) is not None
        assert scoped_access.read_customer_proof(token, WEBSITE_ID, PHONE, now=just_before + 2) is None

    @pytest.mark.parametrize("mutate", [
        lambda t: t[:-2] + ("AA" if not t.endswith("AA") else "BB"),
        lambda t: t.replace("c1.", "c2.", 1),
        lambda t: ".".join([t.split(".")[0], str(int(t.split(".")[1]) + 999999), *t.split(".")[2:]]),
        lambda t: ".".join([*t.split(".")[:2], "x" * 22, t.split(".")[3]]),
        lambda t: "",
        lambda t: "not-a-proof",
        lambda t: t + "." + t,
        lambda t: "x" * 5000,
    ])
    def test_a_changed_or_made_up_proof_is_refused(self, mutate):
        token = scoped_access.issue_customer_proof(WEBSITE_ID, PHONE, NAME, ADDRESS)
        assert scoped_access.read_customer_proof(mutate(token), WEBSITE_ID, PHONE) is None

    def test_none_is_issued_without_a_usable_phone(self):
        assert scoped_access.issue_customer_proof(WEBSITE_ID, "12", NAME, ADDRESS) is None
        assert scoped_access.issue_customer_proof("", PHONE, NAME, ADDRESS) is None

    def test_reads_only_its_own_header_scheme(self):
        assert scoped_access.proof_from_authorization("Customer abc.def") == "abc.def"
        assert scoped_access.proof_from_authorization("customer   abc") == "abc"
        assert scoped_access.proof_from_authorization("Bearer abc") is None
        assert scoped_access.proof_from_authorization("") is None
        assert scoped_access.proof_from_authorization(None) is None


class TestOrderReferences:
    def test_new_references_are_random_and_never_look_counted(self):
        seen = {order_refs.new_order_number() for _ in range(500)}
        assert len(seen) == 500
        for number in seen:
            assert number.startswith("BNA-") and len(number) == 20  # the column limit
            assert not order_refs.is_counted(number)
            assert order_refs.looks_like_reference(number)

    def test_the_date_part_is_the_day_the_order_was_placed(self):
        number = order_refs.new_order_number(datetime(2026, 12, 13, 10, tzinfo=timezone.utc))
        assert number.startswith("BNA-20261213-")

    @pytest.mark.parametrize("number,counted", [
        ("BNA-20261213-0042", True),
        ("BNA-20261213-12", True),
        ("bna-20261213-0042", True),
        ("BNA-20261213-7K3QX9", False),
        ("ORD-1A2B3C4D", False),
        ("", False),
        (None, False),
    ])
    def test_which_references_are_counted(self, number, counted):
        assert order_refs.is_counted(number) is counted

    def test_counted_references_show_details_only_while_fresh(self):
        now = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
        fresh = (now - timedelta(hours=3)).isoformat()
        old = (now - timedelta(hours=25)).isoformat()
        assert order_refs.reference_shows_details("BNA-20261213-0042", fresh, now)
        assert not order_refs.reference_shows_details("BNA-20261212-0042", old, now)
        assert not order_refs.reference_shows_details("BNA-20261212-0042", None, now)
        assert not order_refs.reference_shows_details("BNA-20261212-0042", "not a date", now)
        assert order_refs.reference_shows_details("BNA-20261212-7K3QX9", old, now)

    @pytest.mark.parametrize("value", ["", "a", "../../etc", "BNA 1", "x" * 60, "BNA-1;drop", None])
    def test_things_that_are_not_references(self, value):
        assert not order_refs.looks_like_reference(value)

    def test_personal_fields_are_emptied_and_the_rest_kept(self):
        order = {"status": "delivered", "total_amount": 35.0, "customer_name": NAME, "customer_phone": PHONE,
                 "customer_email": "a@b.my", "delivery_address": ADDRESS, "delivery_latitude": 3.0,
                 "delivery_longitude": 101.0}
        cleaned = order_refs.without_personal_details(order)
        assert cleaned["status"] == "delivered" and cleaned["total_amount"] == 35.0
        assert all(cleaned[k] is None for k in order if k not in ("status", "total_amount"))
        assert order["customer_name"] == NAME  # the original is untouched
        assert order_refs.rider_without_contact({"name": "Hafiz", "phone": "019"}) == {"name": "Hafiz", "phone": ""}
        assert order_refs.rider_without_contact(None) is None


class TestDistinctLimit:
    def test_repeating_one_item_is_free_and_new_items_are_capped(self):
        limit = DistinctLimit("t", cap=3, window_seconds=60)
        for _ in range(50):
            assert limit.take("ip", "A", now=100) == 0
        assert limit.take("ip", "B", now=100) == 0
        assert limit.take("ip", "C", now=100) == 0
        assert limit.take("ip", "D", now=100) > 0
        assert limit.take("ip", "A", now=100) == 0
        assert limit.take("other", "D", now=100) == 0

    def test_the_window_slides(self):
        limit = DistinctLimit("t", cap=1, window_seconds=60)
        assert limit.take("ip", "A", now=100) == 0
        assert limit.take("ip", "B", now=130) > 0
        assert limit.take("ip", "B", now=161) == 0


# ---------------------------------------------------------------------------
# Customer lookup by phone
# ---------------------------------------------------------------------------

LOOKUP = "/api/v1/customers/lookup"


class TestCustomerLookup:
    def test_a_phone_number_alone_returns_nothing(self, api, db):
        db.add_customer()
        known = api.get(LOOKUP, params={"website_id": WEBSITE_ID, "phone": PHONE})
        unknown = api.get(LOOKUP, params={"website_id": WEBSITE_ID, "phone": "0111111111"})
        assert known.status_code == unknown.status_code == 200
        assert known.json() == unknown.json() == {"exists": False}

    def test_the_browser_that_ordered_gets_its_details_back(self, api, db):
        db.add_customer()
        r = api.get(LOOKUP, params={"website_id": WEBSITE_ID, "phone": PHONE}, headers=_customer_proof())
        assert r.status_code == 200
        body = r.json()
        assert body["exists"] is True
        assert body["customer"]["name"] == NAME and body["customer"]["address"] == ADDRESS

    def test_a_proof_does_not_open_details_it_was_not_issued_for(self, api, db):
        db.add_customer()  # the saved details belong to someone else's order
        stranger = _customer_proof(name="Orang Lain", address="1 Jalan Asing")
        r = api.get(LOOKUP, params={"website_id": WEBSITE_ID, "phone": PHONE}, headers=stranger)
        assert r.json() == {"exists": False}

    @pytest.mark.parametrize("headers", [
        _customer_proof(phone="0198765432"),
        _customer_proof(website_id=OTHER_WEBSITE_ID),
        {"Authorization": "Customer made.up.proof.value"},
        {"Authorization": "Bearer something"},
        OWNER,
    ])
    def test_other_credentials_do_not_help(self, api, db, headers):
        db.add_customer()
        r = api.get(LOOKUP, params={"website_id": WEBSITE_ID, "phone": PHONE}, headers=headers)
        assert r.status_code == 200 and r.json() == {"exists": False}

    def test_input_checks_are_unchanged(self, api, db):
        assert api.get(LOOKUP, params={"website_id": "nope", "phone": PHONE}).status_code == 400
        assert api.get(LOOKUP, params={"website_id": WEBSITE_ID, "phone": "12"}).status_code == 400
        missing = str(uuid.uuid4())
        assert api.get(LOOKUP, params={"website_id": missing, "phone": PHONE}).status_code == 404

    def test_lookups_are_paced(self, api, db):
        codes = [api.get(LOOKUP, params={"website_id": WEBSITE_ID, "phone": f"01{i:08d}"}).status_code
                 for i in range(customers_ep.lookup_limit.cap + 1)]
        assert codes[:-1] == [200] * customers_ep.lookup_limit.cap
        assert codes[-1] == 429

    def test_one_restaurants_visitors_do_not_use_up_anothers_allowance(self, shared, db):
        def lookup(website_id, i):
            return shared.get(LOOKUP, params={"website_id": website_id, "phone": f"01{i:08d}"}).status_code

        cap = customers_ep.lookup_limit.cap
        assert [lookup(WEBSITE_ID, i) for i in range(cap)] == [200] * cap
        assert lookup(WEBSITE_ID, cap) == 429
        # A customer of another restaurant, behind the same address.
        assert lookup(OTHER_WEBSITE_ID, 1) == 200

    def test_one_address_still_has_a_ceiling_across_restaurants(self, shared, db):
        sites = [str(uuid.uuid4()) for _ in range(6)]
        for site in sites:
            db.tables["websites"].append({"id": site, "user_id": OWNER_ID})
        ceiling = customers_ep.lookup_address_limit.cap
        codes = [shared.get(LOOKUP, params={"website_id": sites[i % 6], "phone": f"01{i:08d}"}).status_code
                 for i in range(ceiling + 1)]
        assert codes[:-1] == [200] * ceiling and codes[-1] == 429
        # Another address is not affected.
        other = shared.get(LOOKUP, params={"website_id": sites[0], "phone": PHONE}, headers=OTHER_ADDRESS)
        assert other.status_code == 200


class TestActiveOrders:
    URL = f"/api/v1/customers/{PHONE}/active-orders"

    def test_a_phone_number_alone_lists_no_orders(self, api, db):
        db.add_order("BNA-20261213-7K3QX9")
        r = api.get(self.URL, params={"website_id": WEBSITE_ID})
        assert r.status_code == 200 and r.json() == {"orders": []}

    def test_the_browser_that_ordered_sees_its_own_active_orders(self, api, db):
        db.add_order("BNA-20261213-7K3QX9")
        db.add_order("BNA-20261213-DONE22", status="delivered")
        db.add_order("BNA-20261213-0THER2", customer_name="Orang Lain", delivery_address="1 Jalan Asing")
        r = api.get(self.URL, params={"website_id": WEBSITE_ID}, headers=_customer_proof())
        assert r.status_code == 200
        orders = r.json()["orders"]
        assert [o["order_number"] for o in orders] == ["BNA-20261213-7K3QX9"]
        assert set(orders[0]) == {"order_number", "restaurant_name", "restaurant_subdomain", "status",
                                  "total", "created_at"}

    def test_a_proof_for_other_details_sees_nothing(self, api, db):
        db.add_order("BNA-20261213-7K3QX9")
        stranger = _customer_proof(name="Orang Lain", address="1 Jalan Asing")
        assert api.get(self.URL, params={"website_id": WEBSITE_ID}, headers=stranger).json() == {"orders": []}


# ---------------------------------------------------------------------------
# Placing an order (the legitimate customer flow, end to end)
# ---------------------------------------------------------------------------

def _order_body(**overrides):
    body = {
        "website_id": WEBSITE_ID, "customer_name": NAME, "customer_phone": PHONE,
        "delivery_address": ADDRESS, "delivery_latitude": 3.07, "delivery_longitude": 101.5,
        "items": [{"menu_item_id": ITEM_ID, "quantity": 3}], "payment_method": "cod",
    }
    body.update(overrides)
    return body


class TestPlacingAnOrder:
    def test_the_order_gets_a_random_reference(self, api, db):
        first = api.post("/api/v1/delivery/orders", json=_order_body())
        second = api.post("/api/v1/delivery/orders", json=_order_body())
        assert first.status_code == second.status_code == 200, first.text
        numbers = [first.json()["order_number"], second.json()["order_number"]]
        assert numbers[0] != numbers[1]
        for number in numbers:
            assert number.startswith("BNA-") and not order_refs.is_counted(number)
        assert [o["order_number"] for o in db.tables["delivery_orders"]] == numbers

    def test_totals_are_still_the_servers(self, api, db):
        body = api.post("/api/v1/delivery/orders", json=_order_body()).json()
        assert float(body["subtotal"]) == 30.0
        assert float(body["delivery_fee"]) == 5.0
        assert float(body["total_amount"]) == 35.0

    def test_the_customer_can_then_be_recognised_and_track_the_order(self, api, db):
        placed = api.post("/api/v1/delivery/orders", json=_order_body()).json()
        proof = {"Authorization": f"Customer {placed['customer_token']}"}

        looked_up = api.get(LOOKUP, params={"website_id": WEBSITE_ID, "phone": PHONE}, headers=proof).json()
        assert looked_up["exists"] is True and looked_up["customer"]["address"] == ADDRESS

        active = api.get(f"/api/v1/customers/{PHONE}/active-orders", params={"website_id": WEBSITE_ID},
                         headers=proof).json()
        assert [o["order_number"] for o in active["orders"]] == [placed["order_number"]]

        tracked = api.get(f"/api/v1/delivery/orders/{placed['order_number']}/track")
        assert tracked.status_code == 200
        assert tracked.json()["order"]["delivery_address"] == ADDRESS
        assert tracked.json()["order"]["customer_phone"]


# ---------------------------------------------------------------------------
# Order lookup by reference
# ---------------------------------------------------------------------------

def _track(api, number):
    return api.get(f"/api/v1/delivery/orders/{number}/track")


class TestTracking:
    def test_a_random_reference_shows_the_full_view(self, api, db):
        db.add_order("BNA-20261101-7K3QX9", age_hours=400)
        body = _track(api, "BNA-20261101-7K3QX9").json()
        assert body["order"]["customer_name"] == NAME
        assert body["order"]["delivery_address"] == ADDRESS
        assert body["rider"]["phone"] == "0190000000"

    def test_a_fresh_counted_reference_still_shows_the_full_view(self, api, db):
        db.add_order("BNA-20261213-0042", age_hours=2)
        body = _track(api, "BNA-20261213-0042").json()
        assert body["order"]["delivery_address"] == ADDRESS
        assert body["rider"]["phone"] == "0190000000"

    def test_an_old_counted_reference_keeps_progress_but_not_personal_details(self, api, db):
        db.add_order("BNA-20261101-0042", age_hours=400, status="delivered")
        r = _track(api, "BNA-20261101-0042")
        assert r.status_code == 200
        body = r.json()
        order = body["order"]
        assert order["status"] == "delivered" and order["total_amount"] == 35.0
        assert order["order_number"] == "BNA-20261101-0042"
        for field in ("customer_name", "customer_phone", "customer_email", "delivery_address",
                      "delivery_latitude", "delivery_longitude"):
            assert order[field] is None, field
        assert body["rider"]["name"] == "Hafiz" and body["rider"]["phone"] == ""
        assert PHONE not in r.text and ADDRESS not in r.text and "0190000000" not in r.text

    def test_unknown_and_malformed_references_get_the_same_answer(self, api, db):
        unknown = _track(api, "BNA-20261213-ZZZZZZ")
        malformed = _track(api, "x" * 60)
        assert unknown.status_code == malformed.status_code == 404
        assert unknown.json() == malformed.json() == {"detail": "Order not found"}

    def test_following_one_order_is_never_slowed_down(self, api, db):
        db.add_order("BNA-20261213-7K3QX9")
        codes = {_track(api, "BNA-20261213-7K3QX9").status_code for _ in range(60)}
        assert codes == {200}

    def test_trying_many_references_is_slowed_down(self, api, db):
        cap = delivery_ep.order_unknown_limit.cap
        codes = [_track(api, f"BNA-20261213-{i:04d}").status_code for i in range(cap + 1)]
        assert codes[:-1] == [404] * cap
        assert codes[-1] == 429
        db.add_order("BNA-20261213-7K3QX9")
        assert _track(api, "BNA-20261213-7K3QX9").status_code == 429

    def test_guessing_gets_no_further_by_finding_a_real_order_now_and_then(self, api, db):
        cap = delivery_ep.order_unknown_limit.cap
        for i in range(5):
            db.add_order(f"BNA-20261213-REAL{i:02d}")
            assert _track(api, f"BNA-20261213-REAL{i:02d}").status_code == 200
        codes = [_track(api, f"BNA-20261213-{i:04d}").status_code for i in range(cap + 1)]
        assert codes[:-1] == [404] * cap and codes[-1] == 429

    def test_an_order_already_being_followed_stays_open(self, api, db):
        db.add_order("BNA-20261213-7K3QX9")
        assert _track(api, "BNA-20261213-7K3QX9").status_code == 200
        cap = delivery_ep.order_unknown_limit.cap
        assert [_track(api, f"BNA-20261213-{i:04d}").status_code for i in range(cap)] == [404] * cap
        assert _track(api, "BNA-20261213-NEW001").status_code == 429
        assert _track(api, "BNA-20261213-7K3QX9").status_code == 200

    def test_customers_behind_one_address_each_follow_their_own_order(self, shared, db):
        """More customers than one restaurant's allowance, spread over
        several restaurants, all behind one address."""
        cap = delivery_ep.order_lookup_limit.cap
        sites = [WEBSITE_ID, OTHER_WEBSITE_ID, str(uuid.uuid4())]
        numbers = []
        for s, site in enumerate(sites):
            for i in range(cap):
                number = f"BNA-20261213-C{s}X{i:03d}"
                db.add_order(number, website_id=site)
                numbers.append(number)
        assert len(numbers) > cap
        assert {_track(shared, n).status_code for n in numbers} == {200}
        # ...and each page keeps polling its order.
        assert {_track(shared, n).status_code for n in numbers[:5] * 3} == {200}

    def test_one_restaurant_and_address_has_its_own_allowance(self, shared, db):
        cap = delivery_ep.order_lookup_limit.cap
        for i in range(cap + 1):
            db.add_order(f"BNA-20261213-A{i:04d}")
        db.add_order("BNA-20261213-OTHER1", website_id=OTHER_WEBSITE_ID)
        codes = [_track(shared, f"BNA-20261213-A{i:04d}").status_code for i in range(cap + 1)]
        assert codes[:-1] == [200] * cap and codes[-1] == 429
        assert _track(shared, "BNA-20261213-OTHER1").status_code == 200

    def test_guessing_from_a_shared_address_is_as_limited_as_before(self, shared, db):
        cap = delivery_ep.order_unknown_limit.cap
        codes = [_track(shared, f"BNA-20261213-{i:04d}").status_code for i in range(cap + 1)]
        assert codes[:-1] == [404] * cap and codes[-1] == 429
        # Another address is not affected.
        db.add_order("BNA-20261213-7K3QX9")
        assert shared.get("/api/v1/delivery/orders/BNA-20261213-7K3QX9/track",
                          headers=OTHER_ADDRESS).status_code == 200

    def test_one_address_has_a_ceiling_across_restaurants(self, shared, db):
        ceiling = delivery_ep.order_lookup_address_limit.cap
        per_site = delivery_ep.order_lookup_limit.cap
        numbers = []
        for i in range(ceiling + 1):
            number = f"BNA-20261213-W{i:05d}"
            db.add_order(number, website_id=f"site-{i // per_site}")
            numbers.append(number)
        codes = [_track(shared, n).status_code for n in numbers]
        assert codes[:-1] == [200] * ceiling and codes[-1] == 429

    def test_the_short_status_view_follows_the_same_rule(self, api, db):
        db.add_order("BNA-20261101-0042", age_hours=400)
        db.add_order("BNA-20261101-7K3QX9", age_hours=400)
        old = api.get("/api/v1/delivery/orders/BNA-20261101-0042/status").json()
        new = api.get("/api/v1/delivery/orders/BNA-20261101-7K3QX9/status").json()
        assert old["status"] == "pending" and old["rider"]["phone"] == ""
        assert new["rider"]["phone"] == "0190000000"
        assert api.get("/api/v1/delivery/orders/BNA-20261101-9999/status").status_code == 404

    def test_the_legacy_lookup_follows_the_same_rule(self, api, db):
        db.add_order("BNA-20261101-0042", age_hours=400)
        db.add_order("ORD-1A2B3C4D", age_hours=400)
        old = api.get("/api/orders/BNA-20261101-0042")
        assert old.status_code == 200 and old.json()["success"] is True
        assert old.json()["order"]["status"] == "pending"
        assert old.json()["order"]["customer_phone"] is None
        assert ADDRESS not in old.text
        assert api.get("/api/orders/ORD-1A2B3C4D").json()["order"]["delivery_address"] == ADDRESS
        assert api.get("/api/orders/ORD-00000000").status_code == 404


class TestCancelling:
    def _cancel(self, api, number, headers=None):
        return api.post(f"/api/v1/delivery/orders/{number}/cancel", headers=headers or {})

    def test_a_counted_reference_alone_cannot_cancel(self, api, db):
        order = db.add_order("BNA-20261213-0042")
        r = self._cancel(api, "BNA-20261213-0042")
        assert r.status_code == 404 and r.json() == {"detail": "Order not found"}
        assert order["status"] == "pending"

    def test_another_restaurant_cannot_cancel_it_either(self, api, db):
        order = db.add_order("BNA-20261213-0042")
        assert self._cancel(api, "BNA-20261213-0042", OTHER_OWNER).status_code == 404
        assert self._cancel(api, "BNA-20261213-0042", RIDER).status_code == 404
        assert order["status"] == "pending"

    def test_the_owning_restaurant_can(self, api, db):
        order = db.add_order("BNA-20261213-0042")
        r = self._cancel(api, "BNA-20261213-0042", OWNER)
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        assert order["status"] == "cancelled"

    def test_a_customer_holding_a_random_reference_can(self, api, db):
        order = db.add_order("BNA-20261213-7K3QX9")
        assert self._cancel(api, "BNA-20261213-7K3QX9").status_code == 200
        assert order["status"] == "cancelled"

    def test_an_order_already_being_prepared_cannot_be_cancelled(self, api, db):
        db.add_order("BNA-20261213-7K3QX9", status="preparing")
        assert self._cancel(api, "BNA-20261213-7K3QX9").status_code == 400

    def test_guessing_references_is_slowed_down(self, api, db):
        cap = delivery_ep.order_unknown_limit.cap
        codes = [self._cancel(api, f"BNA-20261213-A{i:04d}").status_code for i in range(cap + 1)]
        assert codes[:-1] == [404] * cap and codes[-1] == 429

    def test_counted_references_that_cannot_be_cancelled_count_as_guesses(self, api, db):
        cap = delivery_ep.order_unknown_limit.cap
        for i in range(cap + 1):
            db.add_order(f"BNA-20261213-{i:04d}")
        codes = [self._cancel(api, f"BNA-20261213-{i:04d}").status_code for i in range(cap + 1)]
        assert codes[:-1] == [404] * cap and codes[-1] == 429


# ---------------------------------------------------------------------------
# Chat: who may act as whom
# ---------------------------------------------------------------------------

def _send(api, headers=None, **overrides):
    body = {"conversation_id": CONVERSATION_ID, "sender_type": "customer", "sender_id": "customer_1",
            "sender_name": NAME, "message_type": "text", "message_text": "Hai"}
    body.update(overrides)
    return api.post("/api/v1/chat/messages/send", json=body, headers=headers or {})


class TestChatRoles:
    def test_role_names(self):
        assert chat_roles.claimed_role("Customer") == "customer"
        assert chat_roles.claimed_role("restaurant") == chat_roles.claimed_role("owner") == "owner"
        assert chat_roles.claimed_role("rider") == "rider"
        for name in ("system", "admin", "", None, "owner "[::-1]):
            assert chat_roles.claimed_role(name) == ""

    def test_a_customer_sends_a_message_without_a_login(self, api, db):
        r = _send(api)
        assert r.status_code == 200 and r.json()["status"] == "sent"
        assert [(m["sender_type"], m["message_text"]) for m in db.messages()] == [("customer", "Hai")]

    def test_a_customer_message_is_plain_text_only(self, api, db):
        r = _send(api, message_type="payment", media_url="https://example.com/x.png",
                  metadata={"status": "verified", "amount": 1})
        assert r.status_code == 200
        stored = db.messages()[0]
        assert stored["message_type"] == "text" and stored["sender_type"] == "customer"
        assert "media_url" not in stored and "metadata" not in stored

    @pytest.mark.parametrize("sender_type", ["owner", "restaurant", "rider", "system", "admin", ""])
    def test_no_other_role_without_proof(self, api, db, sender_type):
        assert _send(api, sender_type=sender_type).status_code == 403
        assert db.messages() == []

    def test_the_owning_restaurant_replies(self, api, db):
        r = _send(api, OWNER, sender_type="owner", message_text="Pesanan sedang disediakan")
        assert r.status_code == 200
        assert db.messages()[0]["sender_type"] == "owner"

    def test_another_restaurant_cannot_reply_in_this_conversation(self, api, db):
        assert _send(api, OTHER_OWNER, sender_type="owner").status_code == 403
        assert db.messages() == []

    def test_a_restaurant_login_cannot_post_as_the_system(self, api, db):
        assert _send(api, OWNER, sender_type="system").status_code == 403

    def test_riders_need_a_rider_login_for_this_restaurant(self, api, db):
        assert _send(api, RIDER, sender_type="rider").status_code == 200
        assert _send(api, OTHER_RIDER, sender_type="rider").status_code == 403
        assert _send(api, OWNER, sender_type="rider").status_code == 403
        assert _send(api, RIDER, sender_type="owner").status_code == 403
        assert [m["sender_type"] for m in db.messages()] == ["rider"]

    def test_nothing_is_stored_for_a_conversation_that_does_not_exist(self, api, db):
        assert _send(api, conversation_id=str(uuid.uuid4())).status_code == 404
        assert _send(api, conversation_id="not-an-id").status_code == 404
        assert db.messages() == []

    def test_very_long_messages_are_cut(self, api, db):
        _send(api, message_text="a" * 10000)
        assert len(db.messages()[0]["message_text"]) == chat_roles.MAX_MESSAGE_CHARS

    def test_customer_messages_are_paced_per_conversation(self, api, db):
        cap = chat_ep.chat_message_limit.cap
        codes = [_send(api).status_code for _ in range(cap + 1)]
        assert codes[:-1] == [200] * cap and codes[-1] == 429
        assert _send(api, OWNER, sender_type="owner").status_code == 200  # a login is not paced

    def test_customers_behind_one_address_do_not_slow_each_other_down(self, shared, db):
        other = str(uuid.uuid4())
        db.tables["chat_conversations"].append(
            {"id": other, "website_id": OTHER_WEBSITE_ID, "customer_phone": "0198887777", "status": "active"})
        cap = chat_ep.chat_message_limit.cap
        assert [_send(shared).status_code for _ in range(cap)] == [200] * cap
        assert _send(shared).status_code == 429
        # Another customer, another restaurant, the same address.
        assert _send(shared, conversation_id=other).status_code == 200
        url = "/api/v1/chat/messages"
        assert shared.post(url, json={"conversation_id": other, "message_text": "Hai",
                                      "sender_type": "customer"}).status_code == 200

    def test_one_address_has_a_ceiling_across_conversations(self, shared, db):
        ceiling = chat_ep.chat_message_address_limit.cap
        per_conversation = chat_ep.chat_message_limit.cap
        ids = [str(uuid.uuid4()) for _ in range(ceiling // per_conversation + 1)]
        for conversation_id in ids:
            db.tables["chat_conversations"].append(
                {"id": conversation_id, "website_id": WEBSITE_ID, "customer_phone": PHONE, "status": "active"})
        codes = [_send(shared, conversation_id=ids[i // per_conversation]).status_code for i in range(ceiling + 1)]
        assert codes[:-1] == [200] * ceiling and codes[-1] == 429
        assert _send(shared, headers=OTHER_ADDRESS, conversation_id=ids[-1]).status_code == 200

    def test_a_made_up_conversation_gets_no_allowance(self, shared, db):
        assert _send(shared, conversation_id=str(uuid.uuid4())).status_code == 404
        assert db.messages() == []

    def test_the_simple_message_route_follows_the_same_rule(self, api, db):
        url = "/api/v1/chat/messages"
        body = {"conversation_id": CONVERSATION_ID, "message_text": "Hai"}
        assert api.post(url, json={**body, "sender_type": "customer"}).status_code == 200
        assert api.post(url, json={**body, "sender_type": "restaurant"}).status_code == 403
        assert api.post(url, json={**body, "sender_type": "restaurant"}, headers=OTHER_OWNER).status_code == 403
        assert api.post(url, json={**body, "sender_type": "restaurant"}, headers=OWNER).status_code == 200
        assert [m["sender_type"] for m in db.messages()] == ["customer", "owner"]

    def test_the_legacy_message_route_follows_the_same_rule(self, api, db):
        url = f"/api/chat/conversations/{CONVERSATION_ID}/messages"
        assert api.post(url, json={"message": "Hai", "sender_type": "customer"}).status_code == 200
        assert api.post(url, json={"message": "Hai", "sender_type": "owner"}).status_code == 403
        assert api.post(url, json={"message": "Hai", "sender_type": "system"}).status_code == 403
        assert api.post(url, json={"message": "Hai", "sender_type": "owner"}, headers=OWNER).status_code == 200
        missing = f"/api/chat/conversations/{uuid.uuid4()}/messages"
        assert api.post(missing, json={"message": "Hai"}).status_code == 404
        assert [m["sender_type"] for m in db.messages()] == ["customer", "owner"]

    def test_marking_read(self, api, db):
        url = "/api/v1/chat/messages/mark-read"
        body = {"conversation_id": CONVERSATION_ID}
        assert api.post(url, json={**body, "user_type": "customer"}).status_code == 200
        assert api.post(url, json={**body, "user_type": "owner"}).status_code == 403
        assert api.post(url, json={**body, "user_type": "owner"}, headers=OTHER_OWNER).status_code == 403
        assert api.post(url, json={**body, "user_type": "owner"}, headers=OWNER).status_code == 200
        assert api.post(url, json={"conversation_id": str(uuid.uuid4()), "user_type": "customer"}).status_code == 404


class TestConversationManagement:
    CLOSE = f"/api/v1/chat/conversations/{CONVERSATION_ID}/close"
    ADD_RIDER = f"/api/v1/chat/conversations/{CONVERSATION_ID}/add-rider"
    BY_ORDER = f"/api/v1/chat/conversations/order/{ORDER_ID}"

    def _status(self, db):
        return db.tables["chat_conversations"][0]["status"]

    def test_closing_needs_the_owning_restaurant(self, api, db):
        assert api.post(self.CLOSE).status_code in (401, 403)
        assert api.post(self.CLOSE, headers=OTHER_OWNER).status_code == 403
        assert api.post(self.CLOSE, headers=RIDER).status_code == 403
        assert self._status(db) == "active" and db.messages() == []

    def test_the_owning_restaurant_closes_it(self, api, db):
        r = api.post(self.CLOSE, headers=OWNER)
        assert r.status_code == 200 and r.json() == {"status": "closed"}
        assert self._status(db) == "closed"

    def test_closing_an_unknown_conversation(self, api, db):
        assert api.post(f"/api/v1/chat/conversations/{uuid.uuid4()}/close", headers=OWNER).status_code == 404

    def test_adding_a_rider_needs_the_owning_restaurant(self, api, db):
        params = {"rider_id": RIDER_ID, "rider_name": "Hafiz"}
        assert api.post(self.ADD_RIDER, params=params).status_code in (401, 403)
        assert api.post(self.ADD_RIDER, params=params, headers=OTHER_OWNER).status_code == 403
        assert db.tables.get("chat_participants", []) == [] and db.messages() == []
        assert api.post(self.ADD_RIDER, params=params, headers=OWNER).status_code == 200
        assert db.tables["chat_participants"][0]["user_id"] == RIDER_ID

    def test_finding_a_conversation_by_order_needs_the_owning_restaurant(self, api, db):
        assert api.get(self.BY_ORDER).status_code in (401, 403)
        assert api.get(self.BY_ORDER, headers=OTHER_OWNER).json() == {"conversation": None, "exists": False}
        mine = api.get(self.BY_ORDER, headers=OWNER).json()
        assert mine["exists"] is True and mine["conversation"]["id"] == CONVERSATION_ID


# ---------------------------------------------------------------------------
# Rider position
# ---------------------------------------------------------------------------

class TestRiderLocation:
    URL = "/api/v1/chat/rider/update-location"

    def _body(self, **overrides):
        body = {"rider_id": RIDER_ID, "order_id": ORDER_ID, "latitude": 3.07, "longitude": 101.5}
        body.update(overrides)
        return body

    def _assign(self, db, rider_id=RIDER_ID):
        return db.add_order("BNA-20261213-7K3QX9", id=ORDER_ID, rider_id=rider_id)

    def test_needs_a_rider_login(self, api, db):
        self._assign(db)
        assert api.post(self.URL, json=self._body()).status_code in (401, 403)
        assert api.post(self.URL, json=self._body(), headers=OWNER).status_code == 403
        assert db.tables.get("rider_locations", []) == []

    def test_a_rider_cannot_report_for_another_rider(self, api, db):
        self._assign(db)
        assert api.post(self.URL, json=self._body(), headers=OTHER_RIDER).status_code == 403
        assert api.post(self.URL, json=self._body(rider_id=OTHER_RIDER_ID), headers=RIDER).status_code == 403
        assert db.tables.get("rider_locations", []) == []

    def test_only_for_an_order_assigned_to_that_rider(self, api, db):
        self._assign(db, rider_id=OTHER_RIDER_ID)
        assert api.post(self.URL, json=self._body(), headers=RIDER).status_code == 403
        assert api.post(self.URL, json=self._body(order_id="not-an-id"), headers=RIDER).status_code == 403
        assert db.tables.get("rider_locations", []) == []

    def test_coordinates_must_be_real(self, api, db):
        self._assign(db)
        assert api.post(self.URL, json=self._body(latitude=123.0), headers=RIDER).status_code == 400

    def test_the_assigned_rider_updates_the_position(self, api, db):
        self._assign(db)
        r = api.post(self.URL, json=self._body(), headers=RIDER)
        assert r.status_code == 200 and r.json() == {"status": "updated"}
        assert db.tables["rider_locations"][0]["latitude"] == 3.07
        assert db.tables["riders"][0]["current_latitude"] == 3.07


# ---------------------------------------------------------------------------
# Chat socket
# ---------------------------------------------------------------------------

def _token(headers):
    return headers["Authorization"].split(" ", 1)[1]


class TestChatSocket:
    def _url(self, role, who="someone"):
        return f"/api/v1/chat/ws/{CONVERSATION_ID}/{role}/{who}"

    def test_a_customer_chats_without_a_login(self, api, db):
        with api.websocket_connect(self._url("customer", "customer_1")) as ws:
            ws.send_json({"type": "message", "message_text": "Hai", "message_type": "payment",
                          "metadata": {"status": "verified"}, "media_url": "https://example.com/x.png"})
            assert ws.receive_json()["type"] == "new_message"
        stored = db.messages()[0]
        assert stored["sender_type"] == "customer" and stored["message_type"] == "text"
        assert "metadata" not in stored and "media_url" not in stored

    @pytest.mark.parametrize("role", ["owner", "rider", "system"])
    def test_other_roles_must_prove_themselves_first(self, api, db, role):
        with api.websocket_connect(self._url(role)) as ws:
            ws.send_json({"type": "message", "message_text": "Pembayaran disahkan"})
            assert ws.receive_json() == {"type": "error", "code": "auth_required"}
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}
        assert db.messages() == []

    def test_the_owning_restaurant_signs_in_and_replies(self, api, db):
        with api.websocket_connect(self._url("owner", OWNER_ID)) as ws:
            ws.send_json({"type": "auth", "token": _token(OWNER)})
            assert ws.receive_json() == {"type": "auth_result", "ok": True}
            ws.send_json({"type": "message", "message_text": "Baik"})
            assert ws.receive_json()["type"] == "new_message"
        assert [(m["sender_type"], m["message_text"]) for m in db.messages()] == [("owner", "Baik")]

    @pytest.mark.parametrize("role,headers", [
        ("owner", OTHER_OWNER), ("owner", RIDER), ("rider", OTHER_RIDER), ("rider", OWNER), ("system", OWNER),
    ])
    def test_the_wrong_login_is_refused(self, api, db, role, headers):
        with api.websocket_connect(self._url(role)) as ws:
            ws.send_json({"type": "auth", "token": _token(headers)})
            assert ws.receive_json() == {"type": "auth_result", "ok": False}
            ws.send_json({"type": "message", "message_text": "Hai"})
            assert ws.receive_json() == {"type": "error", "code": "auth_required"}
        assert db.messages() == []

    def test_a_made_up_token_is_refused(self, api, db):
        with api.websocket_connect(self._url("owner")) as ws:
            ws.send_json({"type": "auth", "token": "not.a.token"})
            assert ws.receive_json() == {"type": "auth_result", "ok": False}

    def test_a_rider_signs_in(self, api, db):
        with api.websocket_connect(self._url("rider", RIDER_ID)) as ws:
            ws.send_json({"type": "auth", "token": _token(RIDER)})
            assert ws.receive_json() == {"type": "auth_result", "ok": True}
            ws.send_json({"type": "message", "message_text": "Dalam perjalanan"})
            assert ws.receive_json()["type"] == "new_message"
        assert db.messages()[0]["sender_type"] == "rider"
