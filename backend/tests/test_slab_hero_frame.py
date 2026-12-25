"""
The slab look shows the hero photo, not a strip of it.

Live test, 25 Dec 2026 (kedaijer): the slab look framed the hero photo
9:16 at half the column width. On a 390 px phone that was a 171 px strip,
and because the hero is cropped 16:9 before the look is chosen, only the
middle third of the photo was in it (fish tails and half a prawn).
"""

import re

import pytest

from app.services import design_directions as dd
from app.services.image_intelligence import cloudinary_transform, recrop
from app.services.sections import build_spec, compose_page, fallback_copy, studio, theme_from_plan
from app.services.sections.studio_depth import SLAB_CSS

from tests.test_studio_looks import _req, _theme  # the look tests' own builders

RAW = "https://res.cloudinary.com/demo/image/upload/v1798156762/binaapp/hero.jpg"
WIDE = cloudinary_transform(RAW, "hero")
SLAB_KEYS = [d.key for d in dd.STUDIO_DIRECTIONS if _theme(d.key).variant == "slab"]


def _hero_img(html: str) -> str:
    return re.search(r'<div class="bs-hero-media"><img[^>]*>', html).group(0)


def _page(key: str) -> str:
    spec = build_spec(_req("kedai_telefon"), image_urls={"hero": WIDE})
    return compose_page(spec, _theme(key), fallback_copy(spec))


def test_recrop_changes_only_the_shape():
    assert "c_fill,ar_16:9,g_auto,w_1600,q_auto,f_auto/" in WIDE
    assert recrop(WIDE, "3:4") == WIDE.replace("ar_16:9", "ar_3:4").replace("w_1600", "w_900")
    assert recrop(WIDE, "3:4").endswith("/v1798156762/binaapp/hero.jpg")


@pytest.mark.parametrize("url", [
    "", None, RAW,  # no crop transform to change
    "https://example.com/hero.jpg", "data:image/png;base64,AAAA",
])
def test_recrop_leaves_anything_else_alone(url):
    assert recrop(url, "3:4") == url


def test_recrop_ignores_a_shape_that_is_not_a_ratio():
    assert recrop(WIDE, "") == WIDE and recrop(WIDE, "tall") == WIDE


def test_the_slab_look_exists_and_names_its_frame():
    assert SLAB_KEYS
    assert studio.hero_frame("slab") == "3:4"
    assert studio.hero_frame("") == "" and studio.hero_frame("grand") == ""


@pytest.mark.parametrize("key", SLAB_KEYS)
def test_a_slab_page_asks_for_a_photo_shaped_like_its_frame(key):
    img = _hero_img(_page(key))
    assert "ar_3:4" in img and "ar_16:9" not in img
    assert 'width="900" height="1200"' in img


def test_the_slab_frame_is_no_longer_a_strip():
    frame = re.search(r'\.bs-hero\[data-hero="split"\] \.bs-hero-media\{aspect-ratio:([\d/]+)', SLAB_CSS).group(1)
    assert frame == "3/4"
    width = re.search(r'\.bs-hero\[data-hero="split"\] \.bs-hero-figure\{width:100%;max-width:min\(([\d.]+)rem,(\d+)%\)', SLAB_CSS)
    # At least 70% of the column: about 250 px of a 390 px phone, where it was 171.
    assert float(width.group(1)) >= 22 and int(width.group(2)) >= 70


def test_other_looks_keep_their_hero_photo_as_it_was():
    other = next(d.key for d in dd.STUDIO_DIRECTIONS if _theme(d.key).variant != "slab" and _theme(d.key).hero == "split")
    img = _hero_img(_page(other))
    assert "ar_16:9" in img and 'width="1600" height="900"' in img
    # A house page too.
    spec = build_spec(_req("kedai_telefon"), image_urls={"hero": WIDE})
    house = compose_page(spec, theme_from_plan({}, color_mode="light"), fallback_copy(spec))
    assert "ar_16:9" in _hero_img(house)
