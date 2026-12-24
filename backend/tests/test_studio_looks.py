"""Studio looks: thirty-seven complete page dressings on top of the composer.

``grand``, ``atelier``, ``lab``, ``console``, ``index``, ``resort``,
``gazette``, ``sprint``, ``block``, ``quiet``, ``raw``, ``dial``, ``plate``,
``cinema``, ``atlas``, ``pulse`` and ``window`` give a composed page the furniture of an agency-built site: display type at poster scale, a
floating navigation pill, a band of the merchant's own words, a seal, a
wordmark that closes the footer, and motion as the page is scrolled (each
look takes the pieces that suit it). Twenty more (``studio_depth.py``) are
drawn in depth: perspective, layers at different distances, a picture that
turns with the pointer. These tests pin what must stay true of all of them:

* every look is reachable (by direction, by the "Studio Premium" style, by
  the plan's ``surface``) and every style x theme still has two directions;
* the furniture is built from the merchant's own data only: the band and
  the seal never print a word the merchant did not give, and never repeat
  an item name (the item-integrity check counts those);
* motion is an enhancement: nothing is hidden unless the page's own script
  has started, and never for a visitor who asked for reduced motion;
* a page that is not a studio look is byte-for-byte what it was.
"""

from __future__ import annotations

import dataclasses
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from golden_run import FIXTURES_DIR, load_fixture  # noqa: E402

from app.models.schemas import WebsiteGenerationRequest  # noqa: E402
from app.services import design_directions as dd  # noqa: E402
from app.services import design_plan as dp  # noqa: E402
from app.services.sections import build_spec, compose_page, fallback_copy, theme_from_plan  # noqa: E402
from app.services.sections import studio  # noqa: E402
from app.services.sections.compose import section_order  # noqa: E402
from app.services.sections.studio_depth import DEPTH_LABEL_LOOKS, DEPTH_LOOKS, DEPTH_SCRIPT  # noqa: E402
from app.services.sections.studio_signature import SIGNATURE_LOOKS  # noqa: E402
from app.services.sections.theme import (  # noqa: E402
    AA_TEXT, HOUSE_VARIANTS, VARIANTS, align_for, derived_colours, render_css, served_weights, tone_for, variant_for,
)
from app.services.theme_patcher import contrast_ratio  # noqa: E402

HERO = "https://res.cloudinary.com/x/image/upload/hero.jpg"
STUDIO_KEYS = sorted(d.key for d in dd.STUDIO_DIRECTIONS)
#: Looks that carry no band of words under the hero.
BANDLESS = ("lab", "quiet", "plate", "wall", "slab")
FIXTURE_FOR = {"food": "mamak", "bakery": "kek", "salon": "salon", "services": "kedai_telefon", "general": "kedai_telefon",
               "clothing": "kedai_telefon"}


def _req(name: str) -> WebsiteGenerationRequest:
    return WebsiteGenerationRequest(**load_fixture(FIXTURES_DIR / f"{name}.json")["request"])


def _plan(key: str, **over) -> dict:
    d = dd.DIRECTION_BY_KEY[key]
    plan = {"direction": d.key, "palette": dict(d.palette), "type": dict(d.type), "hero_treatment": d.hero_treatment,
            "layout_notes": d.layout_notes, "theme": d.theme}
    plan.update(over)
    return plan


def _theme(key: str, style=None, **over):
    d = dd.DIRECTION_BY_KEY[key]
    return theme_from_plan(_plan(key, **over), color_mode="dark" if d.theme == "dark" else "light", design_style=style)


def _page(key: str, fixture: str = "", *, hero: bool = True, style=None):
    d = dd.DIRECTION_BY_KEY[key]
    spec = build_spec(_req(fixture or FIXTURE_FOR[d.verticals[0]]), image_urls={"hero": HERO} if hero else None)
    theme = _theme(key, style)
    return spec, theme, compose_page(spec, theme, fallback_copy(spec))


# ---------------------------------------------------------------------------
# The library
# ---------------------------------------------------------------------------

