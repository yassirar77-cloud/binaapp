"""Order amounts are decided on the server, from the restaurant's own menu.

What must hold:

  1. A price, subtotal, delivery fee, total or discount sent by the browser
     is never stored.
  2. Every ordered item must be on the menu of the website being ordered
     from. An item of another restaurant is refused, by id and by name.
  3. A line cannot reduce the bill (negative, zero or fractional quantity).
  4. Honest orders keep working, on both order routes, with the response
     shape the published pages already read.
"""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.core.supabase import get_supabase_client
from app.main import app
from app.services import order_pricing as op
from tests.test_promotions_and_dine_in import (
    ITEM_ID,
    OTHER_WEBSITE_ID,
    WEBSITE_ID,
    FakeDb,
    _order_body,
)

OTHER_ITEM_ID = "66666666-6666-6666-6666-666666666666"
TEH_ID = "77777777-7777-7777-7777-777777777777"
LEGACY_ROUTES = ["/api/orders", "/api/delivery/orders"]

MENU = [
    {"id": ITEM_ID, "website_id": WEBSITE_ID, "name": "Nasi Lemak", "price": 10.0},
    {"id": TEH_ID, "website_id": WEBSITE_ID, "name": "Teh Tarik", "price": 2.5},
    {"id": OTHER_ITEM_ID, "website_id": OTHER_WEBSITE_ID, "name": "Air Kosong", "price": 0.1},
]


# ---------------------------------------------------------------------------
# Pure pricing
# ---------------------------------------------------------------------------

