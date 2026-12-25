"""
Opening hours a merchant wrote in the story are shown on the page.

Live test, 25 Dec 2026 (kedaijer, a fresh fish shop): the merchant wrote
"Buka setiap hari 7 pagi hingga 2 petang, tutup hari Isnin". The create
form has no hours field, and the page took hours from that field only, so
the hours were on no page built from the form. The About text said "dari
pagi hingga awal petang".

The sentence is copied, never interpreted, and only when the story has
exactly one statement of hours.
"""

import pytest

from app.models.schemas import Language, MenuItemInput, WebsiteGenerationRequest
from app.services.data_consistency import hours_from_story, normalize_hours
from app.services.sections import build_spec, compose_page, fallback_copy, theme_from_plan

FISH_SHOP = (
    "Kedai ikan segar di Seksyen 7, Shah Alam sejak 2015. Ikan sampai terus dari jeti setiap pagi. "
    "Buka setiap hari 7 pagi hingga 2 petang, tutup hari Isnin. "
    "Penghantaran RM5 dalam 5 km, RM8 dalam 10 km, percuma untuk pesanan RM100 ke atas."
)
FISH_HOURS = "Setiap hari 7 pagi hingga 2 petang, tutup hari Isnin"


def test_the_live_brief():
    assert hours_from_story(FISH_SHOP) == FISH_HOURS
    info = normalize_hours(None, FISH_SHOP, "ms")
    assert (info.text, info.is_24h, info.source) == (FISH_HOURS, False, "story")


@pytest.mark.parametrize("story, hours", [
    ("Kami buka dari 9 pagi hingga 10 malam setiap hari.", "9 pagi hingga 10 malam setiap hari"),
    ("Waktu operasi: 10:00 - 22:00, tutup Jumaat", "10:00 - 22:00, tutup Jumaat"),
    ("Open daily 9am-10pm. Free parking.", "Daily 9am-10pm"),
    ("We are open from 8.30am to 5pm, closed on Sundays and public holidays",
     "8.30am to 5pm, closed on Sundays and public holidays"),
    ("Buka 8 hingga 5 petang, Isnin hingga Sabtu", "8 hingga 5 petang, Isnin hingga Sabtu"),
    ("Buka Isnin hingga Jumaat 9 pagi - 6 petang", "Isnin hingga Jumaat 9 pagi - 6 petang"),
    ("Open Monday to Saturday, 10am - 8pm", "Monday to Saturday, 10am - 8pm"),
    ("Restoran kami beroperasi dari jam 7 pagi sehingga 11 malam, setiap hari kecuali Selasa.",
     "7 pagi sehingga 11 malam, setiap hari kecuali Selasa"),
])
def test_the_merchants_words_are_kept(story, hours):
    assert hours_from_story(story) == hours


@pytest.mark.parametrize("story, hours", [
    # The sentence goes on to something else: it is cut there.
    ("Kedai buka 11 pagi - 9 malam dan kami hantar sekitar Bangi dengan caj RM5", "11 pagi - 9 malam"),
    ("Buka 9 pagi - 6 petang, harga dari RM5", "9 pagi - 6 petang"),
])
def test_the_sentence_is_cut_where_it_stops_being_about_hours(story, hours):
    assert hours_from_story(story) == hours


@pytest.mark.parametrize("story", [
    "",
    "Kedai biasa. Kami buka cawangan baru pada 2020.",
    "Buka cawangan kedua di Bangi dengan 9 pagi - 5 petang servis.",
    "Tempahan dibuka 1 hingga 5 haribulan setiap bulan.",
    "Harga dari RM5 hingga RM20. Buka setiap hari.",
    "Buka harga RM7 - 9 malam",
    "Sejak 2015 hingga 2026 kami berniaga. Menu RM7 - RM12.",
    # Two statements of hours are not merged or chosen between.
    "Buka Isnin-Jumaat 9 pagi - 6 petang. Buka Sabtu 9 pagi - 1 tengah hari.",
    # Too long to be an hours line.
    "Buka 9 pagi - 6 petang, " + ", ".join(["tutup hari Isnin"] * 8),
])
def test_nothing_is_shown_when_the_story_is_not_plainly_one_statement_of_hours(story):
    assert hours_from_story(story) is None
    assert normalize_hours(None, story, "ms").text is None


def test_the_hours_field_still_wins_and_24_hours_still_reads_24_hours():
    assert normalize_hours("10am - 10pm", FISH_SHOP).as_dict() == {"is_24h": False, "text": "10am - 10pm", "source": "structured"}
    always = normalize_hours(None, "Dobi layan diri 24 jam. Buka 7 pagi hingga 2 petang.", "ms")
    assert (always.is_24h, always.text) == (True, "Buka 24 jam")


def test_the_page_shows_the_hours():
    hours = normalize_hours(None, FISH_SHOP, "ms").text
    request = WebsiteGenerationRequest(
        description=FISH_SHOP, language=Language.MALAY, business_name="Kedai ikan wee", subdomain="kedaijer",
        whatsapp_number="0198765432", color_mode="light", opening_hours=hours,
        menu_items=[MenuItemInput(name="Ikan Kembung", price="14"), MenuItemInput(name="Sotong", price="28")],
    )
    spec = build_spec(request, image_urls={"hero": "https://res.cloudinary.com/x/image/upload/hero.jpg"})
    assert spec.hours == FISH_HOURS and spec.is_24h is False
    html = compose_page(spec, theme_from_plan({}, color_mode="light"), fallback_copy(spec))
    assert f"{FISH_HOURS}</span>" in html and 'class="bs-hero-note"' in html
