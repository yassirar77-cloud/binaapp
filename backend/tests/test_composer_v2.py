"""Composer v2: the design system behind every composed page.

The page is still written by code from the merchant's facts; what changed
is how much of the art direction the code can now carry out. These tests
pin that contract:

* the plan's layout choices (surface, alignment, tone, hero treatment, type
  scale, display weight) reach the page instead of being ignored;
* every colour the stylesheet uses is a real, contrast-checked hex (the
  visual gate cannot read ``color-mix()``);
* a display font is requested in a weight the family really serves;
* the three hero compositions, the phone drawer, the section bands, the
  category links and the footer are built from real data only;
* the "smart" menu shows every item exactly once: photographed items as
  cards, the rest as a price list;
* the model routing: glm-5.4 writes the plan and the copy first, under its
  own time limit, and DeepSeek still gets its turn when it fails.

No network: every model call is mocked.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from golden_run import FIXTURES_DIR, load_fixture  # noqa: E402

import app.services.ai_service as ai_service_module  # noqa: E402
from app.models.schemas import WebsiteGenerationRequest  # noqa: E402
from app.services import design_directions as dd  # noqa: E402
from app.services import design_plan as dp  # noqa: E402
from app.services import menu_fidelity as mf  # noqa: E402
from app.services.ai_service import AIService  # noqa: E402
from app.services.sections import build_spec, compose_page, fallback_copy, theme_from_plan  # noqa: E402
from app.services.sections.compose import COMPOSER_VERSION, is_composed, section_bands, section_order  # noqa: E402
from app.services.sections.copy import LIMITS, TITLE_OVERRUN, fit_sentence, parse_copy  # noqa: E402
from app.services.sections.render import (  # noqa: E402
    HERO_CARD_ROWS, LONG_HEADLINE_FROM, MIN_CATEGORIES_FOR_JUMP_LINKS, about_facts, hero_card_items, named_categories,
    render_about, render_footer, render_hero, render_nav,
)
from app.services.sections.theme import (  # noqa: E402
    AA_TEXT, ALIGNMENTS, HERO_LAYOUTS, TONES, VARIANTS, align_for, derived_colours, hero_for, mix, nearest_weight,
    render_css, scale_ratio, served_weights, tone_for, variant_for,
)
from app.services.theme_patcher import contrast_ratio  # noqa: E402

FIXTURES = ("agp", "kedai_telefon", "kek", "mamak", "salon")
HERO = "https://res.cloudinary.com/x/image/upload/hero.jpg"
PHOTO = "https://res.cloudinary.com/x/image/upload/item{}.jpg"
HEX = re.compile(r"^#[0-9A-F]{6}$")


def _req(name: str) -> WebsiteGenerationRequest:
    return WebsiteGenerationRequest(**load_fixture(FIXTURES_DIR / f"{name}.json")["request"])


def _spec(name: str, *, hero: bool = False, photos: int = 0):
    spec = build_spec(_req(name), image_urls={"hero": HERO} if hero else None)
    if photos:
        spec.items = [
            dataclasses.replace(it, image_url=PHOTO.format(i)) if i < photos else it for i, it in enumerate(spec.items)
        ]
    return spec


def _plan(key: str, **over) -> dict:
    d = dd.DIRECTION_BY_KEY[key]
    plan = {"direction": d.key, "palette": dict(d.palette), "type": dict(d.type), "hero_treatment": d.hero_treatment,
            "layout_notes": d.layout_notes, "theme": d.theme}
    plan.update(over)
    return plan


def _page(name: str, plan=None, *, hero: bool = False, photos: int = 0, mode: str = "light"):
    spec = _spec(name, hero=hero, photos=photos)
    theme = theme_from_plan(plan, color_mode=mode, design_style=_req(name).design_style)
    html = compose_page(spec, theme, fallback_copy(spec))
    block = mf.render_menu_block(spec.items, language=spec.lang, wa_digits=spec.wa_digits, show_prices=spec.show_prices,
                                 order_prefill="saya nak order", layout="smart")
    html, filled = mf.fill_menu_slot(html, block)
    assert filled
    return spec, theme, html


def _body(html: str) -> str:
    return html[html.index("<body"):]


# ---------------------------------------------------------------------------
# Theme: the plan's layout reaches the page
# ---------------------------------------------------------------------------

def test_plan_layout_block_decides_surface_alignment_and_tone():
    theme = theme_from_plan(_plan("warung_cerah", layout={"align": "left", "tone": "quiet", "surface": "editorial"}))
    assert (theme.variant, theme.align, theme.tone) == ("editorial", "left", "quiet")
    theme = theme_from_plan(_plan("warung_cerah", layout={"align": "center", "tone": "bold", "surface": "outline"}))
    assert (theme.variant, theme.align, theme.tone) == ("outline", "center", "bold")


def test_unknown_layout_values_fall_back_to_a_complete_layout():
    theme = theme_from_plan(_plan("warung_cerah", layout={"align": "diagonal", "tone": "loud", "surface": "glass"}))
    assert theme.variant in VARIANTS and theme.align in ALIGNMENTS and theme.tone in TONES


def test_merchant_design_style_still_outranks_the_plan_surface():
    """A merchant who picked "doodle" gets the outline look whatever the
    plan suggests."""
    assert variant_for("mewah_cerah", "doodle", "editorial") == "outline"
    assert variant_for("warung_cerah", None, "editorial") == "editorial"
    assert variant_for("", None, None) == "soft"


def test_hero_treatment_picks_the_composition():
    assert hero_for("photo-full-bleed") == "cover"
    assert hero_for("") == "cover" and hero_for(None) == "cover"
    for treatment in ("photo-split", "typographic", "menu-first", "pattern"):
        assert hero_for(treatment) == "split"
    assert set(HERO_LAYOUTS) == {"cover", "split"}


def test_alignment_and_tone_have_safe_defaults():
    assert align_for("soft", None, "") in ALIGNMENTS
    assert align_for("editorial", "left", "") == "left"
    assert align_for("soft", None, "left aligned, no cards outside the menu") == "left"
    assert tone_for("soft", "quiet") == "quiet"
    assert tone_for("editorial", None) in TONES


def test_type_scale_is_clamped_and_reaches_the_stylesheet():
    assert scale_ratio("1.333 perfect fourth") == pytest.approx(1.333)
    assert scale_ratio(9) == pytest.approx(1.618) and scale_ratio(1.0) == pytest.approx(1.2)
    assert scale_ratio("big") == pytest.approx(1.25)
    small = render_css(theme_from_plan(_plan("warung_cerah", type={"display": "Manrope", "body": "Inter", "scale": 1.2})))
    large = render_css(theme_from_plan(_plan("warung_cerah", type={"display": "Manrope", "body": "Inter", "scale": 1.5})))
    h1 = lambda css: re.search(r"--h1:([^;]+);", css).group(1)  # noqa: E731
    assert h1(small) != h1(large), "the plan's scale must change the headline size"
    assert "clamp(" in h1(large), "headlines stay fluid so a big ratio cannot overflow a phone"


# ---------------------------------------------------------------------------
# Fonts: only weights the family really serves
# ---------------------------------------------------------------------------

def test_single_weight_display_fonts_are_requested_at_the_weight_they_have():
    """Archivo Black and Instrument Serif ship ONE weight. Asking Google
    Fonts for 700/800 returned an error stylesheet, so the page fell back
    to a system font and the direction's whole character was lost."""
    for name in ("Archivo Black", "Instrument Serif"):
        if name not in dd.ALLOWED_FONTS:
            continue
        assert served_weights(name) == [400]
        assert nearest_weight(name, 800) == 400
        theme = theme_from_plan(_plan("warung_cerah", type={"display": name, "body": "Inter", "display_weight": 800}))
        assert theme.display_weight == 400
        assert f"family={name.replace(' ', '+')}:wght@400&" in theme.fonts_href


