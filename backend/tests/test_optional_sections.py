"""The composer's optional sections: promotion, gallery, testimonials, FAQ.

One rule runs through all four: a section exists only when the merchant
gave the material for it, and that material reaches the page as they gave
it. These tests pin both halves:

* nothing appears for a merchant who supplied nothing (no invented quote,
  no stock gallery, no made-up offer, no question without a real answer);
* what was supplied is shown word for word, laid out for its count, in
  every surface, tone and colour mode, with readable colours.

No network and no browser here; the rendered checks live in the gate
calibration and the golden suite.
"""

from __future__ import annotations

import html as html_lib
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from golden_run import FIXTURES_DIR, load_fixture  # noqa: E402

from app.models.schemas import WebsiteGenerationRequest  # noqa: E402
from app.services import brief_facts as bf  # noqa: E402
from app.services import design_directions as dd  # noqa: E402
from app.services import menu_fidelity as mf  # noqa: E402
from app.services.sections import build_spec, compose_page, fallback_copy, theme_from_plan  # noqa: E402
from app.services.sections.compose import section_bands, section_order  # noqa: E402
from app.services.sections.render import (  # noqa: E402
    LONG_PROMO_FROM, render_faq, render_footer, render_gallery, render_nav, render_promo, render_testimonials,
)
from app.services.sections.spec import (  # noqa: E402
    FAQ_MAX, FAQ_MIN, GALLERY_COUNTS, GALLERY_MIN_PHOTOS, TESTIMONIALS_MAX, Faq, Promo, faqs_for, gallery_photos,
)
from app.services.sections.theme import TONES, VARIANTS, colour_tokens, render_css  # noqa: E402
from app.services.theme_patcher import contrast_ratio  # noqa: E402

FIXTURES = ("agp", "kedai_telefon", "kek", "mamak", "salon")
C = "https://res.cloudinary.com/x/image/upload/"
HERO = C + "hero.jpg"


def _raw(name: str, **over) -> dict:
    raw = dict(load_fixture(FIXTURES_DIR / f"{name}.json")["request"])
    raw.update(over)
    return raw


def _req(name: str, **over) -> WebsiteGenerationRequest:
    return WebsiteGenerationRequest(**_raw(name, **over))


def _uploads(n: int, start: int = 1) -> list:
    return [{"url": f"{C}shop{i}.jpg", "name": ""} for i in range(start, start + n)]


def _page(spec, plan=None, mode: str = "light", **theme_over) -> str:
    theme = theme_from_plan(plan, color_mode=mode)
    for key, value in theme_over.items():
        setattr(theme, key, value)
    html = compose_page(spec, theme, fallback_copy(spec))
    block = mf.render_menu_block(spec.items, language=spec.lang, wa_digits=spec.wa_digits, show_prices=spec.show_prices,
                                 order_prefill="saya nak order", layout="smart")
    html, _ = mf.fill_menu_slot(html, block)
    return html


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


# ---------------------------------------------------------------------------
# Nothing supplied, nothing shown
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", FIXTURES)
def test_a_brief_without_the_material_gets_none_of_the_supplied_sections(name):
    # two golden fixtures carry a promotion / testimonials; take them away
    spec = build_spec(_req(name, testimonials=[], promo_text=None))
    assert spec.promo is None and spec.gallery == [] and spec.testimonials == []
    html = _page(spec)
    for section_id in ("promo", "gallery", "testimonials"):
        assert f'id="{section_id}"' not in html
    assert not re.search(r"bs-quote|bs-gal-item|bs-promo-card", html[html.index("<body"):])


def test_generated_images_never_become_a_gallery_on_a_page_with_items():
    """With no uploads the image slots hold generated pictures, each made
    for an item's card. One its card did not take is not shown elsewhere."""
    urls = {"hero": HERO, **{f"gallery{i}": f"{C}ai{i}.jpg" for i in range(1, 5)}}
    spec = build_spec(_req("kek"), image_urls=urls, ai_image_urls=list(urls.values()))
    assert spec.gallery == []


def test_praise_in_the_story_is_not_turned_into_a_testimonial():
    story = (
        "Kedai kek di Shah Alam. Pelanggan selalu cakap kek kami paling sedap dan lembut. "
        '"Kek paling sedap" adalah moto kami. Ramai yang repeat order setiap minggu.'
    )
    spec = build_spec(_req("kek", description=story))
    assert spec.testimonials == []


# ---------------------------------------------------------------------------
# Promotion
# ---------------------------------------------------------------------------

def test_promo_text_field_is_shown_word_for_word_with_the_whatsapp_button():
    line = "Beli 2 set, percuma 1 air setiap Jumaat"
    spec = build_spec(_req("agp", promo_text=line))
    assert spec.promo == Promo(text=line)
    out = render_promo(spec)
    assert line in _text(out)
    assert 'id="promo"' in out and "bs-btn-wa" in out and "wa.me/" in out


