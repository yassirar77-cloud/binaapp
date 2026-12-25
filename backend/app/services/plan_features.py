"""
Plan-feature lookup for subscription gating.

Reads subscription_plans.features (JSONB) for a user's active subscription.
Source of truth: the database — not the hardcoded TIER_LIMITS in
subscription_service.py.

If the lookup fails for any reason (network, missing row, etc.) we FAIL CLOSED:
the requested feature is denied. This matches the existing limit-check
behaviour in main.py:/api/publish.
"""

import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx
from loguru import logger

from app.core.config import settings


_SVC_HEADERS = {
    "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
    "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
    "Content-Type": "application/json",
}


async def _active_plan(user_id: str) -> Optional[Dict[str, Any]]:
    """The user's active subscription as ``{"tier", "plan_name", "features"}``,
    or None when they have none or the lookup failed."""
    try:
        url = f"{settings.SUPABASE_URL}/rest/v1/subscriptions"
        # A plan that has just run out is in its grace period: the merchant
        # is told the site stays up for a few more days while they renew.
        # Reading only status=active took the site down on the day of
        # expiry instead, so the grace window (expired/grace with
        # grace_period_end still ahead) counts as having the plan.
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        params = {
            "user_id": f"eq.{user_id}",
            "or": f"(status.eq.active,and(status.in.(expired,grace),grace_period_end.gt.{now}))",
            "select": "tier,plan_id,subscription_plans(plan_name,features)",
            "order": "current_period_end.desc.nullslast,end_date.desc.nullslast",
            "limit": "1",
        }
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, headers=_SVC_HEADERS, params=params)
        if resp.status_code != 200:
            logger.warning(f"[plan_features] non-200 for user {user_id}: {resp.status_code}")
            return None
        rows = resp.json()
        if not rows:
            return None
        sp = rows[0].get("subscription_plans") or {}
        return {
            "tier": rows[0].get("tier"),
            "plan_name": sp.get("plan_name"),
            "features": sp.get("features") or {},
        }
    except Exception as e:
        logger.error(f"[plan_features] lookup failed for {user_id}: {e}")
        return None


async def get_plan_features(user_id: str) -> Optional[Dict[str, Any]]:
    """
    Return the user's active subscription_plans.features dict, or None on
    error. The dict may be empty for legacy plans that haven't been backfilled.
    """
    plan = await _active_plan(user_id)
    return None if plan is None else plan["features"]


#: The plans sold with the delivery ordering system: Bisnes (RM49, "pro"),
#: and Asas (RM29, "basic"), no longer sold but still honoured for those who
#: have it. Permulaan (RM5, "starter") is sold with WhatsApp ordering only.
DELIVERY_PLANS = ("pro", "basic")
#: A plan row may say so itself in its features; that wins over the names.
DELIVERY_FEATURE_KEY = "can_use_delivery"


def plan_includes_delivery(plan: Optional[Dict[str, Any]]) -> bool:
    """Whether a plan (as ``_active_plan`` returns it) has delivery ordering."""
    if not plan:
        return False
    features = plan.get("features") or {}
    if DELIVERY_FEATURE_KEY in features:
        return bool(features[DELIVERY_FEATURE_KEY])
    name = str(plan.get("plan_name") or plan.get("tier") or "").strip().lower()
    return name in DELIVERY_PLANS


async def can_use_delivery(user_id: str) -> bool:
    """
    True if the user's plan includes the delivery ordering system, which
    puts the "Pesan Delivery" button on their site. Admin (founder)
    accounts always pass. Fails closed, as the publish gate does.

    Live test, 25 Dec 2026 (nasi-lemak-mak-jah): a new RM5 account switched
    delivery on in the create form and its site got the button. That plan
    has no riders and no order dashboard, the site had no delivery zone, and
    every customer who tapped the button was refused at checkout.
    """
    if await _is_admin_user(user_id):
        return True
    return plan_includes_delivery(await _active_plan(user_id))


#: Sites that had a working delivery zone before delivery became a Bisnes
#: feature keep their button, whatever the owner's plan: nobody loses
#: something that was working for them. Malaysia time.
DELIVERY_KEPT_FOR_ZONES_BEFORE = "2026-12-26T00:00:00+08:00"


async def site_keeps_delivery(website_id: str) -> bool:
    """True if this site had an active delivery zone before the cut-off
    (DELIVERY_KEPT_FOR_ZONES_BEFORE). Fails closed."""
    if not website_id:
        return False
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{settings.SUPABASE_URL}/rest/v1/delivery_zones",
                headers=_SVC_HEADERS,
                params={
                    "website_id": f"eq.{website_id}",
                    "active": "is.true",
                    "created_at": f"lt.{DELIVERY_KEPT_FOR_ZONES_BEFORE}",
                    "select": "id",
                    "limit": "1",
                },
            )
        if resp.status_code != 200:
            logger.warning(f"[plan_features] zone lookup non-200 for {website_id}: {resp.status_code}")
            return False
        return bool(resp.json())
    except Exception as e:
        logger.warning(f"[plan_features] zone lookup failed for {website_id}: {e}")
        return False


async def _is_admin_user(user_id: str) -> bool:
    """Check public.users.role == 'admin'. Fails closed (False) on error."""
    try:
        url = f"{settings.SUPABASE_URL}/rest/v1/users"
        params = {"id": f"eq.{user_id}", "select": "role", "limit": "1"}
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, headers=_SVC_HEADERS, params=params)
        if resp.status_code == 200:
            rows = resp.json()
            return bool(rows) and rows[0].get("role") == "admin"
    except Exception as e:
        logger.warning(f"[plan_features] admin check failed for {user_id}: {e}")
    return False


