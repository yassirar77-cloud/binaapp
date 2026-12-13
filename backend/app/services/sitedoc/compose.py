"""Build a ``SiteDocument`` from the restaurant's content, a direction and
(optionally) a model's concept plan.

The plan is untrusted input. Nothing in it reaches a document unchecked:

* a section type the registry does not know is dropped;
* a variant that is not approved falls back to the direction's own;
* the navigation, hero and menu variants ARE the direction, so a plan
  cannot change them;
* every string is cleaned, fitted to its field and checked against the
  merchant's description (``sections.copy.suspicious`` /
  ``unsupported_claim``): an invented price, phone number, year, rating or
  claim is replaced by the deterministic copy;
* item and asset references must name things the restaurant really has;
* colours must be hex, and only the brand roles (primary, accent, band)
  may move; contrast is repaired in ``tokens.resolve`` at render.

With no plan at all the result is still a complete, honest site: the
deterministic copy is the merchant's own sentences. That is what the test
suite and the offline design lab render.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pydantic import ValidationError

from app.services.sitedoc.content import spec_from_content
from app.services.sitedoc.schema import (
    SECTION_MODELS, SINGLETON_TYPES, Asset, Concept, Content, Integrations, MenuItem, Page, Seo, SiteDocument, Theme,
    clean_text, variants_of,
)
from app.services.sitedoc.worlds import Direction

#: These variants carry a direction's identity; a plan cannot swap them.
LOCKED_VARIANTS = ("header", "hero", "menu")
#: The palette roles a plan may set. The page, surface and ink colours are
#: the direction's: they are what keeps a concept legible and itself.
PLAN_PALETTE_ROLES = ("primary", "accent", "band")
REQUIRED_TYPES = ("header", "hero", "footer")
HEAD_TYPES = ("header", "hero")
TAIL_TYPES = ("footer", "whatsapp_fab")
TONES = ("page", "surface", "band", "accent")

#: field name → (kind, limit). Kinds decide how an over-long value is fitted.
FIELD_RULES: Dict[str, Tuple[str, int]] = {
    "eyebrow": ("label", 40), "tagline": ("label", 40), "label": ("label", 40),
    "headline": ("heading", 90), "heading": ("heading", 90),
    "subheadline": ("sentence", 220), "lead": ("sentence", 220), "pull_quote": ("sentence", 220), "note": ("sentence", 220),
    "body": ("sentence", 220), "closing_line": ("sentence", 220),
}
PARAGRAPH_LIMIT = 600
ITEM_CAPS = {"hero": 4, "featured": 6}
MAX_PARAGRAPHS = 3


#: Popularity and superlative claims. The composer's guards cover prices,
#: phone numbers, years, ratings, halal and delivery; these are the lines
#: a model reaches for when it has nothing true to say about a dish. Each
#: is allowed only when the merchant's own description uses the term.
_POPULARITY = re.compile(
    r"paling\s+(?:laku|laris|popular|sedap|terkenal|ramai|digemari)|terlaris|ter(?:baik|sedap|kenal|hebat|masyhur)\b|"
    r"best[\s-]?sell\w*|best\b|famous|favou?rite?s?|favorit|kegemaran|pilihan\s+ramai|viral|legend\w*|award\w*|anugerah|"
    r"no\.?\s*1\b|nombor\s+satu|number\s+one|selalu\s+(?:order|pesan|habis)|sold\s+out|laris|rahsia|secret|resipi\s+(?:turun|asli)|"
    r"turun[\s-]temurun|generasi|sejak\s+dulu|authentic|asli\b|original\b|premium|world[\s-]class|bertaraf",
    re.IGNORECASE,
)


def popularity_claim(text: str, description: str) -> Optional[str]:
    """The first popularity or superlative term in ``text`` that the
    merchant's description does not itself use, else None."""
    source = (description or "").lower()
    for match in _POPULARITY.finditer(text or ""):
        term = re.sub(r"\s+", " ", match.group(0).lower())
        if term not in re.sub(r"\s+", " ", source):
            return term
    return None


