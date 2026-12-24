"""
Subscription Management Service
Handles subscription status, usage tracking, limits, and addons
"""

import httpx
from typing import Optional, Dict, Any, List
from datetime import datetime, timedelta
from loguru import logger
from app.core.config import settings
import secrets

# Website rows that never occupy a website slot:
#   pending_payment - pre-payment draft (the generator keeps the HTML so the
#                     work is never lost; it starts counting at publish time)
#   failed          - the AI run never produced a site. A failed generation
#                     must not eat a paid slot; a later regenerate/publish of
#                     that row re-runs the slot check before it counts.
WEBSITE_NON_COUNTING_STATUSES = ("pending_payment", "failed")
WEBSITE_QUOTA_STATUS_FILTER = "not.in.(" + ",".join(WEBSITE_NON_COUNTING_STATUSES) + ")"


class SubscriptionService:
    """Service for managing subscriptions, usage tracking, and limits"""

    # Subscription tier pricing (RM)
    # "free" is legacy tier name (renamed to "starter" in migration 005)
    # but some subscriptions may still reference it
    TIER_PRICES = {
        "free": 0.00,
        "starter": 5.00,
        "basic": 29.00,
        "pro": 49.00
    }

    # Addon pricing (RM)
    # ai_image / ai_hero remain here so existing purchased credits keep their
    # recorded value and check_limit can still consume them, but NEW sales of
    # those two are blocked (see DISCONTINUED_ADDONS).
    ADDON_PRICES = {
        "ai_image": 1.00,
        "ai_hero": 2.00,
        "website": 5.00,
        "rider": 3.00,
        "zone": 2.00,
        # One AI hero video background clip (HappyHorse costs ~USD 0.70 to
        # make; RM5 covers it). Consumed on a successful submit, refunded
        # if the provider then fails to deliver.
        "hero_video": 5.00,
    }

    # Addons retired from sale: AI images are free product-wide, so paid AI
    # image credits are no longer sold. Purchase endpoints reject these;
    # already-purchased credits stay usable until they expire.
    DISCONTINUED_ADDONS = {"ai_image", "ai_hero"}

    # Tiers that can be newly purchased. "basic" was retired from sale
    # (2-tier lineup: starter RM5 + pro RM49) but stays in TIER_PRICES and
    # TIER_LIMITS so grandfathered subscribers keep their plan, pricing
    # display, limits, and renewals.
    PURCHASABLE_TIERS = {"starter", "pro"}

    # Tier limits
    # A "free" subscription has no entry of its own: get_user_limits falls
    # back to "starter", so the two tiers share these numbers. The AI
    # allowance is the one the Free plan is sold with (3 heroes, 10 images
    # a month; subscription_plans, migrations 025 and 077): a merchant who
    # pays RM5 must never get less than one who pays nothing.
    TIER_LIMITS = {
        "starter": {
            "websites_limit": 1,
            "menu_items_limit": 20,
            "ai_hero_limit": 3,
            "ai_images_limit": 10,
            "delivery_zones_limit": 1,
            "riders_limit": 0
        },
        "basic": {
            "websites_limit": 5,
            "menu_items_limit": None,  # Unlimited
            "ai_hero_limit": 10,
            "ai_images_limit": 30,
            "delivery_zones_limit": 5,
            "riders_limit": 0
        },
        "pro": {
            "websites_limit": None,  # Unlimited
            "menu_items_limit": None,
            "ai_hero_limit": None,
            "ai_images_limit": None,
            "delivery_zones_limit": None,
            "riders_limit": 10
        }
    }

    def __init__(self):
        self.url = settings.SUPABASE_URL
        self.service_key = settings.SUPABASE_SERVICE_ROLE_KEY
        self.headers = {
            "apikey": self.service_key,
            "Authorization": f"Bearer {self.service_key}",
            "Content-Type": "application/json"
        }

    def get_current_billing_period(self) -> str:
        """Get current billing period in YYYY-MM format"""
        return datetime.now().strftime("%Y-%m")

    async def generate_invoice_number(self) -> str:
        """
        Generate an invoice number in format: INV-YYYYMMDD-XXXX

        Prefers the DB function `generate_invoice_number()` if available.
        Falls back to a local generator if RPC is unavailable.
        """
        # 1) Try Supabase RPC (if migration created the function)
        try:
            url = f"{self.url}/rest/v1/rpc/generate_invoice_number"
            async with httpx.AsyncClient() as client:
                resp = await client.post(url, headers=self.headers, json={})
            if resp.status_code == 200:
                data = resp.json()
                # Supabase may return a scalar JSON string, e.g. "INV-20260125-0001"
                if isinstance(data, str) and data.startswith("INV-"):
                    return data
        except Exception as e:
            logger.debug(f"Invoice RPC generation failed, using fallback: {e}")

        # 2) Fallback (best-effort uniqueness)
        date_part = datetime.utcnow().strftime("%Y%m%d")
        suffix = secrets.randbelow(10000)
        return f"INV-{date_part}-{suffix:04d}"

    async def get_subscription_plans(self) -> List[Dict[str, Any]]:
        """Get all active subscription plans"""
        try:
            url = f"{self.url}/rest/v1/subscription_plans"
            params = {"is_active": "eq.true", "order": "sort_order.asc"}

            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=self.headers, params=params)

            if response.status_code == 200:
                return response.json()

            # Fallback to hardcoded plans
            return [
                {
                    "plan_name": "starter",
                    "display_name": "Starter",
                    "price": 5.00,
                    **self.TIER_LIMITS["starter"]
                },
                {
                    "plan_name": "basic",
                    "display_name": "Basic",
                    "price": 29.00,
                    **self.TIER_LIMITS["basic"]
                },
                {
                    "plan_name": "pro",
                    "display_name": "Pro",
                    "price": 49.00,
                    **self.TIER_LIMITS["pro"]
                }
            ]
        except Exception as e:
            logger.error(f"Error getting subscription plans: {e}")
            return []

    async def get_user_subscription(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Get user's current subscription.

        Picks the longest-running active subscription so users with multiple
        rows (e.g. legacy STARTER + current PRO) resolve to their highest tier.
        Falls back to the latest row by created_at if no active row exists.
        """
        try:
            url = f"{self.url}/rest/v1/subscriptions"
            params = {
                "user_id": f"eq.{user_id}",
                "status": "eq.active",
                "order": "current_period_end.desc.nullslast,end_date.desc.nullslast",
                "limit": "1",
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=self.headers, params=params)

            records = response.json() if response.status_code == 200 else []
            if not records:
                # Fallback: no active row — fetch latest by created_at so
                # callers still see expired/pending state instead of None.
                fallback_params = {
                    "user_id": f"eq.{user_id}",
                    "order": "created_at.desc",
                    "limit": "1",
                }
                async with httpx.AsyncClient() as client:
                    response = await client.get(url, headers=self.headers, params=fallback_params)
                records = response.json() if response.status_code == 200 else []

            if records:
                sub = records[0]
                # Check if expired
                if sub.get("end_date"):
                    end_date = datetime.fromisoformat(sub["end_date"].replace("Z", "+00:00"))
                    if end_date < datetime.now(end_date.tzinfo):
                        sub["status"] = "expired"
                return sub
            return None
        except Exception as e:
            logger.error(f"Error getting user subscription: {e}")
            return None

    async def _is_admin(self, user_id: str) -> bool:
        """Return True if the user has role='admin' in public.users.

        Founder/admin accounts bypass quota enforcement. Fails closed (False)
        on any lookup error so non-admins are never accidentally bypassed.
        """
        try:
            url = f"{self.url}/rest/v1/users"
            params = {"id": f"eq.{user_id}", "select": "role", "limit": "1"}
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=self.headers, params=params)
            if resp.status_code == 200:
                rows = resp.json()
                return bool(rows) and rows[0].get("role") == "admin"
        except Exception as e:
            logger.warning(f"[is_admin] check failed for {user_id}: {e}")
        return False

    async def get_subscription_status(self, user_id: str) -> Dict[str, Any]:
        """Get detailed subscription status for a user"""
        subscription = await self.get_user_subscription(user_id)

        if not subscription:
            return {
                "plan_name": "starter",
                "status": "active",
                "start_date": None,
                "end_date": None,
                "days_remaining": 30,
                "auto_renew": True,
                "is_expired": False
            }

        # Calculate days remaining
        days_remaining = 0
        is_expired = False
        if subscription.get("end_date"):
            end_date = datetime.fromisoformat(subscription["end_date"].replace("Z", "+00:00"))
            now = datetime.now(end_date.tzinfo)
            days_remaining = max(0, (end_date - now).days)
            is_expired = end_date < now

        return {
            "plan_name": subscription.get("tier", "starter"),
            "status": "expired" if is_expired else subscription.get("status", "active"),
            "start_date": subscription.get("start_date"),
            "end_date": subscription.get("end_date"),
            "days_remaining": days_remaining,
            "auto_renew": subscription.get("auto_renew", True),
            "is_expired": is_expired
        }

    async def get_user_limits(self, user_id: str) -> Dict[str, Any]:
        """Get user's subscription limits"""
        subscription = await self.get_user_subscription(user_id)
        tier = subscription.get("tier", "starter") if subscription else "starter"
        return self.TIER_LIMITS.get(tier, self.TIER_LIMITS["starter"])

    async def get_actual_resource_counts(self, user_id: str) -> Dict[str, int]:
        """
        Count actual persistent resources from their respective tables.
        This ensures we always have accurate counts regardless of billing period.
        """
        counts = {
            "websites_count": 0,
            "menu_items_count": 0,
            "delivery_zones_count": 0,
            "riders_count": 0
        }

        try:
            async with httpx.AsyncClient() as client:
                # Count websites. WEBSITE_QUOTA_STATUS_FILTER excludes
                # pre-payment drafts (the generator persists generated HTML as
                # a status='pending_payment' row so the work is never lost, but
                # a draft must not consume a slot until it publishes) and
                # failed generations (no site was produced).
                response = await client.get(
                    f"{self.url}/rest/v1/websites",
                    headers={**self.headers, "Prefer": "count=exact"},
                    params={
                        "user_id": f"eq.{user_id}",
                        "status": WEBSITE_QUOTA_STATUS_FILTER,
                        "select": "id",
                    }
                )
                if response.status_code == 200:
                    count_header = response.headers.get("content-range", "")
                    if "/" in count_header:
                        counts["websites_count"] = int(count_header.split("/")[1])
                    else:
                        counts["websites_count"] = len(response.json())

                # Count menu items, delivery zones, and riders across all user's websites
                # First get user's website IDs (drafts excluded — their resources
                # must not count against quota either).
                websites_response = await client.get(
                    f"{self.url}/rest/v1/websites",
                    headers=self.headers,
                    params={
                        "user_id": f"eq.{user_id}",
                        "status": WEBSITE_QUOTA_STATUS_FILTER,
                        "select": "id",
                    }
                )
                if websites_response.status_code == 200:
                    website_ids = [w["id"] for w in websites_response.json()]
                    if website_ids:
                        # Count menu items for these websites
                        menu_response = await client.get(
                            f"{self.url}/rest/v1/menu_items",
                            headers={**self.headers, "Prefer": "count=exact"},
                            params={"website_id": f"in.({','.join(website_ids)})", "select": "id"}
                        )
                        if menu_response.status_code == 200:
                            count_header = menu_response.headers.get("content-range", "")
                            if "/" in count_header:
                                counts["menu_items_count"] = int(count_header.split("/")[1])
                            else:
                                counts["menu_items_count"] = len(menu_response.json())

                        # Count delivery zones for these websites
                        zones_response = await client.get(
                            f"{self.url}/rest/v1/delivery_zones",
                            headers={**self.headers, "Prefer": "count=exact"},
                            params={"website_id": f"in.({','.join(website_ids)})", "select": "id"}
                        )
                        if zones_response.status_code == 200:
                            count_header = zones_response.headers.get("content-range", "")
                            if "/" in count_header:
                                counts["delivery_zones_count"] = int(count_header.split("/")[1])
                            else:
                                counts["delivery_zones_count"] = len(zones_response.json())

                        # Count riders for these websites (riders linked via website_id, not user_id)
                        riders_response = await client.get(
                            f"{self.url}/rest/v1/riders",
                            headers={**self.headers, "Prefer": "count=exact"},
                            params={"website_id": f"in.({','.join(website_ids)})", "select": "id"}
                        )
                        if riders_response.status_code == 200:
                            count_header = riders_response.headers.get("content-range", "")
                            if "/" in count_header:
                                counts["riders_count"] = int(count_header.split("/")[1])
                            else:
                                counts["riders_count"] = len(riders_response.json())

        except Exception as e:
            logger.error(f"Error counting actual resources for user {user_id}: {e}")

        logger.info(f"📊 Actual resource counts for user {user_id}: {counts}")
        return counts

    async def get_or_create_usage_tracking(self, user_id: str) -> Dict[str, Any]:
        """Get or create usage tracking for current billing period"""
        billing_period = self.get_current_billing_period()

        try:
            # Try to get existing record
            url = f"{self.url}/rest/v1/usage_tracking"
            params = {
                "user_id": f"eq.{user_id}",
                "billing_period": f"eq.{billing_period}"
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=self.headers, params=params)

            existing_record = None
            if response.status_code == 200:
                records = response.json()
                if records:
                    existing_record = records[0]

            # IMPORTANT: Always get actual counts for persistent resources
            # This ensures limits are enforced correctly even if usage_tracking is stale
            actual_counts = await self.get_actual_resource_counts(user_id)

            if existing_record:
                # Update with actual counts for persistent resources
                # Keep AI usage from the tracking table (those reset each billing period)
                #
                # G.1 self-healing: when the persisted websites_count or
                # menu_items_count disagrees with reality (e.g. because the
                # frontend dashboard deletes go around the backend's
                # decrement_usage; see frontend/src/app/dashboard/page.tsx),
                # persist the correction so direct-SQL readers (admin tools,
                # diagnostics, future code paths) see the same value the
                # helper returns. Best-effort — limit gating already uses
                # the actual count via the in-memory override below, so
                # PATCH failure here is non-fatal.
                drifted = (
                    existing_record.get("websites_count")   != actual_counts["websites_count"]
                    or existing_record.get("menu_items_count") != actual_counts["menu_items_count"]
                )
                existing_record["websites_count"]       = actual_counts["websites_count"]
                existing_record["menu_items_count"]     = actual_counts["menu_items_count"]
                existing_record["delivery_zones_count"] = actual_counts["delivery_zones_count"]
                existing_record["riders_count"]         = actual_counts["riders_count"]
                if drifted:
                    try:
                        async with httpx.AsyncClient() as client:
                            await client.patch(
                                url,
                                headers={**self.headers, "Prefer": "return=minimal"},
                                params={
                                    "user_id":        f"eq.{user_id}",
                                    "billing_period": f"eq.{billing_period}",
                                },
                                json={
                                    "websites_count":   actual_counts["websites_count"],
                                    "menu_items_count": actual_counts["menu_items_count"],
                                    "updated_at":       datetime.utcnow().isoformat(),
                                },
                            )
                    except Exception as drift_persist_err:
                        logger.warning(f"[USAGE DRIFT PERSIST] {drift_persist_err}")
                return existing_record

            # Create new record with actual counts + explicit defaults for
            # every NOT NULL column. In production we've seen the addon_* DEFAULTs
            # drop off the schema (migration 005 set DEFAULT 0 but prod drifted),
            # causing 23502 errors on upsert. Sending 0 explicitly makes the upsert
            # resilient to schema drift — see supabase_migration_usage_tracking_defaults.sql
            # for the defensive ALTER TABLE that restores the DEFAULTs.
            usage_data = {
                "user_id": user_id,
                "billing_period": billing_period,
                "websites_count": actual_counts["websites_count"],
                "menu_items_count": actual_counts["menu_items_count"],
                "delivery_zones_count": actual_counts["delivery_zones_count"],
                "riders_count": actual_counts["riders_count"],
                "ai_hero_used": 0,
                "ai_images_used": 0,
                # Addon counters — these were the NULLs behind the prod 23502
                "addon_websites_used": 0,
                "addon_ai_hero_used": 0,
                "addon_ai_images_used": 0,
                "addon_riders_used": 0,
                "addon_zones_used": 0,
            }

            logger.info(
                f"[USAGE_UPSERT] user={user_id} period={billing_period} "
                f"payload_keys={list(usage_data.keys())}"
            )

            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{url}?on_conflict=user_id,billing_period",
                    headers={
                        **self.headers,
                        "Prefer": "return=representation,resolution=merge-duplicates"
                    },
                    json=usage_data
                )

            if response.status_code in [200, 201]:
                records = response.json()
                result = records[0] if records else usage_data
            else:
                logger.warning(f"Usage tracking upsert failed: {response.status_code} {response.text[:200]}")
                result = usage_data

            # Add computed counts that aren't in the DB table but are needed by callers
            result["delivery_zones_count"] = actual_counts["delivery_zones_count"]
            result["riders_count"] = actual_counts["riders_count"]
            return result

        except Exception as e:
            logger.error(f"Error getting usage tracking: {e}")
            # On error, still try to get actual counts
            try:
                actual_counts = await self.get_actual_resource_counts(user_id)
                return {
                    "websites_count": actual_counts["websites_count"],
                    "menu_items_count": actual_counts["menu_items_count"],
                    "ai_hero_used": 0,
                    "ai_images_used": 0,
                    "delivery_zones_count": actual_counts["delivery_zones_count"],
                    "riders_count": actual_counts["riders_count"]
                }
            except Exception:
                return {
                    "websites_count": 0,
                    "menu_items_count": 0,
                    "ai_hero_used": 0,
                    "ai_images_used": 0,
                    "delivery_zones_count": 0,
                    "riders_count": 0
                }

    async def get_usage_with_limits(self, user_id: str) -> Dict[str, Any]:
        """Get user's usage alongside their limits"""
        subscription_status = await self.get_subscription_status(user_id)
        limits = await self.get_user_limits(user_id)
        usage = await self.get_or_create_usage_tracking(user_id)
        addons = await self.get_available_addon_credits(user_id)
        website_slots = await self.get_website_slot_purchases(user_id)

        def calc_usage(used: int, limit: Optional[int], addon_credits: int = 0) -> Dict[str, Any]:
            if limit is None:
                return {"used": used, "limit": None, "percentage": 0, "unlimited": True, "addon_credits": addon_credits}
            total_available = limit + addon_credits
            percentage = min(100, int((used / total_available) * 100)) if total_available > 0 else 0
            return {"used": used, "limit": limit, "percentage": percentage, "unlimited": False, "addon_credits": addon_credits}

        return {
            "plan": {
                "name": subscription_status["plan_name"],
                "status": subscription_status["status"],
                "days_remaining": subscription_status["days_remaining"],
                "end_date": subscription_status["end_date"],
                "is_expired": subscription_status["is_expired"]
            },
            "usage": {
                "websites": calc_usage(
                    usage.get("websites_count", 0),
                    limits.get("websites_limit"),
                    # Website slots are permanent capacity, not consumable
                    # credits: a slot already holding a site must keep
                    # counting or the dashboard reads "3/1" for a user who
                    # legitimately owns three slots.
                    website_slots["purchased"],
                ),
                "menu_items": calc_usage(
                    usage.get("menu_items_count", 0),
                    limits.get("menu_items_limit")
                ),
                "ai_hero": calc_usage(
                    usage.get("ai_hero_used", 0),
                    limits.get("ai_hero_limit"),
                    addons.get("ai_hero", 0)
                ),
                "ai_images": calc_usage(
                    usage.get("ai_images_used", 0),
                    limits.get("ai_images_limit"),
                    addons.get("ai_image", 0)
                ),
                "delivery_zones": calc_usage(
                    usage.get("delivery_zones_count", 0),
                    limits.get("delivery_zones_limit"),
                    addons.get("zone", 0)
                ),
                "riders": calc_usage(
                    usage.get("riders_count", 0),
                    limits.get("riders_limit"),
                    addons.get("rider", 0)
                )
            },
            "addon_prices": self.ADDON_PRICES
        }

    async def check_limit(self, user_id: str, action: str) -> Dict[str, Any]:
        """
        Check if user can perform a specific action based on their limits

        Actions: 'create_website', 'add_menu_item', 'generate_ai_hero',
                 'generate_ai_image', 'add_zone', 'add_rider'
        """
        # Admin (founder) accounts bypass all quota enforcement.
        if await self._is_admin(user_id):
            return {
                "allowed": True,
                "current_usage": 0,
                "limit": None,
                "unlimited": True,
                "admin_bypass": True,
                "message": "Admin bypass",
            }

        limits = await self.get_user_limits(user_id)
        usage = await self.get_or_create_usage_tracking(user_id)
        subscription_status = await self.get_subscription_status(user_id)

        # Check if subscription is expired
        if subscription_status.get("is_expired"):
            return {
                "allowed": False,
                "current_usage": 0,
                "limit": 0,
                "can_buy_addon": False,
                "addon_price": None,
                "message": "Langganan anda telah tamat. Sila perbaharui untuk meneruskan.",
                "requires_renewal": True
            }

        # Map action to usage and limit fields
        action_mapping = {
            "create_website": ("websites_count", "websites_limit", "website"),
            "add_menu_item": ("menu_items_count", "menu_items_limit", None),
            "generate_ai_hero": ("ai_hero_used", "ai_hero_limit", "ai_hero"),
            "generate_ai_image": ("ai_images_used", "ai_images_limit", "ai_image"),
            "add_zone": ("delivery_zones_count", "delivery_zones_limit", "zone"),
            "add_rider": ("riders_count", "riders_limit", "rider")
        }

        if action not in action_mapping:
            return {
                "allowed": False,
                "message": f"Tindakan tidak dikenali: {action}"
            }

        usage_field, limit_field, addon_type = action_mapping[action]
        current = usage.get(usage_field, 0)
        limit = limits.get(limit_field)

        # Check for unlimited
        if limit is None:
            return {
                "allowed": True,
                "current_usage": current,
                "limit": None,
                "unlimited": True,
                "message": "Tiada had"
            }

        # Website slots are capacity, not consumable credits — see
        # _check_website_slots. Every other action keeps the monthly
        # credit model below.
        if action == "create_website":
            return await self._check_website_slots(user_id, current, limit)


        # Check if within limit
        if current < limit:
            return {
                "allowed": True,
                "current_usage": current,
                "limit": limit,
                "remaining": limit - current,
                "message": f"Dalam had ({current}/{limit})"
            }

        # Check for addon credits
        if addon_type:
            addon_credits = await self.get_available_addon_credits(user_id, addon_type)
            addon_count = addon_credits.get(addon_type, 0)

            if current < limit + addon_count:
                return {
                    "allowed": True,
                    "current_usage": current,
                    "limit": limit,
                    "using_addon": True,
                    "addon_credits": addon_count,
                    "message": f"Menggunakan kredit addon ({addon_count} baki)"
                }

            # Feature not included in the plan at all (limit 0, e.g. riders
            # on Permulaan): addons can't unlock it — upgrade required. Note
            # this runs AFTER the addon-credit check above, so already-owned
            # credits (grandfathered purchases) keep working.
            if limit == 0:
                return {
                    "allowed": False,
                    "current_usage": current,
                    "limit": limit,
                    "can_buy_addon": False,
                    "requires_upgrade": True,
                    "message": (
                        "Ciri ini tidak termasuk dalam pelan anda. "
                        "Naik taraf ke pelan Bisnes (RM49) untuk mengaktifkannya."
                    )
                }

            # Retired addons (AI images are free now): never advertise a
            # purchase that the purchase endpoints would reject. The monthly
            # cap acts as a fair-use guard and resets with the billing period.
            if addon_type in self.DISCONTINUED_ADDONS:
                return {
                    "allowed": False,
                    "current_usage": current,
                    "limit": limit,
                    "can_buy_addon": False,
                    "message": (
                        f"Had penggunaan bulan ini dicapai ({current}/{limit}). "
                        "Had akan direset bulan hadapan."
                    )
                }

            # Limit reached, offer addon purchase
            return {
                "allowed": False,
                "current_usage": current,
                "limit": limit,
                "can_buy_addon": True,
                "addon_type": addon_type,
                "addon_price": self.ADDON_PRICES.get(addon_type),
                "message": f"Had tercapai ({current}/{limit}). Naik taraf atau beli addon."
            }

        # Limit reached, no addon available (like menu items)
        return {
            "allowed": False,
            "current_usage": current,
            "limit": limit,
            "can_buy_addon": False,
            "message": f"Had tercapai ({current}/{limit}). Sila naik taraf pelan anda."
        }

    async def _check_website_slots(self, user_id: str, current: int, limit: int) -> Dict[str, Any]:
        """create_website quota, slot model.

        A "Laman Web Tambahan" purchase is a permanent extra slot (RM5, one
        site, for as long as the site lives), not a monthly credit. The user
        may build on

            plan websites_limit + every website slot ever purchased

        sites at once, whether or not the slot is already marked used. The
        old check compared the live site count against limit + *unused*
        credits, so the moment a slot was consumed the site it funded still
        counted but the slot no longer did — buying a second slot could
        never unblock the user ("I paid, still shows the popup").

        `using_addon` tells the caller to mark one unused slot as used (pure
        bookkeeping: it drives the non-refundable "sudah digunakan" state on
        the billing page and never changes the entitlement). Deleting a site
        frees its slot again because the count drops.
        """
        slots = await self.get_website_slot_purchases(user_id)
        purchased = slots["purchased"]
        available = slots["available"]
        total_allowed = limit + purchased

        base = {
            "current_usage": current,
            "limit": limit,
            "addon_credits": purchased,
            "addon_credits_available": available,
            "total_allowed": total_allowed,
        }

        if current < limit:
            return {
                **base,
                "allowed": True,
                "remaining": total_allowed - current,
                "message": f"Dalam had ({current}/{total_allowed})",
            }

        if current < total_allowed:
            return {
                **base,
                "allowed": True,
                "remaining": total_allowed - current,
                # Only ask the caller to consume a slot when an unused one
                # exists; a slot freed by deleting a site is reused as-is.
                "using_addon": available > 0,
                "message": f"Menggunakan slot laman web tambahan ({current}/{total_allowed})",
            }

        # Preview-only plans (Free) cannot publish, so an extra slot would
        # be wasted money: send them to the Starter upgrade, never the
        # add-on purchase.
        from app.services.plan_features import has_paid_publish_plan

        # A publish trial does not count: the slot would be useless after it.
        if not await has_paid_publish_plan(user_id):
            return {
                **base,
                "allowed": False,
                "can_buy_addon": False,
                "requires_upgrade": True,
                "message": (
                    f"Had laman web tercapai ({current}/{total_allowed}). "
                    "Pelan Percuma hanya untuk pratonton — naik taraf ke "
                    "Starter (RM5/bulan) untuk terbit laman web anda."
                ),
            }

        return {
            **base,
            "allowed": False,
            "can_buy_addon": True,
            "addon_type": "website",
            "addon_price": self.ADDON_PRICES.get("website"),
            "message": (
                f"Had laman web tercapai ({current}/{total_allowed}). "
                "Naik taraf pelan atau beli slot laman web tambahan."
            ),
        }

    async def get_website_slot_purchases(self, user_id: str) -> Dict[str, Any]:
        """Website slot add-ons for a user.

        Returns
            purchased: total slots ever bought and still valid (status
                       active OR depleted — a used slot still holds a site)
            available: slots not yet marked used (active rows only)
            rows:      the active, not-fully-used purchase rows, oldest
                       first, for callers that mark one as used
        Rows in any other status (refunded, cancelled, ...) are ignored.
        """
        empty = {"purchased": 0, "available": 0, "rows": []}
        try:
            url = f"{self.url}/rest/v1/addon_purchases"
            params = {
                "user_id": f"eq.{user_id}",
                "addon_type": "eq.website",
                "status": "in.(active,depleted)",
                "select": "id,quantity,quantity_used,status,created_at",
                "order": "created_at.asc",
            }
            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=self.headers, params=params)
            if response.status_code != 200:
                logger.warning(
                    f"⚠️ Failed to query website slot purchases: "
                    f"{response.status_code} {response.text[:200]}"
                )
                return empty

            purchased = 0
            available = 0
            rows: List[Dict[str, Any]] = []
            for record in response.json():
                qty = int(record.get("quantity") or 0)
                used = int(record.get("quantity_used") or 0)
                purchased += qty
                if record.get("status") == "active" and qty - used > 0:
                    available += qty - used
                    rows.append(record)

            logger.info(
                f"🪑 Website slots for user {user_id[:8]}...: "
                f"purchased={purchased} available={available}"
            )
            return {"purchased": purchased, "available": available, "rows": rows}
        except Exception as e:
            logger.error(f"Error getting website slot purchases: {e}")
            return empty

    async def increment_usage(self, user_id: str, action: str, count: int = 1) -> bool:
        """Increment usage counter for a specific action"""
        billing_period = self.get_current_billing_period()

        logger.info(f"[INCREMENT] action={action}, user={user_id}, period={billing_period}, count={count}")

        # Ensure usage record exists
        await self.get_or_create_usage_tracking(user_id)

        # Map action to field name in usage_tracking table
        # Note: delivery_zones and riders counts are computed from their actual tables
        # via get_actual_resource_counts(), so they don't need tracking here
        field_mapping = {
            "create_website": "websites_count",
            "add_menu_item": "menu_items_count",
            "generate_ai_hero": "ai_hero_used",
            "generate_ai_image": "ai_images_used"
        }

        field = field_mapping.get(action)
        if not field:
            logger.warning(f"[INCREMENT] Unknown action: {action}")
            return False

        try:
            # Get current value first
            url = f"{self.url}/rest/v1/usage_tracking"
            params = {
                "user_id": f"eq.{user_id}",
                "billing_period": f"eq.{billing_period}",
                "select": field
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=self.headers, params=params)
                if response.status_code == 200:
                    records = response.json()
                    if records:
                        current_value = records[0].get(field, 0)
                    else:
                        logger.warning(f"[INCREMENT] No usage_tracking row found for user={user_id}, period={billing_period}")
                        current_value = 0
                else:
                    logger.warning(f"[INCREMENT] GET failed: status={response.status_code}, body={response.text[:200]}")
                    current_value = 0

            # Update with incremented value
            new_value = current_value + count
            update_data = {field: new_value}

            async with httpx.AsyncClient() as client:
                response = await client.patch(
                    url,
                    headers={**self.headers, "Prefer": "return=representation"},
                    params={"user_id": f"eq.{user_id}", "billing_period": f"eq.{billing_period}"},
                    json=update_data
                )

            if response.status_code in [200, 204]:
                # Verify the update actually affected a row
                updated_rows = response.json() if response.status_code == 200 else []
                if response.status_code == 200 and updated_rows:
                    logger.info(f"[INCREMENT] SUCCESS: {field} updated {current_value} -> {new_value} for user {user_id}")
                    await self._consume_addon_overflow(user_id, action, current_value, new_value)
                    return True
                elif response.status_code == 204:
                    # 204 with return=representation shouldn't happen, but treat as success
                    logger.info(f"[INCREMENT] OK (204): {field} set to {new_value} for user {user_id}")
                    await self._consume_addon_overflow(user_id, action, current_value, new_value)
                    return True
                else:
                    # 200 but empty body = 0 rows matched the filter
                    logger.error(f"[INCREMENT] PATCH returned 200 but updated 0 rows! Row may not exist for user={user_id}, period={billing_period}")
                    return False
            else:
                logger.error(f"[INCREMENT] PATCH failed: status={response.status_code}, body={response.text[:200]}")
                return False

        except Exception as e:
            logger.error(f"[INCREMENT] Error incrementing usage for {action}: {e}")
            return False

    async def _consume_addon_overflow(
        self, user_id: str, action: str, prev_value: int, new_value: int
    ) -> None:
        """Consume addon credits for the part of an increment that exceeded the
        plan's base (monthly) limit.

        Background: AI generations are allowed when current < base_limit +
        addon_credits, but the generation endpoints only call increment_usage —
        they never consumed the addon credit, so purchased ai_hero/ai_image
        credits never depleted (they acted as a permanent monthly limit boost).
        This centralises consumption so every generation path behaves the same,
        mirroring create_website's use_addon_credit on the addon-backed slot.

        Scope is intentionally limited to the monthly AI actions:
        - create_website consumes its `website` credit at the call site (and is
          not monthly), so it is excluded here to avoid double consumption.
        - add_menu_item has no addon product.
        - add_rider / add_zone are live-counted from their tables and consumed
          (rider) at their own endpoints; they never reach this method because
          they are not mapped in increment_usage's field_mapping.
        """
        addon_map = {
            "generate_ai_hero": ("ai_hero_limit", "ai_hero"),
            "generate_ai_image": ("ai_images_limit", "ai_image"),
        }
        if action not in addon_map:
            return

        limit_field, addon_type = addon_map[action]
        try:
            limits = await self.get_user_limits(user_id)
            base_limit = limits.get(limit_field)
            # Unlimited tier (None) => no addon allowance is ever drawn down.
            if base_limit is None:
                return

            # Units in THIS increment that landed beyond the base limit. If the
            # user was already over the limit, the whole increment is overflow;
            # if it straddles the boundary, only the part above it counts.
            overflow = int(new_value) - max(int(prev_value), int(base_limit))
            if overflow <= 0:
                return

            consumed = 0
            for _ in range(overflow):
                if not await self.use_addon_credit(user_id, addon_type):
                    break  # no credits left (e.g. admin bypass) — stop quietly
                consumed += 1
            if consumed:
                logger.info(
                    f"🧾 Consumed {consumed} {addon_type} addon credit(s) for "
                    f"user {user_id} ({action}: {prev_value}->{new_value}, base limit {base_limit})"
                )
        except Exception as e:
            # Never let credit accounting undo a successful usage increment.
            logger.warning(f"Addon overflow consumption skipped for {action}/{user_id}: {e}")

    async def decrement_usage(self, user_id: str, action: str, count: int = 1) -> bool:
        """Decrement usage counter (for deletions)"""
        billing_period = self.get_current_billing_period()

        # Note: delivery_zones and riders counts are computed from their actual tables
        # via get_actual_resource_counts(), so they don't need tracking here
        field_mapping = {
            "create_website": "websites_count",
            "delete_website": "websites_count",
            "add_menu_item": "menu_items_count",
            "delete_menu_item": "menu_items_count"
        }

        field = field_mapping.get(action)
        if not field:
            return False

        try:
            url = f"{self.url}/rest/v1/usage_tracking"
            params = {
                "user_id": f"eq.{user_id}",
                "billing_period": f"eq.{billing_period}",
                "select": field
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=self.headers, params=params)
                if response.status_code == 200:
                    records = response.json()
                    current_value = records[0].get(field, 0) if records else 0
                else:
                    return False

            # Update with decremented value (minimum 0)
            new_value = max(0, current_value - count)
            update_data = {field: new_value}

            async with httpx.AsyncClient() as client:
                response = await client.patch(
                    url,
                    headers={**self.headers, "Prefer": "return=minimal"},
                    params={"user_id": f"eq.{user_id}", "billing_period": f"eq.{billing_period}"},
                    json=update_data
                )

            return response.status_code in [200, 204]

        except Exception as e:
            logger.error(f"Error decrementing usage: {e}")
            return False

    async def get_available_addon_credits(self, user_id: str, addon_type: Optional[str] = None) -> Dict[str, int]:
        """Get available addon credits for a user.

        Schema (production table - migration 015 + 024):
        id, user_id, toyyibpay_bill_code, addon_type, quantity, status,
        transaction_id, reference_no, created_at, updated_at,
        quantity_used, unit_price, total_price, expires_at

        Status 'active' means credits are available.
        Available credits = quantity - quantity_used WHERE status='active'
        """
        try:
            url = f"{self.url}/rest/v1/addon_purchases"
            params = {
                "user_id": f"eq.{user_id}",
                "status": "eq.active",
                "select": "addon_type,quantity,quantity_used"
            }

            if addon_type:
                params["addon_type"] = f"eq.{addon_type}"

            logger.debug(f"🔍 Querying addon credits for user {user_id[:8]}... status=active")

            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=self.headers, params=params)

            if response.status_code == 200:
                records = response.json()
                logger.debug(f"📦 Found {len(records)} addon_purchases records with status=active")

                credits = {}
                for record in records:
                    atype = record.get("addon_type")
                    qty = record.get("quantity", 0)
                    qty_used = record.get("quantity_used", 0)
                    available = max(0, qty - qty_used)

                    if available > 0:
                        if atype in credits:
                            credits[atype] += available
                        else:
                            credits[atype] = available

                logger.info(f"✅ Addon credits for user {user_id[:8]}...: {credits}")
                return credits

            logger.warning(f"⚠️ Failed to query addon_purchases: {response.status_code} {response.text[:200]}")
            return {}

        except Exception as e:
            logger.error(f"Error getting addon credits: {e}")
            return {}

    async def use_addon_credit(self, user_id: str, addon_type: str) -> bool:
        """Use one addon credit.

        Schema (production table - migration 015 + 024):
        id (PK), user_id, addon_type, quantity, quantity_used, status, ...

        Increments quantity_used by 1. Sets status to 'depleted' when fully consumed.
        """
        try:
            url = f"{self.url}/rest/v1/addon_purchases"
            params = {
                "user_id": f"eq.{user_id}",
                "addon_type": f"eq.{addon_type}",
                "status": "eq.active",
                "order": "created_at.asc",
                "limit": 1
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=self.headers, params=params)

            if response.status_code != 200:
                return False

            records = response.json()
            if not records:
                return False

            addon = records[0]
            # Production table PK is "id" (migration 015), not "addon_id" (migration 005)
            record_id = addon.get("id") or addon.get("addon_id")
            qty = addon.get("quantity", 1)
            qty_used = addon.get("quantity_used", 0)

            # Check if there are remaining credits
            if qty_used >= qty:
                return False

            new_qty_used = qty_used + 1
            new_status = "depleted" if new_qty_used >= qty else "active"

            update_url = f"{self.url}/rest/v1/addon_purchases"
            async with httpx.AsyncClient() as client:
                response = await client.patch(
                    update_url,
                    headers={**self.headers, "Prefer": "return=minimal"},
                    params={"id": f"eq.{record_id}"},
                    json={
                        "quantity_used": new_qty_used,
                        "status": new_status
                    }
                )

            return response.status_code in [200, 204]

        except Exception as e:
            logger.error(f"Error using addon credit: {e}")
            return False

    async def refund_addon_credit(self, user_id: str, addon_type: str) -> bool:
        """Give one consumed credit back (a paid job the provider never
        delivered). Decrements quantity_used on the most recently used
        purchase and re-activates it. False when nothing was consumed."""
        try:
            url = f"{self.url}/rest/v1/addon_purchases"
            params = {
                "user_id": f"eq.{user_id}",
                "addon_type": f"eq.{addon_type}",
                "quantity_used": "gt.0",
                "status": "in.(active,depleted)",
                "order": "updated_at.desc.nullslast,created_at.desc",
                "limit": 1,
            }
            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=self.headers, params=params)
            if response.status_code != 200 or not response.json():
                return False
            addon = response.json()[0]
            record_id = addon.get("id") or addon.get("addon_id")
            new_qty_used = max(0, int(addon.get("quantity_used", 0)) - 1)
            async with httpx.AsyncClient() as client:
                response = await client.patch(
                    url,
                    headers={**self.headers, "Prefer": "return=minimal"},
                    params={"id": f"eq.{record_id}"},
                    json={"quantity_used": new_qty_used, "status": "active"},
                )
            ok = response.status_code in [200, 204]
            if ok:
                logger.info(f"↩️ Refunded 1 {addon_type} credit to user {user_id[:8]}...")
            return ok
        except Exception as e:
            logger.error(f"Error refunding addon credit: {e}")
            return False

    async def create_subscription(self, user_id: str, tier: str, toyyibpay_bill_code: str = None) -> bool:
        """Create or update user subscription"""
        try:
            price = self.TIER_PRICES.get(tier, 5.00)
            now = datetime.utcnow()
            end_date = now + timedelta(days=30)

            subscription_data = {
                "user_id": user_id,
                "tier": tier,
                "status": "active",
                "price": price,
                "start_date": now.isoformat(),
                "end_date": end_date.isoformat(),
                "auto_renew": True,
                "toyyibpay_bill_code": toyyibpay_bill_code
            }

            # Check if subscription exists
            existing = await self.get_user_subscription(user_id)

            url = f"{self.url}/rest/v1/subscriptions"

            if existing:
                # Update existing
                async with httpx.AsyncClient() as client:
                    response = await client.patch(
                        url,
                        headers={**self.headers, "Prefer": "return=minimal"},
                        params={"user_id": f"eq.{user_id}"},
                        json=subscription_data
                    )
            else:
                # Create new
                async with httpx.AsyncClient() as client:
                    response = await client.post(
                        url,
                        headers={**self.headers, "Prefer": "return=representation"},
                        json=subscription_data
                    )

            success = response.status_code in [200, 201, 204]
            if success:
                logger.info(f"Subscription created/updated for user {user_id}: {tier}")
            return success

        except Exception as e:
            logger.error(f"Error creating subscription: {e}")
            return False

    async def renew_subscription(self, user_id: str) -> Dict[str, Any]:
        """Renew user's current subscription"""
        subscription = await self.get_user_subscription(user_id)
        if not subscription:
            return {"success": False, "message": "No subscription found"}

        tier = subscription.get("tier", "starter")
        price = self.TIER_PRICES.get(tier, 5.00)

        now = datetime.utcnow()
        # If current subscription is still valid, extend from end date
        current_end = subscription.get("end_date")
        if current_end:
            try:
                end_dt = datetime.fromisoformat(current_end.replace("Z", "+00:00"))
                if end_dt > now.replace(tzinfo=end_dt.tzinfo):
                    now = end_dt.replace(tzinfo=None)
            except Exception:
                pass

        new_end_date = now + timedelta(days=30)

        try:
            url = f"{self.url}/rest/v1/subscriptions"
            async with httpx.AsyncClient() as client:
                response = await client.patch(
                    url,
                    headers={**self.headers, "Prefer": "return=minimal"},
                    params={"user_id": f"eq.{user_id}"},
                    json={
                        "status": "active",
                        "end_date": new_end_date.isoformat()
                    }
                )

            if response.status_code in [200, 204]:
                return {
                    "success": True,
                    "new_end_date": new_end_date.isoformat(),
                    "amount": price
                }

            return {"success": False, "message": "Failed to renew subscription"}

        except Exception as e:
            logger.error(f"Error renewing subscription: {e}")
            return {"success": False, "message": str(e)}

    async def suspend_service(self, user_id: str) -> bool:
        """Suspend user's service (when subscription expires)"""
        try:
            url = f"{self.url}/rest/v1/subscriptions"
            async with httpx.AsyncClient() as client:
                response = await client.patch(
                    url,
                    headers={**self.headers, "Prefer": "return=minimal"},
                    params={"user_id": f"eq.{user_id}"},
                    json={"status": "suspended"}
                )

            success = response.status_code in [200, 204]
            if success:
                logger.info(f"Service suspended for user: {user_id}")
                # TODO: Disable user's websites
            return success

        except Exception as e:
            logger.error(f"Error suspending service: {e}")
            return False

    async def reactivate_service(self, user_id: str) -> bool:
        """Reactivate user's service after renewal"""
        try:
            url = f"{self.url}/rest/v1/subscriptions"
            async with httpx.AsyncClient() as client:
                response = await client.patch(
                    url,
                    headers={**self.headers, "Prefer": "return=minimal"},
                    params={"user_id": f"eq.{user_id}"},
                    json={"status": "active"}
                )

            success = response.status_code in [200, 204]
            if success:
                logger.info(f"Service reactivated for user: {user_id}")
                # TODO: Enable user's websites
            return success

        except Exception as e:
            logger.error(f"Error reactivating service: {e}")
            return False

    async def get_expiring_subscriptions(self, days: int) -> List[Dict[str, Any]]:
        """Get subscriptions expiring in the specified number of days"""
        try:
            target_date = (datetime.utcnow() + timedelta(days=days)).date()
            url = f"{self.url}/rest/v1/subscriptions"
            # Use an explicit range query (avoid duplicate dict keys)
            query_url = (
                f"{url}"
                f"?status=eq.active"
                f"&end_date=gte.{target_date}T00:00:00"
                f"&end_date=lt.{target_date}T23:59:59"
            )

            async with httpx.AsyncClient() as client:
                response = await client.get(query_url, headers=self.headers)

            if response.status_code == 200:
                return response.json()
            return []

        except Exception as e:
            logger.error(f"Error getting expiring subscriptions: {e}")
            return []


# Singleton instance
subscription_service = SubscriptionService()