@pytest.mark.parametrize("key", sorted(dd.DIRECTION_BY_KEY))
def test_every_direction_requests_real_weights_and_uses_one_of_them(key):
    theme = theme_from_plan(_plan(key), color_mode="dark" if dd.DIRECTION_BY_KEY[key].theme == "dark" else "light")
    assert theme.display_weight in served_weights(theme.display_font)
    for family, weights in re.findall(r"family=([^:&]+):wght@([0-9;]+)", theme.fonts_href):
        name = family.replace("+", " ")
        asked = [int(w) for w in weights.split(";")]
        assert asked == sorted(set(asked)), "Google Fonts rejects unsorted or repeated weights"
        assert set(asked) <= set(served_weights(name)), f"{name} does not serve {asked}"
    assert f"--hw:{theme.display_weight}" in render_css(theme)


# ---------------------------------------------------------------------------
# Colour: precomputed, real, readable
# ---------------------------------------------------------------------------

def test_mix_is_plain_hex_arithmetic():
    assert mix("#000000", "#FFFFFF", 0.5) in ("#808080", "#7F7F7F")
    assert mix("#FF0000", "#FFFFFF", 0) == "#FFFFFF" and mix("#FF0000", "#FFFFFF", 1) == "#FF0000"


@pytest.mark.parametrize("key", sorted(dd.DIRECTION_BY_KEY))
@pytest.mark.parametrize("tone", TONES)
def test_derived_colours_are_readable_for_every_direction(key, tone):
    d = dd.DIRECTION_BY_KEY[key]
    theme = theme_from_plan(_plan(key, layout={"tone": tone}), color_mode="dark" if d.theme == "dark" else "light")
    c = derived_colours(theme)
    for name in ("line", "line_strong", "tint", "tint_2", "pill_bg", "pill_fg", "cta_dark_bg", "cta_dark_fg",
                 "band_bg", "band_fg", "band_muted", "band_btn_bg", "band_btn_fg", "band_line", "band_rule", "ink"):
        assert HEX.match(c[name]), f"{name} = {c[name]!r} is not a hex colour"
    pairs = {
        "order pill": (c["pill_fg"], c["pill_bg"]),
        "button over a photo": (c["cta_dark_fg"], c["cta_dark_bg"]),
        "contact band text": (c["band_fg"], c["band_bg"]),
        "contact band lead": (c["band_muted"], c["band_bg"]),
        "contact band button": (c["band_btn_fg"], c["band_btn_bg"]),
        "body text on a tinted band": (theme.text, c["tint"]),
        "muted text on a tinted band": (theme.muted, c["tint"]),
        "footer text": ("#FFFFFF", c["ink"]),
    }
    for what, (fg, bg) in pairs.items():
        assert contrast_ratio(fg, bg) >= AA_TEXT, f"{key}/{tone}: {what} is {contrast_ratio(fg, bg):.2f}:1"


@pytest.mark.parametrize("key", sorted(dd.DIRECTION_BY_KEY))
def test_stylesheet_has_no_colour_the_gate_cannot_measure(key):
    """The visual gate parses rgb()/rgba() only. ``color-mix()`` or a
    relative colour would make every contrast check on it silently pass."""
    css = render_css(theme_from_plan(_plan(key)))
    for banned in ("color-mix(", "oklch(", "oklab(", "lab(", "from var("):
        assert banned not in css
    # Nothing may start invisible: the gate reads the first paint. The one
    # exception is a studio look's arrival animation, whose hidden state
    # exists only under a class its own script sets (never under reduced
    # motion, which is how the gate renders).
    flat = css.replace(" ", "")
    for rule in re.finditer(r"([^{}]+)\{[^{}]*opacity:0[;}]", flat):
        assert rule.group(1).strip().startswith("html.bs-m"), f"starts invisible without the script: {rule.group(1)}"