@dataclass
class BuildReport:
    """What happened to the plan on its way into a document."""
    source: str = "fallback"                      # fallback | plan
    dropped_sections: List[str] = field(default_factory=list)
    repaired: List[str] = field(default_factory=list)
    rejected_copy: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {"source": self.source, "dropped_sections": self.dropped_sections, "repaired": self.repaired,
                "rejected_copy": self.rejected_copy}


# ---------------------------------------------------------------------------
# Deterministic copy and picks
# ---------------------------------------------------------------------------

def _feature_worthy(it: MenuItem) -> bool:
    return bool(it.signature or it.description or it.asset_id)


def pick_hero_items(content: Content, limit: int = 4) -> List[str]:
    """Signature dishes first, then one from each category in menu order."""
    picked: List[MenuItem] = [it for it in content.menu if it.signature][:limit]
    seen_cats = {it.category for it in picked}
    for it in content.menu:
        if len(picked) >= limit:
            break
        if it not in picked and it.category not in seen_cats:
            picked.append(it)
            seen_cats.add(it.category)
    for it in content.menu:
        if len(picked) >= limit:
            break
        if it not in picked:
            picked.append(it)
    return [it.id for it in picked]


def pick_featured_items(content: Content, exclude: Sequence[str], limit: int) -> List[str]:
    """Dishes worth a second look: a signature, a description or a photo.
    Fewer than three is no section; the menu already lists everything."""
    pool = [it for it in content.menu if _feature_worthy(it) and it.id not in exclude]
    return [it.id for it in pool[:limit]] if len(pool) >= 3 else []


def _pull_quote(content: Content) -> str:
    """A short sentence of the merchant's own, for the story's opening."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", content.restaurant.description):
        s = sentence.strip()
        if 24 <= len(s) <= 130 and not re.search(r"RM\s?\d|\bcaj\b|\d{5}|\+?6?01\d", s, re.IGNORECASE):
            return s
    return ""


def fallback_props(content: Content, assets: Sequence[Asset], direction: Direction,
                   lead_item_ids: Sequence[str] = ()) -> Dict[str, Dict[str, Any]]:
    """Props for every section type, written from the merchant's own
    words. A plan's props are laid over these field by field."""
    from app.services.sections.copy import fallback_copy
    copy = fallback_copy(spec_from_content(content))
    hero_asset = next((a.id for a in assets if a.kind == "hero"), None)
    interior = next((a.id for a in assets if a.kind in ("interior",)), None)
    known = {it.id for it in content.menu}
    hero_items = [i for i in dict.fromkeys(lead_item_ids) if i in known][:4] or pick_hero_items(content)
    limit = {"tiles": 3, "ledger": 4, "rail": 6}
    featured_variant = dict(direction.kit).get("featured", "tiles")
    return {
        "header": {"tagline": "", "show_order_button": True},
        "hero": {"eyebrow": copy.kicker, "headline": copy.headline, "subheadline": copy.subheadline, "asset_id": hero_asset,
                 "item_ids": hero_items},
        "featured": {"heading": "", "lead": "", "item_ids": pick_featured_items(content, hero_items, limit.get(featured_variant, 3))},
        "menu": {"heading": "", "lead": copy.menu_lead if content.restaurant.wa_digits else "", "show_descriptions": True},
        "promo": {"label": ""},
        "story": {"heading": copy.about_title, "paragraphs": list(copy.about_paragraphs)[:MAX_PARAGRAPHS], "pull_quote": _pull_quote(content),
                  "asset_id": interior},
        "gallery": {"heading": "", "asset_ids": list(content.gallery)[:8]},
        "reviews": {"heading": ""}, "hours": {"heading": ""}, "location": {"heading": "", "note": ""},
        "delivery": {"heading": ""}, "faq": {"heading": ""}, "cta": {"heading": "", "body": ""},
        "footer": {"closing_line": copy.tagline}, "whatsapp_fab": {"label": ""},
    }


