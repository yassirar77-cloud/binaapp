"""
A site whose owner did not switch delivery on must not get a "Pesan
Delivery" button.

Live test, 25 Dec 2026 (Kedai ikan wee): delivery was off in the form and
the site had no delivery zones, yet the live page showed a floating "Pesan
Delivery" button that opened the ordering flow. The composed page's
order-bar script names the button's id in a CSS selector
("#binaapp-delivery-btn"), and the marker test was a plain substring test,
so the selector was read as "this site uses delivery". Five live sites had
the button for that reason alone.
"""

import pytest

from app.api.simple.publish import inject_delivery_widget_if_needed
from app.middleware.subdomain import _inject_widgets
from app.services.delivery_markers import DELIVERY_MARKERS, has_delivery_button, has_delivery_markers
from app.services.sections.render import ORDER_BAR_SCRIPT

WEBSITE_ID = "d57ba048-6d1a-4ddb-ab8f-0e015811242e"
PAGE = "<html><head><title>Kedai</title></head><body><main><h1>Kedai</h1></main>{extra}</body></html>"
ORDER_BAR_ONLY = PAGE.format(extra=f'<div class="bs-orderbar" id="bs-orderbar"></div>{ORDER_BAR_SCRIPT}')
REAL_BUTTON = '<button onclick="showDeliveryPage(\'order\')" id="binaapp-delivery-btn">Pesan</button>'


def test_the_order_bar_script_still_names_the_button_in_a_selector():
    # The premise of this file: if the script stops naming it, these tests
    # would pass for the wrong reason.
    assert "#binaapp-delivery-btn" in ORDER_BAR_SCRIPT
    assert "binaapp-delivery-btn" in ORDER_BAR_ONLY


def test_a_selector_is_not_a_delivery_marker():
    assert has_delivery_markers(ORDER_BAR_ONLY) is False
    assert has_delivery_button(ORDER_BAR_ONLY) is False
    assert has_delivery_markers("") is False and has_delivery_markers(None) is False


@pytest.mark.parametrize("marker_html", [
    REAL_BUTTON,
    "<!-- Delivery Button - BinaApp -->",
    "<script>var deliveryMenuData = [];</script>",
    "<script>var deliveryCart = [];</script>",
    "<script>function showDeliveryPage(p){}</script>",
])
def test_real_delivery_content_is_still_found(marker_html):
    # Alone, and next to the order-bar script.
    assert has_delivery_markers(PAGE.format(extra=marker_html)) is True
    assert has_delivery_markers(PAGE.format(extra=ORDER_BAR_SCRIPT + marker_html)) is True


def test_every_marker_is_covered_by_the_cases_above():
    cases = REAL_BUTTON + "Delivery Button - BinaApp deliveryMenuData deliveryCart showDeliveryPage"
    assert all(marker in cases for marker in DELIVERY_MARKERS)


def test_the_button_itself_is_found_next_to_the_selector():
    assert has_delivery_button(PAGE.format(extra=ORDER_BAR_SCRIPT + REAL_BUTTON)) is True


def test_the_live_page_gets_no_delivery_button_when_delivery_is_off():
    served = _inject_widgets(ORDER_BAR_ONLY, WEBSITE_ID, "general", "ms", "kedai-ikan-wee")
    assert "Pesan Delivery" not in served
    # (The dine-in table script mentions the ordering address too; it only
    # acts on a table QR link. No LINK to the ordering flow is on the page.)
    assert 'order/identify?r=kedai-ikan-wee"' not in served
    assert 'class="binaapp-order-button"' not in served
    # The chat widget is for every site and stays.
    assert "chat-widget.js" in served


def test_the_live_page_keeps_the_delivery_button_when_delivery_is_on():
    served = _inject_widgets(PAGE.format(extra=ORDER_BAR_SCRIPT + REAL_BUTTON), WEBSITE_ID, "food", "ms", "nasi-kandar")
    assert "Pesan Delivery" in served
    assert 'order/identify?r=nasi-kandar"' in served


def test_publishing_adds_no_delivery_widget_when_delivery_is_off():
    assert inject_delivery_widget_if_needed(ORDER_BAR_ONLY, WEBSITE_ID, "Kedai ikan wee", "Kedai ikan segar") == ORDER_BAR_ONLY


def test_publishing_adds_the_delivery_widget_when_delivery_is_on():
    html = PAGE.format(extra=ORDER_BAR_SCRIPT + REAL_BUTTON)
    published = inject_delivery_widget_if_needed(html, WEBSITE_ID, "Nasi Kandar Majid", "Restoran nasi kandar")
    assert "delivery-widget.js" in published and WEBSITE_ID in published