def test_a_visible_brand_colour_is_kept_for_fills_when_text_needs_a_darker_one():
    """The merchant's signboard yellow is too faint for a hairline on
    white, so thin lines get a darker mustard (3:1, the non-text bar);
    filled shapes (the heading rule, badges) keep the real yellow."""
    plan = _plan("warung_cerah")
    plan["palette"] = dict(plan["palette"], bg="#FFFFFF", surface="#FFFFFF", accent="#D32F2F", accent_2="#FFC400")
    theme = theme_from_plan(plan)
    assert theme.accent_fill == "#FFC400"
    assert theme.accent != "#FFC400" and contrast_ratio(theme.accent, theme.bg) >= 3.0
    css = render_css(theme)
    assert "--accent-fill:#FFC400" in css and "--on-accent-fill:" in css


# ---------------------------------------------------------------------------
# Hero: three compositions from one set of parts
# ---------------------------------------------------------------------------

def test_cover_hero_puts_the_copy_over_a_scrimmed_photo():
    spec = _spec("agp", hero=True)
    html = render_hero(spec, fallback_copy(spec), "cover")
    assert 'class="bs-hero" id="home"' in html and 'data-hero="split"' not in html
    assert html.index("bs-hero-media") < html.index("bs-hero-scrim") < html.index("bs-hero-copy")
    assert "bs-on-dark" in html, "buttons over a photo use the on-photo treatment"
    assert html.count("<h1") == 1


def test_split_hero_sets_the_photo_beside_the_copy_with_no_scrim():
    spec = _spec("agp", hero=True)
    html = render_hero(spec, fallback_copy(spec), "split")
    assert 'data-hero="split"' in html and "bs-hero-scrim" not in html
    assert html.index("bs-hero-copy") < html.index("bs-hero-figure"), "copy first: it is what a phone shows above the fold"
    assert "bs-on-dark" not in html, "the copy sits on the page colour, not on the photo"
    assert f'src="{HERO}"' in html and html.count("<h1") == 1


@pytest.mark.parametrize("layout", HERO_LAYOUTS)
def test_no_photo_means_a_solid_hero_whatever_the_plan_asked_for(layout):
    spec = _spec("agp")
    html = render_hero(spec, fallback_copy(spec), layout)
    assert "bs-hero-solid" in html and "bs-hero-media" not in html and "<img" not in html
    assert html.count("<h1") == 1


def test_solid_hero_card_lists_only_the_merchants_own_items():
    spec = _spec("kedai_telefon")
    html = render_hero(spec, fallback_copy(spec), "cover")
    rows = re.findall(r'<span class="bs-hero-card-name">([^<]+)</span>', html)
    names = {it.name for it in spec.items}
    assert 1 <= len(rows) <= HERO_CARD_ROWS
    assert all(__import__("html").unescape(r) in names for r in rows), "the card may not invent an offer"
    assert [it.name for it in hero_card_items(spec)] == [__import__("html").unescape(r) for r in rows]
    assert f"{len(spec.items)}" in re.search(r'class="bs-hero-card-more"[^>]*>([^<]+)', html).group(1)


def test_solid_hero_without_items_has_no_card():
    spec = _spec("agp")
    spec.items = []
    html = render_hero(spec, fallback_copy(spec), "cover")
    assert "bs-hero-card" not in html and "bs-has-card" not in html


def test_long_headlines_step_down_a_size():
    spec = _spec("agp")
    copy = fallback_copy(spec)
    short = dataclasses.replace(copy, headline="Sambal segar, nasi panas")
    long = dataclasses.replace(copy, headline="Ayam gepuk, sambal digiling segar, atas daun pisang")
    assert len(short.headline) < LONG_HEADLINE_FROM <= len(long.headline)
    assert 'class="bs-h1"' in render_hero(spec, short)
    assert 'class="bs-h1 bs-h1-long"' in render_hero(spec, long)
    assert ".bs-h1-long" in render_css(theme_from_plan(None))


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------

def test_phone_drawer_carries_every_page_link_and_the_whatsapp_button():
    spec = _spec("agp")
    html = render_nav(spec)
    drawer = html[html.index('<details class="bs-drawer"'):]
    assert re.search(r"<summary[^>]*aria-label=\"[^\"]+\"", drawer), "the menu button needs a name for screen readers"
    desktop = re.findall(r'href="(#[a-z-]+)"', html[html.index("bs-nav-links"):html.index("bs-nav-end")])
    in_drawer = re.findall(r'class="bs-drawer-link" href="(#[a-z-]+)"', drawer)
    # The desktop bar stays short; the drawer adds the optional sections
    # (here the questions) in page order.
    assert desktop == ["#menu", "#about", "#location", "#contact"]
    assert in_drawer == ["#menu", "#about", "#faq", "#location", "#contact"]
    assert "bs-btn-wa" in drawer


def test_first_whatsapp_button_in_the_page_is_still_the_nav_one():
    """The worker and the gate both look for the first ``bs-btn bs-btn-wa``."""
    _spec_, _theme, html = _page("agp")
    body = _body(html)
    first = body.index('class="bs-btn bs-btn-wa')
    assert body.index('<details class="bs-drawer"') > first > body.index("<nav")