# ---------------------------------------------------------------------------
# Guarding a plan
# ---------------------------------------------------------------------------

def guard_text(value: Any, field_name: str, spec, report: BuildReport, where: str) -> Optional[str]:
    """A plan's string, made safe for ``field_name`` - or None when it must
    not be shown (invented fact, unsupported claim, placeholder, too long
    for a heading)."""
    from app.services.sections.copy import fit_label, fit_sentence, suspicious, unsupported_claim
    if not isinstance(value, str):
        return None
    text = clean_text(value).replace("\n", " ").strip().strip("\"“”")
    if not text:
        return None
    kind, limit = FIELD_RULES.get(field_name, ("sentence", 220))
    why = suspicious(text, spec) or unsupported_claim(text, spec) or popularity_claim(text, spec.description or "")
    if why:
        report.rejected_copy.append(f"{where}.{field_name}: {why}")
        return None
    if kind == "label":
        text = fit_label(text, limit)
    elif kind == "heading":
        if len(text) > limit:
            report.rejected_copy.append(f"{where}.{field_name}: longer than {limit} characters")
            return None
    else:
        text = fit_sentence(text, limit).rstrip("…").strip()
    return text or None


def guard_paragraphs(value: Any, spec, report: BuildReport, where: str) -> List[str]:
    from app.services.sections.copy import drop_unsupported_sentences, fit_sentence, suspicious
    out: List[str] = []
    for raw in (value if isinstance(value, list) else [value]):
        if not isinstance(raw, str):
            continue
        text = clean_text(raw).replace("\n", " ").strip()
        if not text:
            continue
        why = suspicious(text, spec)
        if why:
            report.rejected_copy.append(f"{where}.paragraphs: {why}")
            continue
        kept, dropped = drop_unsupported_sentences(text, spec)
        for label in dropped:
            report.rejected_copy.append(f"{where}.paragraphs: {label}")
        sentences = []
        for sentence in re.split(r"(?<=[.!?])\s+", kept):
            claim = popularity_claim(sentence, spec.description or "")
            if claim:
                report.rejected_copy.append(f"{where}.paragraphs: {claim}")
            else:
                sentences.append(sentence)
        kept = " ".join(sentences)
        kept = fit_sentence(kept, PARAGRAPH_LIMIT).rstrip("…").strip()
        if kept:
            out.append(kept)
        if len(out) >= MAX_PARAGRAPHS:
            break
    return out


def _merge_props(section_type: str, base: Dict[str, Any], plan_props: Any, *, content: Content, asset_ids: set, spec,
                 report: BuildReport) -> Dict[str, Any]:
    props = dict(base)
    if not isinstance(plan_props, dict):
        return props
    fields = SECTION_MODELS[section_type].model_fields["props"].annotation.model_fields
    item_ids = {it.id for it in content.menu}
    for raw_key, value in plan_props.items():
        key = _snake(str(raw_key))
        if key not in fields:
            report.repaired.append(f"{section_type}: unknown prop {raw_key!r} ignored")
            continue
        if key == "item_ids":
            cap = ITEM_CAPS.get(section_type, 6)
            picked = [i for i in (value if isinstance(value, list) else []) if isinstance(i, str) and i in item_ids]
            picked = list(dict.fromkeys(picked))[:cap]
            if picked:
                props[key] = picked
            elif value:
                report.repaired.append(f"{section_type}: item references not on the menu ignored")
        elif key == "asset_ids":
            picked = [i for i in (value if isinstance(value, list) else []) if isinstance(i, str) and i in asset_ids]
            if picked:
                props[key] = list(dict.fromkeys(picked))[:8]
        elif key == "asset_id":
            if isinstance(value, str) and value in asset_ids:
                props[key] = value
        elif key == "paragraphs":
            paragraphs = guard_paragraphs(value, spec, report, section_type)
            if paragraphs:
                props[key] = paragraphs
        elif isinstance(base.get(key), bool) or key.startswith("show_"):
            if isinstance(value, bool):
                props[key] = value
        else:
            text = guard_text(value, key, spec, report, section_type)
            if text:
                props[key] = text
    return props