def test_studio_directions_are_complete_and_distinct():
    assert len(dd.STUDIO_DIRECTIONS) == 135 and len(set(STUDIO_KEYS)) == 135
    assert {d.look for d in dd.STUDIO_DIRECTIONS} == set(dd.LOOKS) == set(studio.STUDIO_VARIANTS)
    for d in dd.STUDIO_DIRECTIONS:
        assert d.look in dd.LOOKS and "studio" in d.styles, d.key
        assert dd.DIRECTION_BY_KEY[d.key] is d and dd.look_of(d.key) == d.look
        assert d.theme in ("bright", "dark") and d.verticals and d.keywords and d.image_cue, d.key
        assert d.type["display"] in dd.DISPLAY_FONTS and d.type["body"] in dd.BODY_FONTS, d.key
        assert int(d.type["display_weight"]) in served_weights(d.type["display"]), d.key
    # Every look can be had on a bright page; the dark ones cover every look too.
    for theme in ("bright", "dark"):
        assert {d.look for d in dd.STUDIO_DIRECTIONS if d.theme == theme} == set(dd.LOOKS), theme
    # A house direction never claims a look.
    assert all(not d.look for d in dd.DIRECTIONS if d.key not in STUDIO_KEYS)


def test_studio_style_is_a_picker_style_with_two_directions_everywhere():
    assert "studio" in dd.STYLE_TAGS and dd.STYLE_LABELS_MS["studio"] == "Studio Premium"
    for theme in ("bright", "dark"):
        for vertical in ("food", "bakery", "clothing", "salon", "services", "general"):
            pool = dd.candidate_directions(vertical, theme=theme, style="studio")
            assert len(pool) >= 2, (theme, vertical)
            assert all("studio" in d.styles and d.theme == theme for d in pool)


@pytest.mark.parametrize("key", STUDIO_KEYS)
def test_studio_palette_reads_at_aa(key):
    theme = _theme(key)
    cols = derived_colours(theme)
    for bg in (theme.bg, theme.surface, cols["tint"]):
        assert contrast_ratio(theme.text, bg) >= AA_TEXT, (key, "text", bg)
        assert contrast_ratio(theme.primary, bg) >= AA_TEXT, (key, "primary", bg)
    assert contrast_ratio(theme.muted, theme.bg) >= AA_TEXT
    # Not sitting on the limit: a rounded pixel must not tip it under.
    assert contrast_ratio(theme.primary, cols["tint"]) >= AA_TEXT + 0.1, key


def test_studio_palettes_stay_clear_of_the_cream_serif_gold_default():
    for d in dd.STUDIO_DIRECTIONS:
        assert not d.cream_allowed and not dp.uses_cream_serif_gold(d.palette, d.type["display"]), d.key


# ---------------------------------------------------------------------------
# Reaching a look
# ---------------------------------------------------------------------------

def test_a_look_is_chosen_by_direction_then_style_then_surface():
    for d in dd.STUDIO_DIRECTIONS:
        # The direction carries its look whatever style chip was pressed.
        assert variant_for(d.key) == variant_for(d.key, "bold", "soft") == d.look
    # "Studio Premium" with a house direction: the plan's surface, else index.
    assert variant_for("warung_cerah", "studio", "atelier") == "atelier"
    assert variant_for("warung_cerah", "studio", "soft") == "index"
    assert variant_for("", "studio") == "index"
    # Nothing changed for the house variants.
    assert variant_for("", None, None) == "soft"
    assert variant_for("mewah_cerah", "doodle", "editorial") == "outline"
    assert variant_for("warung_cerah", None, "editorial") == "editorial"
    assert set(HOUSE_VARIANTS) == {"soft", "outline", "editorial"} and set(VARIANTS) == set(HOUSE_VARIANTS) | set(dd.LOOKS)


def test_a_look_fixes_its_own_alignment_and_tone():
    for look in dd.LOOKS:
        assert align_for(look, "center") == align_for(look, "left") == studio.LOOK_ALIGN[look]
        assert tone_for(look, "tinted", "playful") == studio.LOOK_TONE[look]


