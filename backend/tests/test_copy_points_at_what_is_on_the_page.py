"""
Fix 2 (copy): a page never mentions a section or a contact method it does
not have, a brief with no way to reach the business is sent back before
anything is generated, and a service business shows COD only when the
merchant chose it.

Evidence: weezee.binaapp.my (job ea5fff8d). The published page said
"Browse my portfolio" with no portfolio, "book by email" with no email
button, and showed "Cash on delivery" for a wedding photographer.
"""

import pytest
from fastapi.testclient import TestClient

from app.models.schemas import Language, WebsiteGenerationRequest
from app.services import copy_claims, payment_display, story_contacts
from app.services.sections import build_spec
from app.services.sections import copy as copy_mod
from tests.test_menu_items_roundtrip import _post

WA = '<a class="btn" href="https://wa.me/60126973105?text=Hi">Chat</a>'
MAIL = '<a href="mailto:hello@weezee.my">hello@weezee.my</a>'
GALLERY = '<section id="gallery" class="bs-gallery"><h2>Our work</h2><img src="https://res.cloudinary.com/x/1.jpg"></section>'
EMPTY_GALLERY = '<section id="gallery" class="bs-gallery"><h2>Our work</h2></section>'
MAP_SLOT = '<section id="location"><div id="binaapp-maps-slot"></div></section>'


def _page(*parts: str) -> str:
    return "<!DOCTYPE html><html><head><title>Portfolio email map</title></head><body>" + "".join(parts) + "</body></html>"


# ── what a page has ──────────────────────────────────────────────────────


def test_features_are_read_from_the_page_itself():
    bare = copy_claims.page_features(_page("<p>Hello</p>"))
    assert bare.as_dict() == dict.fromkeys(copy_claims.KINDS, False)
    full = copy_claims.page_features(_page(WA, MAIL, GALLERY, MAP_SLOT), address="12 Jalan Mawar, Shah Alam")
    assert full.as_dict() == {"gallery": True, "email": True, "whatsapp": True, "map": True, "delivery": False, "booking": True}
    # A gallery with no picture in it is not a gallery; a maps slot with no
    # address stays empty (the map is injected only with an address).
    assert copy_claims.page_features(_page(EMPTY_GALLERY)).gallery is False
    assert copy_claims.page_features(_page(MAP_SLOT)).map is False
    # Delivery is the merchant's to state: switched on, COD chosen, or in the brief.
    assert copy_claims.page_features(_page(""), delivery_on=True).delivery
    assert copy_claims.page_features(_page(""), payment_methods=["cod"]).delivery
    assert copy_claims.page_features(_page(""), brief="Kami buat penghantaran sekitar Shah Alam").delivery


# ── the validator, kind by kind ──────────────────────────────────────────

CASES = [
    ("gallery", "Browse my portfolio to see more.", GALLERY),
    ("gallery", "Lihat galeri kami untuk hasil kerja terkini.", GALLERY),
    ("email", "Send us an email for a quote.", MAIL),
    ("email", "Hantar e-mel kepada kami untuk sebut harga.", MAIL),
    ("whatsapp", "Message us on WhatsApp any time.", WA),
    ("map", "Find us on the map below.", MAP_SLOT),
    ("map", "Peta dan arah ada di bahagian Lokasi.", MAP_SLOT),
    ("delivery", "We offer free delivery around town.", None),
    ("delivery", "We accept cash on delivery (COD).", None),
    ("booking", "Tempah slot anda hari ini.", WA),
]


@pytest.mark.parametrize("kind,sentence,backing", CASES, ids=[f"{k}-{i}" for i, (k, _s, _b) in enumerate(CASES)])
def test_a_sentence_is_removed_unless_the_page_has_what_it_points_at(kind, sentence, backing):
    body = f"<section id='about'><h2>About us</h2><p>We are a small family studio. {sentence} We love what we do.</p></section>"
    kwargs = {"address": "12 Jalan Mawar"}
    # Without the section / contact method: reported, then removed.
    claims = copy_claims.check_page(_page(body), **kwargs)
    assert [c.kind for c in claims] == [kind] and claims[0].text == sentence
    html, report = copy_claims.enforce_page(_page(body), **kwargs)
    assert sentence not in html and "We are a small family studio." in html and "We love what we do." in html
    assert report.ok and len(report.removed) == 1 and report.removed[0].startswith(kind)
    # With it: untouched, byte for byte.
    if backing is None:
        backed, rep2 = copy_claims.enforce_page(_page(body), delivery_on=True, **kwargs)
    else:
        backed, rep2 = copy_claims.enforce_page(_page(body, backing), **kwargs)
    assert sentence in backed and rep2.ok and not rep2.removed
    assert backed == (_page(body) if backing is None else _page(body, backing))


