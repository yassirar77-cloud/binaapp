"""
BinaApp Delivery System API Endpoints
Handles real-time food delivery and order tracking
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from supabase import Client
import re
from typing import Any, List, Optional
from loguru import logger
from app.core.pii import mask_name, mask_phone
from decimal import Decimal
from uuid import UUID
from datetime import datetime, timezone
from pydantic import BaseModel
import os
from supabase import create_client
import bcrypt

from app.core.geocoder import (
    ADDRESS_MAX_LEN,
    ADDRESS_MIN_LEN,
    GeocodeResult,
    geocode_address as _geocode_address,
)
from app.core.supabase import get_supabase_client
from app.core.security import get_current_user, get_optional_current_user, create_access_token, decode_access_token
from app.core import scoped_access
from app.core.rate_limit import DistinctLimit, Limit, client_address, enforce, enforce_distinct, scope_key
from app.services import order_refs
from app.middleware.subscription_guard import SubscriptionGuard
from app.services.subscription_service import subscription_service
from app.models.delivery_schemas import (
    # Zones
    ZonesWithSettingsResponse,
    CoverageCheckRequest,
    CoverageCheckResponse,
    # Menu
    MenuResponse,
    MenuItemResponse,
    OrderCreate,
    OrderResponse,
    parse_dine_in_label,
    OrderStatus,
    OrderStatusUpdate,
    RiderLocationUpdate,
    RiderResponse,
    RiderCreateBusiness,
    RiderUpdate,
    RiderStatusUpdate,
    AssignRiderRequest,
    DeliverySettingsResponse,
    DeliverySettingsUpdate,
)
from app.services import promo_engine
from app.utils.whatsapp import (
    notify_owner_new_order,
    notify_rider_assigned,
    notify_customer_status_update,
    notify_customer_order_placed,
)

router = APIRouter(prefix="/delivery", tags=["Delivery System"])
bearer_scheme = HTTPBearer()


async def _db(query):
    """Execute a sync Supabase query in the threadpool.

    The Supabase Python client is synchronous — calling .execute() directly
    inside an async endpoint blocks the whole event loop for the duration of
    the DB round trip, serialising every concurrent request. Hot public
    endpoints route their queries through this helper instead.
    (Perf phase 1; remaining call sites: backend/PERF_PHASE2_SYNC_CALLSITES.md)
    """
    return await run_in_threadpool(query.execute)


# Following an order needs no account, only its reference. Polling one
# order is never slowed down; trying many different references is.
# Order references a caller may look up, counted as DIFFERENT references
# (following one order is free).
#   found references     per restaurant and address together
#   unknown references   per address, the same small numbers: guessing is
#                        what these are for, and a guess has no restaurant
#   any reference        per address, a wider ceiling across restaurants
order_lookup_limit = DistinctLimit("order-lookup", cap=20, window_seconds=600)
order_lookup_daily_limit = DistinctLimit("order-lookup-day", cap=150, window_seconds=86400)
order_unknown_limit = DistinctLimit("order-unknown", cap=20, window_seconds=600)
order_unknown_daily_limit = DistinctLimit("order-unknown-day", cap=150, window_seconds=86400)
order_lookup_address_limit = DistinctLimit("order-lookup-address", cap=120, window_seconds=600)
order_lookup_address_daily_limit = DistinctLimit("order-lookup-address-day", cap=600, window_seconds=86400)
ORDER_NOT_FOUND = "Order not found"
LOOKUP_SLOW_DOWN = "Terlalu banyak permintaan. Sila cuba sebentar lagi."


def pace_order_lookup(request: Request, order_number: str) -> None:
    """Before the lookup. 404 for anything that is not shaped like a
    reference at all; 429 when the address has used up its unknown
    references (a reference it already followed stays open) or its wider
    ceiling."""
    if not order_refs.looks_like_reference(order_number):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=ORDER_NOT_FOUND)
    address = scope_key(ip=client_address(request))
    item = str(order_number).upper()
    if not order_lookup_address_daily_limit.has(address, item):
        wait = max(order_unknown_limit.wait(address), order_unknown_daily_limit.wait(address))
        if wait:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=LOOKUP_SLOW_DOWN,
                headers={"Retry-After": str(wait)},
            )
    enforce_distinct(
        (order_lookup_address_limit, address, item),
        (order_lookup_address_daily_limit, address, item),
    )


def count_order_lookup(request: Request, order_number: str, website_id: Any = None) -> None:
    """After the lookup: ``website_id`` is the restaurant of the order
    that was found, or None when the reference matched nothing the caller
    may see."""
    address = client_address(request)
    item = str(order_number).upper()
    if website_id:
        key = scope_key(site=website_id, ip=address)
        enforce_distinct((order_lookup_limit, key, item), (order_lookup_daily_limit, key, item))
    else:
        key = scope_key(ip=address)
        enforce_distinct((order_unknown_limit, key, item), (order_unknown_daily_limit, key, item))


def get_current_rider(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> dict:
    """
    Resolve the rider identity from a rider JWT (audit C4).

    Rider tokens are minted by POST /delivery/riders/login with role="rider".
    Business/user tokens (role != "rider") are rejected so a merchant JWT can't
    be used to drive rider-only endpoints.
    """
    payload = decode_access_token(credentials.credentials)
    if payload.get("role") != "rider":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Rider authentication required",
        )
    return payload


def _require_rider_self(current_rider: dict, rider_id: str) -> None:
    """403 unless the rider JWT belongs to rider_id (same check as accept/status)."""
    if current_rider.get("sub") != rider_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token does not match rider",
        )


# An order in one of these states is over: nothing more happens to it.
FINISHED_ORDER_STATUSES = ("delivered", "completed", "cancelled", "rejected")


def _phone_key(raw: Any) -> str:
    """The digits that identify a Malaysian phone number however it was
    typed: "+60 12-345 6789", "60123456789" and "0123456789" are one
    number. Country code and the leading zero are dropped."""
    digits = re.sub(r"\D", "", str(raw or ""))
    if digits.startswith("60"):
        digits = digits[2:]
    return digits.lstrip("0")


def _is_dine_in_order(order: dict) -> bool:
    """A table order (migration 064). Told by the table label the schema
    writes into delivery_address and the missing coordinates, both of which
    exist on every database, with or without the order_type column."""
    if (order or {}).get("order_type") == "dine_in":
        return True
    return (
        (order or {}).get("delivery_latitude") is None
        and parse_dine_in_label((order or {}).get("delivery_address")) is not None
    )


def _remove_rider(supabase: Client, rider_id: str) -> None:
    """Delete a rider row.

    delivery_orders.rider_id and chat_conversations.rider_id point at the
    rider without ON DELETE, so deleting a rider who had ever delivered an
    order failed on the foreign key and the owner saw a 500, with the rider
    still using a slot of the plan. Finished orders and their chats are
    detached first; a rider who still carries an unfinished order has to be
    taken off it before they can be deleted.
    """
    busy = (
        supabase.table("delivery_orders")
        .select("id, order_number, status")
        .eq("rider_id", rider_id)
        .not_.in_("status", list(FINISHED_ORDER_STATUSES))
        .limit(1)
        .execute()
    )
    busy_rows = busy.data if isinstance(busy.data, list) else []
    if busy_rows:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Rider ini masih membawa pesanan #{busy_rows[0].get('order_number')}. "
                "Tukar rider pesanan itu dahulu, kemudian padam."
            ),
        )
    for table in ("delivery_orders", "chat_conversations"):
        try:
            supabase.table(table).update({"rider_id": None}).eq("rider_id", rider_id).execute()
        except Exception as detach_err:
            logger.warning(f"Could not detach rider {rider_id} from {table}: {detach_err}")
    supabase.table("riders").delete().eq("id", rider_id).execute()


def _verify_rider_ownership(
    supabase: Client, rider_id: str, user_id: str
) -> dict:
    """Return the rider row after confirming its website belongs to user_id.

    Owner-side rider mutations (update / status / delete) were previously
    unauthenticated; every caller must now hold a merchant JWT whose user owns
    the rider's website. Riders with NULL website_id have no establishable
    owner, so they are rejected too.
    """
    res = (
        supabase.table("riders")
        .select("id, name, website_id")
        .eq("id", rider_id)
        .execute()
    )
    if not res.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Rider tidak dijumpai",
        )
    rider = res.data[0]
    website_id = rider.get("website_id")
    if not website_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Rider ini tiada website berkaitan",
        )
    owner = (
        supabase.table("websites")
        .select("id")
        .eq("id", website_id)
        .eq("user_id", user_id)
        .limit(1)
        .execute()
    )
    if not owner.data:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Rider ini bukan milik anda",
        )
    return rider


# =====================================================
# AUTHENTICATED (RLS) SUPABASE CLIENT
# =====================================================

def get_supabase_rls_client(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> Client:
    """
    Create a Supabase client that uses the caller's Supabase JWT for RLS.

    This is required for business/admin operations so we do NOT bypass Row Level Security.
    """
    SUPABASE_URL = os.getenv("SUPABASE_URL", "")
    SUPABASE_ANON_KEY = (
        os.getenv("SUPABASE_ANON_KEY")
        or os.getenv("SUPABASE_KEY")  # fallback (some envs reuse this name)
        or ""
    )

    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Supabase not configured for authenticated requests (missing SUPABASE_URL / SUPABASE_ANON_KEY)",
        )

    client: Client = create_client(SUPABASE_URL, SUPABASE_ANON_KEY)

    # Apply JWT for PostgREST calls (enforces RLS)
    client.postgrest.auth(credentials.credentials)

    # Log authentication for debugging
    logger.info(f"[RLS Client] Created client with JWT token (length: {len(credentials.credentials)})")

    return client


def get_rider_admin_client(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> Client:
    """
    Prefer service-role client for rider admin endpoints.
    Fallback to RLS client when service role is unavailable.
    """
    service_key = (
        os.getenv("SUPABASE_SERVICE_KEY")
        or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        or ""
    )

    if service_key:
        logger.info("[Rider Admin] Using service role client for rider admin endpoints")
        return get_supabase_client()

    logger.warning("[Rider Admin] Service role key missing; falling back to RLS client")
    return get_supabase_rls_client(credentials)


# =====================================================
# UTILITY FUNCTIONS
# =====================================================

def convert_db_row_to_dict(row: dict) -> dict:
    """Convert database row to dict, handling decimal types"""
    result = {}
    for key, value in row.items():
        if isinstance(value, Decimal):
            result[key] = float(value)
        elif isinstance(value, datetime):
            result[key] = value
        else:
            result[key] = value
    return result


def hash_password(password: str) -> str:
    """Hash password using bcrypt"""
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode('utf-8'), salt)
    return hashed.decode('utf-8')


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify password against bcrypt hash.

    Supports bcrypt hashes and plain text passwords (with auto-rehash migration).
    """
    try:
        if not hashed_password:
            return False

        # Check if stored password is a bcrypt hash (starts with $2a$, $2b$, or $2y$)
        if hashed_password.startswith(('$2a$', '$2b$', '$2y$')):
            # It's a bcrypt hash - verify normally
            return bcrypt.checkpw(
                plain_password.encode('utf-8'),
                hashed_password.encode('utf-8')
            )
        else:
            # Plain text password - compare directly
            # This handles riders created before bcrypt was enforced
            if plain_password == hashed_password:
                logger.warning(
                    "Plain text password matched - will be auto-rehashed on next update. "
                    "Consider running a migration to hash all plain text passwords."
                )
                return True
            return False
    except Exception as e:
        logger.error(f"Password verification error: {e}")
        return False


# =====================================================
# CUSTOMER & CONVERSATION HELPERS
# =====================================================

async def get_or_create_customer(supabase: Client, website_id: str, phone: str, name: str, address: str = "") -> dict:
    """Get existing customer or create new one for the website"""
    try:
        # Check if customer exists
        result = await _db(supabase.table("website_customers").select("*").eq(
            "website_id", website_id
        ).eq("phone", phone))

        if result.data:
            # Update existing customer info
            customer = result.data[0]
            await _db(supabase.table("website_customers").update({
                "name": name,
                "address": address,
                "updated_at": datetime.utcnow().isoformat()
            }).eq("id", customer["id"]))
            logger.info(f"[Customer] Found existing customer: {customer['id']}")
            return customer
        else:
            # Create new customer - UUID MUST be generated server-side only
            import uuid
            new_customer_id = str(uuid.uuid4())
            logger.info(f"[Customer] SERVER-SIDE UUID generated for new customer: {new_customer_id}")
            logger.info(f"[Customer] Bound to website_id: {website_id}")

            customer_data = {
                "id": new_customer_id,
                "website_id": website_id,
                "phone": phone,
                "name": name,
                "address": address
            }
            insert_result = await _db(supabase.table("website_customers").insert(customer_data))
            if insert_result.data:
                logger.info(f"[Customer] Created new customer: {customer_data['id']} for website {website_id}")
                return insert_result.data[0]
            return customer_data
    except Exception as e:
        logger.error(f"[Customer] Error: {e}")
        return None


async def create_order_conversation(supabase: Client, order_id: str, order_number: str, website_id: str,
                                     customer_id: str, customer_name: str, customer_phone: str) -> dict:
    """Create chat conversation for an order"""
    try:
        import uuid

        # CRITICAL: Generate conversation UUID server-side only
        new_conversation_id = str(uuid.uuid4())
        logger.info(f"[Chat] SERVER-SIDE UUID generated for conversation: {new_conversation_id}")
        logger.info(f"[Chat] Conversation bound to website_id: {website_id}, order: {order_number}")

        # Fetch website name for display in owner dashboard (optional)
        website_name = ""
        try:
            website_result = await _db(supabase.table("websites").select("business_name, name").eq("id", website_id).single())
            if website_result.data:
                website_name = website_result.data.get("business_name") or website_result.data.get("name") or ""
        except Exception as website_error:
            logger.warning(f"[Chat] Could not load website name for {website_id}: {website_error}")

        # Build conversation data - ONLY use columns that exist in chat_conversations table
        # Actual schema: id, order_id, website_id, customer_name, customer_phone, status,
        #               unread_owner, unread_customer, unread_rider, created_at, updated_at
        # NOTE: customer_id column was REMOVED from the database
        conversation_data = {
            "id": new_conversation_id,
            "order_id": order_id,
            "website_id": website_id,
            "website_name": website_name,
            "customer_name": customer_name or "Customer",
            "customer_phone": customer_phone or "",
            "status": "active"
        }

        result = await _db(supabase.table("chat_conversations").insert(conversation_data))

        # If insert failed due to missing column (e.g. website_name), retry without it
        if not result.data and getattr(result, "error", None):
            logger.warning(f"[Chat] Conversation insert failed: {result.error}")
            conversation_data.pop("website_name", None)
            result = await _db(supabase.table("chat_conversations").insert(conversation_data))

        if result.data:
            conversation = result.data[0]
            logger.info(f"[Chat] Created conversation {conversation['id']} for order {order_number} (website: {website_id})")
            return conversation

        if getattr(result, "error", None):
            logger.error(f"[Chat] Conversation insert error: {result.error}")
        return conversation_data
    except Exception as e:
        logger.error(f"[Chat] Error creating conversation: {e}")
        return None


async def send_system_message(supabase: Client, conversation_id: str, content: str) -> None:
    """Send a system message to a conversation"""
    try:
        import uuid
        # Use canonical message_text for chat_messages
        await _db(supabase.table("chat_messages").insert({
            "id": str(uuid.uuid4()),
            "conversation_id": conversation_id,
            "sender_type": "system",
            "message_text": content,
            "content": content,
            "is_read": False
        }))
    except Exception as e:
        logger.error(f"[Chat] Error sending system message: {e}")