def test_the_plan_may_name_a_look_as_its_surface():
    assert set(dd.LOOKS) <= set(dp.LAYOUT_SURFACE)
    # The plan prompt's JSON shape names every one of them: the list stopped
    # at "window", and a custom plan built on the thread look came out as index.
    shape = next(line for line in dp._PLAN_JSON_SHAPE.splitlines() if '"layout"' in line)
    offered = [w.strip() for w in shape.split('"surface": "')[1].split('"')[0].split("|")]
    assert offered == list(dp.LAYOUT_SURFACE)
    theme = _theme("warung_cerah", "studio", layout={"surface": "lab", "align": "center", "tone": "bold"})
    assert theme.variant == "lab" and theme.align == "left" and theme.tone == "quiet"


def test_design_style_reaches_the_api_and_the_connector():
    from app.mcp_server import server as mcp_server

    assert "studio" in mcp_server.DESIGN_STYLES
    assert WebsiteGenerationRequest(**{**load_fixture(FIXTURES_DIR / "kek.json")["request"], "design_style": "studio"}).design_style == "studio"


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", STUDIO_KEYS)
def test_studio_page_carries_its_furniture(key):
    spec, theme, html = _page(key)
    look = dd.look_of(key)
    assert theme.variant == look and f'data-variant="{look}"' in html
    body = html[html.index("<body"):]
    # the wordmark closes the footer, ahead of its last row (QR codes are
    # put into that row later, so it must stay the footer's last child)
    # (quiet closes without one)
    footer = body[body.index("<footer"):body.index("</footer>")]
    assert footer.count('class="bs-footer-word"') == (1 if studio.has_wordmark(look) else 0)
    if studio.has_wordmark(look):
        assert footer.index("bs-footer-word") < footer.rindex("bs-footer-end")
    # the script runs last, once
    assert body.count('id="binaapp-studio-js"') == 1 and body.index("binaapp-studio-js") > body.index("</footer>")
    # the band sits right under the hero (lab, quiet, plate, wall and slab have none)
    assert body.count('class="bs-marquee"') == (0 if look in BANDLESS else 1)
    if look not in BANDLESS:
        hero_end = body.index("</section>")
        assert body.index('class="bs-marquee"') > hero_end
        assert body.index('class="bs-marquee"') < body.index("<section", hero_end)
    assert studio.has_seal(look) == (look in ("atelier", "block"))
    assert body.count('class="bs-seal"') == (1 if studio.has_seal(look) else 0)
    assert "{{" not in html and "undefined" not in html


@pytest.mark.parametrize("fixture", ["agp", "kedai_telefon", "kek", "mamak", "salon"])
def test_band_and_seal_print_only_the_merchants_words(fixture):
    spec = build_spec(_req(fixture))
    words = studio.band_words(spec)
    allowed = {spec.business_name} | {c for c in (it.category for it in spec.items) if c}
    assert words and words[0] == spec.business_name and set(words) <= allowed
    item_names = {it.name for it in spec.items}
    assert not (set(words) & item_names), "an item name in the band would be counted as a second copy of the item"
    for look in (look for look in dd.LOOKS if look not in BANDLESS):
        band = studio.render_band(spec, look)
        assert 'aria-hidden="true"' in band and "data-binaapp-not-item" in band
        shown = set(re.findall(r"<span>([^<]+)</span>", band))
        assert shown and {s.replace("&amp;", "&").replace("&#x27;", "'").replace("&#39;", "'") for s in shown} <= allowed
    for look in BANDLESS:
        assert studio.render_band(spec, look) == ""
    assert set(re.findall(r"<span>([^<]+)</span>", studio.render_band(spec, "index"))) == {studio._esc(spec.business_name)}
    seal = studio.render_seal(spec)
    assert 'aria-hidden="true"' in seal
    ring = studio.seal_text(spec)
    assert spec.business_name.upper() in ring.upper()
    for token in re.split(r"[^A-Za-z0-9]+", ring):
        assert not token or token.lower() in f"{spec.business_name} {spec.address or ''}".lower(), token