def _snake(key: str) -> str:
    out = []
    for ch in key:
        if ch.isupper():
            out.append("_")
            out.append(ch.lower())
        else:
            out.append(ch)
    return "".join(out).lstrip("_")


def apply_plan_theme(theme_data: Dict[str, Any], plan_theme: Any, report: BuildReport) -> Dict[str, Any]:
    """Lay a plan's brand colours over the direction's theme. Anything that
    is not a hex colour in an allowed role is ignored."""
    from app.services.theme_patcher import normalize_hex
    data = {**theme_data, "palette": dict(theme_data["palette"])}
    palette = (plan_theme or {}).get("palette") if isinstance(plan_theme, dict) else None
    if isinstance(palette, dict):
        for role, value in palette.items():
            role = _snake(str(role))
            colour = normalize_hex(str(value)) if isinstance(value, str) else None
            if role in PLAN_PALETTE_ROLES and colour:
                data["palette"][role] = colour
            else:
                report.repaired.append(f"theme: palette.{role} ignored")
    return data


# ---------------------------------------------------------------------------
# The builder
# ---------------------------------------------------------------------------

def _kit_sequence(direction: Direction, plan_sections: Any, report: BuildReport) -> List[Dict[str, Any]]:
    """The section list to build: the plan's (cleaned) when it gave one,
    with anything the kit has and the plan forgot added in kit order."""
    kit = list(direction.kit)
    kit_variant = dict(kit)
    out: List[Dict[str, Any]] = []
    seen: Dict[str, int] = {}
    for entry in (plan_sections if isinstance(plan_sections, list) else []):
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("type") or "")
        if kind not in SECTION_MODELS:
            report.dropped_sections.append(f"{kind or '?'}: not an approved section")
            continue
        if kind in SINGLETON_TYPES and seen.get(kind):
            report.dropped_sections.append(f"{kind}: more than one")
            continue
        if seen.get(kind, 0) >= 2:
            report.dropped_sections.append(f"{kind}: more than two")
            continue
        seen[kind] = seen.get(kind, 0) + 1
        variant = str(entry.get("variant") or "")
        approved = variants_of(kind)
        if kind in LOCKED_VARIANTS or variant not in approved:
            if variant and variant != kit_variant.get(kind) and variant in approved:
                report.repaired.append(f"{kind}: variant {variant!r} belongs to another direction")
            elif variant and variant not in approved:
                report.repaired.append(f"{kind}: variant {variant!r} is not approved")
            variant = kit_variant.get(kind, approved[0])
        tone = entry.get("tone") if entry.get("tone") in TONES else None
        out.append({"type": kind, "variant": variant, "props": entry.get("props"), "tone": tone, "hidden": entry.get("hidden") is True})
    present = {s["type"] for s in out}
    for kind, variant in kit:
        if kind not in present:
            # Put a forgotten kit section where the kit has it: after the
            # nearest earlier kit section that is present.
            earlier = [k for k, _v in kit[: kit.index((kind, variant))] if k in {s["type"] for s in out}]
            at = max((i for i, s in enumerate(out) if s["type"] in earlier), default=-1) + 1
            out.insert(at, {"type": kind, "variant": variant, "props": None, "tone": None, "hidden": False})
    head = [s for kind in HEAD_TYPES for s in out if s["type"] == kind]
    tail = [s for kind in TAIL_TYPES for s in out if s["type"] == kind]
    middle = [s for s in out if s["type"] not in HEAD_TYPES + TAIL_TYPES]
    return head + middle + tail