async def create_notification(supabase: Client, user_type: str, user_id: str, website_id: str = None,
                              order_id: str = None, conversation_id: str = None,
                              notif_type: str = "new_order", title: str = "", body: str = "") -> None:
    """Create a notification for a user"""
    try:
        import uuid
        await _db(supabase.table("notifications").insert({
            "id": str(uuid.uuid4()),
            "user_type": user_type,
            "user_id": user_id,
            "website_id": website_id,
            "order_id": order_id,
            "conversation_id": conversation_id,
            "type": notif_type,
            "title": title,
            "body": body
        }))
        logger.info(f"[Notification] Created {notif_type} for {user_type}:{user_id}")
    except Exception as e:
        logger.error(f"[Notification] Error: {e}")


# =====================================================
# ZONE & COVERAGE ENDPOINTS
# =====================================================

@router.get("/zones/{website_id}", response_model=ZonesWithSettingsResponse)
async def get_delivery_zones(
    website_id: str,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Get all delivery zones for a website with delivery settings.

    **DEPRECATED** — kept for backward compatibility only. This endpoint
    queries column names (`zone_name`, `delivery_fee`, `minimum_order`,
    `estimated_time_min/max`, `is_active`) that migration 026 dropped
    from `delivery_zones` when the ring-based schema landed. Pydantic
    silently coerces the schema-mismatched rows to an empty list, so
    callers receive `{"zones": [], "settings": ...}` rather than a 500.
    Behavior is preserved deliberately — third-party widget embeds that
    still hit this URL get graceful degradation rather than a hard break.

    New callers MUST use the auto-detect coverage route instead:
        GET /api/v1/delivery/zones/{website_id}/cover?lat=&lng=
    which returns the smallest active ring covering the customer's
    delivery coordinates. The customer checkout no longer renders a
    zone dropdown — coverage is auto-resolved server-side.

    **Public endpoint** - Used by customer ordering widget (legacy)
    """
    try:
        # Get active delivery zones
        zones_response = supabase.table("delivery_zones").select("*").eq(
            "website_id", website_id
        ).eq("active", True).order("sort_order").execute()

        # Get delivery settings
        settings_response = supabase.table("delivery_settings").select("*").eq(
            "website_id", website_id
        ).execute()

        zones = [convert_db_row_to_dict(z) for z in zones_response.data]
        settings = convert_db_row_to_dict(settings_response.data[0]) if settings_response.data else None

        return {
            "zones": zones,
            "settings": settings
        }

    except Exception as e:
        logger.error(f"Error fetching delivery zones: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch delivery zones: {str(e)}"
        )


@router.post("/check-coverage", response_model=CoverageCheckResponse)
async def check_delivery_coverage(
    request: CoverageCheckRequest,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Check if a location is within delivery coverage.

    **DEPRECATED** — kept for backward compatibility only. The "first
    active zone wins" heuristic predates the PostGIS ring system; it
    cannot tell a customer at the outlet door apart from one 50 km away.
    It also reads column names (`delivery_fee`, `estimated_time_min/max`,
    `zone_name`) that no longer exist after migration 026, so any path
    that does find an active row will KeyError out on the response
    builder. In practice the table never has rows that satisfy the old
    schema, so this endpoint returns `{"covered": False, ...}`. Behavior
    is preserved deliberately for legacy widget callers.

    New callers MUST use the proper PostGIS coverage route:
        GET /api/v1/delivery/zones/{website_id}/cover?lat=&lng=
    which runs `find_zone_for_point` and returns the smallest active
    ring covering the supplied coordinates, or covered=false.
    """
    try:
        # Get all active zones for this website
        response = supabase.table("delivery_zones").select("*").eq(
            "website_id", request.website_id
        ).eq("active", True).execute()

        if not response.data:
            return {
                "covered": False,
                "message": "No delivery zones available for this location"
            }

        # TODO: Implement proper geofencing with PostGIS
        # For MVP, just return the first zone as covered
        zone = convert_db_row_to_dict(response.data[0])

        return {
            "covered": True,
            "zone": zone,
            "fee": zone['delivery_fee'],
            "estimated_time": f"{zone['estimated_time_min']}-{zone['estimated_time_max']} min",
            "message": f"Delivery available to {zone['zone_name']}"
        }

    except Exception as e:
        logger.error(f"Error checking coverage: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to check coverage: {str(e)}"
        )


# =====================================================
# PUBLIC RING-COVERAGE LOOKUP + GEOCODE PROXY
#
# These two endpoints power the anonymous customer checkout flow:
#   1. Geocode the customer's typed address (if no GPS) → lat/lng.
#   2. POST those lat/lng to /zones/{id}/cover → detect the covering ring.
#
# Both are public (no auth) by design — the customer is anonymous. The
# owner-side equivalents in delivery_zones.py do the same thing behind
# get_current_user + ownership verification.
# =====================================================

class CoveredZone(BaseModel):
    """Ring info exposed to anonymous customers — only what the checkout UI
    needs to render and to round-trip back into the order payload. Fees are
    expressed in RM (Decimal, 2dp) so the frontend works in one currency
    unit throughout."""
    id: str
    name: str
    fee: Decimal
    min_order: Decimal
    color: str


class ZoneCoverageResponse(BaseModel):
    covered: bool
    zone: Optional[CoveredZone] = None


@router.get("/zones/{website_id}/cover", response_model=ZoneCoverageResponse)
async def get_ring_coverage(
    website_id: str,
    lat: float = Query(..., ge=-90, le=90),
    lng: float = Query(..., ge=-180, le=180),
    supabase: Client = Depends(get_supabase_client),
):
    """Return the smallest active ring covering (lat, lng), or covered=false.

    **Public endpoint** — used by the customer checkout to auto-detect which
    ring the delivery address falls into. No ownership check: the lookup is
    keyed by the website_id from the public ordering URL, and the underlying
    delivery_zones.find_zone_for_point RPC is granted to `anon`.
    """
    # Validate website_id before hitting the RPC — a malformed UUID from a
    # bad ordering URL should 400, not bubble up as an opaque 500.
    try:
        UUID(website_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid website id")

    try:
        res = await _db(supabase.rpc(
            "find_zone_for_point",
            {
                "p_website_id": website_id,
                "p_lat": lat,
                "p_lng": lng,
                "p_only_active": True,
            },
        ))
        rows = res.data or []
        if not rows:
            return ZoneCoverageResponse(covered=False, zone=None)
        r = rows[0]
        return ZoneCoverageResponse(
            covered=True,
            zone=CoveredZone(
                id=str(r["id"]),
                name=r["name"],
                fee=(Decimal(r["fee_cents"]) / Decimal(100)).quantize(Decimal("0.01")),
                min_order=(Decimal(r["min_order_cents"]) / Decimal(100)).quantize(Decimal("0.01")),
                color=r["color"],
            ),
        )
    except Exception as e:
        logger.error(f"get_ring_coverage failed for website {website_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to check coverage")


@router.get("/geocode-address", response_model=GeocodeResult)
async def geocode_address_public(
    q: str = Query(..., min_length=ADDRESS_MIN_LEN, max_length=ADDRESS_MAX_LEN),
    country: str = Query("MY", min_length=2, max_length=2),
):
    """Resolve a free-text address → lat/lng via Nominatim.

    **Public endpoint** — used by the customer checkout when the customer
    typed an address instead of using GPS. Shares the in-process cache +
    User-Agent with the owner-auth-gated /zones/geocode-address route so
    Nominatim sees a single coherent caller from this backend.
    """
    return await _geocode_address(q, country)


# =====================================================
# MENU ENDPOINTS
# =====================================================

@router.get("/menu/{website_id}", response_model=MenuResponse)
async def get_menu(
    website_id: str,
    response: Response,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Get complete menu with categories and items

    **Public endpoint** - Used by customer ordering widget
    """
    # Menus change rarely relative to how often customers open the widget —
    # let browsers/CDN reuse the response for a minute instead of hitting
    # Supabase on every pageview.
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=120"
    try:
        # Get categories
        categories_response = await _db(supabase.table("menu_categories").select("*").eq(
            "website_id", website_id
        ).eq("is_active", True).order("sort_order"))

        # Get menu items with options
        items_response = await _db(supabase.table("menu_items").select(
            "*"
        ).eq("website_id", website_id).eq("is_available", True).order("sort_order"))

        categories = [convert_db_row_to_dict(c) for c in categories_response.data]
        items = [convert_db_row_to_dict(i) for i in items_response.data]

        # Fetch options for all items in one query (was one query per item —
        # a 40-item menu cost 40 sequential round trips) and group in memory.
        options_by_item: dict = {}
        item_ids = [item['id'] for item in items]
        if item_ids:
            options_response = await _db(supabase.table("menu_item_options").select("*").in_(
                "menu_item_id", item_ids
            ).order("sort_order"))
            for option in options_response.data:
                options_by_item.setdefault(option['menu_item_id'], []).append(
                    convert_db_row_to_dict(option)
                )
        for item in items:
            item['options'] = options_by_item.get(item['id'], [])

        return {
            "categories": categories,
            "items": items
        }

    except Exception as e:
        logger.error(f"Error fetching menu: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch menu: {str(e)}"
        )


@router.get("/menu/{website_id}/item/{item_id}", response_model=MenuItemResponse)
async def get_menu_item(
    website_id: str,
    item_id: str,
    response: Response,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Get single menu item with options
    """
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=120"
    try:
        # Get menu item
        item_response = await _db(supabase.table("menu_items").select("*").eq(
            "id", item_id
        ).eq("website_id", website_id))

        if not item_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Menu item not found"
            )

        item = convert_db_row_to_dict(item_response.data[0])

        # Get options
        options_response = await _db(supabase.table("menu_item_options").select("*").eq(
            "menu_item_id", item_id
        ).order("sort_order"))

        item['options'] = [convert_db_row_to_dict(o) for o in options_response.data]

        return item

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching menu item: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch menu item: {str(e)}"
        )


# =====================================================
# ORDER ENDPOINTS
# =====================================================

@router.post("/orders", response_model=OrderResponse)
async def create_order(
    order: OrderCreate,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Create a new delivery order

    **Public endpoint** - Customers can place orders without authentication
    """
    import re

    try:
        # =====================================================
        # CRITICAL: VALIDATE WEBSITE ID (Single Source of Truth)
        # =====================================================
        # GUARD 1: Reject null/empty website IDs
        if not order.website_id or not order.website_id.strip():
            logger.warning("[Order] REJECTED: Order creation with empty website_id")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "MISSING_WEBSITE_ID",
                    "message": "Website ID is required for order creation"
                }
            )

        # GUARD 2: Validate UUID format (fail fast on malformed IDs)
        uuid_pattern = re.compile(
            r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
            re.IGNORECASE
        )
        if not uuid_pattern.match(order.website_id.strip()):
            logger.warning(f"[Order] REJECTED: Invalid UUID format for website_id: {order.website_id[:50]}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "INVALID_UUID_FORMAT",
                    "message": "Website ID must be a valid UUID"
                }
            )

        # GUARD 3: Verify website exists in database (AUTHORITATIVE CHECK)
        website_check = await _db(supabase.table("websites").select("id, business_name, user_id").eq(
            "id", order.website_id.strip()
        ))

        if not website_check.data:
            logger.warning(f"[Order] REJECTED: Website not found in database: {order.website_id}")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error": "WEBSITE_NOT_FOUND",
                    "message": "No website found with this ID. Cannot create order for non-existent website."
                }
            )

        # Use the CANONICAL ID from database (not user-provided)
        canonical_website_id = website_check.data[0]["id"]
        website_owner_id = website_check.data[0].get("user_id")
        logger.info(f"[Order] Website validated: {canonical_website_id}")

        # Replace order website_id with canonical value
        # This ensures referential integrity even if client sent slightly different ID
        order.website_id = canonical_website_id

        # 1. Fetch menu items to calculate prices — ONLY from this website's
        #    menu. Without the website filter, an id from another
        #    restaurant's menu was accepted and priced from that
        #    restaurant's row.
        menu_item_ids = [item.menu_item_id for item in order.items]
        items_response = await _db(supabase.table("menu_items").select("*").eq(
            "website_id", order.website_id
        ).in_("id", menu_item_ids))

        # IN (...) returns one row per DISTINCT id. The same dish can appear
        # on two lines (one "tak pedas", one "pedas"), so compare the set of
        # ids, not the counts: a count comparison refused every such order
        # with "Some menu items not found".
        found_ids = {item['id'] for item in items_response.data}
        if set(menu_item_ids) - found_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Some menu items not found"
            )

        # A dish the shop has switched off ("habis") is hidden from the menu,
        # but a cart filled before that still holds it. Refuse it here, or
        # the kitchen receives a paid-for order it cannot make.
        sold_out = [
            item.get("name") or "Item"
            for item in items_response.data
            if item.get("is_available") is False
        ]
        if sold_out:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "ITEM_UNAVAILABLE",
                    "message": "Maaf, item ini sudah habis: "
                    + ", ".join(sold_out)
                    + ". Sila buang dari troli dan cuba lagi.",
                    "items": sold_out,
                },
            )

        # Create menu items lookup
        menu_items_map = {item['id']: item for item in items_response.data}

        # 2. Resolve delivery zone server-side from the customer's
        #    coordinates. The client-submitted order.delivery_zone_id is
        #    IGNORED — the canonical ring is whichever one covers the
        #    delivery point per find_zone_for_point. Two reasons:
        #      a) Closes a fee-spoofing hole: customer could otherwise
        #         submit any ring's id and inherit its (lower) fee.
        #      b) Avoids reading the legacy column names (delivery_fee,
        #         minimum_order, estimated_time_min) that migration 026
        #         dropped from delivery_zones.
        #
        #    Delivery is the only flow supported in this PR — coordinates
        #    are required unconditionally. Pickup is a separately scoped
        #    feature for later.
        is_dine_in = order.order_type == "dine_in"

        if not is_dine_in and (
            order.delivery_latitude is None or order.delivery_longitude is None
        ):
            logger.warning(
                f"[Order] REJECTED: missing coordinates for website {order.website_id}"
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "MISSING_COORDINATES",
                    "message": "Lokasi penghantaran diperlukan",
                },
            )

        if is_dine_in:
            # Dine-in (table QR): no delivery leg, so no coordinates, zone,
            # fee or zone minimum. The table label was validated by the
            # schema and is already in order.delivery_address.
            lat = lng = None
            zone_id = None
            delivery_fee = Decimal("0")
            min_order_rm = Decimal("0")
            estimated_delivery_min = None
        else:
            lat = float(order.delivery_latitude)
            lng = float(order.delivery_longitude)

            zone_lookup = await _db(supabase.rpc(
                "find_zone_for_point",
                {
                    "p_website_id": order.website_id,
                    "p_lat": lat,
                    "p_lng": lng,
                    "p_only_active": True,
                },
            ))
            zone_rows = zone_lookup.data or []

            if not zone_rows:
                logger.info(
                    f"[Order] OUT_OF_COVERAGE for website {order.website_id} "
                    f"at ({lat}, {lng})"
                )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "error": "OUT_OF_COVERAGE",
                        "message": "Maaf, lokasi anda di luar kawasan penghantaran",
                    },
                )

            zone = zone_rows[0]
            zone_id = str(zone["id"])
            delivery_fee = Decimal(zone["fee_cents"]) / Decimal(100)
            min_order_rm = Decimal(zone["min_order_cents"]) / Decimal(100)
            estimated_delivery_min = zone.get("estimated_delivery_min")

            # Telemetry only: warn if the client submitted a zone_id and it
            # doesn't match what the server resolved. Helps detect stale
            # frontend caches or tampering. We ignore the submission either way.
            if order.delivery_zone_id and order.delivery_zone_id != zone_id:
                logger.warning(
                    f"[Order] delivery_zone_id mismatch: client submitted "
                    f"{order.delivery_zone_id}, server resolved {zone_id} for "
                    f"website {order.website_id} at ({lat}, {lng})"
                )

        # 3. Calculate order totals
        subtotal = Decimal("0")
        order_items_data = []

        for item_create in order.items:
            menu_item = menu_items_map[item_create.menu_item_id]
            unit_price = Decimal(str(menu_item['price']))

            # TODO: Add price modifiers from options
            total_price = unit_price * item_create.quantity
            subtotal += total_price

            order_items_data.append({
                "menu_item_id": item_create.menu_item_id,
                "item_name": menu_item['name'],
                "quantity": item_create.quantity,
                "unit_price": float(unit_price),
                "total_price": float(total_price),
                "options": item_create.options,
                "notes": item_create.notes
            })

        # Minimum-order check against the server-resolved ring (in RM).
        if subtotal < min_order_rm:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Minimum pesanan untuk zon ini ialah RM{min_order_rm:.2f}",
            )

        # Promotions: only touched when the customer asked for one, so a
        # plain order never depends on the promo tables (migration 063).
        # Claimed BEFORE the order row is written; every failure path below
        # hands the claim back via promo_engine.rollback.
        promo = promo_engine.PromoResult()
        if order.voucher_code or order.redeem_points:
            try:
                promo = await promo_engine.apply_to_order(
                    supabase,
                    _db,
                    website_id=order.website_id,
                    phone=order.customer_phone,
                    subtotal=subtotal,
                    voucher_code=order.voucher_code,
                    redeem_points=order.redeem_points,
                )
            except promo_engine.PromoError as promo_err:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"error": promo_err.code, "message": promo_err.message},
                )

        total_amount = max(subtotal - promo.total_discount, Decimal("0")) + delivery_fee

        # 4. Create order record. The reference is chosen here and is not
        #    derivable from other orders (the database only fills one in
        #    when none is given).
        #    delivery_zone_id, delivery_fee, estimated_delivery_time all
        #    come from the server-resolved ring above — not the client.
        order_data = {
            "order_number": order_refs.new_order_number(),
            "website_id": order.website_id,
            "customer_name": order.customer_name,
            "customer_phone": order.customer_phone,
            "customer_email": order.customer_email,
            "delivery_address": order.delivery_address,
            "delivery_latitude": lat,
            "delivery_longitude": lng,
            "delivery_notes": order.delivery_notes,
            "delivery_zone_id": zone_id,
            "delivery_fee": float(delivery_fee),
            "subtotal": float(subtotal),
            "total_amount": float(total_amount),
            "payment_method": order.payment_method.value,
            "payment_status": "pending",
            "status": "pending",
            "estimated_prep_time": 30,  # Default 30 minutes
            "estimated_delivery_time": estimated_delivery_min,
        }
        # New columns are only written when used, so delivery orders keep
        # saving on a database that has not run migrations 063/064 yet.
        if is_dine_in:
            order_data["order_type"] = "dine_in"
            order_data["table_number"] = order.table_number
        if promo.applied:
            order_data["discount_amount"] = float(promo.voucher_discount)
            order_data["voucher_code"] = promo.voucher_code
            order_data["loyalty_points_redeemed"] = promo.points_redeemed
            order_data["loyalty_discount"] = float(promo.loyalty_discount)

        try:
            order_response = await _db(supabase.table("delivery_orders").insert(order_data))
        except Exception:
            await promo_engine.rollback(supabase, _db, promo)
            raise

        if not order_response.data:
            await promo_engine.rollback(supabase, _db, promo)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create order"
            )

        created_order = order_response.data[0]
        order_id = created_order['id']

        # 5. Create order items
        for item_data in order_items_data:
            item_data['order_id'] = order_id

        try:
            items_result = await _db(supabase.table("order_items").insert(order_items_data))
            if not items_result.data:
                logger.error(f"❌ Failed to insert order items for order {order_id}")
                await promo_engine.rollback(supabase, _db, promo)
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to save order items. Please try again."
                )
            logger.info(f"✅ Saved {len(items_result.data)} order items")
        except HTTPException:
            raise
        except Exception as items_error:
            logger.error(f"❌ Error inserting order items: {items_error}")
            await promo_engine.rollback(supabase, _db, promo)
            # Try to rollback - delete the order if items failed
            try:
                await _db(supabase.table("delivery_orders").delete().eq("id", order_id))
                logger.info(f"🔄 Rolled back order {order_id} due to items failure")
            except Exception as rollback_error:
                logger.error(f"❌ Rollback failed: {rollback_error}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to save order items: {str(items_error)}"
            )

        if promo.applied:
            await promo_engine.attach_order(supabase, _db, promo, order_id)

        # 6. Register/Get customer
        customer = await get_or_create_customer(
            supabase=supabase,
            website_id=order.website_id,
            phone=order.customer_phone,
            name=order.customer_name,
            address=order.delivery_address
        )
        customer_id = customer["id"] if customer else None

        # 7. Create chat conversation for this order
        conversation = None
        conversation_id = None
        if customer_id:
            conversation = await create_order_conversation(
                supabase=supabase,
                order_id=order_id,
                order_number=created_order['order_number'],
                website_id=order.website_id,
                customer_id=customer_id,
                customer_name=order.customer_name,
                customer_phone=order.customer_phone
            )
            conversation_id = conversation["id"] if conversation else None

            # Note: delivery_orders table does NOT have customer_id or conversation_id columns
            # These relationships are maintained through:
            # - website_customers table (customer by phone)
            # - chat_conversations table (conversation by order_id)
            # Skipping update as columns don't exist

            # Send system message to conversation
            await send_system_message(
                supabase=supabase,
                conversation_id=conversation_id,
                content=f"Pesanan baru #{created_order['order_number']}\n"
                        f"{order.customer_name}\n"
                        f"{order.delivery_address}\n"
                        f"RM{total_amount:.2f}"
            )

        # 8. Create notification for owner
        website_result = await _db(supabase.table("websites").select("user_id, business_name").eq("id", order.website_id).single())
        if website_result.data:
            owner_id = website_result.data["user_id"]
            await create_notification(
                supabase=supabase,
                user_type="owner",
                user_id=owner_id,
                website_id=order.website_id,
                order_id=order_id,
                conversation_id=conversation_id,
                notif_type="new_order",
                title="Pesanan Baru!",
                body=f"{order.customer_name} - RM{total_amount:.2f}"
            )

            # NEW: Send WhatsApp notification to owner
            try:
                # Get owner's phone number
                owner_profile = await _db(supabase.table("profiles").select("phone").eq("id", owner_id).single())
                if owner_profile.data and owner_profile.data.get("phone"):
                    notify_owner_new_order(
                        owner_phone=owner_profile.data["phone"],
                        order_number=created_order['order_number'],
                        customer_name=order.customer_name,
                        customer_phone=order.customer_phone,
                        total_amount=float(total_amount),
                        items=order_items_data,
                        delivery_address=order.delivery_address
                    )
                    logger.info(f"📱 WhatsApp notification sent to owner for order {created_order['order_number']}")
            except Exception as wa_error:
                logger.warning(f"⚠️ Failed to send WhatsApp to owner: {wa_error}")
                # Don't fail the order creation if WhatsApp fails

        # 8b. Send WhatsApp confirmation to customer with tracking link
        try:
            restaurant_name = website_result.data.get("business_name", "Restoran") if website_result.data else "Restoran"
            notify_customer_order_placed(
                customer_phone=order.customer_phone,
                order_number=created_order['order_number'],
                restaurant_name=restaurant_name,
                total_amount=float(total_amount),
            )
            logger.info(f"📱 WhatsApp confirmation sent to customer for order {created_order['order_number']}")
        except Exception as wa_error:
            logger.warning(f"⚠️ Failed to send WhatsApp to customer: {wa_error}")
            # Don't fail the order creation if WhatsApp fails

        logger.info(f"✅ Order created: {created_order['order_number']} - Total: RM{total_amount}")

        # 9. Return created order with conversation_id and customer_id
        result = convert_db_row_to_dict(created_order)
        result["conversation_id"] = conversation_id
        result["customer_id"] = customer_id
        # Lets this browser recognise the same customer next time without
        # the phone number alone unlocking anything (see scoped_access).
        result["customer_token"] = scoped_access.issue_customer_proof(
            order.website_id, order.customer_phone, order.customer_name, order.delivery_address
        )
        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating order: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create order: {str(e)}"
        )


@router.get("/orders/my")
def get_my_orders(
    status_filter: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Get all orders for the authenticated user's websites.
    Uses backend-token auth (JWT) to identify user, then fetches
    orders with order_items joined.
    """
    try:
        # 1. Extract user_id from JWT payload ("sub" claim)
        user_id = current_user.get("sub")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token: missing user ID",
            )

        # 2. Get all website IDs owned by this user
        websites_response = (
            supabase.table("websites")
            .select("id")
            .eq("user_id", user_id)
            .execute()
        )

        # No websites = no orders (not an error)
        if not websites_response.data:
            return {"orders": [], "total": 0, "limit": limit, "offset": offset}

        website_ids = [w["id"] for w in websites_response.data]

        # 3. Count total matching orders (for pagination metadata)
        count_query = (
            supabase.table("delivery_orders")
            .select("id", count="exact")
            .in_("website_id", website_ids)
        )
        if status_filter:
            count_query = count_query.eq("status", status_filter)
        count_response = count_query.execute()
        total = count_response.count if count_response.count is not None else len(count_response.data or [])

        # 4. Fetch orders with order_items joined, paginated
        query = (
            supabase.table("delivery_orders")
            .select("*, order_items(id, item_name, quantity, unit_price, total_price)")
            .in_("website_id", website_ids)
            .order("created_at", desc=True)
            .range(offset, offset + limit - 1)
        )

        if status_filter:
            query = query.eq("status", status_filter)

        orders_response = query.execute()

        orders = [convert_db_row_to_dict(o) for o in (orders_response.data or [])]

        return {
            "orders": orders,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching user orders: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch orders: {str(e)}",
        )


@router.get("/orders/{order_number}/track")
async def track_order(
    order_number: str,
    request: Request,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Track order status for customer widget - used by polling

    **Public endpoint** - the order reference is what lets a customer
    follow an order. References of new orders are random. Orders with an
    older counted reference keep their progress view, but contact and
    address details are left out once the order is no longer fresh.
    """
    pace_order_lookup(request, order_number)
    try:
        logger.info(f"[TRACK] Fetching order: {order_number}")

        # Only select columns that EXIST in the delivery_orders table
        # Note: updated_at does NOT exist, and it's delivery_address NOT customer_address
        response = await _db(supabase.table("delivery_orders").select(
            "id, order_number, status, created_at, confirmed_at, "
            "customer_name, customer_phone, customer_email, delivery_address, "
            "total_amount, subtotal, delivery_fee, payment_method, "
            "rider_id, website_id, delivery_latitude, delivery_longitude, "
            "estimated_delivery_time"
        ).eq("order_number", order_number))

        if not response.data:
            logger.warning(f"[TRACK] Order not found: {order_number}")
            count_order_lookup(request, order_number)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

        order = response.data[0]
        count_order_lookup(request, order_number, order.get("website_id"))
        order_id = order['id']
        logger.info(f"[TRACK] Order found, status: {order.get('status')}")

        # Get order items
        items_response = await _db(supabase.table("order_items").select(
            "id, order_id, menu_item_id, item_name, quantity, unit_price, total_price, options, notes"
        ).eq("order_id", order_id))
        items = items_response.data if items_response.data else []

        # Get status history
        history_response = await _db(supabase.table("order_status_history").select(
            "id, order_id, status, notes, updated_by, created_at"
        ).eq("order_id", order_id).order("created_at"))
        status_history = history_response.data if history_response.data else []

        dine_in_table = (
            parse_dine_in_label(order.get("delivery_address"))
            if not order.get("delivery_latitude")
            else None
        )
        discount_total = round(max(
            float(order.get("subtotal") or 0)
            + float(order.get("delivery_fee") or 0)
            - float(order.get("total_amount") or 0),
            0.0,
        ), 2)

        result = {
            "order": {
                "id": order["id"],
                "order_number": order["order_number"],
                "status": order["status"],
                "created_at": order.get("created_at"),
                "confirmed_at": order.get("confirmed_at"),
                "customer_name": order.get("customer_name"),
                "customer_phone": order.get("customer_phone"),
                "customer_email": order.get("customer_email"),
                "delivery_address": order.get("delivery_address"),
                "total_amount": float(order.get("total_amount", 0)) if order.get("total_amount") else 0,
                "delivery_fee": float(order.get("delivery_fee", 0)) if order.get("delivery_fee") else 0,
                "subtotal": float(order.get("subtotal", 0)) if order.get("subtotal") else 0,
                "payment_method": order.get("payment_method"),
                "rider_id": order.get("rider_id"),
                "website_id": order.get("website_id"),
                "delivery_latitude": float(order.get("delivery_latitude")) if order.get("delivery_latitude") else None,
                "delivery_longitude": float(order.get("delivery_longitude")) if order.get("delivery_longitude") else None,
                "estimated_delivery_time": order.get("estimated_delivery_time"),
                # Derived from columns this query already selects, so the
                # tracking page keeps working before migrations 063/064.
                "order_type": "dine_in" if dine_in_table else "delivery",
                "table_number": dine_in_table,
                "discount_total": discount_total,
            },
            "items": items,
            "status_history": status_history,
            "rider": None,
            "rider_location": None,
            "eta_minutes": order.get("estimated_delivery_time", 30)
        }

        # Fetch rider info if assigned
        if order.get("rider_id"):
            try:
                rider_response = await _db(supabase.table("riders").select(
                    "id, name, phone, photo_url, vehicle_type, vehicle_plate, rating, "
                    "current_latitude, current_longitude, last_location_update"
                ).eq("id", order["rider_id"]))

                if rider_response.data:
                    rider = rider_response.data[0]
                    result["rider"] = rider
                    logger.info(f"[TRACK] Rider found: {rider.get('name')}")

                    # Build rider_location if GPS available
                    if rider.get('current_latitude') and rider.get('current_longitude'):
                        result["rider_location"] = {
                            "latitude": rider['current_latitude'],
                            "longitude": rider['current_longitude'],
                            "recorded_at": rider.get('last_location_update')
                        }

                    # Also check rider_locations table for latest location
                    loc_response = await _db(supabase.table("rider_locations").select(
                        "latitude, longitude, recorded_at"
                    ).eq("rider_id", order["rider_id"]).order(
                        "recorded_at", desc=True
                    ).limit(1))

                    if loc_response.data:
                        result["rider_location"] = {
                            "latitude": loc_response.data[0]["latitude"],
                            "longitude": loc_response.data[0]["longitude"],
                            "recorded_at": loc_response.data[0]["recorded_at"]
                        }
                        logger.info("[TRACK] Rider location from history found")
            except Exception as rider_err:
                logger.warning(f"[TRACK] Could not fetch rider info: {rider_err}")
                # Continue without rider info

        if not order_refs.reference_shows_details(order["order_number"], order.get("created_at")):
            result["order"] = order_refs.without_personal_details(result["order"])
            result["rider"] = order_refs.rider_without_contact(result["rider"])

        logger.info(f"[TRACK] Returning result for {order_number}")
        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[TRACK] Error tracking order {order_number}: {str(e)}")
        logger.exception(e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to track order"
        )


# =====================================================
# BUSINESS ORDER MANAGEMENT ENDPOINTS
# =====================================================

@router.get("/admin/orders", response_model=List[OrderResponse])
async def get_my_business_orders(
    status_filter: Optional[str] = None,
    supabase: Client = Depends(get_supabase_rls_client),
):
    """
    Get orders for the authenticated user's websites (RLS enforced).
    """
    try:
        query = supabase.table("delivery_orders").select("*").order("created_at", desc=True)
        if status_filter:
            query = query.eq("status", status_filter)
        orders_response = query.execute()
        return [convert_db_row_to_dict(o) for o in (orders_response.data or [])]
    except Exception as e:
        logger.error(f"Error fetching authenticated business orders: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch orders: {str(e)}",
        )


@router.get("/orders/business/{user_id}", response_model=List[OrderResponse])
def get_business_orders(
    user_id: str,
    status_filter: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client)
):
    """
    Get all orders for websites owned by a user

    **Authenticated endpoint** - a business owner can read their own orders
    only. The path's user_id must be the signed-in user: it used to be
    trusted as given, so anyone who knew a merchant's id could read that
    merchant's customers' names, phones and addresses.
    """
    if _caller_id(current_user) != str(user_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bukan akaun anda",
        )

    try:
        # 1. Get all websites owned by this user
        websites_response = supabase.table("websites").select("id").eq(
            "user_id", user_id
        ).execute()

        if not websites_response.data:
            return []

        website_ids = [w['id'] for w in websites_response.data]

        # 2. Get all orders for these websites
        query = supabase.table("delivery_orders").select("*").in_(
            "website_id", website_ids
        ).order("created_at", desc=True)

        if status_filter:
            query = query.eq("status", status_filter)

        orders_response = query.execute()

        orders = [convert_db_row_to_dict(o) for o in orders_response.data]

        return orders

    except Exception as e:
        logger.error(f"Error fetching business orders: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch orders: {str(e)}"
        )


@router.put("/admin/orders/{order_id}/status", response_model=OrderResponse)
async def update_order_status_admin(
    order_id: str,
    status_update: OrderStatusUpdate,
    supabase: Client = Depends(get_supabase_rls_client),
):
    """
    Update order status (RLS enforced).
    """
    try:
        # 1. Get current order (RLS will restrict)
        order_response = supabase.table("delivery_orders").select("*").eq("id", order_id).execute()
        if not order_response.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

        current_order = order_response.data[0]
        new_status = status_update.status.value

        # 2. Prepare update data with timestamp
        update_data = {"status": new_status}
        timestamp_field = f"{new_status}_at"
        if timestamp_field in [
            "confirmed_at",
            "preparing_at",
            "ready_at",
            "picked_up_at",
            "delivered_at",
            "completed_at",
            "cancelled_at",
        ]:
            update_data[timestamp_field] = datetime.utcnow().isoformat()

        updated_response = supabase.table("delivery_orders").update(update_data).eq("id", order_id).execute()
        if not updated_response.data:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update order status")

        # Also insert explicit history row (in addition to DB trigger), so Phase 1 admin UI works
        # even if triggers are disabled in some environments.
        try:
            supabase.table("order_status_history").insert(
                {
                    "order_id": order_id,
                    "status": new_status,
                    "notes": status_update.notes,
                    "updated_by": "business",
                }
            ).execute()
        except Exception as history_err:
            logger.warning(f"⚠️ Could not insert order_status_history (continuing): {history_err}")

        logger.info(
            f"✅ Order {current_order.get('order_number')} status updated: {current_order.get('status')} → {new_status}"
        )

        # NEW: Send WhatsApp notification to customer on status changes
        if new_status in ['confirmed', 'ready', 'picked_up', 'delivering', 'delivered']:
            try:
                # Get rider info if available
                rider_name = None
                rider_phone = None
                if current_order.get('rider_id'):
                    rider_resp = supabase.table("riders").select("name, phone").eq("id", current_order['rider_id']).single().execute()
                    if rider_resp.data:
                        rider_name = rider_resp.data.get('name')
                        rider_phone = rider_resp.data.get('phone')

                notify_customer_status_update(
                    customer_phone=current_order['customer_phone'],
                    order_number=current_order['order_number'],
                    status=new_status,
                    rider_name=rider_name,
                    rider_phone=rider_phone,
                    eta_minutes=15  # TODO: Calculate based on GPS distance
                )
                logger.info(f"📱 WhatsApp status update sent to customer for order {current_order['order_number']}")
            except Exception as wa_error:
                logger.warning(f"⚠️ Failed to send WhatsApp to customer: {wa_error}")
                # Don't fail the status update if WhatsApp fails

        return convert_db_row_to_dict(updated_response.data[0])

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating order status (admin): {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update order status: {str(e)}",
        )


# Legal order-status transitions (audit C3). Keys are the current status; the
# set is the statuses a business owner may move the order to next. Terminal
# states (completed/cancelled/rejected) allow no outbound transition. Setting a
# status equal to the current one is treated as an idempotent no-op.
ALLOWED_ORDER_TRANSITIONS = {
    "pending":    {"confirmed", "cancelled", "rejected"},
    "confirmed":  {"preparing", "assigned", "cancelled"},
    "assigned":   {"preparing", "ready", "cancelled"},
    "preparing":  {"ready", "cancelled"},
    "ready":      {"picked_up", "delivering", "cancelled"},
    "picked_up":  {"delivering", "delivered"},
    "delivering": {"delivered"},
    "delivered":  {"completed"},
    "completed":  set(),
    "cancelled":  set(),
    "rejected":   set(),
}

# Dine-in orders (table QR, migration 064) have no rider leg: the kitchen
# marks the food ready and the order is completed when it is served.
DINE_IN_ORDER_TRANSITIONS = {
    "pending":   {"confirmed", "cancelled", "rejected"},
    "confirmed": {"preparing", "ready", "cancelled"},
    "preparing": {"ready", "cancelled"},
    "ready":     {"completed", "cancelled"},
    "completed": set(),
    "cancelled": set(),
    "rejected":  set(),
}


def allowed_order_transitions(order: dict) -> dict:
    """The transition table that applies to this order's type."""
    if (order or {}).get("order_type") == "dine_in":
        return DINE_IN_ORDER_TRANSITIONS
    return ALLOWED_ORDER_TRANSITIONS


@router.put("/orders/{order_id}/status", response_model=OrderResponse)
def update_order_status(
    order_id: str,
    status_update: OrderStatusUpdate,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Update order status — business owner only.

    Hardened (audit C3): previously this endpoint had NO authentication and used
    the service-role client, so anyone on the internet could flip any order to
    any status. It now requires a valid JWT, verifies the caller owns the
    website the order belongs to, and enforces a legal-transition state machine
    (see ALLOWED_ORDER_TRANSITIONS).

    Status flow: pending → confirmed → preparing → ready → picked_up →
    delivering → delivered → completed (cancelled/rejected are terminal).
    """
    try:
        user_id = current_user.get("sub") or current_user.get("id")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User ID not found in token",
            )

        # 1. Get current order
        order_response = supabase.table("delivery_orders").select("*").eq(
            "id", order_id
        ).execute()

        if not order_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Order not found"
            )

        current_order = order_response.data[0]

        # 2. Ownership: the caller must own the website this order belongs to.
        order_website_id = current_order.get("website_id")
        website_check = supabase.table("websites").select("id").eq(
            "id", order_website_id
        ).eq("user_id", user_id).execute()
        if not website_check.data:
            logger.warning(
                f"[Order STATUS] User {user_id} attempted to update order "
                f"{order_id} on unowned website {order_website_id}"
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: You don't own this order"
            )

        current_status = current_order.get("status")
        new_status = status_update.status.value

        # 3. Legal-transition check (idempotent no-op when unchanged).
        if new_status != current_status:
            allowed = allowed_order_transitions(current_order).get(current_status, set())
            if new_status not in allowed:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Illegal status transition: {current_status} → {new_status}"
                    ),
                )

        # 4. Prepare update data with timestamp
        update_data = {"status": new_status}
        timestamp_field = f"{new_status}_at"
        if timestamp_field in ['confirmed_at', 'preparing_at', 'ready_at', 'picked_up_at', 'delivered_at', 'completed_at', 'cancelled_at']:
            update_data[timestamp_field] = datetime.utcnow().isoformat()

        # 5. Update order status
        updated_response = supabase.table("delivery_orders").update(
            update_data
        ).eq("id", order_id).execute()

        if not updated_response.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update order status"
            )

        # 6. Add to status history
        history_data = {
            "order_id": order_id,
            "status": new_status,
            "notes": status_update.notes,
            "updated_by": "business"
        }
        supabase.table("order_status_history").insert(history_data).execute()

        logger.info(f"✅ Order {current_order['order_number']} status updated: {current_status} → {new_status}")

        return convert_db_row_to_dict(updated_response.data[0])

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating order status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update order status: {str(e)}"
        )


@router.put("/admin/orders/{order_id}/assign-rider", response_model=OrderResponse)
async def assign_rider_to_order(
    order_id: str,
    payload: AssignRiderRequest,
    supabase: Client = Depends(get_supabase_rls_client),
):
    """
    Assign (or unassign) a rider to an order (RLS enforced).

    Allows riders that:
    - Belong to the same website as the order
    - Are shared riders (NULL website_id)
    - Belong to any website owned by the same user (multi-site owners)

    Sends WhatsApp notification to rider when assigned.
    """
    try:
        # Get full order details for WhatsApp notification
        order_resp = supabase.table("delivery_orders").select(
            "id, order_number, website_id, customer_name, customer_phone, "
            "delivery_address, total_amount"
        ).eq("id", order_id).execute()

        if not order_resp.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
        order = order_resp.data[0]

        rider_id = payload.rider_id
        rider_info = None

        if rider_id:
            # Get full rider details for notification
            rider_resp = supabase.table("riders").select(
                "id, website_id, is_active, name, phone"
            ).eq("id", rider_id).execute()

            if not rider_resp.data:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid rider")
            rider_info = rider_resp.data[0]

            if not rider_info.get("is_active", True):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Rider is inactive")

            # Validate rider belongs to the same owner's network
            rider_website_id = rider_info.get("website_id")
            order_website_id = order.get("website_id")

            # Allow shared riders (NULL website_id)
            if rider_website_id is None:
                logger.info(f"✅ Shared rider {rider_info.get('name')} can be assigned to any order")
            elif str(rider_website_id) == str(order_website_id):
                logger.info(f"✅ Rider {rider_info.get('name')} belongs to same website as order")
            else:
                # Check if both websites belong to the same owner
                order_website_resp = supabase.table("websites").select("user_id").eq("id", order_website_id).execute()
                rider_website_resp = supabase.table("websites").select("user_id").eq("id", rider_website_id).execute()

                if not order_website_resp.data or not rider_website_resp.data:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Rider does not belong to this website")

                order_owner = order_website_resp.data[0].get("user_id")
                rider_owner = rider_website_resp.data[0].get("user_id")

                if order_owner != rider_owner:
                    logger.warning(f"❌ Rider {rider_info.get('name')} (owner: {rider_owner}) cannot be assigned to order from website owned by {order_owner}")
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Rider does not belong to this website")

                logger.info(f"✅ Rider {rider_info.get('name')} belongs to same owner's network, allowing assignment")

        updated = supabase.table("delivery_orders").update({"rider_id": rider_id}).eq("id", order_id).execute()
        if not updated.data:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to assign rider")

        # Optional history note
        try:
            supabase.table("order_status_history").insert(
                {
                    "order_id": order_id,
                    "status": updated.data[0].get("status", "pending"),
                    "notes": "Rider assigned" if rider_id else "Rider unassigned",
                    "updated_by": "business",
                }
            ).execute()
        except Exception as history_err:
            logger.warning(f"⚠️ Could not insert order_status_history for rider assignment (continuing): {history_err}")

        logger.info(f"✅ Rider assignment updated for order {order.get('order_number')}: rider_id={rider_id}")

        # NEW: Send WhatsApp notification to rider
        if rider_id and rider_info:
            try:
                notify_rider_assigned(
                    rider_phone=rider_info['phone'],
                    rider_name=rider_info['name'],
                    order_number=order['order_number'],
                    customer_name=order['customer_name'],
                    customer_phone=order['customer_phone'],
                    delivery_address=order['delivery_address'],
                    total_amount=order['total_amount']
                )
                logger.info(f"📱 WhatsApp notification sent to rider {rider_info['name']} for order {order['order_number']}")
            except Exception as wa_error:
                logger.warning(f"⚠️ Failed to send WhatsApp to rider: {wa_error}")
                # Don't fail the assignment if WhatsApp fails

        # Return response with WhatsApp notification info
        response_data = convert_db_row_to_dict(updated.data[0])

        # Add WhatsApp notification details if rider was assigned
        if rider_id and rider_info:
            # Format phone number for WhatsApp (remove non-digits)
            rider_phone = rider_info.get('phone', '').replace('+', '').replace(' ', '').replace('-', '')

            # Create WhatsApp message
            message = (
                f"🛵 *Pesanan Baru!*\n\n"
                f"Order: #{order.get('order_number')}\n"
                f"Pelanggan: {order.get('customer_name')}\n"
                f"Telefon: {order.get('customer_phone')}\n"
                f"Alamat: {order.get('delivery_address')}\n"
                f"Jumlah: RM {order.get('total_amount', 0):.2f}\n\n"
                f"Buka rider app: https://binaapp.my/rider\n"
                f"Login dengan Rider ID anda untuk lihat pesanan."
            )

            # URL encode the message
            import urllib.parse
            encoded_message = urllib.parse.quote(message)

            # Add WhatsApp link to response
            response_data['whatsapp_notification'] = {
                'rider_name': rider_info.get('name'),
                'rider_phone': rider_phone,
                'whatsapp_link': f"https://wa.me/{rider_phone}?text={encoded_message}",
                'message_preview': message
            }

        return response_data

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error assigning rider: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to assign rider: {str(e)}",
        )


@router.get("/admin/websites/{website_id}/riders", response_model=List[RiderResponse])
async def list_riders(
    website_id: str,
    include_inactive: bool = False,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_rider_admin_client),
):
    """
    List riders for a website (Admin endpoint).

    Uses service role when available and falls back to RLS with user JWT.
    This keeps riders visible even when the service role key is missing.
    """
    try:
        user_id = current_user.get("sub") or current_user.get("id")
        if not user_id:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User ID not found in token")

        logger.info(f"[Rider LIST] Checking ownership - user_id={user_id}, website_id={website_id}")
        website_check = supabase.table("websites").select("id, user_id").eq("id", website_id).eq("user_id", user_id).execute()
        logger.info(f"[Rider LIST] Website ownership check result: {website_check.data}")

        if not website_check.data:
            # Check if website exists at all
            website_exists = supabase.table("websites").select("id, user_id").eq("id", website_id).execute()
            if website_exists.data:
                logger.warning(f"[Rider LIST] Website {website_id} exists but belongs to user {website_exists.data[0].get('user_id')} (not {user_id})")
            else:
                logger.warning(f"[Rider LIST] Website {website_id} does not exist in database")

            logger.warning(f"[Rider LIST] User {user_id} attempted to access riders for unauthorized website: {website_id}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: You don't own this website"
            )

        logger.info(f"[Rider LIST] user_id={user_id} website_id={website_id}")

        # Riders are a shared pool across all outlets owned by the same account
        # owner — any rider can be assigned to any of the owner's orders. So
        # resolve the owner from the current outlet, then return every active
        # rider belonging to ANY website owned by that same user. Mirrors the
        # aggregation already done client-side in ProfileHub.
        owner_websites = (
            supabase.table("websites").select("id").eq("user_id", user_id).execute()
        )
        owner_website_ids = [w["id"] for w in (owner_websites.data or []) if w.get("id")]
        logger.info(
            f"[Rider LIST] Owner {user_id} owns {len(owner_website_ids)} websites"
        )

        # Scope strictly to the owner's outlets. A rider with website_id IS NULL
        # belongs to no account, so including it here would leak that rider into
        # every other tenant's picker — multi-tenant safety, not just hygiene.
        if not owner_website_ids:
            riders_data: list = []
        else:
            # The order screens only want riders that can be assigned. The
            # rider management screen passes include_inactive: a rider the
            # owner switched off used to vanish from every list, so it could
            # never be switched back on or deleted while it still used up a
            # rider slot of the plan.
            riders_query = (
                supabase.table("riders")
                .select("*")
                .in_("website_id", owner_website_ids)
            )
            if not include_inactive:
                riders_query = riders_query.eq("is_active", True)
            resp = riders_query.order("created_at", desc=True).execute()
            riders_data = resp.data or []

        logger.info(f"[Rider LIST] Found {len(riders_data)} riders")
        if riders_data:
            logger.info(f"[Rider LIST] Rider IDs: {[r.get('id', 'unknown') for r in riders_data]}")
            logger.info(f"[Rider LIST] Rider names: {[r.get('name', 'unknown') for r in riders_data]}")
            logger.info(f"[Rider LIST] Rider website_ids: {[r.get('website_id', 'NULL') for r in riders_data]}")
        else:
            logger.warning(f"[Rider LIST] No riders found for owner={user_id}")

        return [convert_db_row_to_dict(r) for r in riders_data]
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Rider LIST] Error listing riders: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list riders: {str(e)}",
        )


@router.post("/admin/websites/{website_id}/riders", response_model=RiderResponse)
async def create_rider(
    website_id: str,
    rider: RiderCreateBusiness,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_rider_admin_client),
    _limit_check: dict = Depends(SubscriptionGuard.check_limit("add_rider")),
):
    """
    Create a rider for a website (Admin endpoint).

    Uses service role when available and falls back to RLS with user JWT.
    This keeps rider creation working even when the service role key is missing.

    Quota: gated by SubscriptionGuard.check_limit("add_rider"), mirroring
    create_website. Free/Starter/Basic have riders_limit=0, so a rider can only
    be created against a purchased `rider` addon credit (or the Pro plan's 10
    base slots). When the slot comes from an addon credit, the credit is
    consumed below. Note: rider counts are read live from the `riders` table
    (get_actual_resource_counts), so the INSERT itself is the count increment —
    no increment_usage("add_rider") call is needed (that action isn't tracked
    in usage_tracking and the call would be a silent no-op).
    """
    try:
        user_id = current_user.get("sub") or current_user.get("id")
        if not user_id:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User ID not found in token")

        website_check = supabase.table("websites").select("id").eq("id", website_id).eq("user_id", user_id).execute()
        if not website_check.data:
            logger.warning(f"[Rider CREATE] User {user_id} attempted to create rider for unauthorized website: {website_id}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: You don't own this website"
            )

        logger.info(f"[Rider CREATE] Creating rider for website_id: {website_id}")
        logger.info(f"[Rider CREATE] user_id={user_id} website_id={website_id}")
        logger.info(f"[Rider CREATE] Rider data: {rider.dict(exclude={'password'})}")

        data = rider.dict()
        data["website_id"] = website_id

        # Hash password before storing (SECURITY FIX)
        password = data.pop("password", None)
        if password:
            data["password_hash"] = hash_password(password)
            logger.info("[Rider CREATE] Creating rider with hashed password")

        resp = supabase.table("riders").insert(data).execute()

        if not resp.data:
            logger.error("[Rider CREATE] Failed - no data returned from insert")
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to create rider")

        created_rider = resp.data[0]
        logger.info(f"[Rider CREATE] ✅ Successfully created rider with ID: {created_rider.get('id', 'unknown')}")
        logger.info(f"[Rider CREATE] Created rider name: {created_rider.get('name', 'unknown')}")
        logger.info(f"[Rider CREATE] Created rider website_id: {created_rider.get('website_id', 'unknown')}")

        # Immediately verify the rider exists by querying it back
        verify_resp = supabase.table("riders").select("*").eq("id", created_rider.get('id')).execute()
        if verify_resp.data:
            logger.info("[Rider CREATE] ✅ Verification successful - rider exists in database")
        else:
            logger.warning("[Rider CREATE] ⚠️ Verification failed - rider not found immediately after creation")

        # If this rider slot came from a purchased addon (the guard reported the
        # base plan limit was already reached), consume one `rider` credit so it
        # actually depletes — mirrors create_website's use_addon_credit("website").
        # Best-effort: a tracking failure must not undo a successfully created rider.
        try:
            if _limit_check and _limit_check.get("using_addon"):
                await subscription_service.use_addon_credit(user_id, "rider")
                logger.info(f"🧾 Consumed rider addon credit for user {user_id}")
        except Exception as usage_err:
            logger.warning(f"⚠️ Rider addon credit consumption failed for user {user_id}: {usage_err}")

        return convert_db_row_to_dict(created_rider)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Rider CREATE] ❌ Error creating rider: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create rider: {str(e)}",
        )


@router.put("/riders/{rider_id}", response_model=RiderResponse)
async def update_rider(
    rider_id: str,
    update_data: RiderUpdate,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Update a rider (Admin endpoint - uses service role to bypass RLS).

    Requires a merchant JWT; the rider must belong to a website owned by the
    caller (this endpoint used to be completely unauthenticated).

    Supports updating all rider fields including password reset.
    Password will be hashed before storage.
    """
    try:
        _verify_rider_ownership(supabase, rider_id, current_user["sub"])
        # Convert to dict and filter out None values
        data = {k: v for k, v in update_data.dict().items() if v is not None}

        if not data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No valid fields to update"
            )

        # Hash password if provided
        password = data.pop("password", None)
        if password:
            data["password_hash"] = hash_password(password)
            logger.info(f"Updating rider {rider_id} with new hashed password")

        resp = supabase.table("riders").update(data).eq("id", rider_id).execute()

        if not resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Rider not found"
            )
        return convert_db_row_to_dict(resp.data[0])
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating rider: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update rider: {str(e)}",
        )


