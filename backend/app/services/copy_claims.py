"""Copy may only point at what is on the page.

Weezee (Dec 2026, job ea5fff8d): the published page said "Browse my
portfolio" over no portfolio and "book by email" over no email link. The
words were the merchant's own, lifted from the story into the copy; the
sections they point at were not there.

Six things a sentence can send a reader to, and what has to be on the
page for the sentence to stay:

==========  =================================================  ==========================================
kind        the copy says                                      the page must have
==========  =================================================  ==========================================
gallery     portfolio, gallery, galeri                         a gallery section with a picture in it
email       email, e-mel, emel                                 a mailto: link
whatsapp    WhatsApp, wasap                                    a wa.me / WhatsApp link
map         map, peta, Google Maps, Waze                       a map (the maps slot + an address, or a link)
delivery    delivery, penghantaran, COD                        delivery switched on, COD chosen, or the
                                                               merchant's own brief saying so
booking     book, booking, tempah, appointment, temu janji     a way to book: WhatsApp, email, phone or form
==========  =================================================  ==========================================

``check_page`` reports what is not backed; ``enforce_page`` removes the
sentence that says it (the element, when nothing else is in it) and
checks again. What is still there afterwards (a claim inside the page's
main heading, which is never deleted) is a validation error: the build is
flagged for a human and is not reported as a pass.

The business's own name and the merchant's item names are never read as
claims ("Galeri Seni Aina", "Pakej Portfolio"). Pure functions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from bs4 import BeautifulSoup, NavigableString, Tag

_I = re.IGNORECASE

KINDS: Tuple[str, ...] = ("gallery", "email", "whatsapp", "map", "delivery", "booking")

CLAIM_WORDS: Dict[str, "re.Pattern[str]"] = {
    "gallery": re.compile(r"\bportfolio\b|\bportfolio\b|\bgaleri\b|\bgallery\b", _I),
    "email": re.compile(r"\be[\s-]?mail(?:s|ed|ing)?\b|\be[\s-]?mel\b|\bemel\b", _I),
    "whatsapp": re.compile(r"\bwhats\s*app\b|\bwasap\b|\bwassap\b", _I),
    "map": re.compile(r"\bpeta\b|\bgoogle\s+maps?\b|\bmaps?\b|\bwaze\b", _I),
    "delivery": re.compile(
        r"\bpenghantaran\b|\bdeliver(?:y|ies|ed)\b|\bhantar\s+(?:ke|terus|sampai)\b|\bdihantar\b|\bCOD\b|"
        r"\bcash\s+on\s+delivery\b|\bbayar(?:an)?\s+semasa\s+terima\b", _I),
    "booking": re.compile(
        r"\bbook(?:ing|ings|ed)?\b|\btempah(?:an)?\b|\bappointments?\b|\btemu\s?janji\b|\breserv(?:e|ation|ations)\b", _I),
}

#: What the merchant's brief must say for a delivery sentence to stand
#: when delivery is not switched on: it is the merchant's fact to state.
_DELIVERY_IN_BRIEF = re.compile(
    r"\bpenghantaran\b|\bdeliver(?:y|ies)\b|\bhantar\b|\bCOD\b|\bpos\b|\brider\b|\bbayar(?:an)?\s+semasa\s+terima\b", _I)

_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head", "title", "option", "textarea", "code", "form"}
#: Elements whose text is one unit of copy.
_LEAF_TAGS = (
    "p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "a", "button", "span", "dd", "dt", "td", "th", "summary",
    "figcaption", "blockquote", "label", "small", "strong", "em", "div",
)
_BLOCK_CHILDREN = {"p", "li", "ul", "ol", "div", "section", "article", "table", "h1", "h2", "h3", "h4", "h5", "h6", "form", "img", "picture", "iframe", "input"}
_NEVER_REMOVED = {"h1"}
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


@dataclass
class PageFeatures:
    gallery: bool = False
    email: bool = False
    whatsapp: bool = False
    map: bool = False
    delivery: bool = False
    booking: bool = False

    def has(self, kind: str) -> bool:
        return bool(getattr(self, kind))

    def as_dict(self) -> Dict[str, bool]:
        return {k: self.has(k) for k in KINDS}


@dataclass
class Claim:
    kind: str
    text: str

    def message(self) -> str:
        return f"copy_claim_unbacked: {self.kind} — \"{self.text[:120]}\""


@dataclass
class ClaimReport:
    features: Dict[str, bool] = field(default_factory=dict)
    removed: List[str] = field(default_factory=list)
    remaining: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.remaining

    def as_dict(self) -> Dict:
        return {"ok": self.ok, "features": dict(self.features), "removed": list(self.removed), "remaining": list(self.remaining)}


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html or "", "html.parser")


def _has_picture(node: Tag) -> bool:
    for img in node.find_all("img"):
        src = str(img.get("src") or img.get("data-src") or "").strip()
        if src and not src.startswith(("data:", "#")):
            return True
    return bool(re.search(r"background(?:-image)?\s*:\s*[^;]*url\(", str(node), _I))


def page_features(
    html: str,
    *,
    address: str = "",
    delivery_on: bool = False,
    payment_methods: Iterable[str] = (),
    brief: str = "",
    soup: Optional[BeautifulSoup] = None,
) -> PageFeatures:
    """What this page really has. ``address`` backs the map slot (the map
    is injected into it later, and only with an address); ``delivery_on``,
    ``payment_methods`` and ``brief`` are what the merchant set or wrote."""
    soup = soup or _soup(html)
    hrefs = [str(a.get("href") or "") for a in soup.find_all("a")]
    whatsapp = any(re.search(r"wa\.me/\d|api\.whatsapp\.com/send|whatsapp://send", h, _I) for h in hrefs)
    email = any(re.match(r"\s*mailto:[^?\s]+@[^?\s]+", h, _I) for h in hrefs)
    phone = any(re.match(r"\s*tel:\+?\d", h, _I) for h in hrefs)
    form = bool(soup.find("form")) or bool(soup.find(id="binaapp-contact-slot")) or bool(soup.find(attrs={"data-binaapp-booking": True}))
    gallery = False
    for node in soup.find_all(["section", "div"]):
        marks = f"{node.get('id') or ''} {' '.join(node.get('class') or [])}".lower()
        if re.search(r"gallery|galeri|portfolio", marks) and _has_picture(node):
            gallery = True
            break
    map_link = any(re.search(r"google\.[a-z.]+/maps|maps\.google|maps\.app\.goo\.gl|goo\.gl/maps|waze\.com", h, _I) for h in hrefs)
    map_frame = any(re.search(r"google\.[a-z.]+/maps|maps\.google", str(f.get("src") or ""), _I) for f in soup.find_all("iframe"))
    map_slot = bool(soup.find(id="binaapp-maps-slot")) and bool(str(address or "").strip())
    delivery = (
        bool(delivery_on) or "cod" in {str(p).lower() for p in (payment_methods or ())}
        or bool(_DELIVERY_IN_BRIEF.search(str(brief or "")))
        or bool(soup.find(id=re.compile(r"binaapp-delivery|delivery-widget", _I)))
    )
    return PageFeatures(
        gallery=gallery, email=email, whatsapp=whatsapp, map=map_link or map_frame or map_slot,
        delivery=delivery, booking=whatsapp or email or phone or form,
    )


def _names_pattern(business_name: str, item_names: Sequence[str]) -> Optional["re.Pattern[str]"]:
    names = sorted({n.strip() for n in [business_name, *item_names] if n and len(n.strip()) >= 3}, key=len, reverse=True)
    if not names:
        return None
    return re.compile("|".join(re.escape(n) for n in names), _I)


def unbacked_kinds(text: str, features: PageFeatures, names: Optional["re.Pattern[str]"] = None) -> List[str]:
    """The kinds ``text`` mentions that the page does not have."""
    if not text:
        return []
    scan = names.sub(" ", text) if names else text
    return [k for k in KINDS if not features.has(k) and CLAIM_WORDS[k].search(scan)]


def _visible_leaves(soup: BeautifulSoup) -> List[Tag]:
    """Innermost elements that carry copy, in document order."""
    root = soup.body or soup
    leaves: List[Tag] = []
    for node in root.find_all(_LEAF_TAGS):
        if any(p.name in _SKIP_TAGS for p in node.parents if isinstance(p, Tag)) or node.name in _SKIP_TAGS:
            continue
        if node.find(list(_BLOCK_CHILDREN)):
            continue
        # The innermost carrier only: a <p> whose text sits in a <span> is
        # judged as the <p> (so a sentence across inline tags stays whole).
        if node.name in ("span", "strong", "em", "small", "label") and isinstance(node.parent, Tag) \
                and node.parent.name in _LEAF_TAGS and not node.parent.find(list(_BLOCK_CHILDREN)):
            continue
        if node.get_text(" ", strip=True):
            leaves.append(node)
    return leaves


def _cut_from_strings(leaf: Tag, bad: Sequence[str]) -> bool:
    """Cut each bad sentence out of the one text node that holds it, so
    the links and emphasis in the sentences that stay are kept. False when
    a sentence runs across inline tags (the caller then rewrites the
    element as plain text)."""
    for sentence in bad:
        pattern = re.compile(r"\s*" + r"\s+".join(re.escape(w) for w in sentence.split()) + r"\s*")
        holder = next(
            (n for n in leaf.descendants if isinstance(n, NavigableString) and pattern.search(str(n))), None,
        )
        if holder is None:
            return False
        holder.replace_with(NavigableString(pattern.sub(" ", str(holder), count=1)))
    return True


def check_page(
    html: str,
    features: Optional[PageFeatures] = None,
    *,
    business_name: str = "",
    item_names: Sequence[str] = (),
    soup: Optional[BeautifulSoup] = None,
    **feature_kwargs,
) -> List[Claim]:
    """Every sentence on the page that points at something the page lacks."""
    soup = soup or _soup(html)
    features = features or page_features(html, soup=soup, **feature_kwargs)
    names = _names_pattern(business_name, item_names)
    found: List[Claim] = []
    for leaf in _visible_leaves(soup):
        text = re.sub(r"\s+", " ", leaf.get_text(" ", strip=True))
        for sentence in (s for s in _SENTENCE_SPLIT.split(text) if s.strip()):
            for kind in unbacked_kinds(sentence, features, names):
                found.append(Claim(kind, sentence.strip()))
    return found


def enforce_page(
    html: str,
    *,
    business_name: str = "",
    item_names: Sequence[str] = (),
    address: str = "",
    delivery_on: bool = False,
    payment_methods: Iterable[str] = (),
    brief: str = "",
) -> Tuple[str, ClaimReport]:
    """Remove every sentence that points at something the page lacks, then
    check again. Returns (html, report); the html is untouched when there
    was nothing to remove."""
    report = ClaimReport()
    if not html:
        return html, report
    soup = _soup(html)
    features = page_features(
        html, soup=soup, address=address, delivery_on=delivery_on, payment_methods=payment_methods, brief=brief,
    )
    report.features = features.as_dict()
    names = _names_pattern(business_name, item_names)
    changed = False
    for leaf in _visible_leaves(soup):
        if leaf.parent is None:  # already removed with an ancestor
            continue
        text = re.sub(r"\s+", " ", leaf.get_text(" ", strip=True))
        sentences = [s for s in _SENTENCE_SPLIT.split(text) if s.strip()]
        bad = [s for s in sentences if unbacked_kinds(s, features, names)]
        if not bad:
            continue
        kept = [s for s in sentences if s not in bad]
        if leaf.name in _NEVER_REMOVED and not kept:
            continue  # reported below as remaining
        for s in bad:
            report.removed.append(f"{'/'.join(unbacked_kinds(s, features, names))}: {s.strip()[:120]}")
        changed = True
        if kept:
            if not _cut_from_strings(leaf, bad):
                leaf.clear()
                leaf.append(NavigableString(" ".join(kept)))
            continue
        parent = leaf.parent
        leaf.decompose()
        # A list item or wrapper left with nothing in it goes too.
        while isinstance(parent, Tag) and parent.name in ("li", "p", "span", "strong", "em", "small") \
                and not parent.get_text(strip=True) and not parent.find(["img", "svg", "iframe", "input"]):
            up = parent.parent
            parent.decompose()
            parent = up
    out = str(soup) if changed else html
    left = check_page(out, features, business_name=business_name, item_names=item_names, soup=soup if changed else None)
    report.remaining = [c.message() for c in left]
    return out, report
