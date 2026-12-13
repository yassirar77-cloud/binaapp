"""Deterministic checks on a document and the page rendered from it.

These need no browser and no model, so they run on every generation,
every edit and in the test suite. They look for the faults that make a
restaurant page wrong rather than merely plain: a dead control, an order
link to someone else's number, a price that is not the merchant's, a
placeholder left in.

``errors`` block a concept from being offered. ``warnings`` are shown in
the design lab and kept with the version.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List
from urllib.parse import unquote

from app.services.sitedoc.render import render_document
from app.services.sitedoc.schema import SiteDocument
from app.services.sitedoc.tokens import resolve

MAX_HTML_BYTES = 400_000
PLACEHOLDER = re.compile(r"lorem ipsum|dolor sit amet|\bTODO\b|\bTBD\b|\{\{|\}\}|\[(?:nama|name|alamat|address|phone|telefon)[^\]]*\]", re.IGNORECASE)
_HREF = re.compile(r'<a\b[^>]*?\bhref="([^"]*)"', re.IGNORECASE)
_ID = re.compile(r'\bid="([^"]+)"')
_IMG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_H1 = re.compile(r"<h1\b", re.IGNORECASE)
_WA = re.compile(r"https://wa\.me/(\d+)")
_TAGS = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.IGNORECASE | re.DOTALL)
_PRICE = re.compile(r"RM\s?(\d+(?:\.\d{1,2})?)")


@dataclass
class Issue:
    code: str
    severity: str            # error | warning
    message: str

    def as_dict(self) -> Dict[str, str]:
        return {"code": self.code, "severity": self.severity, "message": self.message}


@dataclass
class CheckReport:
    issues: List[Issue] = field(default_factory=list)

    @property
    def errors(self) -> List[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> List[Issue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def passed(self) -> bool:
        return not self.errors

    def add(self, code: str, message: str, severity: str = "error") -> None:
        self.issues.append(Issue(code, severity, message))

    def as_dict(self) -> Dict[str, Any]:
        return {"passed": self.passed, "errors": len(self.errors), "warnings": len(self.warnings),
                "issues": [i.as_dict() for i in self.issues]}


def visible_text(html: str) -> str:
    return re.sub(r"\s+", " ", _TAGS.sub(" ", html)).strip()


def check_document(doc: SiteDocument, html: str = "") -> CheckReport:
    report = CheckReport()
    html = html or render_document(doc)
    page = doc.home
    content = doc.content
    types = [s.type for s in page.sections if not s.hidden]

    for required in ("header", "hero", "footer"):
        if required not in types:
            report.add("missing_section", f"The page has no {required} section.")
    if content.menu and "menu" not in types:
        report.add("missing_menu", "The restaurant has a menu but the page does not show it.")
    hero = page.first("hero")
    if hero is not None and not hero.props.headline.strip():
        report.add("empty_headline", "The hero has no headline.")
    if len(_H1.findall(html)) != 1:
        report.add("h1_count", f"The page should have exactly one h1, found {len(_H1.findall(html))}.")

    # Controls: nothing dead, every in-page link lands somewhere.
    ids = set(_ID.findall(html))
    for href in _HREF.findall(html):
        if href in ("", "#") or href.lower().startswith("javascript:"):
            report.add("dead_link", f"A link goes nowhere ({href or 'empty'}).")
        elif href.startswith("#") and href[1:] not in ids:
            report.add("broken_anchor", f"A link points to #{href[1:]}, which is not on the page.")

    # Ordering: only ever the restaurant's own number.
    wa = content.restaurant.wa_digits
    numbers = set(_WA.findall(html))
    if wa and not numbers:
        report.add("no_order_link", "The restaurant takes WhatsApp orders but the page has no order link.")
    for number in numbers - ({wa} if wa else set()):
        report.add("foreign_whatsapp", "An order link uses a number that is not the restaurant's.")

    # Prices: every amount on the page is one the merchant gave.
    text = visible_text(html)
    if content.restaurant.show_prices:
        allowed = _known_amounts(doc)
        for amount in set(_PRICE.findall(text)):
            if _canon(amount) not in allowed:
                report.add("unknown_price", f"The page shows RM{amount}, which is not a price the restaurant gave.")
        missing = [it.name for it in content.menu if it.price and f"{it.price}" not in text]
        if missing and "menu" in types:
            report.add("price_missing", f"{len(missing)} menu price(s) are not shown, e.g. {missing[0]}.")
    for it in content.menu:
        if "menu" in types and it.name not in unquote(text) and _escape(it.name) not in html:
            report.add("item_missing", f"Menu item {it.name!r} is not on the page.")
            break

    if PLACEHOLDER.search(text):
        report.add("placeholder", "Placeholder text is visible on the page.")
    for tag in _IMG.findall(html):
        if not re.search(r'\balt="', tag):
            report.add("img_alt", "An image has no alt attribute.")
            break
    if len(html.encode("utf-8")) > MAX_HTML_BYTES:
        report.add("too_large", "The page is larger than the size budget.", "warning")
    if not doc.seo.title.strip() or not doc.seo.description.strip():
        report.add("seo", "The page is missing a title or a description.", "warning")
    for repair in resolve(doc.theme).repairs:
        report.add("contrast_repaired", repair, "warning")
    return report


def _canon(amount: str) -> str:
    try:
        return f"{float(amount):.2f}"
    except ValueError:
        return amount


def _escape(text: str) -> str:
    from html import escape
    return escape(text, quote=True)


def _known_amounts(doc: SiteDocument) -> set:
    """Every ringgit amount the merchant wrote anywhere: prices, the
    description, promotions, notices, FAQs and reviews."""
    content = doc.content
    amounts = {_canon(it.price) for it in content.menu if it.price}
    sources = [content.restaurant.description, f"{content.promo.text} {content.promo.detail}" if content.promo else ""]
    sources += [f"{n.title} {n.text}" for n in content.notices] + [f.question + " " + f.answer for f in content.faqs]
    sources += [r.text for r in content.reviews]
    for source in sources:
        amounts.update(_canon(a) for a in re.findall(r"RM\s?(\d+(?:\.\d{1,2})?)", source or "", re.IGNORECASE))
    return amounts