def test_the_weezee_page():
    """Portfolio with no portfolio, email with no email, COD for a
    photographer: all three leave the page; the rest of it stays."""
    html = _page(
        '<header><nav><a href="#about">About</a><a href="#gallery">Portfolio</a><a href="#contact">Contact</a></nav></header>',
        '<section id="home"><h1>Weezee Photography</h1><p>Wedding and event photographer in Shah Alam.</p></section>',
        '<section id="about"><h2>About</h2><p>Natural light, candid moments. Browse my portfolio and book by email.</p></section>',
        '<section id="contact"><h2>Get in touch</h2><p>Email me to book your session.</p>'
        '<a href="https://instagram.com/weezee">Instagram</a></section>',
        '<footer><div class="bs-footer-pay"><span>Cash on delivery (COD)</span></div><p>© Weezee Photography</p></footer>',
    )
    out, report = copy_claims.enforce_page(html, business_name="Weezee Photography", brief="Wedding and event photographer.")
    for gone in ("Browse my portfolio", "book by email", "Email me to book", "Cash on delivery", ">Portfolio<"):
        assert gone not in out, gone
    for kept in ("Weezee Photography", "Natural light, candid moments.", "Get in touch", "Instagram", ">About<", ">Contact<"):
        assert kept in out, kept
    assert report.ok and len(report.removed) == 4
    assert copy_claims.check_page(out, business_name="Weezee Photography") == []


def test_names_are_not_claims_and_forms_are_not_copy():
    html = _page(
        "<section><h1>Galeri Seni Aina</h1><p>Galeri Seni Aina menjual lukisan asli.</p>"
        "<ul><li>Pakej Portfolio Korporat</li></ul></section>",
        "<form><label>Email</label><input name='email'><button>Send booking</button></form>",
    )
    out, report = copy_claims.enforce_page(html, business_name="Galeri Seni Aina", item_names=["Pakej Portfolio Korporat"])
    assert out == html and report.ok and not report.removed


def test_a_claim_in_the_main_heading_is_an_error_not_a_silent_pass():
    html = _page("<section><h1>Browse my portfolio</h1><p>Wedding photographer.</p></section>")
    out, report = copy_claims.enforce_page(html)
    assert "<h1>Browse my portfolio</h1>" in out  # the page's main heading is never deleted
    assert not report.ok and report.remaining[0].startswith("copy_claim_unbacked: gallery")


def test_links_in_the_sentences_that_stay_are_kept():
    html = _page(f"<p>Call us at <a href='tel:+60126973105'>012-697 3105</a>. Browse my portfolio for more. {MAIL}</p>")
    out, report = copy_claims.enforce_page(html)
    assert "portfolio" not in out and "tel:+60126973105" in out and "mailto:hello@weezee.my" in out and report.ok


# ── the copy writer is told, and its fallback is filtered ────────────────


def _photographer(**kw) -> WebsiteGenerationRequest:
    base = dict(
        description=(
            "Weezee Photography is a wedding and event photographer in Shah Alam. Browse my portfolio to see my work. "
            "Book by email to reserve your date. Natural light, candid moments."
        ),
        language=Language.ENGLISH, business_name="Weezee Photography", business_type="services", subdomain="weezee-t",
        include_whatsapp=False, include_maps=False,
    )
    base.update(kw)
    return WebsiteGenerationRequest(**base)


def test_the_merchants_own_sentence_is_left_out_when_the_page_cannot_back_it():
    spec = build_spec(_photographer(), image_urls={}, items=[])
    fallback = copy_mod.fallback_copy(spec)
    text = " ".join([fallback.subheadline, fallback.tagline, fallback.contact_lead, *fallback.about_paragraphs]).lower()
    assert "portfolio" not in text and "email" not in text and "whatsapp" not in text
    assert "candid moments" in text  # the rest of the story is still told
    prompt = copy_mod.build_copy_prompt(spec)
    assert "never mention email" in prompt and "never mention a portfolio or a gallery" in prompt and "never mention a map" in prompt
    # A model that writes them anyway loses the field, not the page.
    assert copy_mod.missing_channel("Browse my portfolio.", spec) == "portfolio or gallery without a gallery section"
    assert copy_mod.missing_channel("Book by email.", spec) == "email without an address"
    assert copy_mod.missing_channel("See the map below.", spec) == "map without a map"


def test_with_the_email_given_the_sentence_stays():
    spec = build_spec(_photographer(contact_email="hello@weezee.my"), image_urls={}, items=[])
    assert copy_mod.missing_channel("Book by email.", spec) is None
    assert "email" in " ".join(copy_mod.fallback_copy(spec).about_paragraphs).lower()


# ── no contact method: asked for before anything is generated ────────────


def test_contact_methods_from_what_the_merchant_gave():
    cm = story_contacts.contact_methods
    assert cm(None, "Kedai kek di Shah Alam") == []
    assert cm("", "") == []
    assert cm("012-697 3105", "Kedai kek") == ["whatsapp"]
    assert "whatsapp" in cm(None, "WhatsApp kami di 012-697 3105")
    assert cm(None, "Emel kami: hello@kedai.my") == ["email"]
    assert cm(None, "Telefon pejabat 03-5544 1234") == ["phone"]
    assert cm(None, "Kedai kek", social_media={"instagram": "https://instagram.com/kedai", "facebook": ""}) == ["social"]
    assert cm(None, "Kedai kek", social_media={"instagram": "  "}) == []
    # A placeholder number is not a contact method.
    assert cm("0123456789", "Kedai kek") == []


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app)