def test_promo_button_claims_the_offer_and_names_it_in_the_message():
    from urllib.parse import unquote
    line = "Beli 2 set, percuma 1 air setiap Jumaat"
    out = render_promo(build_spec(_req("agp", promo_text=line)))
    assert "Tuntut Promosi" in out and "Pesan di WhatsApp" not in out
    assert line in unquote(out.split("wa.me/", 1)[1].split('"', 1)[0])


def test_promo_is_read_from_the_story_with_its_conditions():
    story = _raw("agp")["description"] + "\nPromo: Diskaun 10% untuk pelajar setiap Isnin. Sah sehingga 31 Disember 2026."
    spec = build_spec(_req("agp", description=story))
    assert spec.promo == Promo(text="Diskaun 10% untuk pelajar setiap Isnin.", detail="Sah sehingga 31 Disember 2026.")
    out = _text(render_promo(spec))
    assert "Diskaun 10% untuk pelajar setiap Isnin." in out and "Sah sehingga 31 Disember 2026." in out


def test_the_typed_promo_wins_over_one_in_the_story():
    story = _raw("agp")["description"] + "\nPromosi: Diskaun 10% untuk pelajar."
    spec = build_spec(_req("agp", description=story, promo_text="Set keluarga RM49 hujung minggu ini"))
    assert spec.promo.text == "Set keluarga RM49 hujung minggu ini"


@pytest.mark.parametrize("sentence", [
    "Kami 100% halal dan bersih.",
    "Makan di kedai: FREE refill nasi & sambal (dine-in sahaja).",
    "Take away caj RM2.00.",
    "Tiada promosi buat masa ini.",
    "After sale service disediakan untuk semua pelanggan.",
    "Coming soon: promosi raya, menu baharu",
])
def test_sentences_that_are_not_an_offer_do_not_become_a_promo(sentence):
    assert bf.extract_promos("Kedai makan di Klang. " + sentence) == []


@pytest.mark.parametrize("sentence", [
    "Beli 2 percuma 1 untuk semua minuman.",
    "Buy 1 free 1 every Tuesday.",
    "Diskaun 15% untuk warga emas.",
    "Enjoy 20% off your first repair.",
    "Tawaran istimewa pembukaan: potong rambut RM10.",
    "Jualan murah hujung tahun bermula 1 Disember.",
])
def test_offers_are_recognised_in_malay_and_english(sentence):
    found = bf.extract_promos("Kedai kami di Klang. " + sentence)
    assert [p.text for p in found] == [sentence]


def test_design_wishes_are_never_read_as_a_promotion():
    """The design brief steers the look only: "gaya promosi raya" is a
    style wish, not an offer the shop is running."""
    spec = build_spec(_req("kek", design_brief="Gaya promosi raya, warna hijau dan emas, diskaun besar-besaran feel"))
    assert spec.promo is None


def test_a_promo_too_long_for_a_banner_is_left_out_not_cut():
    long_line = "Promo " + "sangat panjang " * 20
    assert bf.extract_promos(long_line.strip() + ".") == []
    spec = build_spec(_req("agp"))
    spec.promo = Promo(text="x" * LONG_PROMO_FROM)
    assert "bs-promo-long" in render_promo(spec)
    spec.promo = Promo(text="Diskaun 10%")
    assert "bs-promo-long" not in render_promo(spec)


def test_promo_band_sits_between_the_hero_and_the_menu():
    spec = build_spec(_req("agp", promo_text="Diskaun 10% untuk pelajar"))
    html = _page(spec)
    body = html[html.index("<body"):]
    assert body.index('id="home"') < body.index('id="promo"') < body.index('id="menu"')


# ---------------------------------------------------------------------------
# Gallery
# ---------------------------------------------------------------------------

def test_gallery_is_built_only_from_uploads_nothing_else_uses():
    items = _raw("kek")["menu_items"]
    uploads = [
        {"url": HERO, "name": "Hero Image"},
        {"url": f"{C}item-a.jpg", "name": items[0]["name"]},      # an item's photo
        {"url": f"{C}poster.jpg", "name": ""},                    # a menu board
        {"url": f"{C}free1.jpg", "name": ""},                     # becomes the about photo
        {"url": f"{C}free2.jpg", "name": "Suasana kedai"},
        {"url": f"{C}free3.jpg", "name": ""},
        {"url": f"{C}free4.jpg", "name": "IMG_2041.jpg"},
        {"url": "", "name": "Baris tanpa gambar"},
    ]
    urls = {"hero": HERO, "gallery1": f"{C}item-a.jpg", "gallery1_name": items[0]["name"], "gallery2": f"{C}poster.jpg",
            "gallery2_name": "", "gallery3": f"{C}free1.jpg", "gallery3_name": "", "gallery4": f"{C}free2.jpg",
            "gallery4_name": "Suasana kedai"}
    spec = build_spec(_req("kek", uploaded_images=uploads), image_urls=urls, poster_urls=[f"{C}poster.jpg"])
    assert spec.hero_url == HERO and spec.about_url == f"{C}free1.jpg"
    assert [p.url for p in spec.gallery] == [f"{C}free2.jpg", f"{C}free3.jpg", f"{C}free4.jpg"]
    # the merchant's caption is the alt text; a camera file name is not one
    assert spec.gallery[0].alt == "Suasana kedai"
    assert spec.gallery[2].alt == "Kek Mak Teh – gambar 3"