@router.put("/riders/{rider_id}/status")
async def update_rider_status(
    rider_id: str,
    status_data: dict,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Update rider status (activate/deactivate).

    Requires a merchant JWT owning the rider's website (was unauthenticated).

    Body:
    - status: "active" or "inactive"

    This is a soft delete - rider remains in database but is marked inactive.
    """
    try:
        _verify_rider_ownership(supabase, rider_id, current_user["sub"])
        new_status = status_data.get("status", "inactive")

        # Validate status value
        if new_status not in ["active", "inactive"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Status mesti 'active' atau 'inactive'"
            )

        # Update rider status
        resp = supabase.table("riders").update({
            "is_active": new_status == "active"
        }).eq("id", rider_id).execute()

        if not resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Rider tidak dijumpai"
            )

        action = "diaktifkan" if new_status == "active" else "dinyahaktifkan"
        logger.info(f"✅ Rider {rider_id} {action}")

        return {
            "success": True,
            "message": f"Rider berjaya {action}",
            "rider": convert_db_row_to_dict(resp.data[0])
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating rider status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal mengemas kini status rider: {str(e)}"
        )


@router.delete("/riders/{rider_id}")
async def delete_rider(
    rider_id: str,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Permanently delete a rider (hard delete).

    Requires a merchant JWT owning the rider's website (was unauthenticated).

    Warning: This cannot be undone. Use PUT /riders/{rider_id}/status
    for soft delete (deactivation) instead.
    """
    try:
        rider = _verify_rider_ownership(supabase, rider_id, current_user["sub"])
        rider_name = rider.get("name", "Unknown")

        _remove_rider(supabase, rider_id)

        logger.info(f"✅ Rider {rider_name} ({rider_id}) deleted permanently")

        return {
            "success": True,
            "message": f"Rider {rider_name} berjaya dipadam"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting rider: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal memadam rider: {str(e)}"
        )


def _caller_id(current_user: dict) -> str:
    """The signed-in user's id, or 401."""
    user_id = current_user.get("sub") or current_user.get("id")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User ID not found in token",
        )
    return str(user_id)