class TestLinePricing:
    def test_the_menu_price_is_used_not_the_browser_price(self):
        lines, subtotal = op.price_lines(
            [{"name": "Nasi Lemak", "price": 0.01, "quantity": 3}], MENU, WEBSITE_ID)
        assert subtotal == Decimal("30.00")
        assert lines == [{"menu_item_id": ITEM_ID, "name": "Nasi Lemak",
                          "price": 10.0, "quantity": 3, "total": 30.0}]

    def test_names_match_the_way_a_page_may_have_printed_them(self):
        _, subtotal = op.price_lines(
            [{"name": "  nasi   LEMAK ", "quantity": 1}], MENU, WEBSITE_ID)
        assert subtotal == Decimal("10.00")

    def test_an_item_of_another_restaurant_is_refused_by_name(self):
        with pytest.raises(op.PricingError) as err:
            op.price_lines([{"name": "Air Kosong", "quantity": 1}], MENU, WEBSITE_ID)
        assert err.value.code == "ITEM_NOT_ON_MENU"

    def test_an_item_of_another_restaurant_is_refused_by_id(self):
        with pytest.raises(op.PricingError) as err:
            op.price_lines([{"menu_item_id": OTHER_ITEM_ID, "quantity": 1}], MENU, WEBSITE_ID)
        assert err.value.code == "ITEM_NOT_ON_MENU"

    def test_a_foreign_id_does_not_ride_in_on_a_local_name(self):
        # The id is foreign; the name is local. The local dish is what gets
        # priced — never the foreign row.
        lines, subtotal = op.price_lines(
            [{"menu_item_id": OTHER_ITEM_ID, "name": "Nasi Lemak", "quantity": 1}],
            MENU, WEBSITE_ID)
        assert subtotal == Decimal("10.00")
        assert lines[0]["menu_item_id"] == ITEM_ID

    def test_rows_of_another_website_are_ignored_even_if_passed_in(self):
        # A caller that forgot the website filter must not leak items in.
        with pytest.raises(op.PricingError):
            op.price_lines([{"name": "Air Kosong", "quantity": 1}], MENU, WEBSITE_ID)
        _, subtotal = op.price_lines(
            [{"name": "Air Kosong", "quantity": 1}], MENU, OTHER_WEBSITE_ID)
        assert subtotal == Decimal("0.10")

    def test_an_invented_item_is_refused(self):
        with pytest.raises(op.PricingError):
            op.price_lines([{"name": "Lobster Percuma", "price": 0, "quantity": 1}],
                           MENU, WEBSITE_ID)

    @pytest.mark.parametrize("quantity", [
        -1, 0, 0.5, "-3", "1e3", "abc", None, True, 501, 10**9, [], {}, "1.5", float("nan"),
    ])
    def test_a_line_cannot_reduce_or_distort_the_bill(self, quantity):
        with pytest.raises(op.PricingError) as err:
            op.price_lines([{"name": "Nasi Lemak", "quantity": quantity}], MENU, WEBSITE_ID)
        assert err.value.code == "BAD_QUANTITY"

    @pytest.mark.parametrize("quantity,expected", [(1, "10.00"), ("2", "20.00"), (3.0, "30.00")])
    def test_quantities_a_browser_really_sends(self, quantity, expected):
        _, subtotal = op.price_lines(
            [{"name": "Nasi Lemak", "quantity": quantity}], MENU, WEBSITE_ID)
        assert subtotal == Decimal(expected)

    def test_the_old_qty_key_is_understood(self):
        _, subtotal = op.price_lines([{"name": "Teh Tarik", "qty": 2}], MENU, WEBSITE_ID)
        assert subtotal == Decimal("5.00")

    @pytest.mark.parametrize("items", [[], None, "x", {}, [None], ["Nasi Lemak"]])
    def test_an_empty_or_malformed_order_is_refused(self, items):
        with pytest.raises(op.PricingError):
            op.price_lines(items, MENU, WEBSITE_ID)

    def test_too_many_lines_are_refused(self):
        with pytest.raises(op.PricingError) as err:
            op.price_lines([{"name": "Teh Tarik", "quantity": 1}] * 101, MENU, WEBSITE_ID)
        assert err.value.code == "TOO_MANY_ITEMS"

    def test_two_dishes_with_one_name_can_only_take_a_real_price(self):
        menu = MENU + [{"id": "big", "website_id": WEBSITE_ID, "name": "Teh Tarik", "price": 4.0}]
        _, small = op.price_lines([{"name": "Teh Tarik", "price": 2.5, "quantity": 1}], menu, WEBSITE_ID)
        _, large = op.price_lines([{"name": "Teh Tarik", "price": "4.00", "quantity": 1}], menu, WEBSITE_ID)
        assert (small, large) == (Decimal("2.50"), Decimal("4.00"))
        with pytest.raises(op.PricingError):
            op.price_lines([{"name": "Teh Tarik", "price": 0.01, "quantity": 1}], menu, WEBSITE_ID)

    def test_a_menu_row_without_a_usable_price_cannot_be_ordered(self):
        menu = [{"id": "x", "website_id": WEBSITE_ID, "name": "Rosak", "price": None},
                {"id": "y", "website_id": WEBSITE_ID, "name": "Negatif", "price": -5}]
        for name in ("Rosak", "Negatif"):
            with pytest.raises(op.PricingError):
                op.price_lines([{"name": name, "quantity": 1}], menu, WEBSITE_ID)

    def test_cents_add_up_exactly(self):
        menu = [{"id": "c", "website_id": WEBSITE_ID, "name": "Kuih", "price": 0.1}]
        _, subtotal = op.price_lines([{"name": "Kuih", "quantity": 3}], menu, WEBSITE_ID)
        assert subtotal == Decimal("0.30")

    @pytest.mark.parametrize("value", [None, True, "abc", -1, float("nan"), float("inf"), "1e999"])
    def test_money_rejects_what_is_not_an_amount(self, value):
        assert op.money(value) is None