def test_a_generated_photo_with_no_item_to_sit_on_is_the_about_picture():
    """Weezee (live): a photographer with no item list asked for AI images.
    Four were made under service names, none had a card, and the page went
    out with the hero alone."""
    from app.services.sections import compose_page
    from app.services.sections.copy import fallback_copy
    from app.services.sections.theme import theme_from_plan

    req = type("R", (), {
        "business_name": "Weezee", "description": "Professional photographer specializing in weddings and events.",
        "language": "en", "menu_items": [], "uploaded_images": [], "include_whatsapp": False, "include_maps": False,
        "include_contact_form": False,
    })()
    made = [f"{C}ai-{n}.png" for n in (1, 2, 3)]
    urls = {"hero": HERO, "gallery1": made[0], "gallery1_name": "Wedding Photography", "gallery2": made[1],
            "gallery2_name": "Event Coverage", "gallery3": made[2], "gallery3_name": "Pakej Premium"}
    spec = build_spec(req, image_urls=urls, ai_image_urls=[HERO, *made], language="en")
    assert spec.about_url == made[0] and spec.about_illustrative
    # The other two are the gallery's (see the gallery test below).
    assert [p.url for p in spec.gallery] == made[1:]
    html = compose_page(spec, theme_from_plan(None), fallback_copy(spec), description=req.description)
    assert all(url in html for url in made)
    assert html.count("Image for illustration") == 4  # the hero, the about picture, two gallery tiles

    # With items on the page a named photo belongs to its item, as before.
    items = _raw("kek")["menu_items"]
    named = {"hero": HERO, "gallery1": made[0], "gallery1_name": "Sesuatu yang lain"}
    assert build_spec(_req("kek"), image_urls=named, ai_image_urls=made).about_url == ""
    assert items
    # An uploaded photo with a caption is not taken from the gallery.
    uploads = [{"url": f"{C}u1.jpg", "name": "Suasana kedai"}, {"url": f"{C}u2.jpg", "name": "Majlis"}]
    req.uploaded_images = uploads
    up = {"gallery1": uploads[0]["url"], "gallery1_name": "Suasana kedai", "gallery2": uploads[1]["url"], "gallery2_name": "Majlis"}
    spec = build_spec(req, image_urls=up, language="en")
    assert spec.about_url == "" and [p.url for p in spec.gallery] == [u["url"] for u in uploads]


def test_a_transformed_copy_of_a_used_photo_is_still_the_same_photo():
    base = "https://res.cloudinary.com/demo/image/upload/"
    uploads = [{"url": base + "v1/shop/a.jpg", "name": ""}, {"url": base + "v1/shop/b.jpg", "name": ""},
               {"url": base + "v1/shop/c.jpg", "name": ""}]
    photos = gallery_photos(type("R", (), {"uploaded_images": uploads})(), taken=[base + "c_fill,w_1600/v1/shop/a.jpg"])
    assert [p.url for p in photos] == [base + "v1/shop/b.jpg", base + "v1/shop/c.jpg"]


@pytest.mark.parametrize("uploaded,shown", [(0, 0), (1, 0), (2, 2), (3, 3), (4, 4), (5, 5), (6, 6), (7, 6), (8, 8), (12, 8)])
def test_gallery_shows_a_count_its_grid_is_drawn_for(uploaded, shown):
    spec = build_spec(_req("mamak", uploaded_images=_uploads(uploaded)))
    assert len(spec.gallery) == shown
    out = render_gallery(spec)
    if not shown:
        assert out == "" and uploaded < GALLERY_MIN_PHOTOS
        return
    assert shown in GALLERY_COUNTS and f"bs-gal-{shown}" in out
    assert out.count("<img") == out.count("<figure") == shown
    srcs = re.findall(r'<img src="([^"]+)"', out)
    assert len(set(srcs)) == shown, "no photo twice"
    assert all(' alt="' in img and 'loading="lazy"' in img for img in re.findall(r"<img[^>]*>", out))


def test_every_drawn_gallery_count_has_its_own_grid_rule():
    css = render_css(theme_from_plan(None))
    for count in GALLERY_COUNTS:
        assert f".bs-gal-{count}" in css


def test_service_businesses_call_the_gallery_their_work():
    assert "Galeri Kerja" in render_gallery(build_spec(_req("salon", uploaded_images=_uploads(3))))
    assert ">Galeri<" in render_gallery(build_spec(_req("kek", uploaded_images=_uploads(3))))


# ---------------------------------------------------------------------------
# Testimonials
# ---------------------------------------------------------------------------

QUOTES = [
    {"text": "Sambal dia memang padu. Dah tiga kali repeat order minggu ni.", "name": "Kak Ana", "rating": 5},
    {"text": "Servis laju dan harga berpatutan.", "name": "Encik Faiz", "rating": 4},
    {"text": "Porsi besar, memang berbaloi.", "name": ""},
]