def _verify_website_owner(supabase: Client, website_id: str, user_id: str) -> None:
    """403 unless website_id belongs to user_id (zones-style ownership check)."""
    check = (
        supabase.table("websites")
        .select("id")
        .eq("id", website_id)
        .eq("user_id", user_id)
        .limit(1)
        .execute()
    )
    if not check.data:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bukan website anda",
        )


@router.get("/admin/websites/{website_id}/settings", response_model=DeliverySettingsResponse)
async def get_delivery_settings_admin(
    website_id: str,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """Get delivery settings for a website. Creates defaults if missing.

    Uses the zones auth pattern (JWT verified in FastAPI + service-role client
    + Python ownership check) because custom backend JWTs break Supabase RLS.
    """
    try:
        _verify_website_owner(
            supabase, website_id, current_user.get("sub") or current_user.get("id")
        )
        resp = supabase.table("delivery_settings").select("*").eq("website_id", website_id).execute()
        if resp.data:
            return convert_db_row_to_dict(resp.data[0])

        # Create defaults
        inserted = supabase.table("delivery_settings").insert({"website_id": website_id}).execute()
        if not inserted.data:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to initialize delivery settings")
        return convert_db_row_to_dict(inserted.data[0])
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching delivery settings (admin): {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch delivery settings: {str(e)}",
        )


@router.put("/admin/websites/{website_id}/settings", response_model=DeliverySettingsResponse)
async def update_delivery_settings_admin(
    website_id: str,
    update: DeliverySettingsUpdate,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """Update delivery settings for a website (ownership checked in Python)."""
    try:
        _verify_website_owner(
            supabase, website_id, current_user.get("sub") or current_user.get("id")
        )
        # Ensure row exists
        existing = supabase.table("delivery_settings").select("id").eq("website_id", website_id).execute()
        if not existing.data:
            supabase.table("delivery_settings").insert({"website_id": website_id}).execute()

        payload = update.dict(exclude_unset=True)
        updated = supabase.table("delivery_settings").update(payload).eq("website_id", website_id).execute()
        if not updated.data:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update delivery settings")
        return convert_db_row_to_dict(updated.data[0])
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating delivery settings (admin): {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update delivery settings: {str(e)}",
        )


# =====================================================
# WIDGET ID VALIDATION ENDPOINT
# =====================================================

@router.get("/validate-widget/{website_id}")
async def validate_widget_id(
    website_id: str,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Validate website ID for widget initialization.

    This endpoint is the SINGLE SOURCE OF TRUTH for widget ID binding.
    It verifies that the provided website_id exists in the database
    and returns the canonical ID with validation status.

    **CRITICAL**: Widgets MUST call this endpoint before initializing
    to prevent client-side UUID drift and ensure referential integrity.

    Returns:
    - valid: boolean - whether the website_id exists in database
    - website_id: string - the canonical database website.id (NOT user-provided)
    - business_name: string - the website's business name
    - status: string - website publication status
    - error: string (only if invalid) - reason for rejection

    **Public endpoint** - Used by widget bootstrap
    """
    import re

    # GUARD 1: Reject null/empty IDs immediately
    if not website_id or website_id.strip() == '':
        logger.warning("[Widget Validation] REJECTED: Empty website_id provided")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "valid": False,
                "error": "MISSING_WEBSITE_ID",
                "message": "Website ID is required for widget initialization"
            }
        )

    # GUARD 2: Validate UUID format (prevents SQL injection and malformed IDs)
    uuid_pattern = re.compile(
        r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
        re.IGNORECASE
    )
    if not uuid_pattern.match(website_id.strip()):
        logger.warning(f"[Widget Validation] REJECTED: Invalid UUID format: {website_id[:50]}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "valid": False,
                "error": "INVALID_UUID_FORMAT",
                "message": "Website ID must be a valid UUID"
            }
        )

    try:
        # GUARD 3: Verify existence in database - this is the AUTHORITATIVE check
        website_response = supabase.table("websites").select(
            "id, business_name, name, status, subdomain"
        ).eq("id", website_id.strip()).execute()

        if not website_response.data:
            logger.warning(f"[Widget Validation] REJECTED: Website not found in database: {website_id}")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "valid": False,
                    "error": "WEBSITE_NOT_FOUND",
                    "message": "No website found with this ID in database",
                    "website_id": website_id
                }
            )

        website = website_response.data[0]

        # SUCCESS: Return the CANONICAL database ID (not the user-provided one)
        # This ensures the widget always uses the database's source of truth
        canonical_id = website["id"]

        logger.info(f"[Widget Validation] APPROVED: {canonical_id} ({website.get('subdomain', 'unknown')})")

        return {
            "valid": True,
            "website_id": canonical_id,  # ALWAYS return canonical DB value
            "business_name": website.get("business_name") or website.get("name") or "Kedai",
            "subdomain": website.get("subdomain"),
            "status": website.get("status", "unknown"),
            "message": "Widget ID validated successfully"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Widget Validation] Database error validating {website_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "valid": False,
                "error": "DATABASE_ERROR",
                "message": "Failed to validate website ID"
            }
        )


@router.post("/purge-widget-cache/{website_id}")
async def purge_widget_cache(
    website_id: str,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Purge cached widget configuration for a website.

    This endpoint should be called when:
    - Website is regenerated/republished
    - Website settings are changed
    - Widget ID drift is detected

    Returns instructions for client-side cache purging.

    **Public endpoint** - Can be called by admin dashboard
    """
    import re

    # Validate UUID format
    uuid_pattern = re.compile(
        r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
        re.IGNORECASE
    )
    if not uuid_pattern.match(website_id.strip()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid website ID format"
        )

    try:
        # Verify website exists
        website_response = supabase.table("websites").select("id, subdomain").eq(
            "id", website_id
        ).execute()

        if not website_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Website not found"
            )

        website = website_response.data[0]

        logger.info(f"[Widget Cache] Purge requested for {website_id} ({website.get('subdomain')})")

        # Return cache purge instructions
        # Client-side caches that need clearing:
        return {
            "success": True,
            "website_id": website["id"],
            "subdomain": website.get("subdomain"),
            "cache_keys_to_clear": [
                f"binaapp_conv_{website_id}",
                f"binaapp_customer_id_{website_id}",
                "binaapp_customer_name",
                "binaapp_customer_phone",
                "binaapp_customer_id"
            ],
            "message": "Widget cache purge initiated. Clear localStorage keys on client."
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Widget Cache] Error purging cache for {website_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to purge cache: {str(e)}"
        )


# =====================================================
# WIDGET CONFIGURATION ENDPOINT
# =====================================================

@router.get("/config/{website_id}")
async def get_widget_config(
    website_id: str,
    response: Response,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Get widget configuration for a website.

    Returns:
    - businessType: detected from website's business_type or description
    - payment: { cod, qr, qr_image }
    - fulfillment: { delivery, pickup, delivery_fee, min_order, delivery_area, pickup_address }
    - whatsapp_number
    - business_name
    - primary_color (extracted from the site's own palette, neutral dark fallback)
    - categories (from the merchant's actual menu data)

    **Public endpoint** - Used by customer ordering widget
    """
    from app.services.business_types import (
        detect_business_type,
        get_business_config
    )

    # Widget config changes rarely — cache briefly to spare 3 DB round trips
    # per customer pageview.
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=120"

    try:
        # 1. Get website info (only select columns that exist in the table).
        # html_content is included so the widget colour can be extracted
        # from the site's own palette (response is cached 60s above).
        website_response = await _db(supabase.table("websites").select(
            "id, name, whatsapp_number, description, location_address, html_content"
        ).eq("id", website_id))

        website = None
        if website_response.data:
            website = website_response.data[0]

        # 2. Get delivery settings
        settings_response = await _db(supabase.table("delivery_settings").select("*").eq(
            "website_id", website_id
        ))

        settings = settings_response.data[0] if settings_response.data else None

        # 3. Get first active delivery zone for default fee.
        # NOTE: migration 026 recreated delivery_zones with columns
        # name / fee_cents / min_order_cents (fees stored in cents).
        zone_response = await _db(supabase.table("delivery_zones").select(
            "name, fee_cents, min_order_cents"
        ).eq("website_id", website_id).eq("active", True).order("sort_order").limit(1))

        first_zone = zone_response.data[0] if zone_response.data else None

        # 4. Determine business type
        business_type = "general"
        if website:
            if website.get("business_type"):
                business_type = website["business_type"]
            elif website.get("description"):
                business_type = detect_business_type(website["description"])
            elif website.get("name"):
                business_type = detect_business_type(website["name"])

        # 5. Get business config for feature flags/colour fallback
        biz_config = get_business_config(business_type)

        # 5b. Categories come from the merchant's ACTUAL menu data
        # (menu_categories rows), never from the static business-type
        # template categories. Empty list when the merchant has none — the
        # widget then derives tabs from item.category values or shows only
        # "Semua".
        merchant_categories = []
        try:
            # menu_categories has no slug column (migration 002) — the slug
            # is derived from the name, matching the widget's own fallback.
            cat_response = await _db(supabase.table("menu_categories").select(
                "id, name, icon"
            ).eq("website_id", website_id).eq("is_active", True).order("sort_order"))
            for cat in (cat_response.data or []):
                merchant_categories.append({
                    "id": str(cat.get("name", "")).lower().replace(" ", "-"),
                    "name": cat.get("name"),
                    "icon": cat.get("icon") or "📦",
                })
        except Exception as cat_err:
            logger.warning(f"⚠️ Could not load menu categories for widget config: {cat_err}")

        # 5c. Widget colour: extracted from the merchant site's own palette
        # (CSS variables / Tailwind config in the stored HTML); neutral dark
        # fallback when nothing can be extracted — never the business-type
        # template colour.
        from app.services.templates import resolve_widget_primary_color
        widget_primary_color = resolve_widget_primary_color(
            website.get("html_content") if website else None
        )

        # 6. Build response with all configuration needed by widget
        config = {
            "website_id": website_id,
            "business_type": business_type,
            "business_name": website.get("name", "Kedai") if website else "Kedai",
            "whatsapp_number": (
                settings.get("whatsapp_number") if settings else None
            ) or (
                website.get("whatsapp_number") if website else None
            ) or "",
            "language": website.get("language", "ms") if website else "ms",
            "primary_color": widget_primary_color,

            # Payment options
            "payment": {
                "cod": settings.get("accept_cod", True) if settings else True,
                "qr": settings.get("accept_online", False) if settings else False,
                "qr_image": settings.get("qr_payment_image") if settings else None
            },

            # Fulfillment options
            "fulfillment": {
                "delivery": settings.get("delivery_enabled", True) if settings else True,
                "delivery_fee": (float(first_zone.get("fee_cents", 500)) / 100) if first_zone else (
                    float(settings.get("default_delivery_fee", 5)) if settings else 5.0
                ),
                "min_order": (float(first_zone.get("min_order_cents", 2000)) / 100) if first_zone else (
                    float(settings.get("minimum_order", 20)) if settings else 20.0
                ),
                "delivery_area": first_zone.get("name", "") if first_zone else "",
                "pickup": settings.get("pickup_enabled", True) if settings else True,
                "pickup_address": settings.get("pickup_address") or (
                    website.get("location_address") if website else ""
                ) or ""
            },

            # Categories from the merchant's actual menu data (empty when
            # none exist) — never the business-type template categories
            "categories": merchant_categories,

            # Features for this business type
            "features": biz_config.get("features", {})
        }

        logger.info(f"✅ Widget config loaded for {website_id}: type={business_type}")
        return config

    except HTTPException:
        raise
    except Exception as e:
        # Surface real DB/schema errors instead of masking them as a 200
        # with default config (which silently hid the delivery_zones
        # schema drift). Missing data is already handled above via the
        # None checks; only genuine failures reach this handler.
        logger.error(f"Error fetching widget config for {website_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to load widget config: {str(e)}",
        )


# =====================================================
# PUBLIC ORDER MANAGEMENT (for simple business dashboards)
# =====================================================

@router.get("/website/{website_id}/orders", response_model=List[OrderResponse])
def get_website_orders(
    website_id: str,
    status_filter: Optional[str] = None,
    limit: int = 50,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Get all orders for a website (requires authentication and ownership).

    SECURITY: Only website owners can access their orders.
    """
    try:
        # SECURITY: Extract user_id from authenticated token
        user_id = current_user.get("sub") or current_user.get("id")
        if not user_id:
            raise HTTPException(status_code=401, detail="User ID not found in token")

        # SECURITY: Verify user owns this website
        website_check = supabase.table("websites").select("id").eq("id", website_id).eq("user_id", user_id).execute()
        if not website_check.data:
            logger.warning(f"User {user_id} attempted to access orders for unauthorized website: {website_id}")
            raise HTTPException(
                status_code=403,
                detail="Access denied: You don't own this website"
            )

        query = supabase.table("delivery_orders").select("*").eq(
            "website_id", website_id
        ).order("created_at", desc=True).limit(limit)

        if status_filter:
            query = query.eq("status", status_filter)

        orders_response = query.execute()
        return [convert_db_row_to_dict(o) for o in (orders_response.data or [])]
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching website orders: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch orders: {str(e)}",
        )


@router.get("/website/{website_id}/riders", response_model=List[RiderResponse])
async def get_website_riders(
    website_id: str,
    online_only: bool = False,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Get all riders for a website (requires authentication and ownership).

    SECURITY: Only website owners can access their riders.
    Phase 1: Returns basic rider info (no GPS).
    """
    try:
        # SECURITY: Extract user_id from authenticated token
        user_id = current_user.get("sub") or current_user.get("id")
        if not user_id:
            raise HTTPException(status_code=401, detail="User ID not found in token")

        # SECURITY: Verify user owns this website
        website_check = supabase.table("websites").select("id").eq("id", website_id).eq("user_id", user_id).execute()
        if not website_check.data:
            logger.warning(f"User {user_id} attempted to access riders for unauthorized website: {website_id}")
            raise HTTPException(
                status_code=403,
                detail="Access denied: You don't own this website"
            )

        query = supabase.table("riders").select("*").eq(
            "website_id", website_id
        ).eq("is_active", True).order("name")

        if online_only:
            query = query.eq("is_online", True)

        riders_response = query.execute()
        riders = [convert_db_row_to_dict(r) for r in (riders_response.data or [])]

        # Phase 1: Hide GPS coordinates
        for rider in riders:
            rider["current_latitude"] = None
            rider["current_longitude"] = None

        return riders
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching website riders: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch riders: {str(e)}",
        )


@router.post("/website/{website_id}/riders", response_model=RiderResponse)
async def create_website_rider(
    website_id: str,
    rider: RiderCreateBusiness,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_rider_admin_client),
    _limit_check: dict = Depends(SubscriptionGuard.check_limit("add_rider")),
):
    """
    Create a rider for a website (authenticated, owner-only).

    Older address of create_rider (/admin/websites/...). It used to insert
    the rider without the plan's rider limit, so calling this address
    instead of the dashboard's gave unlimited riders without buying a
    slot. Both addresses now run the same code.
    """
    return await create_rider(
        website_id=website_id,
        rider=rider,
        current_user=current_user,
        supabase=supabase,
        _limit_check=_limit_check,
    )


@router.put("/website/{website_id}/riders/{rider_id}", response_model=RiderResponse)
async def update_website_rider(
    website_id: str,
    rider_id: str,
    update_data: dict,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Update a rider for a website (owner only).

    Allowed fields: name, phone, vehicle_type, vehicle_plate, is_active, is_online.
    """
    _verify_website_owner(supabase, website_id, _caller_id(current_user))

    try:
        # Validate allowed fields
        allowed_fields = {"name", "phone", "email", "photo_url", "vehicle_type", "vehicle_plate", "vehicle_model", "is_active", "is_online"}
        filtered_data = {k: v for k, v in update_data.items() if k in allowed_fields}

        if not filtered_data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No valid fields to update"
            )

        resp = supabase.table("riders").update(filtered_data).eq(
            "id", rider_id
        ).eq("website_id", website_id).execute()

        if not resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Rider not found"
            )
        return convert_db_row_to_dict(resp.data[0])
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating rider: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update rider: {str(e)}",
        )


@router.put("/website/{website_id}/riders/{rider_id}/status")
async def update_website_rider_status(
    website_id: str,
    rider_id: str,
    status_data: dict,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Update rider status for a website (activate/deactivate). Owner only.

    Body:
    - status: "active" or "inactive"
    """
    _verify_website_owner(supabase, website_id, _caller_id(current_user))

    try:
        new_status = status_data.get("status", "inactive")

        if new_status not in ["active", "inactive"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Status mesti 'active' atau 'inactive'"
            )

        resp = supabase.table("riders").update({
            "status": new_status,
            "is_active": new_status == "active"
        }).eq("id", rider_id).eq("website_id", website_id).execute()

        if not resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Rider tidak dijumpai"
            )

        action = "diaktifkan" if new_status == "active" else "dinyahaktifkan"
        logger.info(f"✅ Rider {rider_id} {action}")

        return {
            "success": True,
            "message": f"Rider berjaya {action}",
            "rider": convert_db_row_to_dict(resp.data[0])
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating rider status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal mengemas kini status rider: {str(e)}"
        )


@router.delete("/website/{website_id}/riders/{rider_id}")
async def delete_website_rider(
    website_id: str,
    rider_id: str,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Permanently delete a rider for a website. Owner only.
    """
    _verify_website_owner(supabase, website_id, _caller_id(current_user))

    try:
        check_resp = supabase.table("riders").select("id, name").eq(
            "id", rider_id
        ).eq("website_id", website_id).execute()

        if not check_resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Rider tidak dijumpai"
            )

        rider_name = check_resp.data[0].get("name", "Unknown")

        _remove_rider(supabase, rider_id)

        logger.info(f"✅ Rider {rider_name} ({rider_id}) deleted")

        return {
            "success": True,
            "message": f"Rider {rider_name} berjaya dipadam"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting rider: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal memadam rider: {str(e)}"
        )


@router.put("/orders/{order_id}/assign-rider", response_model=OrderResponse)
async def assign_rider_to_order_public(
    order_id: str,
    payload: AssignRiderRequest,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Assign (or unassign) a rider to an order. Only the owner of the order's
    website may do this (it used to be open to anyone who had an order id).

    Allows riders that:
    - Belong to the same website as the order
    - Are shared riders (NULL website_id)
    - Belong to any website owned by the same user (multi-site owners)
    """
    try:
        order_resp = supabase.table("delivery_orders").select(
            "id, order_number, website_id, status, delivery_address, delivery_latitude"
        ).eq("id", order_id).execute()

        if not order_resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Order not found"
            )
        order = order_resp.data[0]
        _verify_website_owner(supabase, order.get("website_id"), _caller_id(current_user))

        rider_id = payload.rider_id
        new_status = order.get("status")

        if rider_id:
            # A rider on an order that is over, or on a table order, would
            # get a delivery job (with the customer's phone) that does not
            # exist. Taking a rider OFF such an order stays allowed.
            if new_status in FINISHED_ORDER_STATUSES:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Pesanan ini sudah selesai atau dibatalkan. Rider tidak boleh ditugaskan.",
                )
            if _is_dine_in_order(order):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Pesanan makan di kedai tidak memerlukan rider.",
                )

            rider_resp = supabase.table("riders").select(
                "id, name, phone, website_id, is_active"
            ).eq("id", rider_id).execute()

            if not rider_resp.data:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid rider"
                )
            rider = rider_resp.data[0]

            if not rider.get("is_active", True):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Rider is inactive"
                )

            # Validate rider belongs to the same owner's network
            rider_website_id = rider.get("website_id")
            order_website_id = order.get("website_id")

            # Allow shared riders (NULL website_id)
            if rider_website_id is None:
                logger.info(f"✅ Shared rider {rider.get('name')} can be assigned to any order")
            elif str(rider_website_id) == str(order_website_id):
                logger.info(f"✅ Rider {rider.get('name')} belongs to same website as order")
            else:
                # Check if both websites belong to the same owner
                order_website_resp = supabase.table("websites").select("user_id").eq("id", order_website_id).execute()
                rider_website_resp = supabase.table("websites").select("user_id").eq("id", rider_website_id).execute()

                if not order_website_resp.data or not rider_website_resp.data:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Rider does not belong to this website"
                    )

                order_owner = order_website_resp.data[0].get("user_id")
                rider_owner = rider_website_resp.data[0].get("user_id")

                if order_owner != rider_owner:
                    logger.warning(f"❌ Rider {rider.get('name')} (owner: {rider_owner}) cannot be assigned to order from website owned by {order_owner}")
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Rider does not belong to this website"
                    )

                logger.info(f"✅ Rider {rider.get('name')} belongs to same owner's network, allowing assignment")

            # Auto-advance status to "ready" or "picked_up" if still preparing
            if new_status in ("pending", "confirmed", "preparing"):
                new_status = "ready"

            logger.info(f"✅ Assigning rider {rider.get('name')} to order {order.get('order_number')}")

        update_data = {"rider_id": rider_id}
        if new_status != order.get("status"):
            update_data["status"] = new_status

        updated = supabase.table("delivery_orders").update(update_data).eq(
            "id", order_id
        ).execute()

        if not updated.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to assign rider"
            )

        # Add to status history
        try:
            note = f"Rider assigned: {rider.get('name')}" if rider_id else "Rider unassigned"
            supabase.table("order_status_history").insert({
                "order_id": order_id,
                "status": updated.data[0].get("status", "pending"),
                "notes": note,
                "updated_by": "business",
            }).execute()
        except Exception as history_err:
            logger.warning(f"⚠️ Could not insert order_status_history: {history_err}")

        # Get conversation_id by looking up chat_conversations via order_id
        # Note: delivery_orders does NOT have conversation_id column
        conv_lookup = supabase.table("chat_conversations").select("id").eq("order_id", order_id).execute()
        conversation_id = conv_lookup.data[0]["id"] if conv_lookup.data else None

        if conversation_id and rider_id:
            # Add rider to conversation
            try:
                supabase.table("chat_conversations").update({
                    "rider_id": rider_id
                }).eq("id", conversation_id).execute()
            except Exception as conv_err:
                logger.warning(f"⚠️ Could not update conversation with rider: {conv_err}")

            # Send system message
            await send_system_message(
                supabase=supabase,
                conversation_id=conversation_id,
                content=f"Rider ditugaskan: {rider.get('name')}\n{rider.get('phone', '')}"
            )

            # Notify rider
            await create_notification(
                supabase=supabase,
                user_type="rider",
                user_id=rider_id,
                website_id=order.get("website_id"),
                order_id=order_id,
                conversation_id=conversation_id,
                notif_type="order_assigned",
                title="Pesanan Baru Ditugaskan!",
                body=f"Hantar ke: #{order.get('order_number')}"
            )

        logger.info(f"✅ Rider assignment updated for order {order.get('order_number')}")
        return convert_db_row_to_dict(updated.data[0])

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error assigning rider: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to assign rider: {str(e)}",
        )


# NOTE (audit C3): the duplicate, unauthenticated `update_order_status_public`
# endpoint that also registered PUT /orders/{order_id}/status was REMOVED. It
# shadowed nothing useful (the authenticated handler above wins route matching)
# and was an open door to mutate any order via the service-role client. The
# status→chat-message notification it carried is handled by the admin status
# endpoint's notification path.


# =====================================================
# ENHANCED TRACKING WITH RIDER STATUS
# =====================================================

@router.get("/orders/{order_number}/status")
async def get_order_status_simple(
    order_number: str,
    request: Request,
    supabase: Client = Depends(get_supabase_client)
):
    """
    Get simplified order status for quick checks.

    Returns essential tracking info including rider assignment status.
    """
    pace_order_lookup(request, order_number)
    try:
        order_response = await _db(supabase.table("delivery_orders").select(
            "id, order_number, status, rider_id, customer_name, total_amount, "
            "created_at, estimated_delivery_time, website_id"
        ).eq("order_number", order_number))

        if not order_response.data:
            count_order_lookup(request, order_number)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Order not found"
            )

        order = order_response.data[0]
        count_order_lookup(request, order_number, order.get("website_id"))

        # Get rider info if assigned
        rider_info = None
        if order.get("rider_id"):
            rider_response = await _db(supabase.table("riders").select(
                "id, name, phone, vehicle_type, vehicle_plate"
            ).eq("id", order["rider_id"]))

            if rider_response.data:
                rider_info = rider_response.data[0]

        if not order_refs.reference_shows_details(order["order_number"], order.get("created_at")):
            rider_info = order_refs.rider_without_contact(rider_info)

        return {
            "order_number": order["order_number"],
            "status": order["status"],
            "has_rider": order.get("rider_id") is not None,
            "rider": rider_info,
            "total_amount": float(order["total_amount"]) if order.get("total_amount") else None,
            "estimated_delivery_time": order.get("estimated_delivery_time"),
            "created_at": order["created_at"],
            "status_message": get_status_message(order["status"], rider_info is not None)
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting order status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get order status"
        )


def get_status_message(status: str, has_rider: bool) -> str:
    """Get human-readable status message in Malay"""
    messages = {
        "pending": "Pesanan anda sedang menunggu pengesahan",
        "confirmed": "Pesanan disahkan! Sedang diproses",
        "preparing": "Makanan sedang disediakan",
        "ready": "Pesanan siap! Menunggu rider" if not has_rider else "Pesanan siap untuk diambil rider",
        "picked_up": "Rider sudah ambil pesanan anda",
        "delivering": "Pesanan dalam perjalanan ke lokasi anda",
        "delivered": "Pesanan telah dihantar! Selamat menikmati",
        "completed": "Pesanan selesai. Terima kasih!",
        "cancelled": "Pesanan dibatalkan",
        "rejected": "Pesanan tidak dapat diproses"
    }
    return messages.get(status, "Status tidak diketahui")


# =====================================================
# RIDER GPS LOCATION UPDATES (PHASE 2)
# =====================================================

@router.put("/riders/{rider_id}/location")
def update_rider_location(
    rider_id: str,
    location: RiderLocationUpdate,
    order_id: Optional[str] = None,
    current_rider: dict = Depends(get_current_rider),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Update rider's GPS location (Phase 2).

    Called by rider mobile app to send GPS updates every 15 seconds.
    Requires the rider's own JWT — previously public, which allowed GPS
    spoofing for any rider UUID.

    Updates:
    - riders.current_latitude
    - riders.current_longitude
    - riders.last_location_update

    Also logs to rider_locations table for tracking history. The active
    order id is read from the body (location.order_id); the legacy query
    parameter is still honoured as a fallback.
    """
    _require_rider_self(current_rider, rider_id)
    try:
        # Validate rider exists
        rider_response = supabase.table("riders").select("id, name, is_active").eq(
            "id", rider_id
        ).execute()

        if not rider_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Rider not found"
            )

        rider = rider_response.data[0]

        if not rider.get("is_active", True):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Rider account is inactive"
            )

        # Update rider's current location
        update_data = {
            "current_latitude": float(location.latitude),
            "current_longitude": float(location.longitude),
            "last_location_update": datetime.utcnow().isoformat()
        }

        updated_rider = supabase.table("riders").update(update_data).eq(
            "id", rider_id
        ).execute()

        if not updated_rider.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update rider location"
            )

        # Log to rider_locations history table
        location_history = {
            "rider_id": rider_id,
            # Body field wins; legacy query param kept for old clients.
            "order_id": location.order_id or order_id,
            "latitude": float(location.latitude),
            "longitude": float(location.longitude),
            "recorded_at": datetime.utcnow().isoformat()
        }

        try:
            supabase.table("rider_locations").insert(location_history).execute()
        except Exception as history_error:
            # Log error but don't fail the request
            logger.warning(f"Failed to log rider location history: {history_error}")

        return {
            "success": True,
            "message": "Location updated successfully",
            "rider_id": rider_id,
            "latitude": float(location.latitude),
            "longitude": float(location.longitude),
            "updated_at": update_data["last_location_update"]
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating rider location: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update rider location: {str(e)}"
        )