class TestDeliveryFee:
    ZONES = [
        {"id": "z-near", "website_id": WEBSITE_ID, "name": "Seksyen 7", "fee_cents": 300, "active": True},
        {"id": "z-far", "website_id": WEBSITE_ID, "name": "Klang", "fee_cents": 800, "active": True},
        {"id": "z-off", "website_id": WEBSITE_ID, "name": "Tutup", "fee_cents": 0, "active": False},
        {"id": "z-other", "website_id": OTHER_WEBSITE_ID, "name": "Percuma", "fee_cents": 0, "active": True},
    ]

    def test_the_picked_area_selects_one_of_the_shops_own_zones(self):
        assert op.resolve_delivery_fee(self.ZONES, None, WEBSITE_ID, zone_id="z-near") == Decimal("3.00")
        assert op.resolve_delivery_fee(self.ZONES, None, WEBSITE_ID, area=" klang ") == Decimal("8.00")

    def test_an_unknown_area_pays_the_highest_fee(self):
        assert op.resolve_delivery_fee(self.ZONES, None, WEBSITE_ID, zone_id="default",
                                       area="Kawasan Delivery") == Decimal("8.00")
        assert op.resolve_delivery_fee(self.ZONES, None, WEBSITE_ID) == Decimal("8.00")

    def test_another_shops_free_zone_cannot_be_picked(self):
        assert op.resolve_delivery_fee(self.ZONES, None, WEBSITE_ID, zone_id="z-other",
                                       area="Percuma") == Decimal("8.00")

    def test_an_inactive_zone_cannot_be_picked(self):
        assert op.resolve_delivery_fee(self.ZONES, None, WEBSITE_ID, zone_id="z-off") == Decimal("8.00")

    def test_no_zones_means_the_shops_default_fee(self):
        assert op.resolve_delivery_fee([], {"default_delivery_fee": "7.50"}, WEBSITE_ID) == Decimal("7.50")
        assert op.resolve_delivery_fee([], {"default_delivery_fee": 0}, WEBSITE_ID) == Decimal("0.00")

    def test_no_records_at_all_means_the_server_default(self):
        assert op.resolve_delivery_fee(None, None, WEBSITE_ID) == op.DEFAULT_DELIVERY_FEE
        assert op.resolve_delivery_fee([], {"default_delivery_fee": None}, WEBSITE_ID) == op.DEFAULT_DELIVERY_FEE

    def test_a_broken_zone_row_is_skipped(self):
        zones = [{"id": "bad", "website_id": WEBSITE_ID, "name": "X", "fee_cents": -100, "active": True},
                 {"id": "bad2", "website_id": WEBSITE_ID, "name": "Y", "fee_cents": None, "active": True}]
        assert op.resolve_delivery_fee(zones, None, WEBSITE_ID, zone_id="bad") == op.DEFAULT_DELIVERY_FEE


# ---------------------------------------------------------------------------
# Legacy order route (the script baked into older published sites)
# ---------------------------------------------------------------------------

@pytest.fixture
def legacy_db(monkeypatch):
    fake = FakeDb()
    fake.tables["menu_items"] = [dict(row) for row in MENU]
    fake.tables["delivery_zones"] = [
        {"id": "z-1", "website_id": WEBSITE_ID, "name": "Shah Alam", "fee_cents": 500, "active": True},
        {"id": "z-free", "website_id": OTHER_WEBSITE_ID, "name": "Percuma", "fee_cents": 0, "active": True},
    ]
    monkeypatch.setattr(main_module, "supabase", fake)
    return fake


@pytest.fixture
def client():
    return TestClient(app)


def _legacy_body(**overrides):
    # Exactly what the inline ordering script posts.
    body = {
        "website_id": WEBSITE_ID,
        "customer_name": "Aisyah",
        "customer_phone": "0123456789",
        "delivery_address": "12 Jalan Mawar, Shah Alam",
        "delivery_area": "Shah Alam",
        "notes": "",
        "delivery_zone_id": "z-1",
        "items": [{"name": "Nasi Lemak", "price": 10, "quantity": 3}],
        "subtotal": 30,
        "delivery_fee": 5,
        "total_amount": 35,
        "payment_method": "cod",
    }
    body.update(overrides)
    return body


def _stored(fake):
    orders = fake.tables.get("delivery_orders", [])
    assert len(orders) == 1
    return orders[0]


