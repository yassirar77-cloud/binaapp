"""Delivery and rider flows that broke in ordinary use.

  1. A rider logs in with their phone number however the owner typed it.
  2. A rider only moves an order forward, and never one that is over.
  3. Table (dine-in) orders are not offered to riders.
  4. A rider who has delivered orders can still be deleted; one who is
     carrying an order cannot.
  5. A rider's position and movement history are not public.
  6. The owner's rider list can include riders that are switched off.
  7. A customer cannot cancel an order the kitchen has started on.
"""

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import delivery as delivery_ep
from app.core.security import create_access_token
from app.core.supabase import get_supabase_client
from app.main import app

WEBSITE_ID = "33333333-3333-3333-3333-333333333333"
OTHER_WEBSITE_ID = "44444444-4444-4444-4444-444444444444"
OWNER_ID = "owner-user-1"
OTHER_OWNER_ID = "owner-user-2"
RIDER_ID = "66666666-6666-6666-6666-666666666666"
ORDER_ID = "99999999-9999-9999-9999-999999999999"
PASSWORD = "rahsia123"


def _like(pattern, value):
    """SQL ILIKE with % wildcards."""
    import re

    regex = "^" + ".*".join(re.escape(part) for part in pattern.split("%")) + "$"
    return re.match(regex, str(value or ""), re.IGNORECASE | re.DOTALL) is not None


class _Not:
    def __init__(self, query):
        self.query = query

    def in_(self, col, vals):
        self.query.filters.append(lambda r, c=col, v=tuple(vals): r.get(c) not in v)
        return self.query

    def is_(self, col, val):
        self.query.filters.append(lambda r, c=col: r.get(c) is not None)
        return self.query


class _Query:
    def __init__(self, db, table):
        self.db, self.table = db, table
        self.op, self.payload = "select", None
        self.filters, self._limit = [], None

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

    def delete(self, **k):
        self.op = "delete"
        return self

    def eq(self, col, val):
        self.filters.append(lambda r, c=col, v=val: r.get(c) == v)
        return self

    def in_(self, col, vals):
        self.filters.append(lambda r, c=col, v=tuple(vals): r.get(c) in v)
        return self

    def is_(self, col, val):
        self.filters.append(lambda r, c=col: r.get(c) is None)
        return self

    def ilike(self, col, pattern):
        self.filters.append(lambda r, c=col, p=pattern: _like(p, r.get(c)))
        return self

    def gte(self, col, val):
        self.filters.append(lambda r, c=col, v=val: (r.get(c) or "") >= v)
        return self

    def order(self, *a, **k):
        return self

    def limit(self, n):
        self._limit = n
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            payloads = self.payload if isinstance(self.payload, list) else [self.payload]
            out = []
            for payload in payloads:
                row = dict(payload)
                row.setdefault("id", str(uuid.uuid4()))
                rows.append(row)
                out.append(dict(row))
            return SimpleNamespace(data=out, count=len(out))
        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            for row in matched:
                row.update(self.payload)
        if self.op == "delete":
            if self.table == "riders":
                # The foreign keys the real tables have (no ON DELETE).
                for row in matched:
                    for other in ("delivery_orders", "chat_conversations"):
                        if any(o.get("rider_id") == row["id"] for o in self.db.tables.get(other, [])):
                            raise RuntimeError(
                                f'update or delete on table "riders" violates foreign key constraint on "{other}"'
                            )
            for row in matched:
                rows.remove(row)
        if self._limit is not None:
            matched = matched[: self._limit]
        return SimpleNamespace(data=[dict(r) for r in matched], count=len(matched))