def _require_rider_or_owner(supabase: Client, rider_id: str, current_user: dict) -> None:
    """The rider themself, or the owner of the rider's restaurant."""
    if current_user.get("role") == "rider":
        _require_rider_self(current_user, rider_id)
        return
    _verify_rider_ownership(supabase, rider_id, _caller_id(current_user))


@router.get("/riders/{rider_id}/location")
def get_rider_location(
    rider_id: str,
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Get rider's current GPS location (Phase 2).

    Returns current location from riders table. For the rider and the
    restaurant that employs them: this address used to answer anyone who
    had a rider id, and a customer's tracking page shows that id. Customers
    get the position of their own order's rider from /orders/{ref}/track.
    """
    _require_rider_or_owner(supabase, rider_id, current_user)
    try:
        rider_response = supabase.table("riders").select(
            "id, name, current_latitude, current_longitude, last_location_update, is_online"
        ).eq("id", rider_id).execute()

        if not rider_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Rider not found"
            )

        rider = rider_response.data[0]

        return {
            "rider_id": rider["id"],
            "rider_name": rider["name"],
            "latitude": rider.get("current_latitude"),
            "longitude": rider.get("current_longitude"),
            "last_update": rider.get("last_location_update"),
            "is_online": rider.get("is_online", False)
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting rider location: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get rider location: {str(e)}"
        )


@router.get("/riders/{rider_id}/location/history")
def get_rider_location_history(
    rider_id: str,
    limit: int = Query(50, ge=1, le=500),
    current_user: dict = Depends(get_current_user),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Get rider's GPS location history (Phase 2).

    Returns recent location updates from rider_locations table. Same
    callers as the current position: it used to hand a rider's whole
    movement history, of any length, to anyone with the rider id.
    """
    _require_rider_or_owner(supabase, rider_id, current_user)
    try:
        history_response = supabase.table("rider_locations").select(
            "latitude, longitude, recorded_at, order_id"
        ).eq("rider_id", rider_id).order(
            "recorded_at", desc=True
        ).limit(limit).execute()

        return {
            "rider_id": rider_id,
            "count": len(history_response.data or []),
            "history": [convert_db_row_to_dict(h) for h in (history_response.data or [])]
        }

    except Exception as e:
        logger.error(f"Error getting rider location history: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get rider location history: {str(e)}"
        )


# Columns returned to the rider app for both assigned and available orders.
# order_items(...) is a PostgREST embedded resource — it joins the items in a
# single round trip so the rider app can finally render the item list.
_RIDER_ORDER_COLUMNS = (
    "id, order_number, customer_name, customer_phone, customer_email, "
    "delivery_address, delivery_latitude, delivery_longitude, delivery_notes, "
    "subtotal, delivery_fee, total_amount, payment_method, payment_status, "
    "payment_received, "
    "status, created_at, confirmed_at, ready_at, picked_up_at, delivered_at, "
    "estimated_prep_time, estimated_delivery_time, "
    "order_items(id, item_name, quantity, unit_price, total_price, notes)"
)


def _rider_order_view(row: dict) -> dict:
    """Serialize a delivery_orders row for the rider app.

    The rider frontend reads `total` (not `total_amount`); expose both so the
    banner/rows render correctly without changing the DB field name.

    order_items rows are reshaped to the rider app's OrderItem contract
    ({name, qty, price}) so the client needs no extra mapping.
    """
    view = convert_db_row_to_dict(row)
    if "total_amount" in view and "total" not in view:
        view["total"] = view["total_amount"]
    raw_items = view.pop("order_items", None) or []
    view["items"] = [
        {
            "id": it.get("id"),
            "name": it.get("item_name") or "",
            "qty": int(it.get("quantity") or 0),
            "price": float(it.get("unit_price") or 0),
            "total": float(it.get("total_price") or 0),
            "notes": it.get("notes"),
        }
        for it in raw_items
        if isinstance(it, dict)
    ]
    return view


@router.get("/riders/{rider_id}/orders")
def get_rider_orders(
    rider_id: str,
    status_filter: Optional[str] = None,
    current_rider: dict = Depends(get_current_rider),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Get orders for a specific rider (Phase 2).

    Requires the rider's own JWT — this endpoint used to be public, which let
    anyone with a rider UUID enumerate customer names/phones/addresses.

    Returns:
    - orders:    deliveries already assigned to this rider (rider_id matches).
    - available: unassigned `pending` orders for the rider's website that the
                 rider can claim. This is the broadcast path — a newly-placed
                 order is inserted unassigned, so without this the rider would
                 never see a new order until a human manually assigned it.

    Query Parameters:
    - status_filter: Filter assigned orders by status (does not affect the
      available list, which is always unassigned `pending`).
    """
    _require_rider_self(current_rider, rider_id)
    try:
        # Validate rider exists (website_id scopes the broadcast list)
        rider_response = supabase.table("riders").select(
            "id, name, website_id, is_active"
        ).eq("id", rider_id).execute()

        if not rider_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Rider not found"
            )
        rider_row = rider_response.data[0]

        # A rider login lasts 30 days. A rider the owner has switched off
        # must stop seeing customers' names, phones and addresses at once;
        # 401 makes the rider app end the session.
        if rider_row.get("is_active") is False:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Akaun rider tidak aktif. Sila hubungi pemilik kedai.",
            )

        # Assigned orders
        query = supabase.table("delivery_orders").select(
            _RIDER_ORDER_COLUMNS
        ).eq("rider_id", rider_id)

        # Apply status filter if provided
        if status_filter:
            query = query.eq("status", status_filter)

        # Order by created_at descending (newest first)
        query = query.order("created_at", desc=True).limit(50)

        orders_response = query.execute()

        orders = [_rider_order_view(o) for o in (orders_response.data or [])]

        # Available (unassigned) orders for this rider's website — the broadcast
        # feed. Shared riders (NULL website_id) don't get a broadcast list here.
        available: list = []
        rider_website_id = rider_row.get("website_id")
        if rider_website_id:
            avail_response = supabase.table("delivery_orders").select(
                _RIDER_ORDER_COLUMNS
            ).eq("website_id", rider_website_id).is_(
                "rider_id", "null"
            ).eq("status", "pending").order(
                "created_at", desc=True
            ).limit(50).execute()
            # Table orders are also unassigned and pending, but there is
            # nothing to deliver: they were offered to riders, and accepting
            # one confirmed the order and took it away from the kitchen flow.
            available = [
                _rider_order_view(o)
                for o in (avail_response.data or [])
                if not _is_dine_in_order(o)
            ]

        return {
            "rider_id": rider_id,
            "rider_name": rider_row["name"],
            "count": len(orders),
            "orders": orders,
            "available": available,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting rider orders: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get rider orders: {str(e)}"
        )


# Statuses a rider is allowed to set from the rider app, and the COD payment
# methods for which `payment_received` may be recorded (audit C4).
RIDER_ALLOWED_STATUSES = {"picked_up", "delivering", "delivered", "completed"}
COD_PAYMENT_METHODS = {"cod", "cash"}

# What a rider may move an order to, by the order's current status. A rider
# only moves an order forward, and never an order that is over: without this
# a rider could mark a cancelled order "delivered" (it then counted as a
# delivery and as earnings), or pull a delivered order back to "picked_up".
# The rider app offers ready → picked_up → delivering → delivered; the
# earlier statuses are accepted for picked_up because a kitchen that hands
# the food over does not always press "ready" first.
RIDER_ORDER_TRANSITIONS = {
    "confirmed":  {"picked_up"},
    "assigned":   {"picked_up"},
    "preparing":  {"picked_up"},
    "ready":      {"picked_up"},
    "picked_up":  {"delivering", "delivered"},
    "delivering": {"delivered"},
    "delivered":  {"completed"},
}


@router.put("/riders/{rider_id}/orders/{order_id}/status")
def update_order_status_by_rider(
    rider_id: str,
    order_id: str,
    status_update: dict,
    current_rider: dict = Depends(get_current_rider),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Update order status by rider (Phase 2).

    Hardened (audit C4): requires a rider JWT (from /riders/login) whose subject
    matches {rider_id}; the status must be a rider-permitted OrderStatus value;
    and `payment_received` may only be set on a `delivered` transition of a COD
    order. Previously this endpoint had no auth (any UUID worked), accepted any
    string as status, and let anyone toggle the COD cash flag.

    Body:
    - status: New status (one of picked_up/delivering/delivered/completed)
    - notes: Optional notes
    - payment_received: Optional bool — COD cash flag, only honored on the
      `delivered` transition of a COD order. None leaves the column untouched.
    """
    try:
        # The token subject must match the rider_id in the path.
        if current_rider.get("sub") != rider_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Rider token does not match this rider",
            )

        new_status = status_update.get("status")
        notes = status_update.get("notes", "")
        payment_received = status_update.get("payment_received")

        if not new_status:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Status field is required"
            )

        # Enum-validate the requested status and restrict to rider-permitted ones.
        valid_statuses = {s.value for s in OrderStatus}
        if new_status not in valid_statuses:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status: {new_status}",
            )
        if new_status not in RIDER_ALLOWED_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Riders may not set status '{new_status}'",
            )

        # Validate order belongs to this rider
        order_response = supabase.table("delivery_orders").select(
            "id, order_number, rider_id, status, payment_method"
        ).eq("id", order_id).execute()

        if not order_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Order not found"
            )

        order = order_response.data[0]

        if order.get("rider_id") != rider_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Order not assigned to this rider"
            )

        current_status = order.get("status")
        if new_status == current_status:
            # A repeated tap, or a retry after a lost reply: nothing to do.
            return {
                "success": True,
                "message": "Order status updated",
                "order_id": order_id,
                "order_number": order["order_number"],
                "new_status": new_status,
                "updated_at": datetime.utcnow().isoformat(),
            }
        if new_status not in RIDER_ORDER_TRANSITIONS.get(current_status, set()):
            if current_status in ("cancelled", "rejected"):
                detail = "Pesanan ini telah dibatalkan."
            else:
                detail = f"Pesanan berstatus '{current_status}' tidak boleh ditukar ke '{new_status}'."
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)

        # Update order status
        update_data = {"status": new_status}

        # Update timestamp fields based on status
        now = datetime.utcnow().isoformat()
        if new_status == "picked_up":
            update_data["picked_up_at"] = now
        elif new_status == "delivering":
            update_data["picked_up_at"] = order.get("picked_up_at") or now
        elif new_status == "delivered":
            update_data["delivered_at"] = now
        elif new_status == "completed":
            update_data["completed_at"] = now

        # Only forward payment_received when (a) the rider explicitly sent it,
        # (b) this is a `delivered` transition, and (c) the order is COD. This
        # prevents the COD cash flag from being toggled on non-COD orders or on
        # unrelated status changes. None means "not provided" and we leave the
        # column alone (so a picked_up update doesn't clobber a prior flag).
        if payment_received is not None:
            order_payment_method = (order.get("payment_method") or "").lower()
            if new_status == "delivered" and order_payment_method in COD_PAYMENT_METHODS:
                update_data["payment_received"] = bool(payment_received)
            else:
                logger.warning(
                    f"Ignoring payment_received for order {order_id}: "
                    f"status={new_status}, payment_method={order_payment_method} "
                    f"(only allowed on COD delivered)"
                )

        # Only if the order is still where it was read: a customer or the
        # restaurant may have cancelled it in between.
        updated_order = supabase.table("delivery_orders").update(update_data).eq(
            "id", order_id
        ).eq("status", current_status).execute()
        if not updated_order.data:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Status pesanan telah berubah. Sila muat semula.",
            )

        # Log to order history
        history_entry = {
            "order_id": order_id,
            "status": new_status,
            "notes": notes or "Updated by rider",
            "updated_by": "rider",
            "created_at": now
        }

        try:
            supabase.table("order_status_history").insert(history_entry).execute()
        except Exception as history_error:
            logger.warning(f"Failed to log order history: {history_error}")

        logger.info(f"✅ Rider {rider_id} updated order {order['order_number']} to {new_status}")

        return {
            "success": True,
            "message": "Order status updated",
            "order_id": order_id,
            "order_number": order["order_number"],
            "new_status": new_status,
            "updated_at": now
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating order status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update order status: {str(e)}"
        )