async def has_paid_publish_plan(user_id: str) -> bool:
    """
    True if the user's *plan* permits publishing to *.binaapp.my.
    Admin (founder) accounts always pass. A publish trial does NOT count:
    use this where the answer must outlive the trial (selling add-ons).
    Fails closed — returns False on any error.
    """
    if await _is_admin_user(user_id):
        return True
    features = await get_plan_features(user_id)
    if features is None:
        return False
    return bool(features.get("can_publish_subdomain", False))


async def can_publish_subdomain(user_id: str) -> bool:
    """
    True if the user may publish to, and be served from, *.binaapp.my now:
    a paid plan, an admin account, or a running 7-day publish trial
    (see app.services.publish_trial). When a trial ends this turns False
    again and the serve-time gate shows the upgrade page.
    Fails closed — returns False on any error.
    """
    if await has_paid_publish_plan(user_id):
        return True
    from app.services.publish_trial import has_active_publish_trial

    return await has_active_publish_trial(user_id)


#: Either key unlocks the hero video background; ``can_use_hero_video`` is
#: the canonical one, the second is accepted so a plan row written with the
#: descriptive name still works.
HERO_VIDEO_FEATURE_KEYS = ("can_use_hero_video", "can_use_video_background")


def hero_video_open_to_all_plans() -> bool:
    """HERO_VIDEO_ALLOW_ALL_PLANS=true skips the plan check (launch/testing).
    The HERO_VIDEO_ENABLED master flag still applies."""
    return os.getenv("HERO_VIDEO_ALLOW_ALL_PLANS", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )


async def can_use_hero_video(user_id: str) -> bool:
    """
    True if the user's plan permits generating a hero video background.
    Admin (founder) accounts always pass; HERO_VIDEO_ALLOW_ALL_PLANS opens it
    to every active plan. Otherwise fails closed like can_publish_subdomain.
    """
    if await _is_admin_user(user_id):
        return True
    if hero_video_open_to_all_plans():
        return True
    features = await get_plan_features(user_id)
    if features is None:
        return False
    return any(bool(features.get(key, False)) for key in HERO_VIDEO_FEATURE_KEYS)


# ---------------------------------------------------------------------------
# Hero video: paid per clip
# ---------------------------------------------------------------------------

#: addon_purchases.addon_type for one hero video clip (migration 008).
HERO_VIDEO_ADDON_TYPE = "hero_video"
#: Shown in the UI; the charge itself is one addon credit.
HERO_VIDEO_PRICE_RM = 5.0

#: Add-ons that only make sense on a plan that can publish to a subdomain.
#: The Free plan is preview-only, so an extra website slot or a hero video
#: clip bought there can never be used — refuse the sale and point at the
#: Starter upgrade instead (a founder paid RM5 for a slot on a Free account
#: and read it as the RM5/month plan).
PAID_PLAN_ADDONS = ("website", HERO_VIDEO_ADDON_TYPE)
PAID_PLAN_ADDON_MESSAGE = (
    "Addon ini memerlukan pelan berbayar. Pelan Percuma hanya untuk pratonton — "
    "naik taraf ke Starter (RM5/bulan) dahulu untuk terbit laman web anda."
)


async def addon_requires_paid_plan(user_id: str, addon_type: str) -> bool:
    """True when ``addon_type`` is a paid-plan add-on and this user's plan
    cannot publish (Free / no active plan). Admin accounts never trip it."""
    if addon_type not in PAID_PLAN_ADDONS:
        return False
    # A publish trial is not a paid plan: an add-on bought during it would
    # be useless once it ends.
    return not await has_paid_publish_plan(user_id)


#: Add-ons that only do something on a plan with the delivery system.
DELIVERY_PLAN_ADDONS = ("zone", "rider")
DELIVERY_PLAN_ADDON_MESSAGE = (
    "Addon ini untuk pelan Bisnes (RM49/bulan) sahaja, kerana sistem "
    "penghantaran hanya ada pada pelan Bisnes. Sila naik taraf dahulu."
)


async def addon_requires_delivery_plan(user_id: str, addon_type: str) -> bool:
    """True when ``addon_type`` is a delivery add-on and this user's plan has
    no delivery system, so the add-on would be paid for and do nothing.

    Found 25 Dec 2026: an RM5 account could still buy "Zon Penghantaran
    Tambahan" (RM2) after delivery became a Bisnes feature."""
    if addon_type not in DELIVERY_PLAN_ADDONS:
        return False
    return not await can_use_delivery(user_id)


async def hero_video_access(user_id: str) -> Dict[str, Any]:
    """How this user may generate a hero video.

    ``free``   — admin, HERO_VIDEO_ALLOW_ALL_PLANS, or a plan feature: no
                 credit is consumed.
    ``credits`` — prepaid hero_video add-on credits available.
    ``allowed`` — free or at least one credit.
    """
    free = await can_use_hero_video(user_id)
    credits = 0
    requires_upgrade = False
    if not free:
        # Preview-only plans cannot buy a clip; existing credits stay usable.
        requires_upgrade = not await has_paid_publish_plan(user_id)
        try:
            from app.services.subscription_service import subscription_service

            available = await subscription_service.get_available_addon_credits(
                user_id, HERO_VIDEO_ADDON_TYPE
            )
            credits = int(available.get(HERO_VIDEO_ADDON_TYPE, 0) or 0)
        except Exception as exc:  # fail closed: no credit, no clip
            logger.warning(f"[plan_features] hero video credit lookup failed for {user_id}: {exc}")
            credits = 0
    return {
        "free": free,
        "credits": credits,
        "allowed": free or credits > 0,
        "price_rm": HERO_VIDEO_PRICE_RM,
        "addon_type": HERO_VIDEO_ADDON_TYPE,
        # Free plan: no purchase offered — upgrade to Starter first.
        "requires_upgrade": requires_upgrade,
    }