class Db:
    def __init__(self):
        self.tables = {
            "websites": [
                {"id": WEBSITE_ID, "user_id": OWNER_ID, "business_name": "Kedai Ali"},
                {"id": OTHER_WEBSITE_ID, "user_id": OTHER_OWNER_ID, "business_name": "Lain"},
            ],
            "riders": [],
            "delivery_orders": [],
            "chat_conversations": [],
        }

    def table(self, name):
        return _Query(self, name)

    def add_rider(self, phone="0123456789", **overrides):
        row = {
            "id": RIDER_ID, "website_id": WEBSITE_ID, "name": "Hafiz", "phone": phone,
            "password_hash": delivery_ep.hash_password(PASSWORD), "is_active": True, "is_online": False,
            "vehicle_type": "motorcycle", "vehicle_plate": "BKX 1234", "email": None, "photo_url": None,
            "vehicle_model": None, "current_latitude": None, "current_longitude": None,
            "last_location_update": None, "total_deliveries": 0, "rating": 5.0, "total_ratings": 0,
            "created_at": "2026-12-01T00:00:00+00:00",
        }
        row.update(overrides)
        self.tables["riders"].append(row)
        return row

    def add_order(self, status="ready", **overrides):
        row = {
            "id": ORDER_ID, "order_number": "BNA-20261213-7K3QX9", "website_id": WEBSITE_ID,
            "status": status, "rider_id": RIDER_ID, "payment_method": "cod",
            "customer_name": "Aisyah", "customer_phone": "+60123456789", "customer_email": None,
            "delivery_address": "12 Jalan Mawar", "delivery_latitude": 3.07, "delivery_longitude": 101.5,
            "delivery_notes": None, "subtotal": 30.0, "delivery_fee": 5.0, "total_amount": 35.0,
            "payment_status": "pending", "payment_received": None, "created_at": "2026-12-13T02:00:00+00:00",
            "confirmed_at": None, "ready_at": None, "picked_up_at": None, "delivered_at": None,
            "estimated_prep_time": 30, "estimated_delivery_time": 30, "order_items": [],
        }
        row.update(overrides)
        self.tables["delivery_orders"].append(row)
        return row

    def order(self, order_id=ORDER_ID):
        return next(o for o in self.tables["delivery_orders"] if o["id"] == order_id)


def _bearer(**claims):
    return {"Authorization": f"Bearer {create_access_token(data=claims)}"}


OWNER = _bearer(sub=OWNER_ID, email="owner@example.my")
OTHER_OWNER = _bearer(sub=OTHER_OWNER_ID, email="other@example.my")
RIDER = _bearer(sub=RIDER_ID, role="rider", website_id=WEBSITE_ID)
OTHER_RIDER = _bearer(sub="77777777-7777-7777-7777-777777777777", role="rider")


@pytest.fixture
def db():
    fake = Db()
    app.dependency_overrides[get_supabase_client] = lambda: fake
    delivery_ep.rider_login_limit.reset()
    delivery_ep.rider_login_address_limit.reset()
    for limit in (delivery_ep.order_lookup_limit, delivery_ep.order_lookup_daily_limit,
                  delivery_ep.order_unknown_limit, delivery_ep.order_unknown_daily_limit,
                  delivery_ep.order_lookup_address_limit, delivery_ep.order_lookup_address_daily_limit):
        limit.reset()
    yield fake
    app.dependency_overrides.pop(get_supabase_client, None)


@pytest.fixture
def api(db):
    return TestClient(app)


# ---------------------------------------------------------------------------
# 1. Rider login
# ---------------------------------------------------------------------------

class TestRiderLogin:
    URL = "/api/v1/delivery/riders/login"

    def _login(self, api, phone, password=PASSWORD):
        return api.post(self.URL, json={"phone": phone, "password": password})

    @pytest.mark.parametrize("stored", ["0123456789", "012-345 6789", "+60123456789", "60123456789", "+60 12-345 6789"])
    @pytest.mark.parametrize("typed", ["0123456789", "+60123456789", "60123456789", "123456789"])
    def test_the_number_matches_however_it_was_written(self, api, db, stored, typed):
        db.add_rider(phone=stored)
        r = self._login(api, typed)
        assert r.status_code == 200, r.text
        assert r.json()["rider"]["id"] == RIDER_ID and r.json()["token"]
        assert "password_hash" not in r.json()["rider"]

    def test_a_different_number_or_a_wrong_password_is_refused(self, api, db):
        db.add_rider(phone="0123456789")
        assert self._login(api, "0123456780").status_code == 401
        assert self._login(api, "01234567890").status_code == 401
        assert self._login(api, "0123456789", "salah-kata").status_code == 401
        assert self._login(api, "12").status_code == 401

    def test_one_number_at_two_restaurants_is_told_apart_by_password(self, api, db):
        db.add_rider(phone="0123456789", id="aaaaaaaa-0000-0000-0000-000000000001",
                     password_hash=delivery_ep.hash_password("lain-sekali"), website_id=OTHER_WEBSITE_ID)
        db.add_rider(phone="012-345 6789")
        r = self._login(api, "0123456789")
        assert r.status_code == 200 and r.json()["rider"]["id"] == RIDER_ID

    def test_a_switched_off_rider_cannot_log_in(self, api, db):
        db.add_rider(is_active=False)
        assert self._login(api, "0123456789").status_code == 403

    def test_guessing_passwords_is_slowed_down(self, api, db):
        db.add_rider()
        codes = [self._login(api, "0123456789", f"teka-{n}").status_code for n in range(12)]
        assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]
        # ... and the right password does not get through the brake either.
        assert self._login(api, "0123456789").status_code == 429