def test_supplied_testimonials_reach_the_page_word_for_word():
    spec = build_spec(_req("agp", testimonials=QUOTES))
    assert [(t.text, t.name, t.rating) for t in spec.testimonials] == [
        (QUOTES[0]["text"], "Kak Ana", 5), (QUOTES[1]["text"], "Encik Faiz", 4), (QUOTES[2]["text"], "", 0),
    ]
    out = render_testimonials(spec)
    text = _text(out)
    for quote in QUOTES:
        assert quote["text"] in text
    assert "Kak Ana" in text and "Encik Faiz" in text
    assert out.count("<blockquote>") == 3 and out.count("<figure") == 3


def test_stars_and_names_appear_only_when_the_merchant_gave_them():
    spec = build_spec(_req("agp", testimonials=QUOTES))
    cards = render_testimonials(spec).split('<figure class="bs-quote">')[1:]
    assert 'aria-label="5 daripada 5 bintang"' in cards[0] and cards[0].count("bs-star-off") == 0
    assert 'aria-label="4 daripada 5 bintang"' in cards[1] and cards[1].count("bs-star-off") == 1
    assert "bs-stars" not in cards[2] and "figcaption" not in cards[2], "no rating and no name were given"


def test_testimonials_written_into_the_story_are_read_in_the_explicit_form_only():
    story = _raw("agp")["description"] + (
        '\nTestimoni: "Sambal dia memang padu" - Kak Ana\n'
        "Ulasan pelanggan:\n"
        '- "Harga berpatutan dan porsi besar" — Aiman\n'
        '- "Sedap!" oleh Siti\n'
        "Kami buka setiap hari.\n"
        '"Bukan dalam blok testimoni" - Abu\n'
    )
    spec = build_spec(_req("agp", description=story))
    assert [(t.text, t.name) for t in spec.testimonials] == [
        ("Sambal dia memang padu", "Kak Ana"), ("Harga berpatutan dan porsi besar", "Aiman"), ("Sedap!", "Siti"),
    ]
    assert all(t.rating == 0 for t in spec.testimonials), "a rating is never assumed"


def test_a_quote_is_shown_whole_or_not_at_all_and_never_twice():
    long_quote = "Sedap sangat. " * 40
    spec = build_spec(_req("agp", testimonials=[
        {"text": "Servis laju dan harga berpatutan.", "name": "Faiz"},
        {"text": "Servis laju dan harga berpatutan.", "name": "Faiz lagi"},
    ]))
    assert len(spec.testimonials) == 1
    request = type("R", (), {"testimonials": [{"text": long_quote}, "Ringkas dan padat."], "description": ""})()
    from app.services.sections.spec import testimonials_for
    assert [t.text for t in testimonials_for(request)] == ["Ringkas dan padat."]


def test_at_most_six_testimonials_and_a_layout_for_every_count():
    many = [{"text": f"Testimoni nombor {i} yang berbeza.", "name": f"Pelanggan {i}"} for i in range(1, 10)]
    for count, cls in ((1, "bs-quotes-1"), (2, "bs-quotes-2"), (3, "bs-quotes-3"), (4, "bs-quotes-2"),
                       (5, "bs-quotes-3 bs-quotes-5"), (6, "bs-quotes-3"), (9, "bs-quotes-3")):
        spec = build_spec(_req("agp", testimonials=many[:count]))
        out = render_testimonials(spec)
        assert len(spec.testimonials) == min(count, TESTIMONIALS_MAX)
        assert f'class="bs-quotes {cls}"' in out


def test_testimonial_text_cannot_inject_markup():
    spec = build_spec(_req("agp", testimonials=[{"text": '<script>alert(1)</script> "bagus" & sedap', "name": "<b>Ana</b>"}]))
    out = render_testimonials(spec)
    assert "<script>" not in out and "<b>" not in out
    assert "&lt;script&gt;" in out


# ---------------------------------------------------------------------------
# Questions and answers
# ---------------------------------------------------------------------------

def test_every_answer_is_a_fact_the_merchant_gave():
    spec = build_spec(_req("agp"))
    answers = {f.question: f.answer for f in spec.faqs}
    assert len(spec.faqs) >= FAQ_MIN
    assert spec.phone_display in answers["Macam mana nak buat pesanan?"]
    assert spec.address in answers["Di mana lokasi anda?"]
    refill = next(b.text for b in spec.banners if b.kind == "refill")
    assert answers["Ada refill percuma?"].rstrip(".") == refill.rstrip(".")
    charge = next(b.text for b in spec.banners if b.kind == "charge")
    assert answers["Ada caj untuk bungkus?"].rstrip(".") == charge.rstrip(".")
    for chip in spec.option_chips:
        assert chip.label in answers["Boleh pilih tahap pedas?"]


def test_no_question_is_asked_about_a_fact_that_was_not_given():
    raw = _raw("agp", opening_hours=None, is_24h=False, payment_methods=None, include_ecommerce=False)
    spec = build_spec(WebsiteGenerationRequest(**raw))
    questions = " | ".join(f.question for f in spec.faqs)
    assert "waktu operasi" not in questions.lower()
    assert "bayaran" not in questions.lower()
    assert "penghantaran" not in questions.lower()