def test_item_names_appear_no_more_often_than_on_a_house_page():
    """The furniture adds no copy of any item: per-item counts match the
    same page composed in a house variant."""
    spec, _theme_, studio_html = _page("gudang_sangai", "agp")
    house_html = compose_page(spec, theme_from_plan(_plan("warung_cerah")), fallback_copy(spec))
    for it in spec.items:
        assert studio_html.count(it.name) == house_html.count(it.name), it.name


def test_a_house_page_is_untouched():
    for name in ("agp", "kek"):
        spec = build_spec(_req(name), image_urls={"hero": HERO})
        html = compose_page(spec, theme_from_plan(_plan("warung_cerah")), fallback_copy(spec))
        for mark in ("bs-marquee", "bs-seal", "bs-footer-word", "binaapp-studio-js", "binaapp-depth-js", "bs-m ", "--h-spill", "--font-label",
                     "JetBrains"):
            assert mark not in html, mark
        assert html.rstrip().endswith("</script>\n</body>\n</html>")
    assert section_order(build_spec(_req("agp")))[:3] == ["nav", "hero", "options"]


# ---------------------------------------------------------------------------
# Type
# ---------------------------------------------------------------------------

def test_label_font_is_loaded_only_where_it_is_used():
    for key in STUDIO_KEYS:
        theme = _theme(key)
        mono = theme.variant in ("console", "index", "sprint", "raw", "plate", "atlas", "pulse", "window") + DEPTH_LABEL_LOOKS
        assert bool(theme.label_font) == mono
        assert ("JetBrains+Mono" in theme.fonts_href) == mono, key
        css = render_css(theme)
        assert ("JetBrains Mono" in css) == mono
    assert "JetBrains" not in theme_from_plan(_plan("warung_cerah")).fonts_href


def test_condensed_display_faces_are_set_in_capitals_and_larger():
    grand_condensed = studio.root_tokens("grand", "condensed", "x", "Oswald")
    grand_round = studio.root_tokens("grand", "grotesk", "x", "Bricolage Grotesque")
    assert grand_condensed["--h-case"] == "uppercase" and grand_round["--h-case"] == "none"
    assert grand_condensed["--h1"] != grand_round["--h1"]
    for look in dd.LOOKS:
        tokens = studio.root_tokens(look, "serif", "x", "Newsreader")
        assert {"--h1", "--h2", "--track", "--h1-lh", "--h-case", "--h1-long", "--font-label", "--section", "--h-spill"} <= set(tokens)
        # ':root{}' is re-read by splitting on ';' and the first ':'
        assert all(";" not in v and "}" not in v for v in tokens.values())


def test_every_display_face_has_a_measured_height_and_headings_clear_their_spill():
    assert set(dd.DISPLAY_FONTS) <= set(studio.CONTENT_HEIGHT)
    assert studio.heading_spill("Oswald", 0.92) == pytest.approx(0.29, abs=0.01)
    assert studio.heading_spill("Newsreader", 1.03) == 0.0
    assert studio.heading_spill("A face nobody measured", 1.0) > 0.15
    css = render_css(_theme("gudang_sangai"))
    assert "--h-spill:0.29em" in css
    assert ".bs-hero .bs-h1{margin-top:max(0px,calc(var(--h-spill) - .8rem));margin-bottom:var(--h-spill)}" in css


# ---------------------------------------------------------------------------
# Motion is an enhancement
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("look", dd.LOOKS)
def test_nothing_is_hidden_until_the_script_has_started(look):
    css = studio.css_for(look).replace(" ", "")
    hidden = re.findall(r"([^{}]+)\{[^{}]*(?:opacity:0[;}]|clip-path:inset\(00100%0\)|translate3d\(0,112%,0\))", css)
    assert hidden, "the arrival states are expected in the stylesheet"
    for selector in hidden:
        sel = selector.strip()
        # bs-m is put on <html> by the script; bs-w wraps words the script itself made
        assert sel.startswith("html.bs-m") or sel.startswith(".bs-w"), sel
    motion = css[css.index("@media(prefers-reduced-motion:no-preference){"):]
    for selector in hidden:
        assert selector.strip() in motion, "arrival states sit inside the reduced-motion guard"
    assert "html.bs-m" not in css[:css.index("@media(prefers-reduced-motion:no-preference){")]