def _start(client, body):
    # An explicit empty number: the shared helper would otherwise add one.
    return _post(client, {"whatsapp_number": "", **body})


BRIEF = {
    "description": "Weezee Photography ialah jurugambar perkahwinan dan majlis di Shah Alam.",
    "business_name": "Weezee Photography", "business_type": "services", "user_id": "u-contact",
}


@pytest.mark.parametrize("language,needle", [("ms", "nombor WhatsApp"), ("en", "WhatsApp number")])
def test_a_brief_with_no_contact_method_is_sent_back_with_a_clear_question(client, language, needle):
    resp, started = _start(client, {**BRIEF, "language": language})
    assert resp.status_code == 400
    data = resp.json()
    assert data["error"] == "contact_method_required" and data["field"] == "whatsapp_number"
    assert needle in data["message"]
    assert started == {}  # nothing was generated, no quota was spent


@pytest.mark.parametrize("extra", [
    {"whatsapp_number": "012-697 3105"},
    {"description": BRIEF["description"] + " Emel: hello@weezee.my"},
    {"description": BRIEF["description"] + " WhatsApp 011-2345 6789"},
    {"social_media": {"instagram": "https://instagram.com/weezee"}},
], ids=["whatsapp-field", "email-in-story", "whatsapp-in-story", "social-link"])
def test_any_one_contact_method_lets_the_build_start(client, extra):
    resp, started = _start(client, {**BRIEF, "language": "ms", **extra})
    assert resp.status_code == 200, resp.text
    assert started and started.get("image_choice")  # the build was handed to the task


# ── COD is not shown for a service business unless it was chosen ─────────

FORM_DEFAULT = {"cod": True, "qr": False}  # what the create page sends untouched


@pytest.mark.parametrize("business_type,name,story", [
    ("services", "Weezee Photography", "Jurugambar perkahwinan dan majlis di Shah Alam"),
    ("services", "Sejuk Aircond", "Servis aircond rumah dan pejabat, cuci kimia dan top-up gas"),
    ("salon", "Salon Seri", "Salon rambut wanita: potong, warna dan rawatan keratin"),
    ("services", "Dobi Bersih", "Dobi layan diri 24 jam"),
    (None, "Homestay Damai", "Homestay tepi sawah di Sekinchan, 3 bilik"),
    ("services", "Bengkel Ah Seng", "Bengkel kereta, tukar minyak hitam dan tayar"),
], ids=["photographer", "aircond", "salon", "dobi", "homestay", "bengkel"])
def test_a_service_business_does_not_show_cod_by_default(business_type, name, story):
    shown = payment_display.shown_payment_methods(FORM_DEFAULT, business_type=business_type, business_name=name, description=story)
    assert shown == []
    # QR the merchant switched on is still shown.
    assert payment_display.shown_payment_methods(
        {"cod": True, "qr": True}, business_type=business_type, business_name=name, description=story,
    ) == ["qr"]


def test_a_service_business_shows_cod_when_the_merchant_chose_it():
    args = dict(business_type="services", business_name="Sejuk Aircond", description="Servis aircond rumah")
    assert payment_display.shown_payment_methods({"cod": True, "cod_explicit": True}, **args) == ["cod"]
    assert payment_display.shown_payment_methods(FORM_DEFAULT, delivery_on=True, **args) == ["cod"]
    for said in ("Bayar COD selepas servis siap", "Bayaran semasa terima", "We accept cash on delivery"):
        assert payment_display.shown_payment_methods(
            FORM_DEFAULT, business_type="services", business_name="Sejuk Aircond", description=f"Servis aircond rumah. {said}.",
        ) == ["cod"], said


@pytest.mark.parametrize("business_type,name,story", [
    ("food", "Mamak Corner", "Nasi kandar dan roti canai 24 jam"),
    ("bakery", "Kek Mama", "Kek dan biskut buatan sendiri"),
    ("clothing", "Butik Benang", "Butik baju kurung dan tudung"),
    (None, "Kafe Senja", "Kafe kopi dan pastri di Shah Alam"),
], ids=["mamak", "bakeri", "butik", "kafe"])
def test_a_shop_that_hands_over_goods_keeps_the_forms_value(business_type, name, story):
    assert payment_display.shown_payment_methods(
        FORM_DEFAULT, business_type=business_type, business_name=name, description=story,
    ) == ["cod"]
    assert payment_display.shown_payment_methods(
        {"cod": False, "qr": True}, business_type=business_type, business_name=name, description=story,
    ) == ["qr"]
    assert payment_display.shown_payment_methods(None, business_type=business_type, description=story) == []