@pytest.mark.parametrize("route", LEGACY_ROUTES)
class TestLegacyOrderRoute:
    def test_an_honest_order_is_stored_as_before(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body())
        assert resp.status_code == 200, resp.text
        data = resp.json()
        # The keys the published pages read.
        assert data["success"] is True
        assert data["order_number"].startswith("ORD-")
        assert data["order_id"]
        assert data["message_ms"] == "Pesanan berjaya dibuat"
        assert data["price_adjusted"] is False
        assert (data["subtotal"], data["delivery_fee"], data["total_amount"]) == (30.0, 5.0, 35.0)
        order = _stored(legacy_db)
        assert (order["subtotal"], order["delivery_fee"], order["total_amount"]) == (30.0, 5.0, 35.0)
        assert order["website_id"] == WEBSITE_ID
        assert order["customer_name"] == "Aisyah"
        assert order["delivery_area"] == "Shah Alam"
        assert order["status"] == "pending"

    def test_manipulated_prices_and_totals_are_not_stored(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body(
            items=[{"name": "Nasi Lemak", "price": 0.01, "quantity": 3}],
            subtotal=0.03, delivery_fee=0, total_amount=0.03))
        assert resp.status_code == 200, resp.text
        order = _stored(legacy_db)
        assert (order["subtotal"], order["delivery_fee"], order["total_amount"]) == (30.0, 5.0, 35.0)
        assert order["items"] == [{"menu_item_id": ITEM_ID, "name": "Nasi Lemak",
                                   "price": 10.0, "quantity": 3, "total": 30.0}]
        data = resp.json()
        assert data["price_adjusted"] is True
        assert data["total_amount"] == 35.0

    @pytest.mark.parametrize("field,value", [
        ("total_amount", 0), ("total_amount", -100), ("total_amount", "free"),
        ("total_amount", "1e999"), ("total_amount", "NaN"), ("total_amount", [1]),
        ("subtotal", 0), ("delivery_fee", 0), ("delivery_fee", -30),
    ])
    def test_no_single_amount_from_the_browser_survives(self, client, legacy_db, route, field, value):
        resp = client.post(route, json=_legacy_body(**{field: value}))
        assert resp.status_code == 200, resp.text
        order = _stored(legacy_db)
        assert (order["subtotal"], order["delivery_fee"], order["total_amount"]) == (30.0, 5.0, 35.0)

    def test_a_discount_sent_by_the_browser_is_ignored(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body(
            discount=30, discount_amount=30, voucher_discount=30, loyalty_discount=30))
        assert resp.status_code == 200, resp.text
        order = _stored(legacy_db)
        assert order["total_amount"] == 35.0
        assert not {"discount", "discount_amount", "voucher_discount", "loyalty_discount"} & set(order)

    def test_an_item_of_another_restaurant_is_refused(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body(
            items=[{"name": "Air Kosong", "price": 0.1, "quantity": 1}]))
        assert resp.status_code == 400
        assert resp.json()["code"] == "ITEM_NOT_ON_MENU"
        assert resp.json()["success"] is False and resp.json()["error_ms"]
        assert not legacy_db.tables.get("delivery_orders")

    def test_another_restaurants_item_id_is_refused(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body(
            items=[{"menu_item_id": OTHER_ITEM_ID, "quantity": 1}]))
        assert resp.status_code == 400
        assert not legacy_db.tables.get("delivery_orders")

    def test_another_restaurants_free_zone_cannot_be_claimed(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body(
            delivery_zone_id="z-free", delivery_area="Percuma", delivery_fee=0, total_amount=30))
        assert resp.status_code == 200, resp.text
        assert _stored(legacy_db)["delivery_fee"] == 5.0

    @pytest.mark.parametrize("quantity", [-3, 0, 0.5, "x"])
    def test_a_line_that_would_reduce_the_bill_is_refused(self, client, legacy_db, route, quantity):
        resp = client.post(route, json=_legacy_body(items=[
            {"name": "Nasi Lemak", "price": 10, "quantity": 3},
            {"name": "Teh Tarik", "price": 2.5, "quantity": quantity},
        ]))
        assert resp.status_code == 400
        assert resp.json()["code"] == "BAD_QUANTITY"
        assert not legacy_db.tables.get("delivery_orders")

    def test_items_sent_as_a_json_string_still_work(self, client, legacy_db, route):
        # Some mobile browsers post the cart as a string.
        resp = client.post(route, json=_legacy_body(
            items='[{"name": "Teh Tarik", "price": 2.5, "quantity": "2"}]',
            subtotal="5", delivery_fee="5", total_amount="10"))
        assert resp.status_code == 200, resp.text
        assert _stored(legacy_db)["total_amount"] == 10.0
        assert resp.json()["price_adjusted"] is False

    @pytest.mark.parametrize("website_id,status,code", [
        ("", 400, "INVALID_WEBSITE_ID"),
        ("not-a-uuid", 400, "INVALID_WEBSITE_ID"),
        ("99999999-9999-9999-9999-999999999999", 404, "WEBSITE_NOT_FOUND"),
    ])
    def test_the_website_must_exist(self, client, legacy_db, route, website_id, status, code):
        resp = client.post(route, json=_legacy_body(website_id=website_id))
        assert resp.status_code == status
        assert resp.json()["code"] == code
        assert not legacy_db.tables.get("delivery_orders")

    def test_ordering_from_one_shop_cannot_be_filed_under_another(self, client, legacy_db, route):
        # Shop B's id with shop A's dish: B does not sell it.
        resp = client.post(route, json=_legacy_body(website_id=OTHER_WEBSITE_ID))
        assert resp.status_code == 400
        assert not legacy_db.tables.get("delivery_orders")

    def test_an_empty_cart_is_refused(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body(items=[], total_amount=0))
        assert resp.status_code == 400
        assert resp.json()["code"] == "EMPTY_ORDER"

    def test_missing_customer_fields_are_still_reported_first(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body(customer_name=""))
        assert resp.status_code == 400
        assert resp.json()["missing_fields"]

    def test_a_database_error_does_not_reach_the_customer(self, client, legacy_db, route):
        legacy_db.fail_on = {"insert": ("delivery_orders",)}
        resp = client.post(route, json=_legacy_body())
        assert resp.status_code == 500
        assert "simulated" not in resp.text and "delivery_orders" not in resp.text