def test_every_in_page_link_has_a_target():
    for name in FIXTURES:
        _spec_, _theme, html = _page(name, hero=True, photos=2)
        ids = set(re.findall(r'\sid="([^"]+)"', html))
        for target in set(re.findall(r'href="#([^"]+)"', _body(html))):
            assert target in ids, f"{name}: #{target} goes nowhere"


def test_drawer_script_is_inline_once_and_asks_for_nothing_external():
    _spec_, _theme, html = _page("agp")
    assert html.count('id="binaapp-sections-js"') == 1
    script = re.search(r'<script id="binaapp-sections-js">(.*?)</script>', html, re.S).group(1)
    assert "fetch(" not in script and "http" not in script and "eval(" not in script


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", FIXTURES)
def test_neighbouring_sections_never_share_a_background(name):
    spec = _spec(name)
    bands = section_bands(spec)
    order = [s for s in section_order(spec) if s in bands]
    assert order, "a page always has at least the about section"
    assert bands[order[0]] is False, "the first band sits on the page colour, under the hero"
    assert all(bands[a] != bands[b] for a, b in zip(order, order[1:]))


def test_category_links_appear_only_for_a_long_menu_and_all_resolve():
    spec, _theme, html = _page("agp")
    cats = named_categories(spec)
    assert len(cats) >= MIN_CATEGORIES_FOR_JUMP_LINKS
    nav = re.search(r'<nav class="bs-cats".*?</nav>', html, re.S).group(0)
    targets = re.findall(r'href="#(menu-cat-\d+)"', nav)
    assert len(targets) == len(cats)
    for target in targets:
        assert f'id="{target}"' in html, "a category link must land on its heading in the menu block"

    short = _spec("agp")
    short.items = [dataclasses.replace(it, category="Set Ayam") for it in short.items[:4]]
    from app.services.sections.render import render_menu_section
    assert "bs-cats" not in render_menu_section(short, fallback_copy(short))


def test_about_facts_are_about_the_business_not_the_page():
    """A count of the page's own items or categories ("18 pilihan dalam
    menu", "4 kategori") is filler: the menu is right there. Only facts a
    customer decides on (open 24 hours, delivers) make the row, and only
    two or more of them."""
    spec = _spec("agp")
    labels = {label for _value, label in about_facts(spec)}
    assert not labels & {"pilihan dalam menu", "produk & servis", "kategori", "items on the menu", "categories"}
    html = render_about(spec, fallback_copy(spec))
    assert "pilihan dalam menu" not in html and "kategori</span>" not in html

    open_and_delivering = _spec("agp")
    open_and_delivering.is_24h = True
    open_and_delivering.delivery_available = True
    assert [v for v, _ in about_facts(open_and_delivering)] == ["24h", "Hantar"]

    bare = _spec("agp")
    bare.items = []
    bare.is_24h, bare.delivery_available = True, False
    assert about_facts(bare) == [], "one lonely fact is not a fact row"
    assert "bs-facts" not in render_about(bare, fallback_copy(bare))


def test_footer_ends_with_the_closing_row_and_speaks_the_page_language():
    """The payment QR is inserted before the footer's last ``</div>``, so
    that container has to be the closing row."""
    en = _spec("kedai_telefon")
    assert en.lang == "en"
    footer = render_footer(en, fallback_copy(en))
    assert footer.rstrip().endswith("</p></div></footer>")
    assert footer.rindex("bs-footer-end") > footer.rindex("bs-footer-grid")
    assert "Pautan" not in footer and ">Explore<" in footer
    ms = _spec("salon")
    assert ">Pautan<" in render_footer(ms, fallback_copy(ms))


def test_page_declares_its_composer_version_and_layout():
    _spec_, theme, html = _page("kek", _plan("mewah_cerah"), hero=True)
    meta = re.search(r'<meta name="generator"[^>]*>', html).group(0)
    assert f'content="binaapp-composer v{COMPOSER_VERSION}"' in meta
    for attr, value in (("variant", theme.variant), ("hero", theme.hero), ("align", theme.align), ("tone", theme.tone)):
        assert f'data-{attr}="{value}"' in meta
    assert is_composed(html)


@pytest.mark.parametrize("name", FIXTURES)
@pytest.mark.parametrize("hero", [False, True])
def test_composed_pages_are_well_formed(name, hero):
    spec, _theme, html = _page(name, hero=hero, photos=3)
    body = _body(html)
    assert body.count("<h1") == 1
    assert body.count("<section") == body.count("</section>")
    # the phone drawer, plus one disclosure row per question
    assert body.count("<details") == body.count("</details>") == 1 + len(spec.faqs)
    assert not re.search(r'\son[a-z]+="', body), "no inline event handlers"
    assert not re.search(r"\{\{|\}\}|\bundefined\b|\bNone\b", re.sub(r"<script.*?</script>|<style.*?</style>", "", body, flags=re.S))
    for img in re.findall(r"<img[^>]*>", body):
        assert " alt=" in img, f"image without alt: {img[:80]}"
    assert spec.business_name in __import__("html").unescape(body)


# ---------------------------------------------------------------------------
# The "smart" menu layout
# ---------------------------------------------------------------------------

def _menu(spec, layout="smart"):
    return mf.render_menu_block(spec.items, language=spec.lang, wa_digits=spec.wa_digits, order_prefill="saya nak order",
                                layout=layout)


@pytest.mark.parametrize("photos", [0, 3, 99])
def test_smart_menu_shows_every_item_exactly_once(photos):
    spec = _spec("agp", photos=photos)
    block = _menu(spec)
    assert block.count('class="bmf-name') == len(spec.items)
    assert block.count("<img") == min(photos, len(spec.items))


