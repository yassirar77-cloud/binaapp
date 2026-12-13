"""A composed page says only what it can deliver, and looks finished.

Pinned here, from a review of a published mamak page:

* a page with no WhatsApp number never sends the reader to WhatsApp or to a
  phone call; its closing band opens the page's chat instead;
* the footer has no heading over an empty list;
* a category with one or two photos sets its price list beside them, and a
  menu with more than a few photos is rows on a phone;
* served pages: an always-open shop that already says so gets no floating
  badge, the chat button takes the site's colour, and a composed page has no
  strip of page colour under its footer on a phone;
* a dish photo is asked for as the dish the name describes.

No network.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from golden_run import FIXTURES_DIR, load_fixture  # noqa: E402

from app.middleware import subdomain as sd  # noqa: E402
from app.models.schemas import WebsiteGenerationRequest  # noqa: E402
from app.services import menu_fidelity as mf  # noqa: E402
from app.services.ai_service import AIService  # noqa: E402
from app.services.sections import build_spec, compose_page, fallback_copy, theme_from_plan  # noqa: E402
from app.services.sections.copy import contact_lead_for, drop_unsupported_sentences, missing_channel, parse_copy  # noqa: E402
from app.services.sections.render import CHAT_OPEN_SCRIPT, render_contact, render_footer  # noqa: E402
from app.services.sections.theme import render_css  # noqa: E402

PHOTO = "https://res.cloudinary.com/x/image/upload/item{}.jpg"
#: The serving and publishing steps read this id, anywhere in a page, as
#: "this page already has a chat" and then do not add one.
INLINE_CHAT_ID = "binaapp-inline-chat-btn"


def _spec(name: str = "mamak", **over):
    spec = build_spec(WebsiteGenerationRequest(**load_fixture(FIXTURES_DIR / f"{name}.json")["request"]))
    return dataclasses.replace(spec, **over) if over else spec


def _no_number(**over):
    return _spec(**{"wa_digits": "", "phone_display": "", "email": "", "address": "", "socials": {}, **over})


# ---------------------------------------------------------------------------
# Copy: no number, no "WhatsApp us"
# ---------------------------------------------------------------------------

class TestCopyNamesOnlyRealChannels:
    @pytest.mark.parametrize("text", [
        "Hubungi kami di WhatsApp.", "Pesan terus di Whatsapp", "Wasap kami sekarang",
        "Telefon kami untuk tempahan.", "Call us to book a table.",
    ])
    def test_a_channel_the_page_lacks_is_refused(self, text):
        assert missing_channel(text, _no_number())
        assert missing_channel(text, _spec(wa_digits="60123456789")) is None

    @pytest.mark.parametrize("text", ["Harga seperti tertera.", "Buka 24 jam, setiap hari.", "Roti canai garing.", ""])
    def test_ordinary_copy_passes(self, text):
        assert missing_channel(text, _no_number()) is None

    @pytest.mark.parametrize("lang", ["ms", "en"])
    def test_fallback_copy_without_a_number(self, lang):
        spec = _no_number(language=lang)
        copy = fallback_copy(spec)
        for value in (copy.menu_lead, copy.contact_lead, copy.subheadline, copy.tagline, *copy.about_paragraphs):
            assert missing_channel(value, spec) is None, value
        assert "chat" in copy.contact_lead.lower()

    def test_fallback_copy_with_a_number_still_invites_whatsapp(self):
        spec = _spec(wa_digits="60123456789")
        assert "WhatsApp" in fallback_copy(spec).menu_lead
        assert contact_lead_for(spec) == "Hantar mesej atau telefon, kami balas segera."

    def test_email_only(self):
        assert "e-mel" in contact_lead_for(_no_number(email="kedai@example.com"))

    def test_model_copy_naming_whatsapp_takes_the_fallback(self):
        spec = _no_number()
        fb = fallback_copy(spec)
        raw = json.dumps({
            "kicker": "Mamak", "headline": spec.business_name, "subheadline": "Roti canai garing setiap hari.",
            "menu_lead": "Pesan terus di WhatsApp.", "about_title": "Tentang Kami",
            "about_paragraphs": ["Kami menyajikan roti canai garing."], "tagline": "Sedap setiap hari",
            "contact_lead": "Hubungi kami di WhatsApp.",
        })
        copy = parse_copy(raw, spec)
        # an optional line is left out, a required one takes the fallback
        assert copy.contact_lead == fb.contact_lead and copy.menu_lead in ("", fb.menu_lead)
        assert "WhatsApp" not in json.dumps(copy.as_dict())

    def test_a_sentence_naming_whatsapp_is_dropped_from_a_paragraph(self):
        kept, dropped = drop_unsupported_sentences(
            "Kami menyajikan roti canai garing. Hubungi kami di WhatsApp untuk tempahan.", _no_number())
        assert "WhatsApp" not in kept and "roti canai" in kept and dropped


# ---------------------------------------------------------------------------
# Contact band and footer
# ---------------------------------------------------------------------------

class TestContactBand:
    def test_no_number_gets_a_button_that_opens_the_chat(self):
        spec = _no_number()
        html = render_contact(spec, fallback_copy(spec))
        assert 'class="bs-btn bs-btn-primary bs-chat-open" hidden' in html and "Chat dengan kami" in html
        assert 'id="binaapp-chatopen-js"' in html
        assert "wa.me" not in html and "tel:" not in html

    def test_english_label(self):
        spec = _no_number(language="en")
        assert "Chat with us" in render_contact(spec, fallback_copy(spec))

    def test_a_page_with_a_number_keeps_its_whatsapp_button(self):
        spec = _spec(wa_digits="60123456789")
        html = render_contact(spec, fallback_copy(spec))
        assert "wa.me/60123456789" in html and "bs-chat-open" not in html and "binaapp-chatopen-js" not in html

    def test_the_button_script_does_not_read_as_a_chat_already_on_the_page(self):
        assert INLINE_CHAT_ID not in CHAT_OPEN_SCRIPT and "widgets/chat-widget.js" not in CHAT_OPEN_SCRIPT
        spec = _no_number()
        page = compose_page(spec, theme_from_plan(None), fallback_copy(spec))
        assert INLINE_CHAT_ID not in page and "widgets/chat-widget.js" not in page
        served = sd._inject_widgets(page, "site-1", "food", "ms", "mamak")
        assert "widgets/chat-widget.js" in served

    def test_the_hidden_button_stays_hidden_in_the_stylesheet(self):
        assert ".bs-chat-open[hidden]{display:none}" in render_css(theme_from_plan(None))


class TestFooterColumns:
    def test_no_heading_over_an_empty_list(self):
        for spec in (_no_number(), _no_number(is_24h=False, hours=""), _spec(wa_digits="60123456789")):
            html = render_footer(spec, fallback_copy(spec))
            assert not re.search(r"<h4>[^<]*</h4>\s*<ul>\s*</ul>", html), html

    @pytest.mark.parametrize("is_24h", [True, False])
    def test_no_contact_means_two_columns(self, is_24h):
        # the hours are in the contact band right above; not said again here
        spec = _no_number(is_24h=is_24h, hours="" if not is_24h else "24 jam")
        html = render_footer(spec, fallback_copy(spec))
        assert html.count("<h4>") == 1 and "Hubungi Kami" not in html and "24 jam" not in html

    def test_a_number_keeps_the_contact_column(self):
        spec = _spec(wa_digits="60123456789")
        assert "wa.me/60123456789" in render_footer(spec, fallback_copy(spec))


# ---------------------------------------------------------------------------
# Menu block
# ---------------------------------------------------------------------------

def _items(*rows):
    return [mf.MenuItemSpec(name=n, price="RM5.00", category=c, image_url=PHOTO.format(i) if photo else "")
            for i, (n, c, photo) in enumerate(rows)]


def _block(items):
    return mf.render_menu_block(items, language="ms", layout="smart")


class TestMixedCategory:
    def test_one_or_two_photos_with_text_items_are_wrapped(self):
        block = _block(_items(("A", "Nasi", True), ("B", "Nasi", True), ("C", "Nasi", False),
                              ("D", "Mee", True), ("E", "Mee", False)))
        assert block.count('<div class="bmf-mixed bmf-mixed-2">') == 1
        assert block.count('<div class="bmf-mixed bmf-mixed-1">') == 1
        assert block.count('class="bmf-name') == 5 and block.count("<img") == 3

    def test_the_wrapper_holds_exactly_that_categorys_two_lists(self):
        block = _block(_items(("A", "Nasi", True), ("B", "Nasi", False), ("C", "Minuman", False)))
        inner = block[block.index('<div class="bmf-mixed'):]
        inner = inner[:re.search(r"</ul>\s*</div>", inner).end()]
        assert inner.count("<ul") == 2 and inner.count("</ul>") == 2
        assert ">A<" in inner and ">B<" in inner and ">C<" not in inner

    @pytest.mark.parametrize("rows", [
        (("A", "Roti", True), ("B", "Roti", True), ("C", "Roti", True)),                       # photos only
        (("A", "Minuman", False), ("B", "Minuman", False)),                                    # text only
        (("A", "Roti", True), ("B", "Roti", True), ("C", "Roti", True), ("D", "Roti", False)),  # a full row of photos
    ])
    def test_other_categories_are_left_as_they_were(self, rows):
        assert "bmf-mixed" not in _block(_items(*rows))

    def test_tags_stay_balanced(self):
        block = _block(_items(("A", "Nasi", True), ("B", "Nasi", False), ("C", "Mee", True), ("D", "Mee", False),
                              ("E", "Minuman", False)))
        assert block.count("<div") == block.count("</div>") and block.count("<ul") == block.count("</ul>")

    def test_the_stylesheet_lays_the_list_beside_the_photos_on_a_wide_page(self):
        css = render_css(theme_from_plan(None))
        assert ".bmf-mixed{display:grid" in css and ".bmf-mixed-2 > .bmf-grid:not(.bmf-list){grid-column:span 2" in css


class TestCompactOnPhones:
    def _photos(self, n):
        return _block(_items(*[(f"Item {i}", "Roti" if i % 2 else "Nasi", True) for i in range(n)]))

    def test_a_few_photos_stay_full_cards(self):
        assert "bmf-compact" not in self._photos(mf.COMPACT_PHOTO_MENU_FROM)

    def test_more_than_a_few_become_rows(self):
        assert "bmf-compact" in self._photos(mf.COMPACT_PHOTO_MENU_FROM + 1)

    def test_six_photos_the_free_plan_budget_are_rows(self):
        assert mf.COMPACT_PHOTO_MENU_FROM < 6


# ---------------------------------------------------------------------------
# Served pages
# ---------------------------------------------------------------------------

PAGE = ('<!DOCTYPE html><html><head><meta name="theme-color" content="{colour}"><title>x</title></head>'
        '<body><main><h1>Kedai</h1></main><footer class="bs-footer">f</footer></body></html>')


class TestChatColour:
    def test_takes_the_sites_colour(self):
        assert sd._chat_colour_css(PAGE.format(colour="#C44314")) == ":root{--binaapp-chat-primary:#C44314}\n"

    @pytest.mark.parametrize("colour", ["#FFF3D6", "#F5C518", "#FFFFFF"])
    def test_a_colour_white_cannot_be_read_on_is_refused(self, colour):
        assert sd._chat_colour_css(PAGE.format(colour=colour)) == ""

    @pytest.mark.parametrize("page", [
        "<html><head><title>x</title></head><body></body></html>",
        PAGE.format(colour="red"), PAGE.format(colour="#C44"), PAGE.format(colour="url(javascript:1)"),
        PAGE.format(colour="#C44314}body{display:none"),
    ])
    def test_anything_but_a_plain_hex_is_ignored(self, page):
        assert sd._chat_colour_css(page) == ""

    def test_a_page_that_sets_the_colour_itself_is_left_alone(self):
        page = PAGE.format(colour="#C44314").replace("<title>", "<style>:root{--binaapp-chat-primary:#123456}</style><title>")
        assert sd._chat_colour_css(page) == ""
        assert "--binaapp-chat-primary:#C44314" not in sd._inject_widgets(page, "site-1", "food", "ms", "kedai")

    def test_found_behind_a_long_stylesheet_and_with_attributes_in_any_order(self):
        # how a published page stores it: content first, after the page's CSS
        page = ("<!DOCTYPE html><html><head><style>" + ".a{color:red}" * 4000 + "</style>"
                '<meta content="#D0291B" name="theme-color"/></head><body><p>x</p></body></html>')
        assert sd._chat_colour_css(page) == ":root{--binaapp-chat-primary:#D0291B}\n"

    def test_a_tag_in_the_body_is_not_read(self):
        page = '<html><head><title>x</title></head><body><meta name="theme-color" content="#D0291B"></body></html>'
        assert sd._chat_colour_css(page) == ""

    def test_reaches_the_served_page(self):
        out = sd._inject_widgets(PAGE.format(colour="#C44314"), "site-1", "food", "ms", "kedai")
        assert ":root{--binaapp-chat-primary:#C44314}" in out


class TestPhoneBottomRoom:
    def test_a_composed_footer_gets_no_strip_below_it(self):
        out = sd._inject_widgets(PAGE.format(colour="#C44314"), "site-1", "food", "ms", "kedai")
        assert "body:has(> footer.bs-footer){padding-bottom:0!important}" in out

    def test_other_pages_keep_their_room_for_the_buttons(self):
        out = sd._inject_widgets("<html><head></head><body><p>lama</p></body></html>", "site-1", "food", "ms", "kedai")
        assert "body{padding-bottom:132px!important}" in out

    def test_css_braces_are_single(self):
        out = sd._inject_widgets(PAGE.format(colour="#C44314"), "site-1", "food", "ms", "kedai")
        style = out[out.index("body:has(> footer.bs-footer)"):]
        style = style[:style.index("</style>")]
        assert "{{" not in style and "}}}" not in style.replace("}}\n", "")


class TestOpenBadge:
    def test_an_always_open_shop_that_says_so_gets_no_badge(self):
        script = sd._OPEN_BADGE_SCRIPT
        check = script.index("if (open && always)")
        assert "24\\s*(?:jam|hours|hrs?)" in script[check:check + 400]
        # the check runs before the badge is built
        assert check < script.index("createElement", check)


# ---------------------------------------------------------------------------
# Dish photos
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def service():
    return AIService()


class TestDishPrompts:
    def test_plain_roti_is_drawn_plain(self, service):
        prompt = service._get_malaysian_prompt("Roti Canai Kosong").lower()
        assert "plain" in prompt and "dhal" in prompt and "no meat" in prompt

    def test_roti_canai_has_no_meat_curry(self, service):
        prompt = service._get_malaysian_prompt("Roti Canai").lower()
        assert "dhal" in prompt and "beef" not in prompt and "mutton" not in prompt

    def test_roti_tisu_is_the_tall_cone(self, service):
        prompt = service._get_malaysian_prompt("Roti Tisu").lower()
        assert "cone" in prompt and "paper-thin" in prompt

    def test_roti_telur_shows_the_egg(self, service):
        assert "egg" in service._get_malaysian_prompt("Roti Telur").lower()

    @pytest.mark.parametrize("name, want, never", [
        ("Nasi Kandar Kambing", "mutton", "chicken"),
        ("Nasi Kandar Ayam Goreng", "fried chicken", "mutton"),
        ("Nasi Kandar Daging", "beef", "chicken"),
        ("Nasi Kandar", "curry chicken", "mutton"),
    ])
    def test_nasi_kandar_shows_what_the_name_says(self, service, name, want, never):
        prompt = service._get_malaysian_prompt(name).lower()
        assert want in prompt and never not in prompt

    def test_a_named_ingredient_is_added_to_a_dish_without_a_slot(self, service):
        assert "made with chicken" in service._get_malaysian_prompt("Nasi Lemak Ayam").lower()

    def test_maggi_goreng_is_instant_noodles(self, service):
        assert "instant noodles" in service._get_malaysian_prompt("Maggi Goreng").lower()

    @pytest.mark.parametrize("name", [
        "Roti Canai Kosong", "Roti Tisu", "Nasi Kandar", "Nasi Kandar Kambing", "Nasi Lemak", "Mee Goreng Mamak",
        "Teh Tarik", "Servis Fotokopi", "Unknown Dish 123",
    ])
    def test_no_template_slot_reaches_the_image_model(self, service, name):
        prompt = service._get_malaysian_prompt(name)
        assert "{main" not in prompt and "{" not in prompt and "}" not in prompt

    def test_a_non_food_item_is_not_given_a_dish(self, service):
        prompt = service._get_malaysian_prompt("Servis Fotokopi").lower()
        assert "roti" not in prompt and "nasi" not in prompt and "made with" not in prompt
