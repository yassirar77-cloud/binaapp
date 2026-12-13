"""Restaurant description in, three validated concepts out.

    intake ─► content (facts, app-controlled)
           ─► creative brief (one model call, grounded or dropped)
           ─► three concept plans, one per direction, in parallel
           ─► each plan repaired into a valid SiteDocument
           ─► deterministic checks; a concept that fails them is rebuilt
              from the deterministic plan (one bounded repair, no loop)

The stages reported through ``on_stage`` are the real ones, in the order
they run. Nothing here reports a percentage.

A model never returns HTML, CSS or script, and never a fact: it picks
sections and approved variants, writes copy, and may tune three brand
colours. If every model call fails the result is still three honest,
complete concepts written from the merchant's own sentences.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Union

from loguru import logger

from app.services.sitedoc.ai import AIError, TextProvider
from app.services.sitedoc.brief import CreativeBrief, brief_for_prompt, brief_from_model, fallback_brief
from app.services.sitedoc.checks import CheckReport, check_document
from app.services.sitedoc.compose import LOCKED_VARIANTS, TONES, BuildReport, build_document
from app.services.sitedoc.content import SiteIntake, build_content, verified_menu_items
from app.services.sitedoc.schema import SECTION_MODELS, Asset, Content, Integrations, SiteDocument, variants_of
from app.services.sitedoc.worlds import DEFAULT_WORLD, Direction, directions

#: Stage keys, in order. The UI maps them to its own wording.
STAGES = ("reading", "brief", "concepts", "checking")

StageCallback = Callable[[str, Dict[str, Any]], Union[None, Awaitable[None]]]


@dataclass
class ConceptResult:
    direction: Direction
    document: SiteDocument
    build: BuildReport
    checks: CheckReport
    source: str = "fallback"            # model | fallback
    error: str = ""                     # why the model's plan was not used

    def summary(self) -> Dict[str, Any]:
        doc = self.document
        return {
            "key": self.direction.key, "name": doc.concept.name, "rationale": doc.concept.rationale,
            "direction": self.direction.name, "source": self.source, "error": self.error,
            "checks": self.checks.as_dict(), "build": self.build.as_dict(),
            "sections": [{"type": s.type, "variant": s.variant} for s in doc.home.sections],
        }


@dataclass
class GenerationResult:
    content: Content
    assets: List[Asset]
    integrations: Integrations
    brief: CreativeBrief
    concepts: List[ConceptResult]
    usage: List[Dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

_RULES = """Rules you must follow:
- Return ONE JSON object and nothing else. No markdown, no HTML, no CSS, no code.
- Write in {language}. Sound like a real Malaysian restaurant: short, warm, specific. Match the register of the owner's description (casual Bahasa Malaysia or Manglish is fine when the owner writes that way).
- You do not write facts. Never write a price, a phone number, an address, opening hours, a year, a rating, a review, an award, a certification (halal included), "No. 1", "best", "famous" or any number that is not in the owner's description. The application adds every fact itself from the owner's data.
- Never invent a dish, an ingredient, a promotion or a delivery promise.
- Never say a dish is popular, best-selling, a favourite, famous, secret-recipe, authentic or "what everyone orders", and never claim history or heritage, unless the owner's description says so in those words.
- No emoji. No exclamation marks in headlines. No placeholder text."""

BRIEF_SYSTEM = (
    "You are a brand strategist for small Malaysian restaurants. From the owner's description, write a short creative brief "
    "that three different designers will work from.\n" + _RULES + """
Return: {{"positioning": "one sentence: what this place is, in the owner's terms", "audience": "who eats here and when",
"voice": ["3 or 4 single words for the tone of voice"], "selling_points": ["up to 4 short points the owner actually states"],
"signature_item_ids": ["up to 4 ids from the menu that the page should lead with"]}}"""
)

CONCEPT_SYSTEM = (
    "You are an art director and copywriter designing one website concept for a Malaysian restaurant. "
    "You are given the restaurant's facts, a creative brief and the design direction you must work in. "
    "You choose which sections the page has and in what order, pick approved variants, and write the copy.\n" + _RULES + """
