"""
BinaApp Customer Lookup API

Public read-only endpoint for the customer-facing /order flow. It feeds
the "Selamat kembali" returning-customer card in the identify page.

A phone number is not a secret, so it is never enough on its own to get a
saved name, address or order list back. The browser must also send the
proof it received when it last placed an order here
(``Authorization: Customer <proof>``, see app.core.scoped_access), and
only records that still carry the details that browser sent are returned.
Without a valid proof the answer is the same as for an unknown number.

Writes happen elsewhere — `get_or_create_customer()` in delivery.py is
called by `POST /api/v1/delivery/orders` when an order is actually placed.
This endpoint is a pure SELECT so we don't pollute `website_customers`
with empty-name rows for users who tap their phone but never order.
"""

import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from supabase import Client
from loguru import logger

from app.core import scoped_access
from app.core.rate_limit import Limit, client_address, enforce, scope_key
from app.core.supabase import get_supabase_client

router = APIRouter(prefix="/customers", tags=["Customer Lookup"])

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


lookup_limit = Limit("customer-lookup", cap=30, window_seconds=600)
lookup_daily_limit = Limit("customer-lookup-day", cap=200, window_seconds=86400)
# Per address, across restaurants: the wider ceiling.
lookup_address_limit = Limit("customer-lookup-address", cap=120, window_seconds=600)
lookup_address_daily_limit = Limit("customer-lookup-address-day", cap=800, window_seconds=86400)


def _pace(request: Request, website_id: str) -> None:
    """Lookups are counted per restaurant and address together, so the
    visitors of one restaurant do not use up another's allowance when
    they share an address; the address alone has a wider ceiling."""
    address = client_address(request)
    enforce((lookup_address_limit, scope_key(ip=address)), (lookup_address_daily_limit, scope_key(ip=address)))
    site = scope_key(site=website_id, ip=address)
    enforce((lookup_limit, site), (lookup_daily_limit, site))


def _proof(request: Request, website_id: str, phone: str) -> Optional[scoped_access.CustomerProof]:
    token = scoped_access.proof_from_authorization(request.headers.get("authorization"))
    return scoped_access.read_customer_proof(token, website_id, phone) if token else None


def _normalize_phone(raw: str) -> str:
    """Strip every non-digit and return what's left.

    Storage convention in this codebase is the 10-digit Malaysian local
    form (e.g. `0176119872`) — see chat.py and the order-creation flow.
    Whatever the caller sends (`+60 17-611 9872`, `0176119872`, etc.),
    we collapse to digits-only and match against stored values that have
    been normalized the same way.
    """
    return re.sub(r"\D", "", raw or "")


@router.get("/lookup")
async def lookup_customer(
    request: Request,
    website_id: str = Query(..., description="UUID of the restaurant website"),
    phone: str = Query(..., min_length=1, max_length=32, description="Customer phone (any format; normalized to digits-only server-side)"),
    supabase: Client = Depends(get_supabase_client),
):
    """Lookup a saved customer by (website_id, phone).

    **Public endpoint** — no account, used by the customer-facing /order flow.

    Returns:
        - `{exists: false}` when there is no matching customer, and also when
          the browser sends no valid proof for this number (200, not 404 —
          "not found" drives the new-customer UI branch).
        - `{exists: true, customer: {id, name, address}}` when the proof is
          valid and the saved details are the ones that browser sent.

    Raises:
        - 400 if website_id is not a UUID, or normalized phone is shorter
          than 9 digits.
        - 404 if the website itself does not exist.
        - 500 on database errors.
    """
    if not website_id or not UUID_RE.match(website_id.strip()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "INVALID_WEBSITE_ID", "message": "website_id must be a valid UUID"},
        )

    normalized = _normalize_phone(phone)
    if len(normalized) < 9:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "INVALID_PHONE", "message": "phone must contain at least 9 digits"},
        )

    _pace(request, website_id.strip())

    try:
        website_check = (
            supabase.table("websites").select("id").eq("id", website_id.strip()).execute()
        )
        if not website_check.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "WEBSITE_NOT_FOUND", "message": "Website not found"},
            )

        proof = _proof(request, website_id.strip(), normalized)
        if proof is None:
            return {"exists": False}

        result = (
            supabase.table("website_customers")
            .select("id, name, address, phone")
            .eq("website_id", website_id.strip())
            .in_("phone", scoped_access.phone_spellings(normalized))
            .execute()
        )

        if not result.data:
            return {"exists": False}

        # The same number can be stored under more than one spelling; only a
        # record that still carries this browser's own details is returned.
        customer = next(
            (row for row in result.data if proof.matches(row.get("name"), row.get("address"))),
            None,
        )
        if customer is None:
            return {"exists": False}
        return {
            "exists": True,
            "customer": {
                "id": customer["id"],
                "name": customer.get("name") or "",
                "address": customer.get("address") or "",
                "phone": customer.get("phone") or normalized,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Customer Lookup] DB error for website={website_id}: {type(e).__name__}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "LOOKUP_FAILED", "message": "Customer lookup failed"},
        )