# ---------------------------------------------------------------------------
# Current order route
# ---------------------------------------------------------------------------

@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    fake.tables["menu_items"] = [dict(row) for row in MENU]
    app.dependency_overrides[get_supabase_client] = lambda: fake
    # No WhatsApp traffic from tests.
    from app.api.v1.endpoints import delivery
    for name in ("notify_owner_new_order", "notify_customer_order_placed",
                 "notify_customer_status_update"):
        monkeypatch.setattr(delivery, name, lambda *a, **k: True)
    yield fake
    app.dependency_overrides.pop(get_supabase_client, None)


@pytest.fixture
def api(db):
    return TestClient(app)


class TestCurrentOrderRoute:
    def test_an_item_id_from_another_restaurant_is_refused(self, api, db):
        resp = api.post("/api/v1/delivery/orders", json=_order_body(items=[
            {"menu_item_id": OTHER_ITEM_ID, "quantity": 100}]))
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Some menu items not found"
        assert not db.tables.get("delivery_orders")
        assert not db.tables.get("order_items")

    def test_one_foreign_item_refuses_the_whole_order(self, api, db):
        resp = api.post("/api/v1/delivery/orders", json=_order_body(items=[
            {"menu_item_id": ITEM_ID, "quantity": 1},
            {"menu_item_id": OTHER_ITEM_ID, "quantity": 1}]))
        assert resp.status_code == 400
        assert not db.tables.get("delivery_orders")

    def test_the_other_restaurant_can_still_sell_its_own_item(self, api, db):
        resp = api.post("/api/v1/delivery/orders", json=_order_body(
            website_id=OTHER_WEBSITE_ID,
            items=[{"menu_item_id": OTHER_ITEM_ID, "quantity": 10}]))
        assert resp.status_code == 200, resp.text
        assert db.tables["delivery_orders"][0]["subtotal"] == 1.0

    def test_amounts_sent_by_the_browser_are_ignored(self, api, db):
        resp = api.post("/api/v1/delivery/orders", json=_order_body(
            items=[{"menu_item_id": ITEM_ID, "quantity": 3, "unit_price": 0.01,
                    "price": 0.01, "total_price": 0.03}],
            subtotal=0.03, delivery_fee=0, total_amount=0.03,
            discount_amount=30, loyalty_discount=30))
        assert resp.status_code == 200, resp.text
        order = db.tables["delivery_orders"][0]
        assert (order["subtotal"], order["delivery_fee"], order["total_amount"]) == (30.0, 5.0, 35.0)
        assert "discount_amount" not in order and "loyalty_discount" not in order
        line = db.tables["order_items"][0]
        assert (line["unit_price"], line["total_price"]) == (10.0, 30.0)

    def test_a_zone_id_sent_by_the_browser_does_not_set_the_fee(self, api, db):
        resp = api.post("/api/v1/delivery/orders", json=_order_body(delivery_zone_id="free-zone"))
        assert resp.status_code == 200, resp.text
        order = db.tables["delivery_orders"][0]
        assert order["delivery_zone_id"] == "zone-1"
        assert order["delivery_fee"] == 5.0

    @pytest.mark.parametrize("quantity", [-1, 0, 1.5])
    def test_a_quantity_that_would_reduce_the_bill_is_refused(self, api, db, quantity):
        resp = api.post("/api/v1/delivery/orders", json=_order_body(items=[
            {"menu_item_id": ITEM_ID, "quantity": 3},
            {"menu_item_id": ITEM_ID, "quantity": quantity}]))
        assert resp.status_code == 422
        assert not db.tables.get("delivery_orders")
