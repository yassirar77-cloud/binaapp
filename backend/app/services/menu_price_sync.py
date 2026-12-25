"""
Keep the two copies of a menu price in step.

A site's menu lives in two places: the cards written into the page
(``bmf-card`` in the ``binaapp-menu-block``) and the ``menu_items`` rows
that the delivery order page and the cart read.

Found by the owner on 26 Dec 2026 (nasi-lemak-mak-jah): he changed two
prices in the site editor. The page showed RM4.50 and RM15.00; the
"Pesan Delivery" page still charged RM3.50 and RM12.50, and showed no
photos, because an editor save writes the page and never the rows.

- ``sync_rows_from_page``: after an editor save, rows take the page's
  prices, and a row with no photo takes the card's photo.
- ``page_with_item_price``: after the Menu screen changes a row's price,
  the card on the page takes it.

Items are matched by name. A name that appears twice on either side is
left alone: guessing which is which could put a wrong price on an order.
Nothing here raises; a failed sync never blocks the save that caused it.
"""
from __future__ import annotations

import html as _html
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from loguru import logger

_CARD_RE = re.compile(r'<li\b[^>]*\bclass="[^"]*\bbmf-card\b[^"]*"[^>]*>(.*?)</li>', re.S | re.I)
_NAME_RE = re.compile(r'<h4\b[^>]*\bclass="[^"]*\bbmf-name\b[^"]*"[^>]*>(.*?)</h4>', re.S | re.I)
_PRICE_RE = re.compile(r'(<span\b[^>]*\bclass="[^"]*\bbmf-price\b[^"]*"[^>]*>)(.*?)(</span>)', re.S | re.I)
_IMG_RE = re.compile(r'<img\b[^>]*\bsrc="([^"]+)"', re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d{1,2})?")


def _text(fragment: str) -> str:
    return " ".join(_html.unescape(_TAG_RE.sub("", fragment or "")).split())


def _key(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def price_value(text: Any) -> Optional[Decimal]:
    """The amount in a shown price ("RM4.50", "RM 12,50", 14) or None when
    there is not exactly one number in it ("RM5 - RM8" is not one price)."""
    found = _NUMBER_RE.findall(str(text if text is not None else ""))
    if len(found) != 1:
        return None
    try:
        value = Decimal(found[0].replace(",", ".")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    return value if value > 0 else None


def page_menu_cards(page_html: str) -> List[Dict[str, Any]]:
    """The menu cards on the page: name, price (Decimal or None), photo."""
    cards: List[Dict[str, Any]] = []
    for body in _CARD_RE.findall(page_html or ""):
        name = _NAME_RE.search(body)
        if not name or not _text(name.group(1)):
            continue
        price = _PRICE_RE.search(body)
        image = _IMG_RE.search(body)
        cards.append(
            {
                "name": _text(name.group(1)),
                "price": price_value(_text(price.group(2))) if price else None,
                "image_url": _html.unescape(image.group(1)) if image else "",
            }
        )
    return cards


def _unique_by_name(entries: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    seen: Dict[str, Optional[Dict[str, Any]]] = {}
    for entry in entries:
        key = _key(entry.get("name"))
        if not key:
            continue
        seen[key] = None if key in seen else entry
    return {k: v for k, v in seen.items() if v is not None}


def row_changes(rows: List[Dict[str, Any]], cards: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What each ``menu_items`` row must change to match the page:
    ``[{"id": ..., "name": ..., "set": {"price": ..., "image_url": ...}}]``."""
    by_name = _unique_by_name(cards)
    changes: List[Dict[str, Any]] = []
    for key, row in _unique_by_name(rows or []).items():
        card = by_name.get(key)
        if not card or not row.get("id"):
            continue
        new: Dict[str, Any] = {}
        if card["price"] is not None and price_value(row.get("price")) != card["price"]:
            new["price"] = float(card["price"])
        if card["image_url"] and not str(row.get("image_url") or "").strip():
            new["image_url"] = card["image_url"]
        if new:
            changes.append({"id": row["id"], "name": row.get("name"), "set": new})
    return changes


def sync_rows_from_page(supabase, website_id: str, page_html: str) -> int:
    """Bring the site's ``menu_items`` rows in step with the page. Returns
    how many rows changed. Never raises."""
    if supabase is None or not website_id:
        return 0
    try:
        cards = page_menu_cards(page_html)
        if not cards:
            return 0
        rows = (
            supabase.table("menu_items")
            .select("id,name,price,image_url")
            .eq("website_id", website_id)
            .execute()
            .data
            or []
        )
        changes = row_changes(rows, cards)
        for change in changes:
            supabase.table("menu_items").update(change["set"]).eq("id", change["id"]).eq(
                "website_id", website_id
            ).execute()
        if changes:
            logger.info(
                f"🍽️ Menu rows brought in step with the page for {website_id}: "
                f"{len(changes)} item(s) changed"
            )
        return len(changes)
    except Exception as err:
        logger.warning(f"🍽️ Menu row sync failed for {website_id}: {err}")
        return 0


def page_with_item_price(page_html: str, item_name: str, price: Any) -> Optional[str]:
    """The page with ``item_name``'s card showing ``price``; None when
    nothing has to change (no such card, two cards with the name, a card
    with no price shown, or the price is already right)."""
    value = price_value(price)
    key = _key(item_name)
    if value is None or not key or not page_html:
        return None
    hits = []
    for match in _CARD_RE.finditer(page_html):
        name = _NAME_RE.search(match.group(1))
        if name and _key(_text(name.group(1))) == key:
            hits.append(match)
    if len(hits) != 1:
        return None
    card = hits[0]
    shown = _PRICE_RE.search(card.group(0))
    if not shown or price_value(_text(shown.group(2))) == value:
        return None
    new_card = (
        card.group(0)[: shown.start(2)] + f"RM{value:.2f}" + card.group(0)[shown.end(2):]
    )
    return page_html[: card.start()] + new_card + page_html[card.end():]