@router.get("/{phone}/active-orders")
async def get_active_orders(
    request: Request,
    phone: str,
    website_id: str = Query(..., description="UUID of the restaurant website"),
    supabase: Client = Depends(get_supabase_client),
):
    """Return a customer's recent active orders for a given restaurant.

    **Public endpoint** — used by the /order/identify page so a customer
    who lost their tracking link can recover it.

    Needs the proof this browser received when it placed an order here.
    Only returns orders that were placed with the same details, where
    `customer_phone` matches the normalised phone AND the status is still
    active (not delivered / cancelled / rejected). Limited to the 5 most
    recent orders. Response is deliberately minimal — no address, payment
    details, or customer_id. Without a valid proof the list is empty.
    """
    if not website_id or not UUID_RE.match(website_id.strip()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "INVALID_WEBSITE_ID", "message": "website_id must be a valid UUID"},
        )

    normalized = _normalize_phone(phone)
    if len(normalized) < 9:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "INVALID_PHONE", "message": "phone must contain at least 9 digits"},
        )

    _pace(request, website_id.strip())
    proof = _proof(request, website_id.strip(), normalized)
    if proof is None:
        return {"orders": []}

    try:
        # Fetch active orders for this phone + website
        terminal_statuses = ("delivered", "cancelled", "rejected")
        result = (
            supabase.table("delivery_orders")
            .select("order_number, status, total_amount, created_at, website_id, customer_name, delivery_address")
            .eq("website_id", website_id.strip())
            .in_("customer_phone", scoped_access.phone_spellings(normalized))
            .not_.in_("status", list(terminal_statuses))
            .order("created_at", desc=True)
            .limit(20)
            .execute()
        )

        own_orders = [
            o for o in (result.data or [])
            if proof.matches(o.get("customer_name"), o.get("delivery_address"))
        ][:5]
        if not own_orders:
            return {"orders": []}

        # Fetch restaurant name + subdomain for the website
        ws = (
            supabase.table("websites")
            .select("business_name, subdomain")
            .eq("id", website_id.strip())
            .single()
            .execute()
        )
        restaurant_name = ws.data.get("business_name", "") if ws.data else ""
        restaurant_subdomain = ws.data.get("subdomain", "") if ws.data else ""

        orders = [
            {
                "order_number": o["order_number"],
                "restaurant_name": restaurant_name,
                "restaurant_subdomain": restaurant_subdomain,
                "status": o["status"],
                "total": float(o.get("total_amount", 0)),
                "created_at": o["created_at"],
            }
            for o in own_orders
        ]

        return {"orders": orders}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Active Orders] DB error: {type(e).__name__}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "ACTIVE_ORDERS_FAILED", "message": "Failed to fetch active orders"},
        )