def test_the_script_fails_open():
    js = studio.STUDIO_SCRIPT
    assert js.startswith('<script id="binaapp-studio-js">') and js.endswith("</script>")
    # no motion for a visitor who asked for none, or a browser that cannot observe
    assert 'prefers-reduced-motion: reduce' in js and '"IntersectionObserver" in w' in js
    assert js.index("prefers-reduced-motion") < js.index('classList.add("bs-m")')
    # any error, a print, or a page shorter than the screen shows everything
    assert "catch(err){showAll()}" in js and '"beforeprint",showAll' in js
    # the observed box is never the clipped one: a fully clipped box never
    # intersects, and the photo would stay hidden for good
    css = studio.css_for("grand").replace(" ", "")
    assert "html.bs-m.bs-rc{overflow:hidden}" in css and "html.bs-m.bs-rcimg{clip-path:inset(00100%0)" in css
    # the headline is given back as plain text once it has arrived
    assert "h.textContent=full" in js
    assert "</script" not in js[len('<script id="binaapp-studio-js">'):-len("</script>")]


def test_the_gate_measures_the_settled_page():
    import inspect

    from app.services import design_critique, visual_gate

    assert 'reduced_motion="reduce"' in inspect.getsource(visual_gate.render)
    assert 'reduced_motion="reduce"' in inspect.getsource(design_critique)
    # the decorative band is skipped by both text walkers, and only when it
    # really is decorative
    assert inspect.getsource(visual_gate).count("""node.closest('.bs-marquee[aria-hidden="true"]')""") == 2


def test_long_names_get_a_smaller_wordmark():
    short = dataclasses.replace(build_spec(_req("kek")), business_name="Kek Mak Teh")
    long = dataclasses.replace(build_spec(_req("kek")), business_name="Restoran Nasi Kandar Bismillah Maju Jaya")

    def size(spec):
        return float(re.search(r"--fw:([\d.]+)vw", studio.render_wordmark(spec, "grotesk")).group(1))

    assert size(long) < size(short) <= 30
    assert 'aria-hidden="true"' in studio.render_wordmark(short, "serif")


# ---------------------------------------------------------------------------
# The six signature looks (studio_signature.py)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("look", SIGNATURE_LOOKS)
def test_a_signature_stylesheet_is_whole(look):
    css = studio.css_for(look)
    assert css.count("{") == css.count("}")
    assert not re.search(r"__[A-Z_]+__", css), "a placeholder was left unfilled"
    # The devices carry numbers, never words the merchant did not write.
    for text in re.findall(r'content:"([^"]*)"', css):
        assert not re.search(r"[A-Za-z]{2,}", re.sub(r"\\[0-9A-Fa-f]{4}", "", text)) or text == "Fig. ", text
    # Colours come from the palette (black and white only ever sit on a photo or a mask).
    assert set(re.findall(r"#[0-9A-Fa-f]{3,6}\b", css[len(studio._SHARED_CSS):])) <= {"#000", "#fff"}


@pytest.mark.parametrize("look", SIGNATURE_LOOKS)
def test_signature_looks_move_only_when_motion_is_welcome(look):
    css = studio.css_for(look)[len(studio._SHARED_CSS):]
    guarded = "".join(re.findall(r"@media \(prefers-reduced-motion:no-preference\)\{(.*?)\n\}", css, re.S))
    for name in re.findall(r"animation:(bs-(?:hand|spin|beat|play))", css):
        assert f"animation:{name}" in guarded, name


def test_the_closing_band_keeps_its_own_colour_where_sections_are_repainted():
    """``.bs-section{background}`` outranks ``.bs-contact{background}``: a look
    that repaints its sections has to give the band its colour back, or the
    band's light text lands on the page colour."""
    for look in ("atlas", "pulse"):
        css = studio.css_for(look)
        assert re.search(r"\.bs-section\.bs-contact\{[^}]*background:var\(--band-bg\)", css), look