@router.post("/riders/{rider_id}/orders/{order_id}/accept")
async def accept_order_by_rider(
    rider_id: str,
    order_id: str,
    current_rider: dict = Depends(get_current_rider),
    supabase: Client = Depends(get_supabase_client),
):
    """
    Rider claims an unassigned order from the broadcast feed (Phase 2).

    Requires a rider JWT whose subject matches {rider_id}. The claim is atomic:
    the UPDATE is filtered on `rider_id IS NULL` so two riders racing for the
    same order can't both win — the loser gets a 409. On success the order is
    assigned to the rider and advanced `pending -> confirmed` so it surfaces in
    the rider's "Baru" tab and the merchant sees it as confirmed for delivery.
    """
    try:
        # The token subject must match the rider_id in the path.
        if current_rider.get("sub") != rider_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Rider token does not match this rider",
            )

        # Load the rider (for website scoping + active check).
        rider_resp = supabase.table("riders").select(
            "id, name, phone, website_id, is_active"
        ).eq("id", rider_id).execute()
        if not rider_resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Rider not found",
            )
        rider = rider_resp.data[0]
        if not rider.get("is_active", True):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Rider is inactive",
            )

        # Load the order and validate it's still claimable.
        order_resp = supabase.table("delivery_orders").select(
            "id, order_number, website_id, rider_id, status, delivery_address, delivery_latitude"
        ).eq("id", order_id).execute()
        if not order_resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Order not found",
            )
        order = order_resp.data[0]

        # Rider must belong to the order's website (shared riders — NULL
        # website_id — are not part of the per-website broadcast feed).
        rider_website_id = rider.get("website_id")
        if not rider_website_id or str(rider_website_id) != str(
            order.get("website_id")
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Order does not belong to this rider's website",
            )

        if order.get("rider_id"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Order already taken by another rider",
            )
        if order.get("status") != "pending" or _is_dine_in_order(order):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Order is no longer available",
            )

        # Atomic claim: only assign if rider_id is still NULL. If another rider
        # won the race, PostgREST returns no rows and we surface a 409.
        now = datetime.utcnow().isoformat()
        claim = supabase.table("delivery_orders").update({
            "rider_id": rider_id,
            "status": "confirmed",
            "assigned_at": now,
            "confirmed_at": now,
        }).eq("id", order_id).is_("rider_id", "null").eq("status", "pending").execute()
        # (still pending as well as unclaimed: a customer who cancelled in
        # the same moment used to get the order confirmed again.)

        if not claim.data:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Order already taken by another rider",
            )

        # Order history (best effort).
        try:
            supabase.table("order_status_history").insert({
                "order_id": order_id,
                "status": "confirmed",
                "notes": f"Accepted by rider: {rider.get('name')}",
                "updated_by": "rider",
                "created_at": now,
            }).execute()
        except Exception as history_err:
            logger.warning(f"⚠️ Could not insert order_status_history: {history_err}")

        # Attach the rider to the order conversation (best effort) so chat and
        # the assigned-rider notification path stay consistent with the manual
        # assign flow.
        try:
            conv_lookup = supabase.table("chat_conversations").select("id").eq(
                "order_id", order_id
            ).execute()
            conversation_id = conv_lookup.data[0]["id"] if conv_lookup.data else None
            if conversation_id:
                supabase.table("chat_conversations").update({
                    "rider_id": rider_id
                }).eq("id", conversation_id).execute()
                await send_system_message(
                    supabase=supabase,
                    conversation_id=conversation_id,
                    content=(
                        f"Rider ditugaskan: {rider.get('name')}\n"
                        f"{rider.get('phone', '')}"
                    ),
                )
        except Exception as conv_err:
            logger.warning(f"⚠️ Could not link rider to conversation: {conv_err}")

        logger.info(
            f"✅ Rider {rider_id} accepted order {order.get('order_number')}"
        )
        return {
            "success": True,
            "order_id": order_id,
            "order_number": order.get("order_number"),
            "new_status": "confirmed",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error accepting order: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to accept order: {str(e)}",
        )