@pytest.mark.parametrize("name", FIXTURES)
def test_smart_menu_page_agrees_with_the_merchants_list_as_it_stands(name):
    """The fidelity pass that guards every page must find nothing to
    correct: no item missing, duplicated, renamed or re-priced."""
    req = _req(name)
    _spec_, _theme, html = _page(name, photos=3)
    fixed, report = mf.reconcile_menu(html, req.menu_items, language=_spec_.lang, wa_digits=_spec_.wa_digits)
    assert report.section_found and report.total == len(_spec_.items)
    assert report.corrections == 0, report.as_dict()
    assert fixed == html


def test_smart_menu_puts_photos_in_cards_and_the_rest_in_a_price_list():
    spec = _spec("agp", photos=3)
    block = _menu(spec)
    lists = re.findall(r'<ul class="bmf-grid bmf-list">(.*?)</ul>', block, re.S)
    cards = re.findall(r'<ul class="bmf-grid(?: bmf-compact)?">(.*?)</ul>', block, re.S)
    assert lists and cards
    assert all("<img" not in part for part in lists), "a price-list row never carries a photo"
    assert sum(part.count("<img") for part in cards) == 3
    assert all("bmf-text-only" not in part for part in cards), "a photo grid never has a blank card"


def test_long_photo_menus_go_compact_on_phones():
    few = _menu(_spec("agp", photos=mf.COMPACT_PHOTO_MENU_FROM))
    many = _menu(_spec("agp", photos=99))
    assert "bmf-compact" not in few
    assert "bmf-compact" in many


def test_default_menu_layout_is_untouched():
    """Freeform pages and already-published sites use the default layout."""
    spec = _spec("agp", photos=3)
    block = _menu(spec, layout="cards")
    assert "bmf-list" not in block and "bmf-compact" not in block and 'id="menu-cat-' not in block


# ---------------------------------------------------------------------------
# The plan: a validated layout block
# ---------------------------------------------------------------------------

def _brief(**kw) -> dp.PlanBrief:
    base = dict(business_name="Nasi Kandar Crystal", description="Nasi kandar mamak buka 24 jam di Shah Alam.",
                vertical="food", theme="bright", menu_item_count=5, has_hero_image=True, address="Shah Alam")
    base.update(kw)
    return dp.PlanBrief(**base)


def _raw_plan(**over) -> str:
    data = {
        "direction": "warung_cerah", "why": "A mamak that never closes wants a loud, bright counter feel.",
        "brief_quotes": [],
        "palette": {"bg": "#FFFFFF", "surface": "#FFF4D6", "text": "#1F1A17", "muted": "#5C5148", "accent": "#E8541E", "accent_2": "#F5B400"},
        "type": {"display": "Archivo Black", "body": "Source Sans 3", "scale": "1.333 perfect fourth", "display_weight": 400},
        "hero_treatment": "menu-first", "signature_element": "a turmeric band with the top three dishes and prices",
        "layout_notes": "left aligned, no cards outside the menu", "motion": "price tiles slide in once",
        "avoid": ["italic headline word"],
    }
    data.update(over)
    return json.dumps(data)


def test_plan_prompt_asks_for_the_layout_block():
    brief = _brief()
    prompt = dp.build_plan_prompt(brief, dp.candidates_for(brief))
    assert '"layout"' in prompt
    for word in ("align", "tone", "surface", "outline", "editorial"):
        assert word in prompt


def test_parsed_plan_always_carries_a_complete_layout():
    brief = _brief()
    candidates = dp.candidates_for(brief)
    plan = dp.parse_plan(_raw_plan(layout={"align": "centre", "tone": "quiet", "surface": "editorial"}), brief, candidates)
    assert plan is not None
    assert plan.layout == {"align": "center", "tone": "quiet", "surface": "editorial"}
    assert plan.as_dict()["layout"] == plan.layout

    missing = dp.parse_plan(_raw_plan(), brief, candidates)
    assert set(missing.layout) == {"align", "tone", "surface"}
    assert missing.layout["surface"] in dp.LAYOUT_SURFACE and missing.layout["align"] in dp.LAYOUT_ALIGN

    odd = dp.parse_plan(_raw_plan(layout={"align": "diagonal", "tone": 7, "surface": ["x"]}), brief, candidates)
    assert odd.layout["align"] in dp.LAYOUT_ALIGN and odd.layout["tone"] in dp.LAYOUT_TONE


def test_a_parsed_plan_drives_the_theme_end_to_end():
    brief = _brief()
    plan = dp.parse_plan(_raw_plan(layout={"align": "left", "tone": "quiet", "surface": "outline"}), brief, dp.candidates_for(brief))
    theme = theme_from_plan(plan.as_dict())
    assert (theme.variant, theme.align, theme.tone) == ("outline", "left", "quiet")
    assert theme.hero == "split", "menu-first is not a full-bleed photo"
    assert theme.display_font == "Archivo Black" and theme.display_weight == 400


# ---------------------------------------------------------------------------
# Copy: finished lines, never a cut-off heading
# ---------------------------------------------------------------------------

def test_footer_line_is_a_finished_sentence():
    line = fit_sentence("Mobile Hub Seremban sells new and used phones, accessories and does same-day screen "
                        "and battery repairs at Seremban Prima.", 90)
    assert line == "Mobile Hub Seremban sells new and used phones."
    assert fit_sentence("Kek buatan rumah. Tempahan untuk hari jadi, kenduri dan majlis korporat di seluruh Lembah "
                        "Klang setiap hari.", 90) == "Kek buatan rumah."
    assert fit_sentence("Roti canai garing.", 90) == "Roti canai garing."
    assert len(fit_sentence("x" * 300, 90)) <= 91


@pytest.mark.parametrize("name", FIXTURES)
def test_fallback_footer_line_never_ends_mid_thought(name):
    tagline = fallback_copy(_spec(name)).tagline
    assert len(tagline) <= LIMITS["tagline"] + 1
    assert not re.search(r"\b(and|or|dan|atau|dengan|with)…?$", tagline)


