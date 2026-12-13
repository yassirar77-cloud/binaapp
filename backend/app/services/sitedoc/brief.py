"""The creative brief: what the three concepts are all written from.

One brief per restaurant, shared by every concept, so the concepts differ
in design and voice but not in what they say is true. The brief is
positioning and tone only. Facts (menu, prices, phone, address, hours,
reviews) are not in it: they live in ``Content`` and no model writes them.
"""

from __future__ import annotations

from typing import Any, Dict, List

from pydantic import Field

from app.services.sitedoc.schema import Content, Model, clean_text

MAX_POINTS = 4


class CreativeBrief(Model):
    #: What this restaurant is, in one sentence of the merchant's language.
    positioning: str = Field(default="", max_length=220)
    #: Who eats here and when.
    audience: str = Field(default="", max_length=160)
    #: Three or four words for the voice ("mesra", "terus terang").
    voice: List[str] = Field(default_factory=list, max_length=4)
    #: What the restaurant itself says it is good at. Every point must be
    #: supported by the merchant's description.
    selling_points: List[str] = Field(default_factory=list, max_length=MAX_POINTS)
    #: Menu item ids the page should lead with.
    signature_item_ids: List[str] = Field(default_factory=list, max_length=6)
    source: str = "fallback"                      # fallback | model


def fallback_brief(content: Content) -> CreativeBrief:
    """A brief from the merchant's own words; used when no model answers."""
    from app.services.sitedoc.compose import pick_hero_items
    r = content.restaurant
    first = clean_text(r.description).split(".")[0].strip()
    return CreativeBrief(
        positioning=(first[:217] + "...") if len(first) > 220 else first,
        audience="",
        voice=["mesra", "terus terang"] if r.language == "ms" else ["warm", "direct"],
        selling_points=[],
        signature_item_ids=pick_hero_items(content, 4),
    )


def brief_from_model(data: Any, content: Content) -> CreativeBrief:
    """A model's brief, kept only where it is grounded. An unsupported
    selling point, an invented fact or an unknown item id is dropped; with
    nothing left this is the fallback brief."""
    from app.services.sections.copy import suspicious, unsupported_claim
    from app.services.sitedoc.compose import popularity_claim
    from app.services.sitedoc.content import spec_from_content
    base = fallback_brief(content)
    r = content.restaurant
    if not isinstance(data, dict):
        return base
    spec = spec_from_content(content)

    def ok(value: Any, limit: int) -> str:
        if not isinstance(value, str):
            return ""
        text = clean_text(value).replace("\n", " ").strip()
        if not text or len(text) > limit or suspicious(text, spec) or unsupported_claim(text, spec) or popularity_claim(text, r.description):
            return ""
        return text

    def words(value: Any, limit: int, count: int) -> List[str]:
        out = [ok(v, limit) for v in (value if isinstance(value, list) else [])]
        return [v for v in out if v][:count]

    ids = {it.id for it in content.menu}
    picked = [i for i in (data.get("signature_item_ids") or data.get("signatureItemIds") or []) if isinstance(i, str) and i in ids]
    return CreativeBrief(
        positioning=ok(data.get("positioning"), 220) or base.positioning,
        audience=ok(data.get("audience"), 160),
        voice=words(data.get("voice"), 24, 4) or base.voice,
        selling_points=words(data.get("selling_points") or data.get("sellingPoints"), 120, MAX_POINTS),
        signature_item_ids=list(dict.fromkeys(picked))[:6] or base.signature_item_ids,
        source="model",
    )


def brief_for_prompt(brief: CreativeBrief) -> Dict[str, Any]:
    return {"positioning": brief.positioning, "audience": brief.audience, "voice": brief.voice,
            "selling_points": brief.selling_points, "signature_item_ids": brief.signature_item_ids}