def test_fewer_than_three_real_answers_is_no_section():
    raw = _raw("kek", whatsapp_number=None, include_whatsapp=False, location_address=None, opening_hours=None,
               payment_methods=None, include_ecommerce=False, is_24h=False)
    raw["description"] = "Kedai kek buatan tangan untuk majlis hari jadi dan perkahwinan."
    spec = build_spec(WebsiteGenerationRequest(**raw))
    assert spec.faqs == [] and render_faq(spec) == ""
    assert 'id="faq"' not in _page(spec)


def test_the_merchants_own_questions_come_first_and_are_verbatim():
    story = _raw("mamak")["description"] + (
        "\nS: Ada parking? J: Ada, parking percuma depan kedai."
        "\nSoalan: Boleh tempah untuk kenduri?\nJawapan: Boleh, WhatsApp kami 3 hari awal."
        "\nQ: Soalan tanpa jawapan?"
    )
    spec = build_spec(_req("mamak", description=story))
    assert (spec.faqs[0].question, spec.faqs[0].answer) == ("Ada parking?", "Ada, parking percuma depan kedai.")
    assert (spec.faqs[1].question, spec.faqs[1].answer) == ("Boleh tempah untuk kenduri?", "Boleh, WhatsApp kami 3 hari awal.")
    assert "Soalan tanpa jawapan?" not in [f.question for f in spec.faqs]
    assert len(spec.faqs) <= FAQ_MAX


def test_faq_speaks_the_page_language():
    spec = build_spec(_req("kedai_telefon"))
    assert spec.lang == "en"
    questions = [f.question for f in spec.faqs]
    assert "How do I book or ask a question?" in questions and "Where are you located?" in questions
    assert not any(re.search(r"\b(kami|anda|waktu|bayaran)\b", f.question + " " + f.answer, re.I) for f in spec.faqs)
    assert "Questions &amp; answers" in render_faq(spec)


def test_hours_answer_matches_what_the_location_section_says():
    spec = build_spec(_req("mamak"))
    answers = {f.question: f.answer for f in spec.faqs}
    if spec.is_24h:
        assert answers["Bila waktu operasi?"] == "Kami buka 24 jam, setiap hari."
    else:
        assert spec.hours in answers["Bila waktu operasi?"]


def test_faq_rows_are_native_disclosures_with_the_first_open():
    spec = build_spec(_req("agp"))
    out = render_faq(spec)
    assert out.count("<details") == out.count("</details>") == out.count("<summary>") == len(spec.faqs)
    assert out.count("<details class=\"bs-faq-item\" open>") == 1
    assert out.index("<details class=\"bs-faq-item\" open>") < out.index("<details class=\"bs-faq-item\">")
    assert "<script" not in out
    assert "wa.me/" in out, "a way to ask what the list does not cover"


def test_faq_without_whatsapp_has_no_dead_link():
    spec = build_spec(_req("agp"))
    spec.wa_digits = ""
    spec.faqs = [Faq("A?", "a."), Faq("B?", "b."), Faq("C?", "c.")]
    out = render_faq(spec)
    assert "<a " not in out and "bs-faq-more" not in out


def test_faqs_for_needs_no_request():
    spec = build_spec(_req("agp"))
    assert [f.question for f in faqs_for(spec)] == [f.question for f in spec.faqs]


# ---------------------------------------------------------------------------
# The page: order, bands, links, styles
# ---------------------------------------------------------------------------

def _full(name: str = "agp", **over):
    return build_spec(_req(name, uploaded_images=_uploads(6), testimonials=QUOTES,
                           promo_text="Beli 2 set, percuma 1 air setiap Jumaat", **over))


def test_sections_appear_in_reading_order():
    spec = _full()
    body = _page(spec)
    body = body[body.index("<body"):]
    ids = ["home", "promo", "menu", "about", "gallery", "testimonials", "faq", "location", "contact", "footer"]
    positions = [body.index(f'id="{i}"') for i in ids]
    assert positions == sorted(positions)
    order = section_order(spec)
    assert order.index("faq") < order.index("location"), "the answer points down to the map"


@pytest.mark.parametrize("name", FIXTURES)
def test_neighbouring_bands_never_share_a_background(name):
    spec = _full(name)
    bands = section_bands(spec)
    present = [s for s in section_order(spec) if s in bands]
    assert {"gallery", "testimonials", "faq"} <= set(present)
    flags = [bands[s] for s in present]
    assert all(a != b for a, b in zip(flags, flags[1:]))
    html = _page(spec)
    for section, alt in bands.items():
        tag = re.search(rf'<section class="([^"]*)" id="{section.replace("_", "-")}"', html)
        assert tag and (("bs-alt" in tag.group(1).split()) == alt), section