def test_a_heading_is_kept_whole_or_replaced_never_cut():
    spec = _spec("agp")
    fb = fallback_copy(spec)
    limit = LIMITS["headline"]
    slightly_long = ("Sambal digiling segar setiap pagi " * 5)[: int(limit * TITLE_OVERRUN) - 2].strip()
    assert limit < len(slightly_long) <= limit * TITLE_OVERRUN
    copy = parse_copy(json.dumps({"headline": slightly_long}), spec)
    assert copy.headline == slightly_long, "a few characters over is better than a cut headline"

    far_too_long = "Sambal digiling segar setiap pagi dan nasi panas " * 8
    copy = parse_copy(json.dumps({"headline": far_too_long}), spec)
    assert copy.headline == fb.headline and "…" not in copy.headline


# ---------------------------------------------------------------------------
# Model routing: glm-5.4 first, with a time limit and a fallback
# ---------------------------------------------------------------------------

@pytest.fixture
def svc():
    s = AIService()
    s.zai_api_key = "zai-test"
    s.deepseek_api_key = "ds-test"
    s.qwen_api_key = None
    return s


def _run(coro):
    return asyncio.run(coro)


def test_plan_is_written_by_glm_first_at_high_effort(svc):
    glm = AsyncMock(return_value='{"direction": "warung_cerah"}')
    deepseek = AsyncMock(return_value='{"direction": "from deepseek"}')
    with patch.object(svc, "_call_glm", glm), patch.object(svc, "_call_deepseek", deepseek):
        raw = _run(svc._call_plan_model("plan prompt"))
    assert raw == '{"direction": "warung_cerah"}'
    deepseek.assert_not_awaited()
    kwargs = glm.await_args.kwargs
    assert kwargs["reasoning_effort"] == ai_service_module.AI_DESIGN_PLAN_REASONING_EFFORT == "high"
    assert kwargs["expect_html"] is False, "a JSON reply must not go through the HTML clean-up"
    assert kwargs["max_tokens"] >= 4000, "reasoning tokens are counted against max_tokens"


@pytest.mark.parametrize("failure", [None, "", RuntimeError("boom")])
def test_plan_falls_to_deepseek_when_glm_fails(svc, failure):
    glm = AsyncMock(side_effect=failure) if isinstance(failure, Exception) else AsyncMock(return_value=failure)
    deepseek = AsyncMock(return_value='{"direction": "from deepseek"}')
    with patch.object(svc, "_call_glm", glm), patch.object(svc, "_call_deepseek", deepseek):
        raw = _run(svc._call_plan_model("plan prompt"))
    assert raw == '{"direction": "from deepseek"}'
    assert glm.await_count == 1, "one GLM attempt, then move on"


def test_a_slow_glm_plan_is_abandoned_in_time_for_deepseek(svc):
    async def slow(*_a, **_k):
        await asyncio.sleep(5)
        return '{"too": "late"}'

    deepseek = AsyncMock(return_value='{"direction": "from deepseek"}')
    with patch.object(ai_service_module, "AI_DESIGN_PLAN_GLM_TIMEOUT_SECONDS", 0.05), \
            patch.object(svc, "_call_glm", slow), patch.object(svc, "_call_deepseek", deepseek):
        raw = _run(asyncio.wait_for(svc._call_plan_model("plan prompt"), timeout=3))
    assert raw == '{"direction": "from deepseek"}'


def test_glm_limit_leaves_room_inside_the_plan_step(svc):
    assert ai_service_module.AI_DESIGN_PLAN_GLM_TIMEOUT_SECONDS < ai_service_module.AI_DESIGN_PLAN_TIMEOUT_SECONDS
    assert ai_service_module.AI_COPY_GLM_TIMEOUT_SECONDS < ai_service_module.AI_COPY_TIMEOUT_SECONDS


def test_glm_never_takes_the_whole_step_even_when_the_limits_are_misconfigured(svc):
    """An operator who sets the step cap below the GLM cap (or leaves an
    old 60s value in the environment) must still leave the fallback model
    time to answer."""
    seen = {}

    async def fake_json_call(prompt, **kwargs):
        seen[kwargs["step"]] = kwargs["timeout"]
        return None

    deepseek = AsyncMock(return_value="{}")
    with patch.object(ai_service_module, "AI_DESIGN_PLAN_TIMEOUT_SECONDS", 30.0), \
            patch.object(ai_service_module, "AI_COPY_TIMEOUT_SECONDS", 10.0), \
            patch.object(svc, "_glm_json_call", fake_json_call), patch.object(svc, "_call_deepseek", deepseek):
        _run(svc._call_plan_model("plan prompt"))
        _run(svc._call_copy_model("copy prompt"))
    share = ai_service_module.GLM_FIRST_MAX_SHARE
    assert seen["plan"] == pytest.approx(30.0 * share) and seen["copy"] == pytest.approx(10.0 * share)
    assert 0 < share < 1


def test_several_plans_in_one_reply_reason_at_the_lighter_level(svc):
    """Measured on glm-5.4: three plans at high effort ran past 40s and the
    merchant got library plans; at low effort the same request took 16s."""
    glm = AsyncMock(return_value="[]")
    with patch.object(svc, "_call_glm", glm), patch.object(svc, "_call_deepseek", AsyncMock(return_value=None)):
        _run(svc._call_plan_model("plan prompt", n_plans=3))
    assert glm.await_args.kwargs["reasoning_effort"] == ai_service_module.AI_DESIGN_PLAN_MULTI_REASONING_EFFORT == "low"


