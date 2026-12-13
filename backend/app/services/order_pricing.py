"""Server-side pricing for orders placed through the legacy order route.

The legacy ordering script (baked into older published sites) sends item
names, prices and totals it worked out in the browser. None of those
numbers may be stored: anyone can edit them before the request leaves the
page. This module rebuilds the order from the restaurant's own records:

  * every line is matched to a ``menu_items`` row OF THAT WEBSITE and takes
    that row's price; a line that matches nothing is refused, so an item
    from another restaurant (or one that never existed) cannot be ordered;
  * the delivery fee comes from the website's delivery zones or settings;
    when those records do not settle it, the order is refused, never
    priced with a fee nobody chose;
  * a restaurant that has no menu rows, or no fee on record, is priced from
    the menu and zones of its own published page AS STORED ON THE SERVER
    (what the restaurant typed when it built the site), never from what
    the browser says that page contains;
  * subtotal and total are computed here.

Everything is pure (rows in, numbers out) so it can be tested without a
database.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

MAX_LINES = 100
MAX_QUANTITY = 500
_CENT = Decimal("0.01")
ZERO = Decimal("0.00")
DELIVERY = "delivery"
PICKUP = "pickup"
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
class FeeDecision:
    """A delivery fee and the record it came from: ``zone`` (the area the
    customer picked is one of the restaurant's zones), ``zones_same_fee``
    (every active zone charges the same), ``settings`` (the restaurant's
    saved default fee), ``published_page`` (the zone list of the restaurant's
    own stored page) or ``pickup`` (collected by the customer: no fee)."""

    fee: Decimal
    source: str


@dataclass
class PricedOrder:
    lines: List[Dict[str, Any]]
    subtotal: Decimal
    delivery_fee: Decimal
    total: Decimal
    fee_source: str = ""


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

_PAGE_DATA = {
    "menu": re.compile(r"\bconst\s+deliveryMenuData\s*=\s*"),
    "zones": re.compile(r"\bconst\s+deliveryZonesData\s*=\s*"),
}
_MAX_PAGE_ROWS = 2000


def published_cart(html: Any) -> Dict[str, List[Dict[str, Any]]]:
    """The menu and zone lists the ordering script of a stored page carries.

    ``html`` must be the page as the SERVER stores it (``websites.html_content``),
    never anything a request sent. A list that is missing or unreadable comes
    back empty, which leaves the caller's refusal standing.
    """
    found: Dict[str, List[Dict[str, Any]]] = {"menu": [], "zones": []}
    if not isinstance(html, str) or not html:
        return found
    decoder = json.JSONDecoder()
    for key, marker in _PAGE_DATA.items():
        match = marker.search(html)
        if not match:
            continue
        try:
            value, _ = decoder.raw_decode(html, match.end())
        except (ValueError, RecursionError):
            continue
        if isinstance(value, list) and len(value) <= _MAX_PAGE_ROWS:
            found[key] = [row for row in value if isinstance(row, dict)]
    return found


def page_may_settle(refusal: "PricingError", menu_rows: Optional[List[Dict[str, Any]]]) -> bool:
    """Whether the stored page is worth reading after ``refusal``: for a fee
    the records do not settle, and for an item only when the website keeps
    no priced menu row at all."""
    if refusal.code in ("DELIVERY_FEE_NOT_SET", "DELIVERY_AREA_NOT_RECOGNISED"):
        return True
    if refusal.code == "ITEM_NOT_ON_MENU":
        return not any(isinstance(row, dict) and money(row.get("price")) is not None for row in menu_rows or [])
    return False


def _page_menu_rows(published: Optional[Dict[str, Any]], website_id: str) -> List[Dict[str, Any]]:
    """Rows shaped like ``menu_items`` rows, from a stored page's menu. They
    carry no id: a page item is not a menu row and must not pass for one."""
    rows = []
    for item in (published or {}).get("menu") or []:
        if isinstance(item, dict) and str(item.get("name") or "").strip() and money(item.get("price")) is not None:
            rows.append({"id": None, "website_id": website_id, "name": item.get("name"), "price": item.get("price")})
    return rows


def _page_fee(published: Optional[Dict[str, Any]], zone_id: Any, area: Any) -> Optional[Decimal]:
    """The fee of the zone the customer picked on the stored page, or the
    one fee every zone of that page charges. None when the page does not
    settle it."""
    fees: List[Tuple[Dict[str, Any], Decimal]] = []
    for zone in (published or {}).get("zones") or []:
        if not isinstance(zone, dict) or zone.get("active") is False:
            continue
        fee = money(zone.get("fee"))
        if fee is not None:
            fees.append((zone, fee))
    if not fees:
        return None
    wanted_id = str(zone_id or "").strip()
    wanted_name = normalise_name(area)
    for zone, fee in fees:
        if wanted_id and zone.get("id") is not None and str(zone.get("id")) == wanted_id:
            return fee
    for zone, fee in fees:
        if wanted_name and normalise_name(zone.get("name")) == wanted_name:
            return fee
    if len({fee for _, fee in fees}) == 1:
        return fees[0][1]
    return None


def _refuse_item(name: str = "") -> PricingError:
    label = f": {name[:60]}" if name else ""
    return PricingError(
        "ITEM_NOT_ON_MENU",
        f"This item is not on the restaurant's menu{label}",
        f"Item ini tiada dalam menu kedai{label}. Sila muat semula halaman dan cuba lagi.",
    )


def price_lines(
    client_items: Any,
    menu_rows: List[Dict[str, Any]],
    website_id: str,
    published: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], Decimal]:
    """Rebuild the order lines from ``menu_rows``.

    ``menu_rows`` must already be the menu of ``website_id``; rows carrying
    a different website id are ignored all the same, so a caller that
    forgets the filter cannot leak another restaurant's items in.

    ``published`` (see ``published_cart``) is read only when the website has
    no priced menu row at all: a restaurant that keeps a menu in the
    database is priced from it alone, so an item it removed stays removed.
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
    if not by_name:
        for row in _page_menu_rows(published, website_id):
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
            "menu_item_id": str(row.get("id")) if row.get("id") is not None else None,
            "name": row.get("name") or name,
            "price": float(unit_price),
            "quantity": quantity,
            "total": float(line_total),
        })
    return lines, subtotal.quantize(_CENT, rounding=ROUND_HALF_UP)


