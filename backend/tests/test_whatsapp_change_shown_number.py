"""
Changing a site's WhatsApp number changes the number the page shows.

Live test through the connector, 25 Dec 2026 (draft "Kedai Ikan Ujian
Jeti"): after the change all 18 WhatsApp links pointed at the new number,
but the page still showed the old one in five places ("Telefon 017-…", the
FAQ answer, the contact card, the footer twice), still dialled it from
three call links, and still gave it to search engines.

Cause: the old number was read only from the `whatsapp_number` column, and
179 of 181 published sites have nothing there, so the swap of the shown
number never ran. Where the column was filled, only the bare digits were
swapped, never the "017-611 9872" form the page prints.
"""

import re
from unittest.mock import AsyncMock, patch

import pytest

from app.api.v1.endpoints.websites import _apply_whatsapp_number, _page_whatsapp_digits
from app.services.sections import build_spec, compose_page, fallback_copy

from tests.test_studio_looks import _req, _theme  # the look tests' own builders

OLD, NEW = "60166548210", "60123456789"  # the fixture's own number, and a new one


def _page() -> str:
    spec = build_spec(_req("kedai_telefon"), image_urls={})
    return compose_page(spec, _theme("tugu_hijau"), fallback_copy(spec))


def _forms_of(digits: str, html: str) -> list:
    """Every place the page writes this number, whatever sits between its digits."""
    national = digits[2:]
    return re.findall(r"(?:\+?60|0)[ \-.]?" + r"[ \-.]?".join(national), html)


def test_the_fixture_page_shows_and_dials_its_number():
    html = _page()
    assert "wa.me/" + OLD in html
    assert "tel:+" + OLD in html
    assert "016-654 8210" in html
    assert _page_whatsapp_digits(html) == OLD


def test_without_a_stored_number_nothing_of_the_old_one_is_left():
    # The row's column is empty, as on nearly every site: old_digits="".
    out = _apply_whatsapp_number(_page(), NEW, "")
    assert _forms_of(OLD, out) == []
    assert "wa.me/" + NEW in out
    assert "tel:+" + NEW in out
    assert "012-345 6789" in out
    assert "tel:+" + OLD not in out and "016-654 8210" not in out


def test_a_stored_number_gives_the_same_page():
    assert _apply_whatsapp_number(_page(), NEW, OLD) == _apply_whatsapp_number(_page(), NEW, "")


def test_as_many_numbers_shown_after_as_before():
    before = _page()
    after = _apply_whatsapp_number(before, NEW, "")
    assert len(_forms_of(NEW, after)) == len(_forms_of(OLD, before))


@pytest.mark.parametrize("shown, expected", [
    ("Telefon 016-654 8210", "Telefon 012-345 6789"),
    ("Hubungi 0166548210 sekarang", "Hubungi 0123456789 sekarang"),
    ("016 654 8210", "012-345 6789"),
    ("+60 16-654 8210", "+60123456789"),
    ('href="tel:+60166548210"', 'href="tel:+60123456789"'),
    ('href="tel:0166548210"', 'href="tel:0123456789"'),
    ('"telephone":"60166548210"', '"telephone":"60123456789"'),
])
def test_every_form_of_the_old_number_follows(shown, expected):
    html = f'<a href="https://wa.me/{OLD}?text=Hi">WhatsApp</a><p>{shown}</p>'
    out = _apply_whatsapp_number(html, NEW, "")
    assert expected in out
    assert f"wa.me/{NEW}?text=Hi" in out


@pytest.mark.parametrize("other", [
    "03-5512 3456",                    # the shop's landline
    "019-555 1234",                    # another person's mobile
    "RM1,665.48",                      # a price
    "https://res.cloudinary.com/x/image/upload/v1601665482100/a.jpg",  # digits inside a longer number
    "/order/0166548210",               # a path
    "?ref=0166548210",                 # a query value
])
def test_other_numbers_are_left_alone(other):
    html = f'<a href="https://wa.me/{OLD}">WhatsApp</a><p>{other}</p>'
    assert f"<p>{other}</p>" in _apply_whatsapp_number(html, NEW, "")


def test_the_page_number_is_the_one_most_links_use():
    html = (
        f'<a href="https://wa.me/{OLD}">a</a><a href="https://wa.me/{OLD}?text=x">b</a>'
        '<a href="https://wa.me/60195551234">rider</a>'
    )
    assert _page_whatsapp_digits(html) == OLD
    assert _page_whatsapp_digits("<p>no links</p>") == ""
    assert _page_whatsapp_digits("") == ""


def test_same_number_again_changes_nothing():
    html = _page()
    assert _apply_whatsapp_number(html, OLD, "") == html
    assert _apply_whatsapp_number(html, OLD, OLD) == html


def test_a_page_with_no_whatsapp_link_is_left_as_it_is():
    html = "<html><body><p>Telefon 016-654 8210</p></body></html>"
    assert _apply_whatsapp_number(html, NEW, "") == html


def test_a_foreign_number_still_swaps_its_bare_digits():
    html = '<a href="https://wa.me/6591234567">wa</a><a href="tel:+6591234567">call</a>'
    out = _apply_whatsapp_number(html, NEW, "")
    assert out == f'<a href="https://wa.me/{NEW}">wa</a><a href="tel:+{NEW}">call</a>'


def test_the_endpoint_changes_the_shown_number_on_a_row_with_no_stored_number(client, auth_headers):
    row = {
        "id": "ws-jeti", "user_id": "test-user-id-12345", "subdomain": "draft-ws-jeti",
        "status": "pending_payment", "whatsapp_number": None, "html_content": _page(),
    }
    with (
        patch("app.api.v1.endpoints.websites.supabase_service.get_website", new=AsyncMock(return_value=row)),
        patch("app.api.v1.endpoints.websites.supabase_service.update_website", new=AsyncMock(return_value=True)) as update,
        patch("app.api.v1.endpoints.websites.storage_service.publish_website", new=AsyncMock()) as publish,
        patch("app.services.website_versions.snapshot", new=AsyncMock()),
    ):
        resp = client.patch(
            "/api/v1/websites/ws-jeti/contact", headers=auth_headers, json={"whatsapp_number": "0123456789"},
        )
    assert resp.status_code == 200
    publish.assert_not_called()  # a draft has no live page
    saved = update.call_args.args[1]["html_content"]
    assert _forms_of(OLD, saved) == []
    assert "tel:+" + NEW in saved and "012-345 6789" in saved
