"""A hero scrim written in the page's stylesheet counts as the hero's own.

Homestay Bukit Damai (studio resort look, 2026-12-18): the composer writes
its hero scrim as ``<div class="bs-hero-scrim"></div>`` with the gradient
in the stylesheet. The patcher only read classes and inline styles, saw no
scrim, and painted a second full-strength one under it. Two veils left the
hero video about 90% black and the merchant could not see the clip.
"""

from __future__ import annotations

import re

from app.services import hero_video_patcher as hp

VIDEO = "https://res.cloudinary.com/demo/video/upload/v1/binaapp/hero-videos/abc.mp4"
POSTER = "https://res.cloudinary.com/demo/video/upload/v1/binaapp/hero-videos/abc.jpg"

PAGE = """<!DOCTYPE html><html><head><style>
.bs-hero{position:relative;min-height:90vh;color:#fff}
.bs-hero-media{position:absolute;inset:0;z-index:-2}
.bs-hero-media img{width:100%;height:100%;object-fit:cover}
.bs-hero-scrim{position:absolute;inset:0;z-index:-1;background:linear-gradient(180deg,rgba(0,0,0,.24) 0%,rgba(0,0,0,.4) 42%,rgba(0,0,0,.84) 100%)}
.bs-hero[data-hero="split"] .bs-hero-scrim{display:none}
/* the studio look deepens the shade */
.bs-hero-scrim{background:linear-gradient(180deg,rgba(0,0,0,.38) 0%,rgba(0,0,0,.6) 34%,rgba(0,0,0,.88) 100%)}
</style></head><body>
<section class="bs-hero" id="home"{HERO_ATTRS}><div class="bs-hero-media"><img src="https://res.cloudinary.com/demo/image/upload/hero.jpg" alt=""></div><div class="bs-hero-scrim"></div><div class="bs-wrap"><h1>Pagi berkabus</h1><p>Dua chalet kayu</p></div></section>
<section id="menu"><h2>Servis</h2></section>
</body></html>"""


def _page(hero_attrs: str) -> str:
    return PAGE.replace("{HERO_ATTRS}", hero_attrs)


def _video_scrim(html: str) -> str:
    rule = re.search(
        r"\[data-binaapp-hero-video\] > \.binaapp-hero-video-layer \.binaapp-hero-video-scrim\{([^}]*)\}", html
    )
    assert rule, "section-level scrim rule missing"
    return rule.group(1)


def _apply(page: str) -> hp.HeroVideoResult:
    return hp.apply_hero_video(page, hp.build_settings(video_url=VIDEO, poster_url=POSTER, poster_luminance=0.32))


def test_stylesheet_scrim_is_the_heros_own_veil():
    # The last rule wins, comments and all: the studio's .88, not the base .84.
    assert hp.hero_own_veil(_page("")) == ("dark", 0.88)


def test_video_gets_no_second_scrim_over_a_studio_hero():
    result = _apply(_page(""))
    assert result.changed
    assert "background:transparent" in _video_scrim(result.html)


def test_a_split_hero_hides_its_scrim_so_the_video_keeps_its_own():
    split = _page(' data-hero="split"')
    assert hp.hero_own_veil(split) is None


def test_a_compound_rule_is_not_read_as_the_elements_own_style():
    rules = hp._sheet_rules(_page(""))
    assert "display:none" not in rules["bs-hero-scrim"]
    assert "rgba(0,0,0,.88)" in rules["bs-hero-scrim"]


def test_a_page_already_patched_with_two_veils_is_upgraded():
    # Live pages patched before this fix carry the double scrim; the editor's
    # self-heal (needs_style_upgrade) re-applies them with one.
    old = _apply(_page("")).html.replace(
        "background:transparent;",
        "background:linear-gradient(180deg,rgba(0,0,0,0.24) 0%,rgba(0,0,0,0.63) 50%,rgba(0,0,0,0.24) 100%);",
    )
    assert hp.needs_style_upgrade(old)


def test_a_stylesheet_scrim_inside_the_hidden_picture_wrapper_does_not_count():
    # The wrapper holding the hero photo is hidden when the clip goes in, and
    # a scrim inside it goes with it: the video keeps a scrim of its own.
    page = (
        "<!DOCTYPE html><html><head><style>"
        ".hero-scrim{background:linear-gradient(to top,rgba(26,18,16,0.85) 0%,rgba(26,18,16,0.2) 100%);}"
        "</style></head><body>"
        '<section class="relative min-h-[70vh] flex items-end" id="hero">'
        '<div class="absolute inset-0"><img class="w-full h-full object-cover" '
        'src="https://res.cloudinary.com/demo/image/upload/hero.jpg" alt="">'
        '<div class="absolute inset-0 hero-scrim"></div></div>'
        '<div class="relative z-10"><h1 class="text-white">Kedai</h1></div></section>'
        "</body></html>"
    )
    assert hp.hero_own_veil(page) is None
    assert "background:transparent" not in _video_scrim(_apply(page).html)
