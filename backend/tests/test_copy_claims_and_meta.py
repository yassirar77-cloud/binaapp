"""Kopi Senja (Dec 2026) review, three things every merchant's site carried:

* the chat widget promised "Online · Biasanya balas dalam 5 minit";
* the model's copy added claims the brief never made ("dengan tangan
  sendiri", "Tempah meja", an origin story);
* the meta description was cut mid-word and og:url appeared twice.
"""

import json
from pathlib import Path

from app.services import seo_metadata
from app.services.sections import copy as c
from app.services.sections.spec import SiteSpec

BRIEF = (
    "Kopi Senja Café ialah kafe santai di Seksyen 7, Shah Alam yang menghidangkan kopi tempatan premium, "
    "minuman sejuk dan makanan ringan ala kampung moden. Biji kopi dibancuh segar setiap hari. Tempat lepak "
    "kegemaran pelajar UiTM dan keluarga pada waktu petang dan malam. Sesuai untuk lepak, buat kerja dengan "
    "WiFi percuma, dan tempahan majlis kecil. Pengusaha Muslim. Tempahan dan pesanan melalui WhatsApp."
)


def _spec(description=BRIEF, **kw):
    return SiteSpec(business_name="Kopi Senja Café", vertical="food", description=description,
                    wa_digits="60176119872", **kw)


class TestUnsupportedClaims:
    def test_the_shipped_sentences_are_caught(self):
        spec = _spec()
        assert c.unsupported_claim("Kami membancuh kopi dengan tangan sendiri.", spec) == "handmade"
        assert c.unsupported_claim("Tempah meja atau pesan melalui WhatsApp sekarang.", spec) == "table booking"
        assert c.unsupported_claim("Kopi Senja Café bermula sebagai tempat lepak santai.", spec) == "origin story"
        assert c.unsupported_claim("Semua hidangan kami halal.", spec) == "halal claim"

    def test_what_the_brief_says_is_allowed(self):
        spec = _spec()
        for line in (
            "Biji kopi tempatan premium dibancuh segar setiap hari.",
            "Kami juga terima tempahan majlis kecil.",
            "Tempah dan pesan melalui WhatsApp.",
            "Diuruskan oleh pengusaha Muslim.",
        ):
            assert c.unsupported_claim(line, spec) is None, line

    def test_a_claim_the_merchant_made_stands(self):
        spec = _spec("Roti buatan tangan dengan resipi keluarga sejak 1998. Ada penghantaran sekitar Klang. Sijil halal JAKIM.")
        for line in ("Roti buatan tangan setiap pagi.", "Resipi keluarga kami.", "Penghantaran sekitar Klang.", "Halal JAKIM."):
            assert c.unsupported_claim(line, spec) is None, line

    def test_delivery_is_fine_when_the_site_has_delivery(self):
        assert c.unsupported_claim("Penghantaran ke rumah anda.", _spec()) == "delivery"
        assert c.unsupported_claim("Penghantaran ke rumah anda.", _spec(delivery_available=True)) is None

    def test_only_the_offending_sentence_is_dropped(self):
        text, dropped = c.drop_unsupported_sentences(
            "Kami membancuh kopi dengan tangan sendiri. Pelajar UiTM suka lepak di sini.", _spec())
        assert text == "Pelajar UiTM suka lepak di sini." and dropped == ["handmade"]


def test_parse_copy_keeps_the_story_and_drops_the_invention():
    spec = _spec()
    raw = json.dumps({
        "kicker": "Kafe santai · Shah Alam",
        "headline": "Kopi dibancuh segar untuk petang di Seksyen 7",
        "subheadline": "Lepak, buat kerja dengan WiFi percuma. Tempah dan pesan melalui WhatsApp.",
        "menu_lead": "",
        "about_title": "Cerita di sebalik senja di Seksyen 7",
        "about_paragraphs": [
            "Kopi Senja Café bermula sebagai tempat lepak santai. Setiap hari kami membancuh kopi dengan tangan sendiri.",
            "Malam dan petang di sini meriah dengan pelajar UiTM. Kami juga terima tempahan majlis kecil.",
        ],
        "tagline": "Kopi tempatan premium, dibancuh segar setiap hari.",
        "contact_lead": "Tempah meja atau pesan minuman kegemaran anda melalui WhatsApp sekarang.",
    })
    out = c.parse_copy(raw, spec)
    page = " ".join([out.headline, out.subheadline, out.tagline, out.contact_lead, *out.about_paragraphs])
    assert "tangan sendiri" not in page and "Tempah meja" not in page and "bermula sebagai" not in page
    assert out.about_paragraphs == ["Malam dan petang di sini meriah dengan pelajar UiTM. Kami juga terima tempahan majlis kecil."]
    assert out.contact_lead == c.fallback_copy(spec).contact_lead
    assert out.headline.startswith("Kopi dibancuh segar")  # honest fields are untouched
    assert out.source == "mixed" and any("handmade" in r for r in out.rejected)


def test_fallback_copy_makes_no_unsupported_claim():
    spec = _spec()
    fb = c.fallback_copy(spec)
    for line in [fb.headline, fb.subheadline, fb.tagline, fb.contact_lead, fb.about_title, *fb.about_paragraphs]:
        assert c.unsupported_claim(line, spec) is None, line


def test_prompt_tells_the_model_not_to_add_claims():
    prompt = c.build_copy_prompt(_spec())
    assert "Do not add anything the brief does not state" in prompt and "table bookings" in prompt


def test_meta_description_never_ends_mid_word():
    out = seo_metadata.meta_description(BRIEF)
    assert len(out) <= 160 and not out.endswith("Biji kop")
    assert out.endswith(".") or out.endswith("…")


def test_composed_page_uses_the_sentence_aware_description():
    src = Path(c.__file__).with_name("compose.py").read_text(encoding="utf-8")
    assert "[:160]" not in src and "_meta_description(" in src


def test_og_url_is_not_duplicated_when_attributes_are_reversed():
    html = ('<html><head><title>x</title><meta content="https://preview.binaapp.my" property="og:url">'
            "</head><body></body></html>")
    out = seo_metadata.finalize_published_seo(html, "https://kopisenja.binaapp.my", "Kopi Senja")
    assert out.count("og:url") == 1 and 'content="https://kopisenja.binaapp.my"' in out
    again = seo_metadata.finalize_published_seo(out, "https://kopisenja.binaapp.my", "Kopi Senja")
    assert again.count("og:url") == 1


def test_chat_widget_makes_no_presence_or_reply_time_promise():
    js = (Path(__file__).resolve().parents[1] / "static" / "widgets" / "chat-widget.js").read_text(encoding="utf-8")
    header = js[js.index('class="binaapp-header"'):js.index('class="binaapp-header-close"')]
    assert "5 minit" not in header and "Online" not in header and "binaapp-status-dot" not in header