def test_several_plans_get_a_longer_step_with_room_left_for_the_fallback(svc):
    """Three plans took 16-37s at the lighter level: the single-plan limits
    would cut a good answer off."""
    m = ai_service_module
    assert m.plan_step_timeout(1) == m.AI_DESIGN_PLAN_TIMEOUT_SECONDS
    assert m.plan_step_timeout(3) >= m.AI_DESIGN_PLAN_TIMEOUT_SECONDS
    seen = {}

    async def fake_json_call(prompt, **kwargs):
        seen["timeout"] = kwargs["timeout"]
        return None

    with patch.object(svc, "_glm_json_call", fake_json_call), patch.object(svc, "_call_deepseek", AsyncMock(return_value="[]")):
        _run(svc._call_plan_model("plan prompt", n_plans=3))
    assert seen["timeout"] >= 45, "long enough for the slowest three-plan answer measured"
    assert seen["timeout"] <= m.plan_step_timeout(3) * m.GLM_FIRST_MAX_SHARE + 1e-6
    assert m.plan_step_timeout(3) - seen["timeout"] >= 30, "the fallback model keeps a real turn"


def test_the_plan_step_tells_the_model_call_how_many_plans_it_asked_for(svc):
    brief = _brief()
    call = AsyncMock(return_value=None)
    with patch.object(svc, "_call_plan_model", call):
        plans = _run(svc._direct_design_plan(brief, n_plans=3, history=[]))
    assert call.await_args.kwargs == {"n_plans": 3}
    assert len(plans) == 3 and all(p.source == "fallback" for p in plans), "no answer still yields three usable plans"


def test_plan_goes_straight_to_deepseek_without_a_zai_key(svc):
    svc.zai_api_key = None
    glm = AsyncMock(return_value="{}")
    deepseek = AsyncMock(return_value='{"direction": "from deepseek"}')
    with patch.object(svc, "_call_glm", glm), patch.object(svc, "_call_deepseek", deepseek):
        raw = _run(svc._call_plan_model("plan prompt"))
    assert raw == '{"direction": "from deepseek"}'
    glm.assert_not_awaited()


def test_plan_can_be_switched_back_to_deepseek_first(svc):
    glm = AsyncMock(return_value='{"direction": "from glm"}')
    deepseek = AsyncMock(return_value='{"direction": "from deepseek"}')
    with patch.object(ai_service_module, "AI_DESIGN_PLAN_USE_GLM", False), \
            patch.object(svc, "_call_glm", glm), patch.object(svc, "_call_deepseek", deepseek):
        raw = _run(svc._call_plan_model("plan prompt"))
    assert raw == '{"direction": "from deepseek"}'
    glm.assert_not_awaited()


def test_copy_is_written_by_glm_first_at_low_effort(svc):
    glm = AsyncMock(return_value='{"headline": "Sambal segar"}')
    deepseek = AsyncMock(return_value='{"headline": "from deepseek"}')
    with patch.object(svc, "_call_glm", glm), patch.object(svc, "_call_deepseek", deepseek):
        raw = _run(svc._call_copy_model("copy prompt"))
    assert raw == '{"headline": "Sambal segar"}'
    deepseek.assert_not_awaited()
    assert glm.await_args.kwargs["reasoning_effort"] == ai_service_module.AI_COPY_REASONING_EFFORT == "low"
    assert glm.await_args.kwargs["expect_html"] is False


def test_copy_falls_to_deepseek_when_glm_fails(svc):
    glm = AsyncMock(return_value=None)
    deepseek = AsyncMock(return_value='{"headline": "from deepseek"}')
    with patch.object(svc, "_call_glm", glm), patch.object(svc, "_call_deepseek", deepseek):
        raw = _run(svc._call_copy_model("copy prompt"))
    assert raw == '{"headline": "from deepseek"}'
    assert glm.await_count == 1


def test_copy_model_never_raises(svc):
    with patch.object(svc, "_call_glm", AsyncMock(side_effect=RuntimeError("x"))), \
            patch.object(svc, "_call_deepseek", AsyncMock(side_effect=RuntimeError("y"))):
        assert _run(svc._call_copy_model("copy prompt")) is None


# ---------------------------------------------------------------------------
# The gate's repairs still fit the new heroes
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("layout", HERO_LAYOUTS)
def test_dropping_a_wrong_hero_photo_leaves_a_clean_solid_hero(layout):
    """When the vision check says the hero photo is not this business, the
    gate removes it. Whatever the composition was, what is left must be
    the composer's own solid hero: no empty photo frame, no two-column
    layout with one column, no white-on-white button."""
    from bs4 import BeautifulSoup

    from app.services.visual_gate import use_photo_free_hero

    spec = _spec("agp", hero=True)
    theme = theme_from_plan(None)
    theme.hero = layout
    html = compose_page(spec, theme, fallback_copy(spec))
    assert HERO in html
    fixed, n = use_photo_free_hero(html)
    assert n == 1
    hero = BeautifulSoup(fixed, "html.parser").select_one("section#home")
    assert "bs-hero-solid" in hero["class"]
    assert not hero.select(".bs-hero-media, .bs-hero-scrim, .bs-hero-figure, img")
    assert not hero.get("data-hero") and not hero.select(".bs-on-dark")
    assert len(hero.select("h1")) == 1 and hero.select_one(".bs-cta-row a")
    assert HERO not in str(hero)


# ---------------------------------------------------------------------------
# Repainting a composed page (Design Studio, the light/dark guard)
# ---------------------------------------------------------------------------

def _root(html: str) -> dict:
    block = re.search(r'<style id="binaapp-sections-css">\s*:root\{([^}]*)\}', html).group(1)
    return dict(pair.split(":", 1) for pair in block.split(";") if ":" in pair)