def test_phone_menu_text_stays_off_the_thumbnail():
    css = studio.css_for("cinema")
    assert ".bmf-grid.bmf-compact:not(.bmf-list) .bmf-card .bmf-body{padding:.85rem .95rem}" in css


def test_new_keywords_do_not_fire_on_everyday_words():
    """Keywords are matched as substrings, so a short one can hide inside a
    common word ("antik" in "cantik") and send every such shop to one look."""
    everyday = (
        "nampak cantik setiap hari. vegetarian menu available. for more information whatsapp us. free wifi. "
        "hidangan ayam goreng, nasi ayam, laksa dan jus dengan sambal. rawatan kulit dan solekan. dinner. "
        "menurut pelanggan kami. attendance. masukkan pesanan. ikan bakar satu pinggan"
    )
    hits = {
        d.key: [k for k in d.keywords if k in everyday and k != "ikan bakar"]
        for d in dd.STUDIO_DIRECTIONS if d.look in SIGNATURE_LOOKS
    }
    assert not {k: v for k, v in hits.items() if v}


# ---------------------------------------------------------------------------
# The twenty looks drawn in depth (studio_depth.py)
# ---------------------------------------------------------------------------

def test_every_depth_look_is_a_studio_look_with_a_bright_and_a_dark_direction():
    assert len(DEPTH_LOOKS) == 20 and set(DEPTH_LOOKS) <= set(dd.LOOKS)
    assert not set(DEPTH_LOOKS) & set(SIGNATURE_LOOKS)
    for look in DEPTH_LOOKS:
        themes = [d.theme for d in dd.STUDIO_DIRECTIONS if d.look == look]
        assert len(themes) >= 3 and {"bright", "dark"} <= set(themes), look


@pytest.mark.parametrize("look", DEPTH_LOOKS)
def test_a_depth_stylesheet_is_whole(look):
    css = studio.css_for(look)
    assert css.count("{") == css.count("}")
    assert not re.search(r"__[A-Z_]+__", css), "a placeholder was left unfilled"
    # The devices carry numbers and marks, never words the merchant did not write.
    for text in re.findall(r'content:"([^"]*)"', css):
        assert not re.search(r"[A-Za-z]{2,}", re.sub(r"\\[0-9A-Fa-f]{4}", "", text)), text
    # Colours come from the palette (black and white only ever sit on a photo, a mask or a highlight),
    # in a form the visual gate can measure.
    assert "color-mix(" not in css
    assert set(re.findall(r"#[0-9A-Fa-f]{3,6}\b", css[len(studio._SHARED_CSS):])) <= {"#000", "#fff"}


@pytest.mark.parametrize("look", DEPTH_LOOKS)
def test_depth_looks_move_only_when_motion_is_welcome(look):
    css = studio.css_for(look)[len(studio._SHARED_CSS):]
    guarded = "".join(re.findall(r"@media \(prefers-reduced-motion:no-preference\)\{(.*?)\n\}", css, re.S))
    names = set(re.findall(r"animation:(bs-[a-z-]+)", css))
    assert css.count("animation:") == guarded.count("animation:") == sum(css.count(f"animation:{n} ") for n in names)
    for name in names:
        assert f"@keyframes {name}{{" in css or f"@keyframes {name}{{" in studio._SHARED_CSS, name


@pytest.mark.parametrize("look", DEPTH_LOOKS)
def test_a_depth_page_stands_still_without_its_script(look):
    """The pointer and the scroll only ever move a layer from where the
    stylesheet already put it: the variables rest at zero, and a picture
    that the scroll brings upright or closer starts that way unless the
    script has said it runs."""
    css = studio.css_for(look)
    assert ".bs-hero{--mx:0;--my:0;--sy:0}" in css
    for rule in re.findall(r"([^{}]+)\{[^{}]*\(1 - var\(--sy\)\)[^{}]*\}", css):
        assert rule.strip().startswith("html.bs-d "), rule


