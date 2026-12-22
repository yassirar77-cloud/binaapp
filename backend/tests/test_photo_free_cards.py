"""A card that loses its photo to the visual gate moves to the price list.

Kopi Seksyen Tujuh, 2026-12: the photo check rightly removed two wrong
pictures, and "Roti Bakar Kaya Butter" stayed in the photo grid as a tall
empty box. The fixed page must have the shape the renderer itself gives a
menu whose item never had a photo.
"""
from dataclasses import replace

import pytest
from bs4 import BeautifulSoup

from app.services.menu_fidelity import MenuItemSpec, render_menu_block
from app.services.visual_gate import Check, GateReport, auto_fix, drop_item_photos

CSS = "<style>#menu .binaapp-menu-block .bmf-grid.bmf-list{gap:0}</style>"


def _items(*rows):
    return [
        MenuItemSpec(name=n, price="RM5.00", category=c, image_url=f"https://img.test/{n}.jpg" if photo else "", illustrative=photo)
        for n, c, photo in rows
    ]


def _page(items, css=CSS):
    return f'<html><head>{css}</head><body><section id="menu">{render_menu_block(items, layout="smart", with_css=False)}</section></body></html>'


def _shape(html):
    """Every list in order: (wrapper, list classes, item names)."""
    soup = BeautifulSoup(html, "html.parser")
    return [
        (" ".join(ul.parent.get("class") or []), " ".join(ul["class"]), [h.get_text() for h in ul.select(".bmf-name")])
        for ul in soup.select("#menu ul")
    ]


CASES = {
    "one of two": ([("Roti", "Makanan", True), ("Telur", "Makanan", True)], ["Roti"]),
    "every photo": ([("Roti", "Makanan", True), ("Telur", "Makanan", True)], ["Roti", "Telur"]),
    "beside a list": ([("Roti", "Makanan", True), ("Telur", "Makanan", True), ("Sup", "Makanan", False)], ["Roti"]),
    "the last photo of a mixed category": ([("Roti", "Makanan", True), ("Sup", "Makanan", False)], ["Roti"]),
    "many photos stay a grid": ([(n, "Kek", True) for n in "ABCDE"], ["B"]),
    "a long menu stops being compact": ([("A", "Kek", True), ("B", "Kek", True), ("C", "Teh", True), ("D", "Teh", True)], ["D"]),
}


@pytest.mark.parametrize("case", CASES)
def test_the_page_matches_a_menu_that_never_had_the_photo(case):
    rows, dropped = CASES[case]
    items = _items(*rows)
    out, n = drop_item_photos(_page(items), dropped)
    assert n == len(dropped)
    expected = _page([replace(i, image_url="") if i.name in dropped else i for i in items])
    assert _shape(out) == _shape(expected)
    assert out.count('class="bmf-name"') == len(rows)  # every item still there, once


def test_a_broken_photo_leaves_no_empty_frame():
    items = _items(("Roti", "Makanan", True), ("Telur", "Makanan", True))
    report = GateReport(rendered=True, checks=[Check("images_load", False, "", 1, [{"src": "https://img.test/Roti.jpg", "ok": False}])])
    out, fixes = auto_fix(_page(items), report)
    assert "dropped_broken_images(1)" in fixes
    assert _shape(out)[-1] == ("bmf-mixed bmf-mixed-1", "bmf-grid bmf-list", ["Roti"])
    assert out.count("bmf-media") == 1


def test_a_page_without_price_list_styles_keeps_its_grid():
    items = _items(("Roti", "Makanan", True), ("Telur", "Makanan", True))
    out, _ = drop_item_photos(_page(items, css=""), ["Roti"])
    assert [s[1:] for s in _shape(out)] == [("bmf-grid", ["Roti", "Telur"])]


def test_the_footer_name_has_room_for_its_descenders():
    from app.services.sections import studio

    assert ".bs-footer-word span{display:block;padding:.08em 0 .24em;" in studio.css_for("block")