BLUE = {"primary": "#1D4ED8", "secondary": "#0F172A", "accent": "#0F172A", "background": "#F8FAFC", "surface": "#FFFFFF",
        "text": "#0F172A", "text_muted": "#475569"}
NIGHT = {"primary": "#FBBF24", "secondary": "#F5F0E8", "accent": "#F5F0E8", "background": "#0B1020", "surface": "#151B2E",
         "text": "#F1F5F9", "text_muted": "#B6C2D6"}


@pytest.mark.parametrize("name", FIXTURES)
@pytest.mark.parametrize("palette", [BLUE, NIGHT], ids=["blue", "night"])
def test_a_repaint_recomputes_every_derived_colour(name, palette):
    """The stylesheet's tints, pill, contact band and footer ink are
    precomputed. A repaint that rewrote only the base tokens would leave
    the new palette on the old tints, or light text on a light tint after
    a switch to dark."""
    from app.services.sections.theme import Theme, colour_tokens, repair_contrast
    from app.services.theme_patcher import apply_theme, relative_luminance

    _spec_, theme, html = _page(name)
    before = _root(html)
    result = apply_theme(html, palette=palette)
    assert result.changed and "derived_colours_refreshed" in result.notes
    after = _root(result.html)
    assert after["--bg-color"] == palette["background"] and after["--surface-color"] == palette["surface"]

    expected = colour_tokens(repair_contrast(Theme(
        bg=palette["background"], surface=palette["surface"], text=palette["text"], muted=palette["text_muted"],
        primary=palette["primary"], on_primary="#FFFFFF", accent=palette["accent"],
        dark=relative_luminance(palette["background"]) < 0.35, tone=theme.tone,
    )))
    for token, value in expected.items():
        assert after[token] == value, f"{token} is stale: {after[token]} (a fresh build would write {value})"
    for token in ("--tint", "--tint-2", "--line", "--pill-bg", "--ink"):
        assert after[token] != before[token], f"{token} still belongs to the old palette"
    for fg, bg in (("--text-color", "--tint"), ("--text-muted", "--tint"), ("--pill-fg", "--pill-bg"), ("--band-fg", "--band-bg"),
                   ("--band-muted", "--band-bg"), ("--band-btn-fg", "--band-btn-bg"), ("--on-primary", "--primary-color")):
        assert contrast_ratio(after[fg], after[bg]) >= AA_TEXT, f"{fg} on {bg} after the repaint"
    # Nothing but colours moved.
    for token in ("--font-heading", "--font-body", "--hw", "--h1", "--h2", "--radius", "--btn-radius", "--gutter"):
        assert after[token] == before[token]
    strip = lambda h: re.sub(r"<style id=\"binaapp-sections-css\">.*?</style>|<meta name=\"theme-color\"[^>]*>", "", h, flags=re.S)  # noqa: E731
    assert _visible_text(strip(result.html)) == _visible_text(strip(html)), "a repaint never moves a word"


def _visible_text(html: str) -> str:
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()


def test_repainting_twice_with_the_same_palette_changes_nothing_more():
    from app.services.theme_patcher import apply_theme

    _spec_, _theme, html = _page("agp")
    once = apply_theme(html, palette=BLUE).html
    twice = apply_theme(once, palette=BLUE)
    assert twice.html == once and not twice.changed


def test_brand_fill_survives_a_repaint_that_leaves_the_accent_alone():
    from app.services.theme_patcher import apply_theme

    plan = _plan("warung_cerah")
    plan["palette"] = dict(plan["palette"], bg="#FFFFFF", surface="#FFFFFF", accent="#D32F2F", accent_2="#FFC400")
    spec = _spec("agp")
    html = compose_page(spec, theme_from_plan(plan), fallback_copy(spec))
    assert _root(html)["--accent-fill"] == "#FFC400"
    repainted = apply_theme(html, palette={"primary": "#1D4ED8"}).html
    root = _root(repainted)
    assert root["--primary-color"] == "#1D4ED8" and root["--accent-fill"] == "#FFC400"
    recoloured = _root(apply_theme(html, palette={"accent": "#0F766E"}).html)
    assert recoloured["--accent-color"] == "#0F766E" and recoloured["--accent-fill"] == "#0F766E"


def test_refresh_leaves_other_pages_alone():
    from app.services.sections.theme import refresh_colour_tokens

    freeform = "<html><head><style>:root{--primary-color:#B91C1C;--bg-color:#FFFFFF}</style></head><body><p>x</p></body></html>"
    assert refresh_colour_tokens(freeform) == freeform
    v1 = ('<html><head><style id="binaapp-sections-css">\n:root{--bg-color:#FFFFFF;--surface-color:#FFFFFF;--text-color:#111111;'
          "--text-muted:#555555;--primary-color:#B91C1C;--accent-color:#111111;}</style></head><body></body></html>")
    assert refresh_colour_tokens(v1) == v1, "a page built before v2 has no derived tokens to refresh"
    assert refresh_colour_tokens("") == ""


def test_a_fresh_page_is_already_what_a_refresh_would_write():
    from app.services.sections.theme import refresh_colour_tokens

    for name in FIXTURES:
        _spec_, _theme, html = _page(name)
        assert refresh_colour_tokens(html, previous_html=html) == html
    spec = _spec("agp")
    for key, d in sorted(dd.DIRECTION_BY_KEY.items()):
        for tone in TONES:
            theme = theme_from_plan(_plan(key, layout={"tone": tone}), color_mode="dark" if d.theme == "dark" else "light")
            html = compose_page(spec, theme, fallback_copy(spec))
            assert refresh_colour_tokens(html, previous_html=html) == html, f"{key}/{tone}"