def build_document(
    content: Content,
    assets: Sequence[Asset],
    integrations: Integrations,
    direction: Direction,
    plan: Optional[Dict[str, Any]] = None,
    *,
    restaurant_id: Optional[str] = None,
    lead_item_ids: Sequence[str] = (),
) -> Tuple[SiteDocument, BuildReport]:
    """A valid document for ``direction``. Never raises on a bad plan: what
    cannot be used is left out and noted in the report."""
    report = BuildReport(source="plan" if isinstance(plan, dict) and plan else "fallback")
    plan = plan if isinstance(plan, dict) else {}
    spec = spec_from_content(content)
    lang = content.restaurant.language
    asset_ids = {a.id for a in assets}
    base_props = fallback_props(content, assets, direction, lead_item_ids)

    theme = Theme.model_validate(apply_plan_theme(direction.theme, plan.get("theme"), report))

    sections = []
    counts: Dict[str, int] = {}
    hero_shown: set = set()
    for entry in _kit_sequence(direction, plan.get("sections"), report):
        kind = entry["type"]
        counts[kind] = counts.get(kind, 0) + 1
        section_id = kind.replace("_", "-") if counts[kind] == 1 else f"{kind.replace('_', '-')}-{counts[kind]}"
        props = _merge_props(kind, base_props[kind], entry["props"], content=content, asset_ids=asset_ids, spec=spec, report=report)
        if kind == "featured" and hero_shown:
            # A dish the hero already shows is not shown again right below.
            rest = [i for i in props.get("item_ids", []) if i not in hero_shown]
            if len(rest) != len(props.get("item_ids", [])):
                report.repaired.append("featured: dishes already in the hero removed")
            props["item_ids"] = rest if len(rest) >= 3 else []
        tone = entry["tone"] or direction.tones.get(kind)
        data = {"id": section_id, "type": kind, "variant": entry["variant"], "props": props,
                "style": {"tone": tone} if tone else {}, "hidden": entry["hidden"]}
        try:
            section = SECTION_MODELS[kind].model_validate(data)
        except ValidationError as err:
            report.repaired.append(f"{kind}: props invalid ({err.error_count()} error(s)); deterministic copy used")
            data["props"] = base_props[kind]
            section = SECTION_MODELS[kind].model_validate(data)
        sections.append(section)
        if kind == "hero" and section.variant in ("signboard", "counter"):
            hero_shown = set(section.props.item_ids)

    concept_plan = plan.get("concept") if isinstance(plan.get("concept"), dict) else {}
    name = guard_text(concept_plan.get("name"), "label", spec, report, "concept") or direction.name
    rationale = guard_text(concept_plan.get("rationale"), "subheadline", spec, report, "concept") or direction.rationale[lang]
    hero_props = next((s.props for s in sections if s.type == "hero"), None)
    seo = _seo(content, hero_props)

    doc = SiteDocument(
        restaurant_id=restaurant_id, concept=Concept(key=direction.key, name=name[:40], rationale=rationale[:280]), theme=theme,
        content=content, pages=[Page(id="home", path="/", title=content.restaurant.name[:120], sections=sections)], seo=seo,
        assets=list(assets), integrations=integrations,
    )
    return prune_empty_sections(doc, report), report


def _seo(content: Content, hero_props) -> Seo:
    from app.services.seo_metadata import meta_description
    r = content.restaurant
    title = f"{r.name} | {r.area}" if r.area and len(r.name) + len(r.area) + 3 <= 70 else r.name[:70]
    source = (hero_props.subheadline if hero_props is not None else "") or r.description
    return Seo(title=title, description=meta_description(source)[:170])


def prune_empty_sections(doc: SiteDocument, report: Optional[BuildReport] = None) -> SiteDocument:
    """Drop sections the restaurant gave nothing for (no reviews, no
    address, no promotion...). The renderer would show nothing for them;
    leaving them out keeps the document honest about what the page has."""
    from app.services.sitedoc.render import _context, _has_material
    page = doc.home
    ctx = _context(doc, page, "preview")
    kept = []
    for section in page.sections:
        if section.type in REQUIRED_TYPES or _has_material(ctx, section):
            kept.append(section)
        elif report is not None:
            report.dropped_sections.append(f"{section.type}: nothing to show")
    if len(kept) == len(page.sections):
        return doc
    pages = [page.model_copy(update={"sections": kept})] + list(doc.pages[1:])
    return doc.model_copy(update={"pages": pages})