def test_the_depth_script_is_added_to_depth_looks_only_and_fails_open():
    for key in STUDIO_KEYS:
        look = dd.look_of(key)
        if look not in ("grand", "window", "orbit", "slab"):
            continue
        _spec, _theme_, html = _page(key)
        body = html[html.index("<body"):]
        assert body.count('id="binaapp-depth-js"') == (1 if look in DEPTH_LOOKS else 0), key
        if look in DEPTH_LOOKS:
            assert body.index("binaapp-depth-js") > body.index("binaapp-studio-js") > body.index("</footer>")
    assert studio.scripts_for("soft") == "" and studio.scripts_for("grand") == studio.STUDIO_SCRIPT
    assert studio.scripts_for("orbit") == studio.STUDIO_SCRIPT + "\n" + DEPTH_SCRIPT
    js = DEPTH_SCRIPT
    assert js.startswith('<script id="binaapp-depth-js">') and js.endswith("</script>")
    assert "</script" not in js[len('<script id="binaapp-depth-js">'):-len("</script>")]
    # nothing moves for a visitor who asked for none; the class that lets the
    # scroll move a picture is taken back if anything throws
    assert js.index("prefers-reduced-motion: reduce") < js.index('classList.add("bs-d")')
    assert 'catch(err){root.classList.remove("bs-d")}' in js
    # the pointer is followed only where there is one
    assert js.index("(hover: hover) and (pointer: fine)") < js.index('"pointermove"')
    assert "{passive:true}" in js


def test_depth_keywords_do_not_fire_on_everyday_words():
    everyday = (
        "nampak cantik setiap hari. vegetarian menu available. for more information whatsapp us. free wifi. "
        "hidangan ayam goreng, nasi ayam, laksa dan jus dengan sambal. rawatan kulit dan solekan. dinner. "
        "menurut pelanggan kami. attendance. masukkan pesanan. ikan bakar satu pinggan"
    )
    hits = {d.key: [k for k in d.keywords if k in everyday] for d in dd.STUDIO_DIRECTIONS if d.look in DEPTH_LOOKS}
    assert not {k: v for k, v in hits.items() if v}


# ---------------------------------------------------------------------------
# The pick reaches the designer
# ---------------------------------------------------------------------------

def test_every_style_the_picker_offers_survives_the_generate_endpoint():
    """/api/generate/start checked picks against the older personality table,
    which has no "studio", so a Studio Premium pick was silently dropped."""
    from app.main import _picked_design_style
    from app.mcp_server.server import DESIGN_STYLES

    for style in {*DESIGN_STYLES, *dd.STYLE_TAGS}:
        assert _picked_design_style({"design_style": style}) == style
        assert _picked_design_style({"designStyle": style}) == style
    assert _picked_design_style({"design_style": " Studio "}) == "studio"
    for junk in ({}, {"design_style": None}, {"design_style": "neon"}, {"design_style": ["studio"]}):
        assert _picked_design_style(junk) is None


def test_the_footer_wordmark_keeps_its_descenders():
    """The wordmark is cropped at the baseline, which suits capitals; in a
    look that keeps the name's own case it cut the "g" of "Benang" in half."""
    assert "padding-bottom:var(--fw-drop,0)" in studio._SHARED_CSS
    for look in studio.STUDIO_VARIANTS:
        for display_class in ("condensed", "serif", "grotesk"):
            tokens = studio.root_tokens(look, display_class, "monospace")
            assert tokens["--fw-drop"] == ("0em" if tokens["--h-case"] == "uppercase" else ".2em")


def test_thread_without_a_photograph_still_lies_in_layers():
    css = studio.css_for("thread")
    assert ".bs-hero-card::before{background:var(--primary-color);transform:translateZ(-70px)" in css
    assert ".bs-hero-card::after{background:var(--accent-fill);transform:translateZ(-35px)" in css
    assert "rotateY(calc(var(--mx) * 5deg))" in css