def test_desktop_bar_stays_short_while_drawer_and_footer_list_everything():
    spec = _full()
    nav = render_nav(spec)
    desktop = re.findall(r'href="(#[a-z-]+)"', nav[nav.index("bs-nav-links"):nav.index("bs-nav-end")])
    drawer = re.findall(r'class="bs-drawer-link" href="(#[a-z-]+)"', nav)
    assert desktop == ["#menu", "#about", "#location", "#contact"]
    assert drawer == ["#menu", "#about", "#gallery", "#testimonials", "#faq", "#location", "#contact"]
    footer = render_footer(spec, fallback_copy(spec))
    assert all(f'href="{href}"' in footer for href in drawer)
    page = _page(spec)
    for href in drawer:
        assert f'id="{href[1:]}"' in page, f"{href} must land on a section"


@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("tone", TONES)
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_full_page_is_well_formed_in_every_style(variant, tone, mode):
    spec = _full()
    html = _page(spec, mode=mode, variant=variant, tone=tone, align="left" if variant == "editorial" else "center")
    body = html[html.index("<body"):]
    assert body.count("<h1") == 1
    for tag in ("section", "figure", "blockquote", "details", "summary", "figcaption"):
        assert body.count(f"<{tag}") == body.count(f"</{tag}>"), tag
    assert not re.search(r'\son[a-z]+="', body)
    for img in re.findall(r"<img[^>]*>", body):
        assert " alt=" in img
    css = html[html.index('<style id="binaapp-sections-css">'):html.index("</style>")]
    assert "color-mix(" not in css
    for cls in (".bs-promo-card", ".bs-gal-item", ".bs-quote", ".bs-faq-item"):
        assert cls in css


@pytest.mark.parametrize("key", sorted(dd.DIRECTION_BY_KEY))
def test_promo_band_and_its_button_are_readable_in_every_direction(key):
    d = dd.DIRECTION_BY_KEY[key]
    plan = {"direction": d.key, "palette": dict(d.palette), "type": dict(d.type), "hero_treatment": d.hero_treatment,
            "layout_notes": d.layout_notes, "theme": d.theme}
    tokens = colour_tokens(theme_from_plan(plan, color_mode=d.theme))
    assert contrast_ratio(tokens["--promo-fg"], tokens["--promo-bg"]) >= 4.5
    # still the accent, at most a shade away from it
    assert contrast_ratio(tokens["--promo-bg"], tokens["--accent-fill"]) < 1.5
    # stars and the quote mark are shapes on a card: they must be visible
    assert contrast_ratio(tokens["--pill-fg"], tokens["--pill-bg"]) >= 4.5


def test_new_sections_use_only_tokens_the_repaint_refreshes():
    """A Design Studio repaint rewrites the colour tokens. A hard-coded
    colour in these rules would keep the old palette."""
    css = render_css(theme_from_plan(None))
    rules = re.findall(r"\.bs-(?:promo|gal|quote|quotes|star|stars|faq)[^{}]*\{[^}]*\}", css)
    assert len(rules) > 40
    tokens = set(colour_tokens(theme_from_plan(None)))
    for rule in rules:
        for var in re.findall(r"var\((--[a-z0-9-]+)", rule):
            if var.endswith(("-color", "-fill", "-fg", "-bg", "-strong", "-2")) or var in ("--line", "--tint"):
                assert var in tokens, (var, rule[:80])
        hard = re.findall(r"#[0-9a-fA-F]{3,6}\b", re.sub(r"mask-image:[^;}]*", "", rule))
        assert not hard, rule[:120]


def test_spec_summary_reports_the_optional_sections():
    summary = _full().as_dict()
    assert summary["promo"] is True and summary["gallery"] == 6 and summary["testimonials"] == 3
    assert summary["faqs"] >= FAQ_MIN


# ---------------------------------------------------------------------------
# The request: form body -> generator
# ---------------------------------------------------------------------------

def test_api_coerces_testimonial_rows_from_the_form():
    from app.main import _coerce_testimonials
    rows = [
        {"text": "  Sambal dia\n memang padu ", "name": " Kak Ana ", "rating": "5"},
        {"text": "", "name": "Baris kosong"},
        {"text": "ok"},
        {"text": "Servis laju", "rating": 9},
        "Ringkas dan padat",
        {"text": "x" * 321},
        42,
    ]
    assert _coerce_testimonials(rows) == [
        {"text": "Sambal dia memang padu", "name": "Kak Ana", "rating": 5},
        {"text": "Servis laju"},
        {"text": "Ringkas dan padat"},
    ]
    assert _coerce_testimonials(None) == [] and _coerce_testimonials("abc") == []
    assert len(_coerce_testimonials([{"text": f"Testimoni {i} bagus"} for i in range(20)])) == 6


def test_job_payload_keeps_what_the_merchant_typed():
    from app.main import _input_payload_for_job
    payload = _input_payload_for_job({"testimonials": [{"text": "Servis laju", "name": "Faiz"}], "promo_text": "Diskaun 10%"})
    assert payload["testimonials"] == [{"text": "Servis laju", "name": "Faiz"}]
    assert payload["promo_text"] == "Diskaun 10%"