@router.get("/riders/{rider_id}/today")
def get_rider_today(
    rider_id: str,
    current_rider: dict = Depends(get_current_rider),
):
    """Today's stats — count + earnings for the Saya screen.

    "Today" is the Malaysian calendar day (Asia/Kuala_Lumpur), not UTC —
    deliveries between midnight and 8am MYT used to be counted under the
    previous day.
    """
    _require_rider_self(current_rider, rider_id)
    try:
        import uuid
        try:
            uuid.UUID(rider_id)
        except (ValueError, AttributeError):
            raise HTTPException(404, "Penghantar tidak dijumpai")

        supabase = get_supabase_client()
        from zoneinfo import ZoneInfo
        now_kl = datetime.now(ZoneInfo("Asia/Kuala_Lumpur"))
        today_start = now_kl.replace(
            hour=0, minute=0, second=0, microsecond=0
        ).astimezone(timezone.utc).isoformat()
        result = (
            supabase.table('delivery_orders')
            .select('delivery_fee, status, delivered_at')
            .eq('rider_id', rider_id)
            .gte('delivered_at', today_start)
            .execute()
        )

        completed = [
            o for o in (result.data or [])
            if o.get('status') in ['delivered', 'completed']
        ]
        count = len(completed)
        earnings = sum(float(o.get('delivery_fee', 0) or 0) for o in completed)

        return {'count': count, 'earnings': f'{earnings:.2f}'}
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"get_rider_today failed for {rider_id}: {e}")
        return {'count': 0, 'earnings': '0.00'}


