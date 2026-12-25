"""
"Pesan Delivery" is for the plans sold with delivery.

Live test, 25 Dec 2026 (nasi-lemak-mak-jah): a new account switched
delivery on in the create form, paid RM5 for Permulaan and went live with
a "Pesan Delivery" button. Permulaan is sold with WhatsApp ordering only:
no riders, no order dashboard. The site had no delivery zone, so every
customer who tapped the button was refused at checkout ("di luar kawasan
penghantaran"). Nothing checked the plan before adding the button.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.middleware import subdomain as mw
from app.middleware.subdomain import _inject_widgets, _wants_delivery
from app.services import plan_features
from app.services.plan_features import can_use_delivery, plan_includes_delivery

WEBSITE_ID = "8006cf97-17a7-45de-aad5-a5b029e41704"
OWNER = "owner-1"
PLAIN = "<html><head><title>Nasi Lemak</title></head><body><main><h1>Nasi Lemak</h1></main></body></html>"
# As a page is saved when delivery was switched on in the create form.
WITH_DELIVERY = PLAIN.replace(
    "</body>",
    '<!-- Delivery Button - BinaApp --><button onclick="showDeliveryPage(\'order\')" '
    'id="binaapp-delivery-btn">Pesan</button></body>',
)
BUTTON = 'class="binaapp-order-button"'


# --- which plans ---------------------------------------------------------------

@pytest.mark.parametrize("plan, expected", [
    ({"tier": "pro", "plan_name": "pro", "features": {}}, True),          # Bisnes, RM49
    ({"tier": "basic", "plan_name": "basic", "features": {}}, True),      # Asas, RM29: no longer sold, still honoured
    ({"tier": "starter", "plan_name": "starter", "features": {}}, False),  # Permulaan, RM5
    ({"tier": "free", "plan_name": "free", "features": {}}, False),
    ({"tier": "PRO", "plan_name": None, "features": {}}, True),           # the row's tier when the plan did not join
    ({"tier": None, "plan_name": None, "features": {}}, False),
    (None, False),
    ({}, False),
])
def test_delivery_comes_with_the_plans_it_is_sold_with(plan, expected):
    assert plan_includes_delivery(plan) is expected


def test_a_plan_row_that_says_so_itself_wins_over_its_name():
    assert plan_includes_delivery({"plan_name": "starter", "features": {"can_use_delivery": True}}) is True
    assert plan_includes_delivery({"plan_name": "pro", "features": {"can_use_delivery": False}}) is False


def _can(plan, admin=False):
    with patch.object(plan_features, "_active_plan", AsyncMock(return_value=plan)), \
         patch.object(plan_features, "_is_admin_user", AsyncMock(return_value=admin)):
        return asyncio.run(can_use_delivery(OWNER))


def test_can_use_delivery_follows_the_plan():
    assert _can({"tier": "pro", "plan_name": "pro", "features": {}}) is True
    assert _can({"tier": "starter", "plan_name": "starter", "features": {}}) is False


def test_no_plan_or_a_failed_lookup_is_no_delivery():
    assert _can(None) is False


def test_the_founder_account_always_has_it():
    assert _can(None, admin=True) is True


def test_the_feature_lookup_still_returns_the_features():
    plan = {"tier": "pro", "plan_name": "pro", "features": {"can_publish_subdomain": True}}
    with patch.object(plan_features, "_active_plan", AsyncMock(return_value=plan)):
        assert asyncio.run(plan_features.get_plan_features(OWNER)) == {"can_publish_subdomain": True}
    with patch.object(plan_features, "_active_plan", AsyncMock(return_value=None)):
        assert asyncio.run(plan_features.get_plan_features(OWNER)) is None


# --- the button on a served page ------------------------------------------------

def test_a_delivery_page_gets_the_button_when_the_plan_has_delivery():
    out = _inject_widgets(WITH_DELIVERY, WEBSITE_ID, subdomain="nasi-lemak-mak-jah", delivery_allowed=True)
    assert out.count(BUTTON) == 1 and "Pesan Delivery" in out
    assert "/order/identify?r=nasi-lemak-mak-jah" in out


def test_the_same_page_gets_no_button_when_the_plan_has_none():
    out = _inject_widgets(WITH_DELIVERY, WEBSITE_ID, subdomain="nasi-lemak-mak-jah", delivery_allowed=False)
    assert BUTTON not in out and "Pesan Delivery" not in out
    assert 'id="binaapp-delivery-btn"' not in out  # the saved inline button goes too
    assert "chat-widget.js" in out                  # chat is for every plan


def test_a_page_without_delivery_never_gets_the_button():
    for allowed in (True, False):
        assert BUTTON not in _inject_widgets(PLAIN, WEBSITE_ID, subdomain="kedai", delivery_allowed=allowed)


def test_the_default_keeps_the_old_behaviour_for_other_callers():
    assert BUTTON in _inject_widgets(WITH_DELIVERY, WEBSITE_ID, subdomain="kedai")


def test_wants_delivery_reads_the_saved_page():
    assert _wants_delivery(WITH_DELIVERY) is True and _wants_delivery(PLAIN) is False
    assert _wants_delivery('<script src="/static/widgets/delivery-widget.js"></script>') is True


# --- the whole serving path -------------------------------------------------------

def _serve(page, allowed, kept=False):
    mw._website_lookup_cache.clear()
    row = {"id": WEBSITE_ID, "user_id": OWNER, "name": "Nasi Lemak Mak Jah"}

    async def lookup(_sb, _sub):
        return [row]

    async def call_next(_req):
        return "NEXT"

    request = SimpleNamespace(headers={"host": "nasi-lemak-mak-jah.binaapp.my"}, url=SimpleNamespace(path="/", query=""))
    plan_check = AsyncMock(return_value=allowed)
    with patch.object(mw, "_get_supabase_client", return_value=object()), \
         patch.object(mw, "_lookup_website_row", side_effect=lookup), \
         patch.object(mw, "_check_website_lock", AsyncMock(return_value=False)), \
         patch.object(mw, "can_publish_subdomain", AsyncMock(return_value=True)), \
         patch.object(mw, "can_use_delivery", plan_check), \
         patch.object(mw, "site_keeps_delivery", AsyncMock(return_value=kept)), \
         patch.object(mw, "_fetch_html_from_storage", AsyncMock(return_value=page)):
        resp = asyncio.run(mw.subdomain_middleware(request, call_next))
    return resp.body.decode("utf-8"), plan_check


def test_a_permulaan_site_is_served_without_the_button():
    body, plan_check = _serve(WITH_DELIVERY, allowed=False)
    assert BUTTON not in body and "Pesan Delivery" not in body
    assert "<h1>Nasi Lemak</h1>" in body  # the site itself is served as before
    plan_check.assert_awaited_once_with(OWNER)


def test_a_bisnes_site_is_served_with_the_button():
    body, plan_check = _serve(WITH_DELIVERY, allowed=True)
    assert body.count(BUTTON) == 1 and "Pesan Delivery" in body
    plan_check.assert_awaited_once_with(OWNER)


def test_a_site_without_delivery_costs_no_plan_lookup():
    body, plan_check = _serve(PLAIN, allowed=False)
    assert BUTTON not in body
    plan_check.assert_not_awaited()


# --- sites whose delivery was already working ---------------------------------------

def test_a_site_that_already_had_a_zone_keeps_its_button():
    body, _ = _serve(WITH_DELIVERY, allowed=False, kept=True)
    assert body.count(BUTTON) == 1 and "Pesan Delivery" in body


class _Zones:
    def __init__(self, status, rows):
        self.status_code, self._rows, self.params = status, rows, None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kwargs):
        assert url.endswith("/rest/v1/delivery_zones")
        self.params = kwargs["params"]
        return self

    def json(self):
        return self._rows


def _kept(status=200, rows=()):
    client = _Zones(status, list(rows))
    with patch.object(plan_features.httpx, "AsyncClient", lambda **kw: client):
        return asyncio.run(plan_features.site_keeps_delivery(WEBSITE_ID)), client


def test_an_active_zone_from_before_the_change_keeps_delivery():
    kept, client = _kept(rows=[{"id": "z1"}])
    assert kept is True
    assert client.params["website_id"] == f"eq.{WEBSITE_ID}"
    assert client.params["active"] == "is.true"
    assert client.params["created_at"] == f"lt.{plan_features.DELIVERY_KEPT_FOR_ZONES_BEFORE}"


def test_no_zone_or_a_failed_lookup_keeps_nothing():
    assert _kept(rows=[])[0] is False
    assert _kept(status=500, rows=[{"id": "z1"}])[0] is False
    assert asyncio.run(plan_features.site_keeps_delivery("")) is False


def test_the_billing_page_does_not_promise_permulaan_a_delivery_zone():
    import inspect

    from app.api.v1.endpoints import subscription

    source = inspect.getsource(subscription)
    starter = source[source.index('"starter": ['):source.index('"basic": [')]
    assert "zon penghantaran" not in starter and "troli" not in starter
    assert "Butang pesanan WhatsApp" in starter