def _photographer(**over):
    fields = {
        "business_name": "Weezee", "description": "Professional photographer specializing in weddings and events.",
        "language": "en", "menu_items": [], "uploaded_images": [], "include_whatsapp": False, "include_maps": False,
        "include_contact_form": False, "business_type": "services",
    }
    fields.update(over)
    return type("R", (), fields)()


def test_spare_generated_photos_are_gallery_tiles_under_their_label():
    """Weezee (live): the owner asked for the generated photos a page with
    no item list has no other place for to be shown in the gallery. Each
    is labelled, and the section is not called the merchant's work."""
    made = [f"{C}ai-{n}.png" for n in (1, 2, 3, 4)]
    urls = {"hero": HERO}
    for i, url in enumerate(made, start=1):
        urls[f"gallery{i}"], urls[f"gallery{i}_name"] = url, f"Pakej {i}"
    spec = build_spec(_photographer(), image_urls=urls, ai_image_urls=[HERO, *made], language="en")
    assert spec.vertical == "services" and spec.about_url == made[0]
    assert [(p.url, p.illustrative) for p in spec.gallery] == [(u, True) for u in made[1:]]
    # The name a picture was generated under is not its caption.
    assert [p.alt for p in spec.gallery] == [f"Weezee – photo {n}" for n in (1, 2, 3)]
    out = render_gallery(spec)
    assert out.count('class="bs-gal-item"') == 3 and out.count('<span class="bs-ai-label">Image for illustration</span>') == 3
    assert "Pakej" not in out
    # "Our Work" over a generated picture would be a claim; it is a gallery.
    assert ">Gallery<" in out and "Our Work" not in out
    from app.services.sections.render import _all_links
    assert ("#gallery", "Gallery") in _all_links(spec)

    # The merchant's own photos come first and carry no label; with one of
    # their own in it the section is still not called their work.
    uploads = [{"url": f"{C}own-{n}.jpg", "name": ""} for n in (1, 2)]
    spec = build_spec(_photographer(uploaded_images=uploads), image_urls=urls, ai_image_urls=[HERO, *made], language="en")
    assert [(p.url, p.illustrative) for p in spec.gallery] == [(u["url"], False) for u in uploads] + [(u, True) for u in made[1:]]
    out = render_gallery(spec)
    assert out.count("bs-ai-label") == 3 and out.index("own-2.jpg") < out.index("ai-2.png") and "Our Work" not in out
    # Uploads alone are the merchant's work, as before.
    own = build_spec(_photographer(uploaded_images=uploads), language="en")
    assert "Our Work" in render_gallery(own) and "bs-ai-label" not in render_gallery(own)

    # One spare picture is no gallery, and a poster is never a tile.
    two = {k: v for k, v in urls.items() if k[:8] in ("hero", "gallery1", "gallery2")}
    assert build_spec(_photographer(), image_urls=two, ai_image_urls=[HERO, *made], language="en").gallery == []
    spec = build_spec(_photographer(), image_urls=urls, ai_image_urls=[HERO, *made], poster_urls=[made[1]], language="en")
    assert [p.url for p in spec.gallery] == made[2:]
    # A picture that was not generated (stock) is not a tile either.
    assert build_spec(_photographer(), image_urls=urls, ai_image_urls=[HERO], language="en").gallery == []


def test_a_generated_gallery_photo_nobody_checked_stays_off_the_page(monkeypatch):
    """The image check passes a picture it could not reach. The text gate
    that runs on the finished page would then swap or empty its tile."""
    from app.services.ai_service import AIService
    from app.services.image_vision_check import VisionVerdict
    made = [f"{C}ai-{n}.png" for n in (1, 2, 3, 4)]
    urls = {"hero": HERO}
    for i, url in enumerate(made, start=1):
        urls[f"gallery{i}"], urls[f"gallery{i}_name"] = url, f"Pakej {i}"
    service = AIService()
    service._ai_image_urls = [HERO, *made]
    kw = dict(image_urls=urls, plan=None, color_mode="light", language="en", image_choice="ai")
    request = WebsiteGenerationRequest(
        business_name="Weezee", description="Professional photographer specializing in weddings and events.", language="en",
        subdomain="weezee",
    )

    def gallery(available, verdicts):
        monkeypatch.setattr(service, "_image_check_available", lambda: available)
        service._image_verdicts = verdicts
        return [p.url for p in service._composed_spec_and_theme(request, **kw)[0].gallery]

    clean, texty = VisionVerdict(has_text=False), VisionVerdict(has_text=True)
    unreached = VisionVerdict(checked=False)
    assert gallery(True, {u: clean for u in made}) == made[1:]
    # the verdict was remembered under the URL before its delivery transform
    assert gallery(True, {u.replace("/upload/", "/upload/c_fill,w_800/"): clean for u in made}) == made[1:]
    assert gallery(True, {made[1]: clean, made[2]: unreached, made[3]: clean}) == [made[1], made[3]]
    assert gallery(True, {made[1]: clean, made[2]: texty}) == []  # one photo is no gallery
    assert gallery(True, {}) == []
    # No image check configured: nothing is checked anywhere, nothing is withheld.
    assert gallery(False, {}) == made[1:]


