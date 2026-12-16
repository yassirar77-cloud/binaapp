"""Publish a generated draft from My Projects ("Terbitkan ke subdomain"):
to an address of its own, or OVER one of the merchant's live sites.

A generation leaves a ``pending_payment`` draft row (``draft-<id>``). The
create page can publish only the page it is holding in memory; a draft made
in another session (agp: generated, reviewed, approved) had no way to go
live. My Projects now offers "Terbitkan ke subdomain" on a draft card: pick
which of your live subdomains to replace, confirm, and the live page is
swapped.

``/api/publish`` alone would do the wrong thing with a draft's HTML: the
page embeds the DRAFT's id (data-website-id, widget script tags), which the
publish step treats as "promote this draft" — a second row on the subdomain,
a quota charge, and chat/delivery widgets pointing at the draft. So the
replace mode resolves the request server-side:

- both rows must belong to the caller; the draft must be a draft, the
  target a published site with a subdomain;
- the HTML comes from the draft row, with every occurrence of the draft id
  rewritten to the live site's id;
- description, business fields, address and the menu come from the draft
  row (the menu from its persisted ``menu_items``);
- a hero video background on the live page is carried onto the draft
  (agp: the swap dropped the clip the merchant had put on the old page —
  the video lives in the page HTML, and a generated draft has none), but
  only when the draft is the SAME business as the live page: a clip made
  for one shop does not belong on the page of a different one, and neither
  does that shop's address;
- the publish then runs as a republish of the live row (same id, same
  subdomain, no promotion, no quota charge).

Returns the body fields to merge, or an (HTTP status, error payload) pair.

The other mode gives the draft an address of its OWN
(``resolve_own_subdomain_request``). Replacing was the only thing the
dialog could do, so a draft for a new business (built from Claude, say) could
go live only by taking over an unrelated shop's page — and the dialog
pre-picked whichever live site came first. There the draft row itself is
promoted: same id, the address the merchant typed, and the publish counts it
as a new website (plan limit checked, usage incremented).
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from loguru import logger

DRAFT_STATUSES = ("pending_payment", "draft", "generated")

_DRAFT_COLUMNS = (
    "id, user_id, status, subdomain, html_content, business_name, name, description, "
    "business_type, location_address, hero_image_prompt"
)
_TARGET_COLUMNS = "id, user_id, status, subdomain, business_name, name, html_content"


def _one(supabase, table: str, columns: str, row_id: str) -> Optional[Dict[str, Any]]:
    res = supabase.table(table).select(columns).eq("id", row_id).limit(1).execute()
    return (res.data or [None])[0]


def carry_hero_video(live_html: str, draft_html: str) -> str:
    """The draft with the live page's hero video on it, with the same clip
    and look. Unchanged when the live page has none, the draft already has
    one, or the draft has no hero to put it on."""
    try:
        from app.services.hero_video_patcher import apply_hero_video, build_settings, detect_hero_video

        current = detect_hero_video(live_html)
        if not current or detect_hero_video(draft_html):
            return draft_html
        result = apply_hero_video(draft_html, build_settings(**current))
        if result.changed:
            logger.info(f"🎬 Hero video carried onto the draft: {current['video_url'][:80]}")
            return result.html
        logger.warning("🎬 Live page has a hero video but the draft has no hero to put it on")
    except Exception as err:  # never block the publish over the clip
        logger.warning(f"🎬 Hero video not carried onto the draft: {err}")
    return draft_html


def resolve_replace_request(
    supabase, user_id: str, draft_id: str, target_id: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[int, Dict[str, Any]]]]:
    """(body fields, None) on success; (None, (status, payload)) on refusal."""
    def _err(status: int, code: str, message: str):
        return None, (status, {"success": False, "error": code, "message": message})

    if not draft_id or not target_id:
        return _err(400, "replace_missing_ids", "draft_id dan replace_website_id diperlukan.")
    if draft_id == target_id:
        return _err(400, "replace_same_row", "Draf dan laman langsung adalah baris yang sama.")
    draft = _one(supabase, "websites", _DRAFT_COLUMNS, draft_id)
    target = _one(supabase, "websites", _TARGET_COLUMNS, target_id)
    if not draft or not target:
        return _err(404, "replace_not_found", "Draf atau laman langsung tidak dijumpai.")
    if draft.get("user_id") != user_id or target.get("user_id") != user_id:
        return _err(403, "replace_not_owner", "Draf dan laman langsung mesti milik akaun anda.")
    if str(draft.get("status") or "") not in DRAFT_STATUSES:
        return _err(409, "replace_not_a_draft", "Hanya draf boleh diterbitkan ke subdomain.")
    subdomain = str(target.get("subdomain") or "").strip().lower()
    if target.get("status") != "published" or not subdomain or subdomain.startswith("draft-"):
        return _err(409, "replace_target_not_live", "Subdomain yang dipilih belum diterbitkan.")
    html = str(draft.get("html_content") or "")
    if len(html) < 500:
        return _err(409, "replace_draft_empty", "Draf ini tiada kandungan untuk diterbitkan.")

    # The page embeds the draft's id (data-website-id, widget tags): point it
    # at the live site so the publish is a republish, not a draft promotion.
    html = html.replace(draft_id, target_id)

    name = str(draft.get("business_name") or draft.get("name") or target.get("business_name") or "").strip()
    # The same business with a new page keeps its clip. A different business
    # taking the subdomain starts clean: the old shop's clip, address and
    # other details are not carried, and the publish clears them on the row.
    from app.services.publish_guard import occupant_name, replaces_other_site
    other_site = replaces_other_site(target, name)
    if other_site:
        logger.info(
            f"🔁 Draft {draft_id[:8]} is a different business from the live page "
            f"({occupant_name(target)!r}): its hero video and details are not carried"
        )
    else:
        html = carry_hero_video(str(target.get("html_content") or ""), html)

    menu_items = []
    try:
        from app.services.menu_persistence import load_menu_items
        menu_items = load_menu_items(supabase, draft_id) or []
    except Exception as err:  # the page still has its menu; only the rows are missing
        logger.warning(f"🔁 Draft {draft_id[:8]} menu rows not loaded: {err}")

    fields: Dict[str, Any] = {
        "html_content": html,
        "subdomain": subdomain,
        "website_id": target_id,
        "project_name": name or subdomain,
        "business_name": name,
        "description": draft.get("description") or None,
        "business_type": draft.get("business_type") or None,
        "hero_image_prompt": draft.get("hero_image_prompt") or None,
        "menu_items": menu_items,
        # The merchant picked this subdomain and confirmed the swap.
        "replace_existing": True,
        # Read by the publish: clear what described the previous business.
        "replaces_other_site": other_site,
    }
    if draft.get("location_address"):
        fields["address"] = draft["location_address"]
    elif other_site:
        fields["address"] = ""
    logger.info(
        f"🔁 Draft {draft_id[:8]} will replace the live page on {subdomain} (row {target_id[:8]}); "
        f"{len(menu_items)} menu item(s) carried over"
    )
    return fields, None


def clean_subdomain(raw: Any) -> str:
    """Lowercase letters, digits and hyphens; no hyphen at either end."""
    return re.sub(r"[^a-z0-9-]", "", str(raw or "").lower().strip()).strip("-")[:63].strip("-")


def subdomain_unusable(subdomain: str) -> bool:
    """A name no site can be served from: a platform host (www, api, ...) or
    the ``draft-<id>`` placeholder unpublished rows carry."""
    from app.middleware.subdomain import RESERVED_SUBDOMAINS

    return subdomain in RESERVED_SUBDOMAINS or subdomain.startswith("draft-")


def resolve_own_subdomain_request(
    supabase, user_id: str, draft_id: str, subdomain: Any,
) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[int, Dict[str, Any]]]]:
    """The draft published to an address of its own.

    (body fields, None) on success; (None, (status, payload)) on refusal.
    The page keeps the draft's id, so widgets already point at the right row.
    """
    def _err(status: int, code: str, message: str, **extra):
        return None, (status, {"success": False, "error": code, "message": message, **extra})

    if not draft_id:
        return _err(400, "publish_missing_draft", "draft_id diperlukan.")
    clean = clean_subdomain(subdomain)
    if len(clean) < 2:
        return _err(
            400, "invalid_subdomain",
            "Subdomain mesti sekurang-kurangnya 2 aksara: huruf kecil, nombor atau tanda sempang.",
        )
    if subdomain_unusable(clean):
        return _err(409, "subdomain_taken", f"Subdomain '{clean}' tidak boleh digunakan. Sila pilih nama lain.",
                    subdomain=clean)
    draft = _one(supabase, "websites", _DRAFT_COLUMNS, draft_id)
    if not draft:
        return _err(404, "publish_draft_not_found", "Draf tidak dijumpai.")
    if draft.get("user_id") != user_id:
        return _err(403, "publish_not_owner", "Draf ini bukan milik akaun anda.")
    if str(draft.get("status") or "") not in DRAFT_STATUSES:
        return _err(409, "publish_not_a_draft", "Hanya draf boleh diterbitkan ke subdomain.")
    html = str(draft.get("html_content") or "")
    if len(html) < 500:
        return _err(409, "publish_draft_empty", "Draf ini tiada kandungan untuk diterbitkan.")

    taken = (
        supabase.table("websites").select("id, user_id, business_name, name, status")
        .eq("subdomain", clean).limit(1).execute()
    )
    occupant = (taken.data or [None])[0]
    if occupant and occupant.get("id") != draft_id:
        if occupant.get("user_id") == user_id:
            from app.services.publish_guard import occupant_name
            return _err(
                409, "subdomain_in_use",
                f"Subdomain '{clean}' sudah digunakan oleh laman anda '{occupant_name(occupant) or clean}'. "
                "Pilih nama lain, atau pilih \"Ganti laman langsung\" untuk menggantikannya.",
                subdomain=clean, existing_business_name=occupant_name(occupant),
                existing_website_id=occupant.get("id"),
            )
        return _err(409, "subdomain_taken", f"Subdomain '{clean}' sudah digunakan. Sila pilih nama lain.",
                    subdomain=clean)

    name = str(draft.get("business_name") or draft.get("name") or "").strip()
    menu_items = []
    try:
        from app.services.menu_persistence import load_menu_items
        menu_items = load_menu_items(supabase, draft_id) or []
    except Exception as err:  # the page still has its menu; only the rows are missing
        logger.warning(f"🆕 Draft {draft_id[:8]} menu rows not loaded: {err}")

    fields: Dict[str, Any] = {
        "html_content": html,
        "subdomain": clean,
        "website_id": draft_id,
        "project_name": name or clean,
        "business_name": name,
        "description": draft.get("description") or None,
        "business_type": draft.get("business_type") or None,
        "hero_image_prompt": draft.get("hero_image_prompt") or None,
        "menu_items": menu_items,
    }
    if draft.get("location_address"):
        fields["address"] = draft["location_address"]
    logger.info(
        f"🆕 Draft {draft_id[:8]} will be published to its own subdomain {clean}; "
        f"{len(menu_items)} menu item(s) carried over"
    )
    return fields, None