# ---------------------------------------------------------------------------
# 2. Rider status updates
# ---------------------------------------------------------------------------

class TestRiderMovesAnOrderForwardOnly:
    URL = f"/api/v1/delivery/riders/{RIDER_ID}/orders/{ORDER_ID}/status"

    def _set(self, api, status, **extra):
        return api.put(self.URL, json={"status": status, **extra}, headers=RIDER)

    def test_the_normal_run(self, api, db):
        db.add_rider()
        db.add_order("ready")
        for step in ("picked_up", "delivering", "delivered"):
            r = self._set(api, step, payment_received=True)
            assert r.status_code == 200, r.text
            assert db.order()["status"] == step
        assert db.order()["payment_received"] is True

    @pytest.mark.parametrize("over", ["cancelled", "rejected", "completed"])
    def test_an_order_that_is_over_stays_over(self, api, db, over):
        db.add_rider()
        db.add_order(over)
        for step in ("picked_up", "delivering", "delivered"):
            assert self._set(api, step).status_code == 409
        assert db.order()["status"] == over

    def test_no_going_back_and_no_skipping_the_pickup(self, api, db):
        db.add_rider()
        db.add_order("delivered")
        assert self._set(api, "picked_up").status_code == 409
        db.order()["status"] = "ready"
        assert self._set(api, "delivered").status_code == 409
        assert db.order()["status"] == "ready"

    def test_a_repeated_tap_is_harmless(self, api, db):
        db.add_rider()
        db.add_order("picked_up", picked_up_at="2026-12-13T03:00:00")
        r = self._set(api, "picked_up")
        assert r.status_code == 200 and r.json()["new_status"] == "picked_up"
        assert db.order()["picked_up_at"] == "2026-12-13T03:00:00"


# ---------------------------------------------------------------------------
# 3. Dine-in orders and the rider feed
# ---------------------------------------------------------------------------

class TestRiderFeed:
    URL = f"/api/v1/delivery/riders/{RIDER_ID}/orders"

    def _table_order(self, db):
        return db.add_order("pending", id="aaaaaaaa-0000-0000-0000-00000000d1e1", rider_id=None,
                            delivery_address="Makan di kedai · Meja 7", delivery_latitude=None,
                            delivery_longitude=None)

    def test_only_deliveries_are_offered(self, api, db):
        db.add_rider()
        db.add_order("pending", rider_id=None)
        self._table_order(db)
        r = api.get(self.URL, headers=RIDER)
        assert r.status_code == 200, r.text
        assert [o["id"] for o in r.json()["available"]] == [ORDER_ID]

    def test_a_table_order_cannot_be_accepted_or_given_a_rider(self, api, db):
        db.add_rider()
        table = self._table_order(db)
        r = api.post(f"/api/v1/delivery/riders/{RIDER_ID}/orders/{table['id']}/accept", headers=RIDER)
        assert r.status_code == 409
        r = api.put(f"/api/v1/delivery/orders/{table['id']}/assign-rider", json={"rider_id": RIDER_ID}, headers=OWNER)
        assert r.status_code == 409
        assert db.order(table["id"])["rider_id"] is None and db.order(table["id"])["status"] == "pending"

    def test_a_finished_order_is_not_given_a_rider(self, api, db):
        db.add_rider()
        db.add_order("cancelled", rider_id=None)
        r = api.put(f"/api/v1/delivery/orders/{ORDER_ID}/assign-rider", json={"rider_id": RIDER_ID}, headers=OWNER)
        assert r.status_code == 409 and db.order()["rider_id"] is None

    def test_an_order_cancelled_meanwhile_is_not_revived_by_accepting(self, api, db, monkeypatch):
        db.add_rider()
        db.add_order("pending", rider_id=None)
        real = _Query.execute

        def cancel_before_the_claim(query):
            if query.table == "delivery_orders" and query.op == "update":
                db.order()["status"] = "cancelled"
            return real(query)

        monkeypatch.setattr(_Query, "execute", cancel_before_the_claim)
        r = api.post(f"/api/v1/delivery/riders/{RIDER_ID}/orders/{ORDER_ID}/accept", headers=RIDER)
        assert r.status_code == 409
        assert db.order()["status"] == "cancelled" and db.order()["rider_id"] is None

    def test_a_switched_off_rider_is_logged_out(self, api, db):
        db.add_rider(is_active=False)
        db.add_order("pending", rider_id=None)
        assert api.get(self.URL, headers=RIDER).status_code == 401


