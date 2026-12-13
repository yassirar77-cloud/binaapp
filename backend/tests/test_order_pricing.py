"""Order amounts are decided on the server, from the restaurant's own menu.

What must hold:

  1. A price, subtotal, delivery fee, total or discount sent by the browser
     is never stored.
  2. Every ordered item must be on the menu of the website being ordered
     from. An item of another restaurant is refused, by id and by name.
  3. A line cannot reduce the bill (negative, zero or fractional quantity).
  4. Honest orders keep working, on both order routes, with the response
     shape the published pages already read.
  5. A delivery fee is never made up: when the restaurant's records do not
     settle it, the order is refused with a reason the customer can act on.
  6. An order whose total is not the one the customer was shown is not
     placed until the customer has seen the server's total.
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

    def _refused(self, code, *args, **kwargs):
        with pytest.raises(op.PricingError) as refusal:
            op.resolve_delivery_fee(*args, **kwargs)
        assert refusal.value.code == code and refusal.value.status_code == 409
        assert refusal.value.message and "TIDAK" in refusal.value.message_ms
        return refusal.value

    def test_the_picked_area_selects_one_of_the_shops_own_zones(self):
        near = op.resolve_delivery_fee(self.ZONES, None, WEBSITE_ID, zone_id="z-near")
        far = op.resolve_delivery_fee(self.ZONES, None, WEBSITE_ID, area=" klang ")
        assert (near.fee, near.source) == (Decimal("3.00"), "zone")
        assert (far.fee, far.source) == (Decimal("8.00"), "zone")

    def test_an_unknown_area_is_refused_when_the_zones_charge_differently(self):
        self._refused("DELIVERY_AREA_NOT_RECOGNISED", self.ZONES, None, WEBSITE_ID,
                      zone_id="default", area="Kawasan Delivery")
        self._refused("DELIVERY_AREA_NOT_RECOGNISED", self.ZONES, None, WEBSITE_ID)
        # The saved default is not used to paper over zones that disagree.
        self._refused("DELIVERY_AREA_NOT_RECOGNISED", self.ZONES, {"default_delivery_fee": "1.00"}, WEBSITE_ID)

    def test_an_unknown_area_takes_the_fee_every_zone_charges(self):
        zones = [dict(z, fee_cents=400) for z in self.ZONES[:2]] + self.ZONES[2:]
        decision = op.resolve_delivery_fee(zones, None, WEBSITE_ID, zone_id="1", area="Kawasan Delivery")
        assert (decision.fee, decision.source) == (Decimal("4.00"), "zones_same_fee")

    def test_another_shops_free_zone_cannot_be_picked(self):
        self._refused("DELIVERY_AREA_NOT_RECOGNISED", self.ZONES, None, WEBSITE_ID,
                      zone_id="z-other", area="Percuma")

    def test_an_inactive_zone_cannot_be_picked(self):
        self._refused("DELIVERY_AREA_NOT_RECOGNISED", self.ZONES, None, WEBSITE_ID, zone_id="z-off")

    def test_no_zones_means_the_shops_saved_fee(self):
        saved = op.resolve_delivery_fee([], {"default_delivery_fee": "7.50"}, WEBSITE_ID)
        assert (saved.fee, saved.source) == (Decimal("7.50"), "settings")
        # Free delivery is a fee the restaurant saved, not a missing one.
        free = op.resolve_delivery_fee([], {"default_delivery_fee": 0}, WEBSITE_ID)
        assert (free.fee, free.source) == (Decimal("0.00"), "settings")

    def test_no_records_at_all_is_refused_not_priced(self):
        self._refused("DELIVERY_FEE_NOT_SET", None, None, WEBSITE_ID)
        self._refused("DELIVERY_FEE_NOT_SET", [], {"default_delivery_fee": None}, WEBSITE_ID)
        self._refused("DELIVERY_FEE_NOT_SET", [], {"default_delivery_fee": "free"}, WEBSITE_ID)
        self._refused("DELIVERY_FEE_NOT_SET", [], {"default_delivery_fee": -5}, WEBSITE_ID)
        assert not hasattr(op, "DEFAULT_DELIVERY_FEE")

    def test_another_shops_settings_are_not_used(self):
        self._refused("DELIVERY_FEE_NOT_SET", [],
                      {"website_id": OTHER_WEBSITE_ID, "default_delivery_fee": 0}, WEBSITE_ID)

    def test_a_broken_zone_row_is_skipped(self):
        zones = [{"id": "bad", "website_id": WEBSITE_ID, "name": "X", "fee_cents": -100, "active": True},
                 {"id": "bad2", "website_id": WEBSITE_ID, "name": "Y", "fee_cents": None, "active": True}]
        self._refused("DELIVERY_FEE_NOT_SET", zones, None, WEBSITE_ID, zone_id="bad")

    def test_collection_by_the_customer_is_the_only_fee_free_case_without_a_record(self):
        decision = op.resolve_delivery_fee(self.ZONES, None, WEBSITE_ID, fulfillment=op.PICKUP)
        assert (decision.fee, decision.source) == (Decimal("0.00"), "pickup")
        assert op.resolve_delivery_fee(None, None, WEBSITE_ID, fulfillment=op.PICKUP).fee == Decimal("0.00")


class TestAgreedTotal:
    @pytest.mark.parametrize("body,agreed", [
        ({"total_amount": 35}, True),
        ({"total_amount": "35.00"}, True),
        ({"total_amount": 34.99}, False),
        ({"total_amount": 0}, False),
        ({"total_amount": None}, False),
        ({"total_amount": "NaN"}, False),
        ({}, False),
        ("35", False),
        # A page that has shown the customer the new total says so.
        ({"total_amount": 33, "confirmed_total": 35}, True),
        ({"total_amount": 35, "confirmed_total": 33}, False),
        ({"total_amount": 33, "confirmed_total": "yes"}, False),
    ])
    def test_only_a_figure_equal_to_the_servers_total_counts(self, body, agreed):
        assert op.agreed_total(body, Decimal("35.00")) is agreed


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
        assert data["price_confirmed"] is False
        assert (data["subtotal"], data["delivery_fee"], data["total_amount"]) == (30.0, 5.0, 35.0)
        order = _stored(legacy_db)
        assert (order["subtotal"], order["delivery_fee"], order["total_amount"]) == (30.0, 5.0, 35.0)
        assert order["website_id"] == WEBSITE_ID
        assert order["customer_name"] == "Aisyah"
        assert order["delivery_area"] == "Shah Alam"
        assert order["status"] == "pending"

    def _not_placed(self, resp, legacy_db, code="PRICE_CHANGED"):
        assert resp.status_code == 409, resp.text
        data = resp.json()
        assert data["success"] is False and data["code"] == code
        assert data["error"] and "TIDAK" in data["error_ms"]
        assert not legacy_db.tables.get("delivery_orders")
        return data

    def test_manipulated_prices_and_totals_place_no_order(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body(
            items=[{"name": "Nasi Lemak", "price": 0.01, "quantity": 3}],
            subtotal=0.03, delivery_fee=0, total_amount=0.03))
        data = self._not_placed(resp, legacy_db)
        assert data["review_required"] is True
        assert data["pricing"] == {
            "items": [{"menu_item_id": ITEM_ID, "name": "Nasi Lemak", "price": 10.0, "quantity": 3, "total": 30.0}],
            "subtotal": 30.0, "delivery_fee": 5.0, "total_amount": 35.0,
        }
        # A page that cannot read the structure shows this text as it is.
        assert "RM35.00" in data["error_ms"] and "Pesan Delivery" in data["error_ms"]
        assert "0.03" not in resp.text

    @pytest.mark.parametrize("value", [0, -100, "free", "1e999", "NaN", [1], None, 34.99, 350])
    def test_a_total_that_is_not_the_servers_places_no_order(self, client, legacy_db, route, value):
        self._not_placed(client.post(route, json=_legacy_body(total_amount=value)), legacy_db)

    @pytest.mark.parametrize("field,value", [("subtotal", 0), ("delivery_fee", 0), ("delivery_fee", -30)])
    def test_the_parts_sent_by_the_browser_are_never_stored(self, client, legacy_db, route, field, value):
        resp = client.post(route, json=_legacy_body(**{field: value}))
        assert resp.status_code == 200, resp.text
        order = _stored(legacy_db)
        assert (order["subtotal"], order["delivery_fee"], order["total_amount"]) == (30.0, 5.0, 35.0)

    def test_a_menu_price_changed_since_the_page_was_published(self, client, legacy_db, route):
        legacy_db.tables["menu_items"][0]["price"] = 12.0
        data = self._not_placed(client.post(route, json=_legacy_body()), legacy_db)
        assert data["pricing"]["total_amount"] == 41.0 and "RM41.00" in data["error_ms"]

    def test_the_customer_agrees_to_the_new_total_and_orders_again(self, client, legacy_db, route):
        legacy_db.tables["menu_items"][0]["price"] = 12.0
        review = self._not_placed(client.post(route, json=_legacy_body()), legacy_db)
        resp = client.post(route, json=_legacy_body(confirmed_total=review["pricing"]["total_amount"]))
        assert resp.status_code == 200, resp.text
        assert resp.json()["price_confirmed"] is True and resp.json()["total_amount"] == 41.0
        order = _stored(legacy_db)
        assert (order["subtotal"], order["delivery_fee"], order["total_amount"]) == (36.0, 5.0, 41.0)
        assert order["items"][0]["price"] == 12.0

    def test_confirming_some_other_amount_places_no_order(self, client, legacy_db, route):
        for confirmed in (0.03, 34.99, "ok", -35):
            self._not_placed(client.post(route, json=_legacy_body(confirmed_total=confirmed)), legacy_db)

    def test_confirming_does_not_carry_the_browsers_prices_in(self, client, legacy_db, route):
        resp = client.post(route, json=_legacy_body(
            items=[{"name": "Nasi Lemak", "price": 0.01, "quantity": 3}],
            subtotal=0.03, delivery_fee=0, total_amount=0.03, confirmed_total=35))
        assert resp.status_code == 200, resp.text
        order = _stored(legacy_db)
        assert (order["subtotal"], order["delivery_fee"], order["total_amount"]) == (30.0, 5.0, 35.0)
        assert order["items"][0]["price"] == 10.0

    def test_no_fee_on_record_places_no_order(self, client, legacy_db, route):
        legacy_db.tables["delivery_zones"] = []
        data = self._not_placed(client.post(route, json=_legacy_body()), legacy_db, "DELIVERY_FEE_NOT_SET")
        assert "pricing" not in data and "5.00" not in data["error_ms"]
        # Agreeing to a total does not help: there is no fee to agree to.
        self._not_placed(client.post(route, json=_legacy_body(confirmed_total=35)), legacy_db,
                         "DELIVERY_FEE_NOT_SET")

    def test_the_restaurants_saved_fee_is_used_when_it_has_no_zones(self, client, legacy_db, route):
        legacy_db.tables["delivery_zones"] = []
        legacy_db.tables["delivery_settings"] = [{"website_id": WEBSITE_ID, "default_delivery_fee": 4.0}]
        review = self._not_placed(client.post(route, json=_legacy_body()), legacy_db)
        assert review["pricing"]["delivery_fee"] == 4.0 and review["pricing"]["total_amount"] == 34.0
        resp = client.post(route, json=_legacy_body(delivery_fee=4, total_amount=34))
        assert resp.status_code == 200, resp.text
        assert _stored(legacy_db)["delivery_fee"] == 4.0

    def test_zones_with_different_fees_need_an_area_the_restaurant_knows(self, client, legacy_db, route):
        legacy_db.tables["delivery_zones"].append(
            {"id": "z-2", "website_id": WEBSITE_ID, "name": "Klang", "fee_cents": 800, "active": True})
        self._not_placed(client.post(route, json=_legacy_body(delivery_area="Kawasan Delivery",
                                                              delivery_zone_id="1")),
                         legacy_db, "DELIVERY_AREA_NOT_RECOGNISED")
        resp = client.post(route, json=_legacy_body(delivery_area="Klang", delivery_zone_id="2",
                                                    delivery_fee=8, total_amount=38))
        assert resp.status_code == 200, resp.text
        assert _stored(legacy_db)["delivery_fee"] == 8.0

    @pytest.mark.parametrize("field", ["fulfillment_type", "fulfillment", "order_type"])
    def test_claiming_collection_does_not_drop_the_fee(self, client, legacy_db, route, field):
        resp = client.post(route, json=_legacy_body(**{field: "pickup"}, delivery_fee=0, total_amount=30))
        self._not_placed(resp, legacy_db, "PICKUP_NOT_AVAILABLE")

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
        assert self._not_placed(resp, legacy_db)["pricing"]["delivery_fee"] == 5.0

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
        assert resp.json()["price_confirmed"] is False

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
# The page's own cart: asking the customer before ordering at a new total
# ---------------------------------------------------------------------------

def _ordering_page():
    from app.services.templates import template_service

    return template_service.inject_ordering_system(
        html="<html><head><title>Kedai Ali</title></head><body><h1>Kedai Ali</h1></body></html>",
        menu_items=[{"id": "1", "name": "Nasi Lemak", "price": 10.0, "category": "Makanan", "description": ""}],
        delivery_zones=[{"id": 1, "name": "Shah Alam", "fee": 5.0, "delivery_fee": 5.0}],
        business_info={"name": "Kedai Ali", "phone": "60123456789", "whatsapp": "60123456789"},
        business_type="food",
        website_id=WEBSITE_ID,
        api_url="https://api.example.test/api/v1",
    )


def test_the_pages_ordering_script_is_valid_javascript(tmp_path):
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", _ordering_page(), flags=re.S)
    cart = [body for body in scripts if "submitOrderToBackend" in body]
    assert cart, "the ordering script is missing from the page"
    for index, body in enumerate(cart):
        path = tmp_path / f"cart{index}.js"
        path.write_text(body, encoding="utf-8")
        checked = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        assert checked.returncode == 0, checked.stderr[:600]


PRICE_CHANGED = {
    "success": False, "code": "PRICE_CHANGED", "review_required": True,
    "error": "changed", "error_ms": "Jumlah semasa pesanan ini ialah RM41.00, pesanan TIDAK dihantar.",
    "pricing": {"items": [], "subtotal": 36.0, "delivery_fee": 5.0, "total_amount": 41.0},
}
PLACED = {"success": True, "order_number": "ORD-1A2B3C4D", "order_id": "1", "message_ms": "Pesanan berjaya dibuat",
          "subtotal": 36.0, "delivery_fee": 5.0, "total_amount": 41.0, "price_confirmed": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("customer_agrees", [True, False])
async def test_the_page_asks_before_ordering_at_a_new_total(customer_agrees):
    import asyncio
    import json
    import os

    try:
        from playwright.async_api import async_playwright
    except Exception:
        pytest.skip("playwright not installed")
    posts, dialogs = [], []
    try:
        async with async_playwright() as pw:
            kwargs = {"headless": True, "args": ["--no-sandbox"]}
            if os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
                kwargs["executable_path"] = os.environ["PLAYWRIGHT_CHROMIUM_EXECUTABLE"]
            browser = await pw.chromium.launch(**kwargs)
    except Exception as err:
        pytest.skip(f"no browser: {err}")
    else:
        await browser.close()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**kwargs)
        page = await browser.new_page(viewport={"width": 390, "height": 844})

        async def answer(route):
            if route.request.url == "https://kedai.example.test/":
                return await route.fulfill(status=200, content_type="text/html", body=_ordering_page())
            if route.request.method == "POST" and route.request.url.endswith("/delivery/orders"):
                posts.append(json.loads(route.request.post_data))
                reply = PRICE_CHANGED if len(posts) == 1 else PLACED
                return await route.fulfill(status=409 if len(posts) == 1 else 200,
                                           content_type="application/json", body=json.dumps(reply),
                                           headers={"Access-Control-Allow-Origin": "*"})
            if route.request.method == "OPTIONS":
                return await route.fulfill(status=204, headers={
                    "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*",
                    "Access-Control-Allow-Methods": "*"})
            await route.abort()

        def on_dialog(dialog):
            dialogs.append((dialog.type, dialog.message))
            if dialog.type == "confirm" and customer_agrees:
                asyncio.ensure_future(dialog.accept())
            else:
                asyncio.ensure_future(dialog.dismiss())

        await page.route("**/*", answer)
        page.on("dialog", on_dialog)
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        await page.goto("https://kedai.example.test/", wait_until="domcontentloaded")
        assert not errors, errors
        assert await page.evaluate("() => typeof window.submitOrderToBackend === 'function'")
        await page.evaluate("() => { showDeliveryPage('delivery');"
                            " document.querySelector('.delivery-zone-card').click();"
                            " addToDeliveryCart(1); addToDeliveryCart(1); addToDeliveryCart(1);"
                            " showCheckoutForm(); }")
        for field, value in (("customer-name", "Aisyah"), ("customer-phone", "0123456789"),
                             ("customer-address", "12 Jalan Mawar")):
            await page.evaluate(f"() => {{ document.getElementById('{field}').value = {value!r}; }}")
        await page.evaluate("() => document.getElementById('submit-order-btn').click()")
        await page.wait_for_function(
            "() => !document.getElementById('submit-order-btn').disabled", timeout=8000)
        await page.wait_for_timeout(200)
        await browser.close()

    confirms = [message for kind, message in dialogs if kind == "confirm"]
    assert len(confirms) == 1
    assert "RM41.00" in confirms[0] and "RM35.00" in confirms[0] and "\n" in confirms[0]
    assert posts[0]["total_amount"] == 35 and "confirmed_total" not in posts[0]
    if customer_agrees:
        assert len(posts) == 2 and posts[1]["confirmed_total"] == 41.0
    else:
        assert len(posts) == 1
        assert any(kind == "alert" and "tidak dihantar" in message for kind, message in dialogs)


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