def _fee_not_set() -> PricingError:
    return PricingError(
        "DELIVERY_FEE_NOT_SET",
        "This restaurant has not set a delivery fee yet, so the order was not placed. "
        "Please contact the restaurant.",
        "Kedai ini belum menetapkan caj penghantaran, jadi pesanan TIDAK dihantar. "
        "Sila hubungi kedai untuk membuat pesanan.",
        status_code=409,
    )


def _area_not_recognised() -> PricingError:
    return PricingError(
        "DELIVERY_AREA_NOT_RECOGNISED",
        "The delivery fee for this area could not be worked out, so the order was not placed. "
        "Please use the restaurant's 'Pesan Delivery' button, or contact the restaurant.",
        "Caj penghantaran untuk kawasan ini tidak dapat ditentukan, jadi pesanan TIDAK dihantar. "
        "Sila guna butang 'Pesan Delivery' di halaman kedai, atau hubungi kedai.",
        status_code=409,
    )


def resolve_delivery_fee(
    zones: Optional[List[Dict[str, Any]]],
    settings: Optional[Dict[str, Any]],
    website_id: str,
    zone_id: Any = None,
    area: Any = None,
    fulfillment: str = DELIVERY,
    published: Optional[Dict[str, Any]] = None,
) -> FeeDecision:
    """The delivery fee from the website's own records, or a refusal.

    The amount is never taken from the browser, and never made up:

      * an order the customer collects carries no delivery fee, and that is
        the only case where a fee of zero does not come from a record;
      * the area the customer picked can only select one of the
        restaurant's own active zones;
      * when it selects none, the fee is known only if every active zone
        charges the same; otherwise the order is refused, because the
        legacy checkout sends no location to choose a zone by;
      * with no zones, the restaurant's saved default fee applies;
      * where those records would refuse the order, the zone list of the
        restaurant's own stored page (``published``) is asked the same
        questions: the picked zone, else the one fee all its zones charge;
      * with none of these, the order is refused.
    """
    if fulfillment == PICKUP:
        return FeeDecision(ZERO, "pickup")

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
                return FeeDecision(fee, "zone")
        for zone, fee in fees:
            if wanted_name and normalise_name(zone.get("name")) == wanted_name:
                return FeeDecision(fee, "zone")
        if len({fee for _, fee in fees}) == 1:
            return FeeDecision(fees[0][1], "zones_same_fee")
        page_fee = _page_fee(published, zone_id, area)
        if page_fee is not None:
            return FeeDecision(page_fee, "published_page")
        raise _area_not_recognised()

    if isinstance(settings, dict) and str(settings.get("website_id") or website_id) == str(website_id):
        default_fee = money(settings.get("default_delivery_fee"))
        if default_fee is not None:
            return FeeDecision(default_fee, "settings")
    page_fee = _page_fee(published, zone_id, area)
    if page_fee is not None:
        return FeeDecision(page_fee, "published_page")
    raise _fee_not_set()


def price_order(
    *,
    website_id: str,
    client_items: Any,
    menu_rows: List[Dict[str, Any]],
    zones: Optional[List[Dict[str, Any]]],
    settings: Optional[Dict[str, Any]],
    zone_id: Any = None,
    area: Any = None,
    fulfillment: str = DELIVERY,
    published: Optional[Dict[str, Any]] = None,
) -> PricedOrder:
    lines, subtotal = price_lines(client_items, menu_rows, website_id, published)
    decision = resolve_delivery_fee(
        zones, settings, website_id, zone_id=zone_id, area=area, fulfillment=fulfillment,
        published=published,
    )
    return PricedOrder(
        lines=lines,
        subtotal=subtotal,
        delivery_fee=decision.fee,
        total=subtotal + decision.fee,
        fee_source=decision.source,
    )


def agreed_total(body: Any, total: Decimal) -> bool:
    """Whether the customer has seen the amount that would be stored.

    The page sends the total it displayed (``total_amount``); a page that
    has shown the customer an updated total sends it back as
    ``confirmed_total``. Either figure is only COMPARED with the server's
    total; neither is ever stored. An order whose displayed total is not
    the server's is not placed until the customer has seen the server's.
    """
    if not isinstance(body, dict):
        return False
    figure = body.get("confirmed_total") if body.get("confirmed_total") is not None else body.get("total_amount")
    shown = money(figure)
    return shown is not None and shown == total