def test_generated_photos_are_still_known_after_the_section_crops(monkeypatch):
    """Weezee, built on production after the gallery change: the page had a
    hero with no label and nothing else. A designed page crops every image
    URL for its section after the generated photos were noted down, so no
    cropped URL was found among them."""
    from app.services.ai_service import AIService
    from app.services.image_intelligence import apply_section_crops
    from app.services.image_vision_check import VisionVerdict
    from app.services.sections.render import render_about, render_hero
    made = [f"{C}v179809874/binaapp/ai-{n}.jpg" for n in (1, 2, 3, 4)]
    urls = {"hero": HERO}
    for i, url in enumerate(made, start=1):
        urls[f"gallery{i}"], urls[f"gallery{i}_name"] = url, f"Pakej {i}"
    cropped = apply_section_crops(urls, item_role="product")
    assert cropped["hero"] != HERO and all(cropped[f"gallery{i}"] != made[i - 1] for i in (1, 2, 3, 4))

    spec = build_spec(_photographer(), image_urls=cropped, ai_image_urls=[HERO, *made], language="en")
    assert spec.hero_url == cropped["hero"] and spec.hero_illustrative
    assert spec.about_url == cropped["gallery1"] and spec.about_illustrative
    assert [(p.url, p.illustrative) for p in spec.gallery] == [(cropped[f"gallery{i}"], True) for i in (2, 3, 4)]
    copy = fallback_copy(spec)
    label = '<span class="bs-ai-label">Image for illustration</span>'
    assert label in render_hero(spec, copy) and label in render_about(spec, copy) and render_gallery(spec).count(label) == 3
    # A cropped poster is still a poster: not the about picture, not a tile.
    spec = build_spec(_photographer(), image_urls=cropped, ai_image_urls=[HERO, *made], poster_urls=[made[0]], language="en")
    assert spec.about_url == cropped["gallery2"] and [p.url for p in spec.gallery] == [cropped["gallery3"], cropped["gallery4"]]

    # The same page through the service, whose verdicts are remembered
    # under the URLs as they were generated.
    service = AIService()
    service._ai_image_urls = {HERO, *made}
    service._image_verdicts = {u: VisionVerdict(has_text=False) for u in made}
    monkeypatch.setattr(service, "_image_check_available", lambda: True)
    request = WebsiteGenerationRequest(
        business_name="Weezee", description="Professional photographer specializing in weddings and events.", language="en",
        subdomain="weezee",
    )
    spec, _theme = service._composed_spec_and_theme(
        request, image_urls=cropped, plan=None, color_mode="light", language="en", image_choice="ai",
    )
    assert spec.hero_illustrative and spec.about_url == cropped["gallery1"]
    assert [p.url for p in spec.gallery] == [cropped[f"gallery{i}"] for i in (2, 3, 4)]


def test_the_gallery_label_sits_clear_of_every_cut_corner():
    """Some looks clip two corners off a tile; the label is bottom centre."""
    css = render_css(theme_from_plan(None))
    rule = re.search(r"\.bs-gal-item \.bs-ai-label\{([^}]*)\}", css)
    assert rule and all(part in rule.group(1) for part in ("left:50%", "translateX(-50%)", "top:auto", "right:auto", "bottom:"))


def test_schema_refuses_a_rating_outside_one_to_five():
    with pytest.raises(Exception):
        _req("agp", testimonials=[{"text": "Servis laju", "rating": 7}])
    assert _req("agp", testimonials=[{"text": "Servis laju"}]).testimonials[0].rating is None


def test_no_images_means_no_gallery_either():
    """``image_choice="none"`` keeps the merchant's uploads off the page as
    hero and item photos; they must not come back as a gallery."""
    from app.services.ai_service import AIService
    service = AIService()
    request = _req("mamak", uploaded_images=_uploads(5))
    kw = dict(image_urls={}, plan=None, color_mode="light", language="ms")
    spec, _theme = service._composed_spec_and_theme(request, image_choice="none", **kw)
    assert spec.gallery == [] and service._last_site_spec["gallery"] == 0
    spec, _theme = service._composed_spec_and_theme(request, image_choice="upload", **kw)
    assert len(spec.gallery) == 5 and service._last_site_spec["gallery"] == 5


def test_list_items_and_names_are_not_mistaken_for_questions():
    story = "S. Ali Enterprise menjual alat ganti.\na) Brek\nb) Tayar\nQ: Do you have a - b sizes?\nA: Yes, all sizes."
    assert bf.extract_qa_pairs(story) == [("Do you have a - b sizes?", "Yes, all sizes.")]


def test_two_charges_of_one_kind_share_one_answer():
    from app.services.sections.spec import Banner
    spec = build_spec(_req("agp"))
    spec.banners = [Banner("charge", "Caj tambahan", "Caj servis RM1.00"), Banner("charge", "Caj tambahan", "Caj bekas RM0.50")]
    answers = {f.question: f.answer for f in faqs_for(spec)}
    assert answers["Ada caj tambahan?"] == "Caj servis RM1.00. Caj bekas RM0.50."