@router.put("/riders/{rider_id}/online")
def set_rider_online(
    rider_id: str,
    body: RiderStatusUpdate,
    current_rider: dict = Depends(get_current_rider),
    supabase: Client = Depends(get_supabase_client),
):
    """Rider self-service online/offline toggle (Saya screen).

    Persists riders.is_online so the owner's live dashboard shows real
    presence instead of a localStorage-only toggle.
    """
    _require_rider_self(current_rider, rider_id)
    try:
        resp = supabase.table("riders").update(
            {"is_online": body.is_online}
        ).eq("id", rider_id).execute()
        if not resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Penghantar tidak dijumpai",
            )
        return {"success": True, "is_online": body.is_online}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"set_rider_online failed for {rider_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mengemas kini status online",
        )


# =====================================================
# CUSTOMER ORDER CANCELLATION
# =====================================================

@router.post("/orders/{order_number}/cancel")
async def cancel_order_by_customer(
    order_number: str,
    request: Request,
    supabase: Client = Depends(get_supabase_client),
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    """
    Cancel an order by order number.

    **Public endpoint** - Customers can cancel their own orders with the
    order's reference. An order with an older counted reference can only
    be cancelled by the restaurant that owns it.
    Only allows cancellation if order is in 'pending' or 'confirmed' status.

    Returns:
    - Success message if cancelled
    - Error if order cannot be cancelled (already in progress, etc.)
    """
    pace_order_lookup(request, order_number)
    try:
        # 1. Find order by order_number
        order_response = supabase.table("delivery_orders").select("*").eq(
            "order_number", order_number
        ).execute()

        if not order_response.data or len(order_response.data) == 0:
            count_order_lookup(request, order_number)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=ORDER_NOT_FOUND
            )

        order = order_response.data[0]
        current_status = order.get("status")

        if order_refs.is_counted(order.get("order_number")):
            user_id = (current_user or {}).get("sub") or (current_user or {}).get("id")
            owned = False
            if user_id and order.get("website_id"):
                owner_check = supabase.table("websites").select("id").eq(
                    "id", order["website_id"]
                ).eq("user_id", user_id).execute()
                owned = bool(owner_check.data)
            if not owned:
                # Same answer as an unknown reference, counted the same way.
                count_order_lookup(request, order_number)
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=ORDER_NOT_FOUND
                )
        count_order_lookup(request, order_number, order.get("website_id"))

        # 2. Check if order can be cancelled
        cancellable_statuses = ["pending", "confirmed"]
        if current_status not in cancellable_statuses:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot cancel order in '{current_status}' status. Only pending or confirmed orders can be cancelled."
            )

        # 3. Update order status to cancelled
        from datetime import datetime
        update_data = {
            "status": "cancelled",
            "cancelled_at": datetime.utcnow().isoformat()
        }

        # Only while it is still cancellable: the kitchen may have started
        # on it between the read above and this write.
        updated_response = supabase.table("delivery_orders").update(
            update_data
        ).eq("id", order["id"]).in_("status", cancellable_statuses).execute()

        if not updated_response.data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pesanan sedang disediakan dan tidak boleh dibatalkan lagi."
            )

        # 4. Add to order status history
        try:
            supabase.table("order_status_history").insert({
                "order_id": order["id"],
                "status": "cancelled",
                "notes": "Cancelled by customer",
                "updated_by": "customer"
            }).execute()
        except Exception as history_err:
            logger.warning(f"Failed to add status history: {history_err}")

        logger.info(f"✅ Order {order_number} cancelled by customer")

        return {
            "success": True,
            "message": "Order cancelled successfully",
            "order_number": order_number,
            "status": "cancelled"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error cancelling order: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to cancel order"
        )


# =====================================================
# RIDER AUTHENTICATION
# =====================================================

class RiderLoginRequest(BaseModel):
    phone: str
    password: str


# Wrong passwords for one phone number from one address, and logins from
# one address across numbers. Like the other limits this is a brake, kept
# in process memory.
rider_login_limit = Limit("rider-login", cap=10, window_seconds=600)
rider_login_address_limit = Limit("rider-login-address", cap=40, window_seconds=600)


@router.post("/riders/login")
def rider_login(
    credentials: RiderLoginRequest,
    request: Request,
    supabase: Client = Depends(get_supabase_client),
):
    """
    Authenticate rider using phone number and password.

    Body:
    - phone: Rider's phone number
    - password: Rider's password

    Returns rider info if authentication successful.

    The number is matched by its digits, not by how it was typed. The owner
    types the rider's number freely when adding the rider ("012-345 6789",
    "+60123456789") and it is stored as typed, while the rider app's field
    shows "+60" and expects "0123456789": compared as text, those riders
    could never log in.
    """
    try:
        phone = credentials.phone.replace(" ", "").replace("-", "").strip()

        if not phone or not credentials.password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Phone number and password are required"
            )

        wrong = HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Nombor telefon atau kata laluan salah"
        )
        key = _phone_key(phone)
        if len(key) < 7:
            raise wrong

        address = client_address(request)
        enforce(
            (rider_login_limit, scope_key(phone=key, ip=address)),
            (rider_login_address_limit, scope_key(ip=address)),
            message="Terlalu banyak cubaan log masuk. Sila cuba sebentar lagi.",
        )

        # Rows whose phone holds these digits in this order, whatever sits
        # between them; the exact comparison is done on the digits below.
        rider_response = supabase.table("riders").select(
            "id, name, phone, password_hash, website_id, vehicle_type, vehicle_plate, is_active"
        ).ilike("phone", "%" + "%".join(key) + "%").limit(50).execute()

        candidates = [
            r for r in (rider_response.data or [])
            if isinstance(r, dict) and _phone_key(r.get("phone")) == key
        ]
        if not candidates:
            raise wrong

        # One person can ride for two restaurants under the same number:
        # the password decides which account this is. Active accounts first.
        candidates.sort(key=lambda r: r.get("is_active") is False)
        rider = next(
            (r for r in candidates if verify_password(credentials.password, r.get("password_hash") or "")),
            None,
        )
        if rider is None:
            raise wrong

        # Check if rider is active
        if rider.get("is_active") is False:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Akaun rider tidak aktif. Sila hubungi pentadbir."
            )

        stored_password = rider.get("password_hash", "")

        # Auto-rehash plain text passwords to bcrypt for security
        if stored_password and not stored_password.startswith(('$2a$', '$2b$', '$2y$')):
            try:
                new_hash = hash_password(credentials.password)
                supabase.table("riders").update({"password_hash": new_hash}).eq("id", rider["id"]).execute()
                logger.info(f"✅ Auto-rehashed plain text password for rider {rider['id']}")
            except Exception as rehash_err:
                logger.error(f"Failed to auto-rehash password for rider {rider['id']}: {rehash_err}")

        # Remove password from response
        rider.pop("password_hash", None)

        # Issue a rider JWT (audit C4). role="rider" so it can drive rider-only
        # endpoints (e.g. order status updates) but not user/business endpoints.
        from datetime import timedelta
        rider_token = create_access_token(
            {
                "sub": rider["id"],
                "role": "rider",
                "website_id": rider.get("website_id"),
                "phone": rider.get("phone"),
            },
            expires_delta=timedelta(days=30),
        )

        logger.info(f"✅ Rider {rider.get('id')} ({mask_name(rider['name'])}, {mask_phone(phone)}) logged in successfully")

        return {
            "success": True,
            "message": "Login berjaya",
            "rider": rider,
            "token": rider_token,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error during rider login: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Login gagal: {str(e)}"
        )


# =====================================================
# HEALTH CHECK
# =====================================================

@router.get("/health")
async def health_check():
    """Check if delivery system is operational"""
    return {
        "status": "healthy",
        "service": "BinaApp Delivery System",
        "version": "2.0.0",  # Updated version for Phase 2
        "timestamp": datetime.utcnow().isoformat(),
        "features": {
            "rider_system": True,
            "order_tracking": True,
            "phase_1_complete": True,
            "phase_2_gps_tracking": True,  # Now enabled!
            "phase_2_google_maps": True,
            "phase_2_gps_updates": True
        }
    }