# ---------------------------------------------------------------------------
# 4. Deleting a rider
# ---------------------------------------------------------------------------

class TestDeleteRider:
    URL = f"/api/v1/delivery/riders/{RIDER_ID}"

    def test_a_rider_with_past_deliveries_can_be_deleted(self, api, db):
        db.add_rider()
        db.add_order("completed")
        db.tables["chat_conversations"].append({"id": "c1", "order_id": ORDER_ID, "rider_id": RIDER_ID})
        r = api.delete(self.URL, headers=OWNER)
        assert r.status_code == 200, r.text
        assert db.tables["riders"] == []
        assert db.order()["rider_id"] is None and db.order()["status"] == "completed"

    def test_a_rider_carrying_an_order_is_kept(self, api, db):
        db.add_rider()
        db.add_order("delivering")
        r = api.delete(self.URL, headers=OWNER)
        assert r.status_code == 409 and "BNA-20261213-7K3QX9" in r.json()["detail"]
        assert len(db.tables["riders"]) == 1 and db.order()["rider_id"] == RIDER_ID

    def test_another_restaurant_cannot_delete_it(self, api, db):
        db.add_rider()
        assert api.delete(self.URL, headers=OTHER_OWNER).status_code == 403
        assert len(db.tables["riders"]) == 1


# ---------------------------------------------------------------------------
# 5. A rider's position
# ---------------------------------------------------------------------------

class TestRiderPositionIsNotPublic:
    @pytest.mark.parametrize("path", ["location", "location/history"])
    def test_who_may_read_it(self, api, db, path):
        db.add_rider(current_latitude=3.07, current_longitude=101.5)
        url = f"/api/v1/delivery/riders/{RIDER_ID}/{path}"
        assert api.get(url).status_code in (401, 403)
        assert api.get(url, headers=OTHER_OWNER).status_code == 403
        assert api.get(url, headers=OTHER_RIDER).status_code == 403
        assert api.get(url, headers=OWNER).status_code == 200
        assert api.get(url, headers=RIDER).status_code == 200

    def test_the_history_has_a_ceiling(self, api, db):
        db.add_rider()
        url = f"/api/v1/delivery/riders/{RIDER_ID}/location/history"
        assert api.get(url, params={"limit": 100000}, headers=OWNER).status_code == 422


# ---------------------------------------------------------------------------
# 6. The owner's rider list
# ---------------------------------------------------------------------------

class TestOwnerRiderList:
    URL = f"/api/v1/delivery/admin/websites/{WEBSITE_ID}/riders"

    def test_switched_off_riders_are_listed_for_management_only(self, api, db, monkeypatch):
        monkeypatch.setenv("SUPABASE_SERVICE_KEY", "service-key")
        monkeypatch.setattr(delivery_ep, "get_supabase_client", lambda: db)
        db.add_rider(is_active=False)
        assert api.get(self.URL, headers=OWNER).json() == []
        listed = api.get(self.URL, params={"include_inactive": "true"}, headers=OWNER)
        assert listed.status_code == 200, listed.text
        assert [r["id"] for r in listed.json()] == [RIDER_ID]

    def test_someone_elses_list_is_refused_not_an_error(self, api, db, monkeypatch):
        monkeypatch.setenv("SUPABASE_SERVICE_KEY", "service-key")
        monkeypatch.setattr(delivery_ep, "get_supabase_client", lambda: db)
        assert api.get(self.URL, headers=OTHER_OWNER).status_code == 403
        orders_url = f"/api/v1/delivery/website/{WEBSITE_ID}/orders"
        assert api.get(orders_url, headers=OTHER_OWNER).status_code == 403


# ---------------------------------------------------------------------------
# 7. Customer cancellation
# ---------------------------------------------------------------------------

class TestCustomerCancel:
    URL = "/api/v1/delivery/orders/BNA-20261213-7K3QX9/cancel"

    def test_a_pending_order_is_cancelled(self, api, db):
        db.add_order("pending", rider_id=None)
        assert api.post(self.URL).status_code == 200
        assert db.order()["status"] == "cancelled"

    def test_not_once_the_kitchen_has_started(self, api, db, monkeypatch):
        db.add_order("confirmed", rider_id=None)
        real = _Query.execute

        def kitchen_starts_first(query):
            if query.table == "delivery_orders" and query.op == "update":
                db.order()["status"] = "preparing"
            return real(query)

        monkeypatch.setattr(_Query, "execute", kitchen_starts_first)
        assert api.post(self.URL).status_code == 400
        assert db.order()["status"] == "preparing"
