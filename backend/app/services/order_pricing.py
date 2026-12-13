"""Server-side pricing for orders placed through the legacy order route.

The legacy ordering script (baked into older published sites) sends item
names, prices and totals it worked out in the browser. None of those
numbers may be stored: anyone can edit them before the request leaves the
page. This module rebuilds the order from the restaurant's own records:

  * every line is matched to a ``menu_items`` row OF THAT WEBSITE and takes
    that row's price; a line that matches nothing is refused, so an item
    from another restaurant (or one that never existed) cannot be ordered;
  * the delivery fee comes from the website's delivery zones or settings;
  * subtotal and total are computed here.

Everything is pure (rows in, numbers out) so it can be tested without a
database.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

MAX_LINES = 100
MAX_QUANTITY = 500
DEFAULT_DELIVERY_FEE = Decimal("5.00")  # same fallback the widget config uses
_CENT = Decimal("0.01")
_MAX_AMOUNT = Decimal("1000000")  # nothing on a menu costs more; also keeps quantize() safe


class PricingError(Exception):
    """The order cannot be priced from server records. Messages are safe to
    show to a customer; they never carry internal detail."""

    def __init__(self, code: str, message: str, message_ms: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.message_ms = message_ms
        self.status_code = status_code


@dataclass
class PricedOrder:
    lines: List[Dict[str, Any]]
    subtotal: Decimal
    delivery_fee: Decimal
    total: Decimal


def is_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def money(value: Any) -> Optional[Decimal]:
    """A non-negative amount to the cent, or None when it is not one."""
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount < 0 or amount > _MAX_AMOUNT:
        return None
    return amount.quantize(_CENT, rounding=ROUND_HALF_UP)


def normalise_name(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def parse_quantity(raw: Any) -> int:
    """A whole number of portions between 1 and MAX_QUANTITY. Fractions,
    zero and negatives are refused: a negative line would reduce the bill."""
    if isinstance(raw, bool):
        raise ValueError("quantity")
    if isinstance(raw, float):
        if not raw.is_integer():
            raise ValueError("quantity")
        raw = int(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not re.fullmatch(r"\d{1,4}", text):
            raise ValueError("quantity")
        raw = int(text)
    if not isinstance(raw, int) or not 1 <= raw <= MAX_QUANTITY:
        raise ValueError("quantity")
    return raw


def _refuse_item(name: str = "") -> PricingError:
    label = f": {name[:60]}" if name else ""
    return PricingError(
        "ITEM_NOT_ON_MENU",
        f"This item is not on the restaurant's menu{label}",
        f"Item ini tiada dalam menu kedai{label}. Sila muat semula halaman dan cuba lagi.",
    )


def price_lines(
    client_items: Any, menu_rows: List[Dict[str, Any]], website_id: str
) -> Tuple[List[Dict[str, Any]], Decimal]:
    """Rebuild the order lines from ``menu_rows``.

    ``menu_rows`` must already be the menu of ``website_id``; rows carrying
    a different website id are ignored all the same, so a caller that
    forgets the filter cannot leak another restaurant's items in.
    """
    if not isinstance(client_items, list) or not client_items:
        raise PricingError("EMPTY_ORDER", "The order has no items", "Pesanan tiada item")
    if len(client_items) > MAX_LINES:
        raise PricingError("TOO_MANY_ITEMS", "Too many items in one order", "Terlalu banyak item dalam satu pesanan")

    by_id: Dict[str, Dict[str, Any]] = {}
    by_name: Dict[str, List[Dict[str, Any]]] = {}
    for row in menu_rows or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("website_id") or "") != str(website_id):
            continue
        if money(row.get("price")) is None:
            continue
        by_id[str(row.get("id"))] = row
        by_name.setdefault(normalise_name(row.get("name")), []).append(row)

    lines: List[Dict[str, Any]] = []
    subtotal = Decimal("0")
    for entry in client_items:
        if not isinstance(entry, dict):
            raise _refuse_item()
        name = str(entry.get("name") or entry.get("item_name") or "").strip()
        try:
            quantity = parse_quantity(entry.get("quantity", entry.get("qty")))
        except ValueError:
            raise PricingError("BAD_QUANTITY", "Invalid quantity", "Kuantiti tidak sah")

        row = None
        item_id = entry.get("menu_item_id") or entry.get("id")
        if item_id is not None and str(item_id) in by_id:
            row = by_id[str(item_id)]
        elif name:
            candidates = by_name.get(normalise_name(name), [])
            prices = {money(c.get("price")) for c in candidates}
            if len(prices) == 1:
                row = candidates[0]
            elif len(prices) > 1:
                # Two dishes share a name at different prices. The browser's
                # price may only choose BETWEEN the restaurant's own prices.
                shown = money(entry.get("price"))
                row = next((c for c in candidates if money(c.get("price")) == shown), None)
        if row is None:
            raise _refuse_item(name)

        unit_price = money(row.get("price"))
        line_total = (unit_price * quantity).quantize(_CENT, rounding=ROUND_HALF_UP)
        subtotal += line_total
        lines.append({
            "menu_item_id": str(row.get("id")),
            "name": row.get("name") or name,
            "price": float(unit_price),
            "quantity": quantity,
            "total": float(line_total),
        })
    return lines, subtotal.quantize(_CENT, rounding=ROUND_HALF_UP)


def resolve_delivery_fee(
    zones: Optional[List[Dict[str, Any]]],
    settings: Optional[Dict[str, Any]],
    website_id: str,
    zone_id: Any = None,
    area: Any = None,
) -> Decimal:
    """The delivery fee from the website's own records.

    The legacy checkout sends no coordinates, only the area the customer
    picked. The amount is never taken from the browser: the area can only
    select one of the restaurant's own active zones. When it selects none,
    the highest active zone fee applies; with no zones at all, the
    restaurant's default fee.
    """
    fees: List[Tuple[Dict[str, Any], Decimal]] = []
    for zone in zones or []:
        if not isinstance(zone, dict):
            continue
        if str(zone.get("website_id") or "") != str(website_id):
            continue
        if zone.get("active") is False:
            continue
        cents = zone.get("fee_cents")
        if isinstance(cents, bool) or not isinstance(cents, (int, float)) or cents < 0:
            continue
        fees.append((zone, (Decimal(str(cents)) / Decimal(100)).quantize(_CENT, rounding=ROUND_HALF_UP)))

    if fees:
        wanted_id = str(zone_id or "").strip()
        wanted_name = normalise_name(area)
        for zone, fee in fees:
            if wanted_id and str(zone.get("id")) == wanted_id:
                return fee
        for zone, fee in fees:
            if wanted_name and normalise_name(zone.get("name")) == wanted_name:
                return fee
        return max(fee for _, fee in fees)

    default_fee = money((settings or {}).get("default_delivery_fee"))
    return default_fee if default_fee is not None else DEFAULT_DELIVERY_FEE


def price_order(
    *,
    website_id: str,
    client_items: Any,
    menu_rows: List[Dict[str, Any]],
    zones: Optional[List[Dict[str, Any]]],
    settings: Optional[Dict[str, Any]],
    zone_id: Any = None,
    area: Any = None,
) -> PricedOrder:
    lines, subtotal = price_lines(client_items, menu_rows, website_id)
    fee = resolve_delivery_fee(zones, settings, website_id, zone_id=zone_id, area=area)
    return PricedOrder(lines=lines, subtotal=subtotal, delivery_fee=fee, total=subtotal + fee)


def differs(client_value: Any, server_value: Decimal) -> bool:
    """True when the browser's figure is not the server's (to the cent)."""
    shown = money(client_value)
    return shown is None or shown != server_value