- headline: at most 60 characters, a real line about the food or the place - not just the restaurant's name.
- subheadline: one sentence, at most 160 characters.
- Use only section types and variants from "sections_allowed". The header, hero and menu variants are fixed by the direction.
- Leave out a section when the restaurant gave nothing for it (the "available" map says what exists).
- Only reference item ids and asset ids that are listed.
- You may tune the brand colours (primary, accent, band) as #RRGGBB to suit this restaurant, or omit "theme" to keep the direction's own.

Return: {{"concept": {{"name": "2 to 4 words naming this concept", "rationale": "one sentence: why this design suits this restaurant"}},
"theme": {{"palette": {{"primary": "#RRGGBB", "accent": "#RRGGBB", "band": "#RRGGBB"}}}},
"sections": [{{"type": "...", "variant": "...", "tone": "page|surface|band|accent", "props": {{...}}}}]}}"""
)

MENU_SYSTEM = (
    "You extract a restaurant's menu from the owner's own description. Return ONE JSON object: "
    '{"items": [{"name": "...", "price": "9.50", "category": "..."}]}. '
    "Only list dishes or drinks that are named in the text with a price right beside them. Copy names as written. "
    "Do not add, guess or translate anything. If none are named with a price, return {\"items\": []}."
)


def _language_name(code: str) -> str:
    return "Bahasa Malaysia" if code == "ms" else "English"


def facts_for_prompt(content: Content, assets: Sequence[Asset]) -> Dict[str, Any]:
    r = content.restaurant
    return {
        "name": r.name, "cuisine": r.cuisine, "area": r.area, "description": r.description,
        "open_24h": r.is_24h, "takes_whatsapp_orders": bool(r.wa_digits),
        "menu": [{"id": it.id, "name": it.name, "category": it.category, "signature": it.signature,
                  "has_photo": bool(it.asset_id), "description": it.description} for it in content.menu[:60]],
        "assets": [{"id": a.id, "kind": a.kind} for a in assets[:20]],
        "available": {
            "menu": bool(content.menu), "reviews": len(content.reviews), "faqs": len(content.faqs), "promo": content.promo is not None,
            "address": bool(r.address), "hours": bool(r.hours or r.is_24h), "gallery": len(content.gallery),
            "delivery_notice": any(n.kind == "delivery" for n in content.notices),
        },
    }


def sections_allowed(direction: Direction) -> List[Dict[str, Any]]:
    kit = dict(direction.kit)
    out = []
    for kind, model in SECTION_MODELS.items():
        props = model.model_fields["props"].annotation.model_fields
        variants = [kit[kind]] if kind in LOCKED_VARIANTS and kind in kit else list(variants_of(kind))
        out.append({"type": kind, "variants": variants, "suggested": kit.get(kind), "props": sorted(props)})
    return out


def concept_prompt(content: Content, assets: Sequence[Asset], brief: CreativeBrief, direction: Direction) -> str:
    lang = content.restaurant.language
    return json.dumps({
        "restaurant": facts_for_prompt(content, assets),
        "brief": brief_for_prompt(brief),
        "direction": {
            "name": direction.name, "stance": direction.angle[lang], "why": direction.rationale[lang],
            "typography": direction.theme["typography"], "palette": direction.theme["palette"],
            "suggested_order": [kind for kind, _v in direction.kit],
        },
        "sections_allowed": sections_allowed(direction),
        "tones": list(TONES),
    }, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

async def _emit(on_stage: Optional[StageCallback], stage: str, **detail: Any) -> None:
    if on_stage is None:
        return
    try:
        result = on_stage(stage, detail)
        if asyncio.iscoroutine(result):
            await result
    except Exception as err:                      # progress must never fail a generation
        logger.warning(f"sitedoc stage callback failed at {stage}: {err}")


async def _read_content(intake: SiteIntake, provider: Optional[TextProvider], usage: List[Dict[str, Any]]):
    """Facts first. When the owner typed no menu and the description has
    no dish the app can read on its own, a model may point at the dishes -
    but each one is kept only if the text really names it with that price."""
    content, assets, integrations = build_content(intake)
    if content.menu or provider is None or "RM" not in intake.description.upper():
        return content, assets, integrations
    try:
        result = await provider.complete_json(system=MENU_SYSTEM, user=intake.description, purpose="menu", max_tokens=1500, temperature=0.0)
        usage.append(result.usage.as_dict())
        items = verified_menu_items(result.data.get("items") or [], intake.description)
        if items:
            return build_content(intake, extra_items=items)
    except AIError as err:
        usage.append({"purpose": "menu", "error": err.code})
    return content, assets, integrations


async def _concept(content: Content, assets: Sequence[Asset], integrations: Integrations, brief: CreativeBrief, direction: Direction,
                   provider: Optional[TextProvider], usage: List[Dict[str, Any]], restaurant_id: Optional[str]) -> ConceptResult:
    plan: Optional[Dict[str, Any]] = None
    error = ""
    lead = brief.signature_item_ids
    if provider is not None:
        try:
            result = await provider.complete_json(
                system=CONCEPT_SYSTEM.format(language=_language_name(content.restaurant.language)),
                user=concept_prompt(content, assets, brief, direction), purpose=f"concept:{direction.key}", max_tokens=2600, temperature=0.8,
            )
            usage.append(result.usage.as_dict())
            plan = result.data
        except AIError as err:
            error = err.code
            usage.append({"purpose": f"concept:{direction.key}", "error": err.code})
    if plan:
        # The brief's lead dishes open the page unless the plan chose its own.
        document, build = build_document(content, assets, integrations, direction, plan, restaurant_id=restaurant_id, lead_item_ids=lead)
        checks = check_document(document)
        if checks.passed:
            return ConceptResult(direction, document, build, checks, source="model")
        error = "checks_failed:" + ",".join(sorted({i.code for i in checks.errors}))
        logger.warning(f"sitedoc concept {direction.key} failed checks ({error}); using the deterministic plan")
    document, build = build_document(content, assets, integrations, direction, None, restaurant_id=restaurant_id, lead_item_ids=lead)
    return ConceptResult(direction, document, build, check_document(document), source="fallback", error=error)


async def generate_concepts(
    intake: SiteIntake,
    provider: Optional[TextProvider] = None,
    *,
    world: str = DEFAULT_WORLD,
    on_stage: Optional[StageCallback] = None,
    restaurant_id: Optional[str] = None,
) -> GenerationResult:
    """Three concepts for one restaurant. Raises ``IntakeError`` when the
    description cannot be made into a restaurant at all; never raises for
    a model failure."""
    usage: List[Dict[str, Any]] = []
    await _emit(on_stage, "reading")
    content, assets, integrations = await _read_content(intake, provider, usage)

    await _emit(on_stage, "brief", restaurant=content.restaurant.name, menu_items=len(content.menu))
    brief = fallback_brief(content)
    if provider is not None:
        try:
            result = await provider.complete_json(
                system=BRIEF_SYSTEM.format(language=_language_name(content.restaurant.language)),
                user=json.dumps(facts_for_prompt(content, assets), ensure_ascii=False), purpose="brief", max_tokens=900, temperature=0.4,
            )
            usage.append(result.usage.as_dict())
            brief = brief_from_model(result.data, content)
        except AIError as err:
            usage.append({"purpose": "brief", "error": err.code})

    chosen_directions = directions(world)
    await _emit(on_stage, "concepts", concepts=[d.name for d in chosen_directions])
    concepts = await asyncio.gather(*[
        _concept(content, assets, integrations, brief, d, provider, usage, restaurant_id) for d in chosen_directions
    ])
    await _emit(on_stage, "checking", concepts=[{"key": c.direction.key, "passed": c.checks.passed, "source": c.source} for c in concepts])
    return GenerationResult(content, assets, integrations, brief, list(concepts), usage)
