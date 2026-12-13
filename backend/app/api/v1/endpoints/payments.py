"""
Payment Endpoints
Handles Stripe payments and subscriptions
"""

from fastapi import APIRouter, HTTPException, status, Depends, Request
from typing import Optional
from pydantic import BaseModel
from loguru import logger

# Request models for payment endpoints
class SubscriptionRequest(BaseModel):
    user_id: str  # UUID string from Supabase

class AddonPurchaseRequest(BaseModel):
    user_id: str  # UUID string from Supabase
    addon_type: str
    quantity: int = 1

from app.models.schemas import (
    CheckoutSessionRequest,
    CheckoutSessionResponse,
    SubscriptionTier
)
from app.services.payment_service import payment_service
from app.services.supabase_client import supabase_service
from app.services.toyyibpay_service import toyyibpay_service
from app.core.security import get_current_user, require_verified_email
from app.core.admin import require_admin
from app.core.config import settings
from app.utils.html_inject import insert_before_body

router = APIRouter()


@router.get("/plans", response_model=dict)
async def get_subscription_plans():
    """
    Get all available subscription plans
    """
    try:
        plans = await payment_service.get_subscription_plans()

        return {
            "plans": [
                {
                    "tier": tier,
                    "name": plan["name"],
                    "price_monthly": plan["price_monthly"],
                    "price_yearly": plan["price_yearly"],
                    "features": plan["features"],
                    "max_websites": plan["max_websites"],
                    "custom_domain": tier == SubscriptionTier.PRO
                }
                for tier, plan in plans.items()
            ]
        }

    except Exception as e:
        logger.error(f"Error getting plans: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve subscription plans"
        )


@router.post("/create-checkout-session", response_model=CheckoutSessionResponse)
async def create_checkout_session(
    request: CheckoutSessionRequest,
    current_user: dict = Depends(require_verified_email)
):
    """
    Create Stripe checkout session for subscription.

    Requires a verified email (require_verified_email) — payment is gated
    behind email verification.
    """
    try:
        user_id = current_user.get("sub")
        email = current_user.get("email")

        # Create checkout session
        session = await payment_service.create_checkout_session(
            user_id=user_id,
            email=email,
            tier=request.tier,
            billing_period=request.billing_period
        )

        return CheckoutSessionResponse(
            session_id=session["session_id"],
            checkout_url=session["checkout_url"]
        )

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error(f"Error creating checkout session: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create checkout session"
        )


# NOTE (audit C2): the Stripe webhook route was REMOVED.
# BinaApp bills via ToyyibPay; STRIPE_WEBHOOK_SECRET defaults to "", which made
# stripe.Webhook.construct_event() accept an attacker-forged signature and grant
# a free subscription via metadata.user_id/tier. The endpoint had no legitimate
# traffic. Stripe payments are handled nowhere else; ToyyibPay uses
# /toyyibpay/callback. payment_service.handle_webhook is now hard-disabled too.


@router.get("/subscription", response_model=dict)
async def get_subscription(current_user: dict = Depends(get_current_user)):
    """
    Get current user's subscription
    """
    try:
        user_id = current_user.get("sub")

        subscription = await supabase_service.get_user_subscription(user_id)

        if not subscription:
            return {
                "tier": SubscriptionTier.FREE,
                "status": "active",
                "max_websites": 1,
                "features": payment_service.PLANS[SubscriptionTier.FREE]["features"]
            }

        tier = subscription.get("tier", SubscriptionTier.FREE)
        plan = payment_service.PLANS.get(tier)

        return {
            "tier": tier,
            "status": subscription.get("status"),
            "max_websites": plan["max_websites"],
            "features": plan["features"],
            "stripe_customer_id": subscription.get("stripe_customer_id"),
            "stripe_subscription_id": subscription.get("stripe_subscription_id")
        }

    except Exception as e:
        logger.error(f"Error getting subscription: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve subscription"
        )


@router.post("/cancel-subscription")
async def cancel_subscription(current_user: dict = Depends(get_current_user)):
    """
    Cancel current subscription
    """
    try:
        user_id = current_user.get("sub")

        subscription = await supabase_service.get_user_subscription(user_id)

        if not subscription or subscription.get("tier") == SubscriptionTier.FREE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No active subscription to cancel"
            )

        stripe_subscription_id = subscription.get("stripe_subscription_id")
        if not stripe_subscription_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No Stripe subscription found"
            )

        # Cancel in Stripe
        success = await payment_service.cancel_subscription(stripe_subscription_id)

        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to cancel subscription"
            )

        # Update database
        await supabase_service.update_subscription(user_id, {
            "status": "cancelled",
            "tier": SubscriptionTier.FREE
        })

        logger.info(f"Subscription cancelled for user: {user_id}")

        return {
            "message": "Subscription cancelled successfully"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error cancelling subscription: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to cancel subscription"
        )


# ============================================
# ToyyibPay Endpoints
# ============================================

@router.get("/test", dependencies=[Depends(require_admin)])
async def test_toyyibpay():
    """
    Test ToyyibPay integration
    Creates a test bill to verify API connection
    """
    try:
        result = toyyibpay_service.test_connection()

        return {
            "success": result.get("success", False),
            "sandbox": settings.TOYYIBPAY_SANDBOX,
            "base_url": toyyibpay_service.base_url,
            "result": result
        }

    except Exception as e:
        logger.error(f"ToyyibPay test failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"ToyyibPay test failed: {str(e)}"
        )


@router.get("/test-credentials", dependencies=[Depends(require_admin)])
async def test_toyyibpay_credentials():
    """
    Test ToyyibPay credentials and configuration
    Returns detailed configuration info and attempts to create a test bill
    """
    try:
        logger.info("🔍 Testing ToyyibPay credentials...")

        result = toyyibpay_service.test_connection()

        return {
            "success": result.get("success", False),
            "sandbox": settings.TOYYIBPAY_SANDBOX,
            "base_url": toyyibpay_service.base_url,
            "config": result.get("config", {}),
            "bill_code": result.get("bill_code"),
            "payment_url": result.get("payment_url"),
            "error": result.get("error"),
            "details": result.get("details")
        }

    except Exception as e:
        logger.error(f"ToyyibPay credentials test failed: {e}", exc_info=True)
        return {
            "success": False,
            "error": str(e),
            "sandbox": settings.TOYYIBPAY_SANDBOX,
            "base_url": toyyibpay_service.base_url
        }


@router.post("/toyyibpay/create-bill")
async def create_toyyibpay_bill(
    request: Request,
    current_user: dict = Depends(require_verified_email)
):
    """
    Create a ToyyibPay bill for subscription payment.

    Requires a verified email (require_verified_email) — payment is gated
    behind email verification.
    """
    # DISABLED (audit C6/H1). This endpoint created a ToyyibPay bill from a
    # CLIENT-SUPPLIED amount and wrote NO transactions/payments record at all, so
    # any payment on it was unmatchable on the callback (money taken, nothing
    # granted) — and the amount was attacker-controlled. It has no callers.
    # Subscription bills go through POST /payments/subscribe/{tier} (server-side
    # price + recorded transaction). Refuse rather than mint an untrackable bill.
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="This endpoint is disabled. Use /payments/subscribe/{tier}.",
    )


@router.post("/toyyibpay/callback")
async def toyyibpay_callback(request: Request):
    """
    Handle ToyyibPay payment callback
    This is called by ToyyibPay after payment is processed.

    Processes payments for:
    - Subscription upgrades/renewals
    - Addon purchases
    """
    try:
        # Get form data from callback
        form_data = await request.form()
        data = dict(form_data)

        logger.info(f"📥 ToyyibPay callback received: {data}")

        result = toyyibpay_service.verify_callback(data)

        # Reject callbacks that failed signature verification
        if result.get("reject"):
            logger.warning(
                f"ToyyibPay callback rejected (signature): {result.get('error')} — "
                f"remote={request.client.host if request.client else 'unknown'}"
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result.get("error", "Invalid callback signature"),
            )

        if result.get("success") and result.get("status") == "paid":
            bill_code = result.get("bill_code")
            tp_transaction_id = result.get("transaction_id")
            reference = result.get("reference")
            amount = result.get("amount")

            logger.info(f"✅ Payment successful for bill: {bill_code}")
            logger.info(f"   ToyyibPay Transaction ID: {tp_transaction_id}")
            logger.info(f"   Reference: {reference}")
            logger.info(f"   Amount: {amount}")

            # Process the payment using the new subscription system tables
            await _process_successful_payment(bill_code, tp_transaction_id)

        elif result.get("status") == "pending":
            logger.info(f"⏳ Payment pending for bill: {result.get('bill_code')}")

        else:
            logger.warning(f"❌ Payment failed or unknown status: {result}")
            # Update transaction status to failed if we can find it
            bill_code = result.get("bill_code")
            if bill_code:
                await _update_transaction_status(bill_code, "failed")

        return {"status": "OK"}

    except Exception as e:
        logger.error(f"ToyyibPay callback error: {e}", exc_info=True)
        return {"status": "ERROR", "message": str(e)}


async def _process_successful_payment(bill_code: str, tp_transaction_id: str = None):
    """
    Process a successful payment by updating the appropriate tables.

    Handles:
    - Subscription payments (new subscriptions, upgrades, renewals)
    - Addon purchases
    """
    from datetime import datetime

    try:
        # Find the transaction by bill_code in the transactions table
        url = f"{settings.SUPABASE_URL}/rest/v1/transactions"
        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json"
        }

        import httpx
        async with httpx.AsyncClient() as client:
            response = await client.get(
                url,
                headers=headers,
                params={"toyyibpay_bill_code": f"eq.{bill_code}"}
            )

        if response.status_code != 200:
            logger.error(f"Failed to find transaction for bill_code {bill_code}")
            return

        transactions = response.json()

        if not transactions:
            # A mysyg.com wish bill has no transactions row (no BinaApp user).
            from app.services.wishes import handle_paid_bill as _handle_wish_bill
            if await _handle_wish_bill(bill_code, tp_transaction_id):
                return
            logger.warning(f"⚠️ No transaction found for bill_code: {bill_code}")
            # Try legacy payments table as fallback
            await _process_legacy_payment(bill_code, tp_transaction_id)
            return

        transaction = transactions[0]
        transaction_id = transaction.get("transaction_id")
        user_id = transaction.get("user_id")
        transaction_type = transaction.get("transaction_type")
        metadata = transaction.get("metadata", {})
        amount = transaction.get("amount")
        invoice_number = transaction.get("invoice_number")
        existing_status = transaction.get("payment_status")

        # Idempotency check: skip if already successfully processed
        if existing_status == "success":
            logger.info(f"⏭️ Duplicate callback — transaction {transaction_id} already processed (bill_code={bill_code}, tp_tx={tp_transaction_id}). Skipping.")
            return

        logger.info(f"📝 Found transaction: {transaction_id}")
        logger.info(f"   User: {user_id}")
        logger.info(f"   Type: {transaction_type}")
        logger.info(f"   Metadata: {metadata}")

        # Apply benefits FIRST, mark the transaction success LAST (audit C5).
        # If a benefit step fails we leave payment_status unchanged (pending) so
        # a later verify-payment / recover-pending run retries it — instead of
        # marking success up-front and having the idempotency guard permanently
        # skip a grant that never actually happened (money taken, nothing given).
        if transaction_type in ["subscription", "renewal"]:
            benefits_ok = await _process_subscription_payment(user_id, metadata, bill_code)
        elif transaction_type == "addon":
            benefits_ok = await _process_addon_payment(user_id, transaction_id, metadata, bill_code)
        else:
            # Unknown type: nothing to grant. Don't wedge the row on retries.
            benefits_ok = True

        if not benefits_ok:
            logger.error(
                f"❌ Benefits not applied for transaction {transaction_id} "
                f"(bill_code={bill_code}); leaving payment_status pending for retry."
            )
            return

        # Benefits applied — now mark the transaction success (ensure invoice #).
        patch_data = {
            "payment_status": "success",
            "toyyibpay_transaction_id": tp_transaction_id,
            "payment_date": datetime.utcnow().isoformat()
        }

        if not invoice_number:
            try:
                from app.services.subscription_service import subscription_service
                patch_data["invoice_number"] = await subscription_service.generate_invoice_number()
            except Exception as inv_err:
                logger.warning(f"Could not generate invoice number: {inv_err}")

        async with httpx.AsyncClient() as client:
            patch_resp = await client.patch(
                url,
                headers={**headers, "Prefer": "return=minimal"},
                params={"transaction_id": f"eq.{transaction_id}"},
                json=patch_data
            )

        if patch_resp.status_code not in [200, 204]:
            logger.error(f"❌ Benefits applied but failed to mark transaction {transaction_id} success: {patch_resp.status_code} {patch_resp.text}")
        else:
            logger.info(f"✅ Transaction {transaction_id} marked as success")

    except Exception as e:
        logger.error(f"Error processing payment for bill_code {bill_code}: {e}", exc_info=True)


async def _resolve_plan_id_for_tier(tier: str) -> Optional[str]:
    """Resolve subscription_plans.plan_id for a tier (plan_name).

    The serve-time subdomain gate (plan_features.can_publish_subdomain) joins
    subscriptions.plan_id → subscription_plans to read the feature flags. If a
    paid activation flips `tier` to starter/basic/pro but leaves `plan_id`
    pointing at the signup-default FREE plan, that join lands on the free plan
    (can_publish_subdomain:false) and the paid user's site serves the paywall.
    Resolving plan_id from the tier on every activation keeps tier and plan_id
    from ever disagreeing.

    Returns None on any error/miss. Callers must treat None as "leave plan_id
    untouched" (writing a guessed/wrong id would be worse than a no-op) and log
    loudly so the drift is visible.
    """
    import httpx

    if not tier:
        return None

    url = f"{settings.SUPABASE_URL}/rest/v1/subscription_plans"
    headers = {
        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                url,
                headers=headers,
                params={"plan_name": f"eq.{tier}", "select": "plan_id", "limit": "1"},
            )
        if resp.status_code == 200:
            rows = resp.json()
            if rows:
                return rows[0].get("plan_id")
            logger.error(
                f"⚠️ plan_id resolver: no subscription_plans row for tier '{tier}'"
            )
        else:
            logger.error(
                f"⚠️ plan_id resolver: non-200 for tier '{tier}': "
                f"{resp.status_code} {resp.text[:200]}"
            )
    except Exception as e:
        logger.error(f"⚠️ plan_id resolver failed for tier '{tier}': {e}")
    return None


async def _process_subscription_payment(user_id: str, metadata: dict, bill_code: str):
    """Process a subscription or renewal payment.

    Targets the user's most-recent subscription row regardless of status
    (a renewing user is typically expired/grace/locked, not active), scopes
    the PATCH to that single row's id, clears stale lock fields, and unlocks
    any subscription-induced website_lock_status rows so public sites
    resume serving.
    """
    from datetime import datetime, timedelta

    plan = metadata.get("plan", "starter")
    price = TIER_PRICES.get(plan, 5.00)

    logger.info(f"📝 Processing subscription payment for user {user_id}, plan: {plan}")

    try:
        url = f"{settings.SUPABASE_URL}/rest/v1/subscriptions"
        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json"
        }

        import httpx

        # Get the user's most-recent subscription row (any status). A user
        # paying to renew is normally expired/grace/locked — filtering to
        # status=active here would miss them and we'd create a duplicate row.
        async with httpx.AsyncClient() as client:
            response = await client.get(
                url,
                headers=headers,
                params={
                    "user_id": f"eq.{user_id}",
                    "select": "id,end_date,current_period_end",
                    "order": "current_period_end.desc.nullslast,end_date.desc.nullslast,created_at.desc",
                    "limit": "1",
                },
            )

        existing_sub = response.json() if response.status_code == 200 else []

        now = datetime.utcnow()

        # Calculate new end date
        if existing_sub:
            current_end = existing_sub[0].get("end_date")
            if current_end:
                try:
                    end_dt = datetime.fromisoformat(current_end.replace("Z", "+00:00"))
                    # If current subscription is still valid, extend from end date
                    if end_dt > now.replace(tzinfo=end_dt.tzinfo):
                        now = end_dt.replace(tzinfo=None)
                except Exception:
                    pass

        new_end_date = now + timedelta(days=30)

        # Resolve plan_id from the tier so the serve-time subdomain gate (which
        # joins subscriptions.plan_id → subscription_plans) reads the PAID
        # plan's features instead of the stale signup-default free plan_id.
        plan_id = await _resolve_plan_id_for_tier(plan)
        if not plan_id:
            logger.error(
                f"❌ Could not resolve plan_id for tier '{plan}' (user {user_id}); "
                f"leaving plan_id unchanged — site may serve the paywall despite payment"
            )

        subscription_data = {
            "tier": plan,
            "status": "active",
            "start_date": datetime.utcnow().isoformat(),
            "end_date": new_end_date.isoformat(),
            "price": price,
            "toyyibpay_bill_code": bill_code,
            "auto_renew": True,
            # A real payment is never a comp sub. Clearing is_promo here is what
            # makes a promo user who converts to paid (month 2) report as paid
            # rather than staying is_promo=true forever and corrupting reporting.
            "is_promo": False,
            # Clear stale lock fields from any previous expired/grace/locked
            # cycle. Without this, the row keeps grace_period_end / locked_at
            # / lock_reason set after payment and readers misinterpret it.
            "grace_period_end": None,
            "locked_at": None,
            "lock_reason": None,
        }

        # Only write plan_id when we resolved it — never overwrite with a guess.
        if plan_id:
            subscription_data["plan_id"] = plan_id

        async with httpx.AsyncClient() as client:
            if existing_sub:
                # Scope the PATCH to the single row we picked. The previous
                # version patched every row matching user_id, which would
                # overwrite unrelated historical rows for the same user.
                subscription_id = existing_sub[0]["id"]
                response = await client.patch(
                    url,
                    headers={**headers, "Prefer": "return=minimal"},
                    params={"id": f"eq.{subscription_id}"},
                    json=subscription_data
                )
            else:
                # No subscription row exists — insert a fresh active one.
                subscription_data["user_id"] = user_id
                response = await client.post(
                    url,
                    headers={**headers, "Prefer": "return=minimal"},
                    json=subscription_data
                )

        if response.status_code in [200, 201, 204]:
            logger.info(f"✅ Subscription updated for user {user_id}: {plan} until {new_end_date}")

            # Clear subscription-induced website locks so the public-site
            # middleware stops serving the locked page. Filtered by
            # lock_reason=subscription_expired so future admin/abuse locks
            # are never auto-cleared by a payment. Best-effort: a failure
            # here must not abort the payment flow.
            try:
                lock_url = f"{settings.SUPABASE_URL}/rest/v1/website_lock_status"
                async with httpx.AsyncClient() as client:
                    unlock_resp = await client.patch(
                        lock_url,
                        headers={**headers, "Prefer": "return=minimal"},
                        params={
                            "user_id": f"eq.{user_id}",
                            "lock_reason": "eq.subscription_expired",
                        },
                        json={
                            "is_locked": False,
                            "unlocked_at": datetime.utcnow().isoformat(),
                            "unlocked_by": "payment",
                            "updated_at": datetime.utcnow().isoformat(),
                        },
                    )
                if unlock_resp.status_code in [200, 204]:
                    logger.info(f"✅ Cleared subscription website locks for user {user_id}")
                else:
                    logger.warning(
                        f"Could not clear website_lock_status for {user_id}: "
                        f"{unlock_resp.status_code} {unlock_resp.text[:200]}"
                    )
            except Exception as unlock_err:
                logger.warning(f"website_lock_status unlock failed for {user_id}: {unlock_err}")

            # Reset monthly usage counters for the new billing period
            billing_period = datetime.utcnow().strftime("%Y-%m")
            usage_url = f"{settings.SUPABASE_URL}/rest/v1/usage_tracking"

            async with httpx.AsyncClient() as client:
                # Check if usage tracking exists for this period
                response = await client.get(
                    usage_url,
                    headers=headers,
                    params={
                        "user_id": f"eq.{user_id}",
                        "billing_period": f"eq.{billing_period}"
                    }
                )

                # Upsert usage tracking for this period (avoids 400 on duplicate)
                await client.post(
                    f"{usage_url}?on_conflict=user_id,billing_period",
                    headers={
                        **headers,
                        "Prefer": "return=minimal,resolution=merge-duplicates"
                    },
                    json={
                        "user_id": user_id,
                        "billing_period": billing_period,
                        "websites_count": 0,
                        "menu_items_count": 0,
                        "ai_hero_used": 0,
                        "ai_images_used": 0,
                        "delivery_zones_count": 0,
                        "riders_count": 0
                    }
                )
                logger.info(f"✅ Upserted usage tracking for billing period {billing_period}")

            # Re-enable suspended websites if any
            websites_url = f"{settings.SUPABASE_URL}/rest/v1/websites"
            async with httpx.AsyncClient() as client:
                await client.patch(
                    websites_url,
                    headers={**headers, "Prefer": "return=minimal"},
                    params={
                        "user_id": f"eq.{user_id}",
                        "status": "eq.suspended"
                    },
                    json={"status": "published"}
                )
            logger.info(f"✅ Re-enabled suspended websites for user {user_id}")

            # Promote the user's pre-payment DRAFT to a live published site.
            # The generator persists finished HTML as a status='pending_payment'
            # draft (main.py), but the only code that turns a draft into a live
            # site lived in the frontend-driven /api/publish path — which the
            # post-payment redirect never reliably calls. The ToyyibPay callback
            # is the one thing guaranteed to run after a real payment, so we do
            # the promotion here, server-side, keyed by user_id. Best-effort:
            # wrapped so a promotion failure can never abort subscription
            # activation (the sub is already active above).
            logger.info(f"🟢 promotion CALLED for user {user_id}")
            try:
                await _promote_pending_draft_for_user(user_id, bill_code)
            except Exception as promo_err:
                import traceback
                logger.error(
                    f"❌ Draft promotion failed for user {user_id} "
                    f"(subscription still active): {promo_err}\n"
                    f"{traceback.format_exc()}"
                )
            # Subscription row was activated — the benefit is applied. The
            # follow-up steps above (unlock/usage/promote) are best-effort.
            return True
        else:
            logger.error(f"❌ Failed to update subscription: {response.status_code}")
            return False

    except Exception as e:
        logger.error(f"Error processing subscription payment: {e}", exc_info=True)
        return False


def _slugify_business_name(name: str) -> str:
    """Turn a business name into a subdomain-safe base slug.

    Lowercase, ASCII alnum + single hyphens, no leading/trailing hyphen,
    trimmed to leave room for a uniqueness suffix. Returns "" if nothing
    usable survives (caller falls back to a uuid-derived slug).
    """
    import re

    base = (name or "").lower()
    base = re.sub(r"[^a-z0-9]+", "-", base)
    base = re.sub(r"-+", "-", base).strip("-")
    return base[:24].strip("-")


async def _subdomain_is_taken(subdomain: str, headers: dict) -> bool:
    """True if any websites row already uses this subdomain."""
    import httpx

    url = f"{settings.SUPABASE_URL}/rest/v1/websites"
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            url,
            headers=headers,
            params={"subdomain": f"eq.{subdomain}", "select": "id", "limit": "1"},
        )
    return resp.status_code == 200 and bool(resp.json())


async def _promote_pending_draft_for_user(user_id: str, bill_code: Optional[str] = None):
    """Promote a user's pre-payment draft into a live site, for a specific bill.

    Steps:
      A. Per-bill idempotency — if this bill already promoted a draft, no-op.
      B. Quota gate — never promote past the plan's website limit.
      C. Find the most-recent UNCLAIMED status='pending_payment' draft.
      D. Atomically claim that draft for this bill (closes the webhook/verify race).
      E. Pick a real subdomain slug (uniqueness-checked).
      F. Ensure the chat widget is present.
      G. Upload the HTML to Supabase Storage (middleware serves from storage).
      H. Flip the draft row to status='published'.
      I. Consume a website addon credit if the slot came from one, then count it.

    Keyed to bill_code (migration 046 column promoted_bill_code) rather than
    "most-recent draft by user_id": one bill promotes at most one specific draft,
    so the callback + verify-payment + recover invocations for a single payment
    can no longer each promote a *different* draft. Gated on
    check_limit("create_website") so a renewal/upgrade can never push a user past
    their website limit. Degrades gracefully (quota gate still applies, per-bill
    race guard disabled) if migration 046 isn't applied yet.

    Best-effort + idempotent: a no-op (no draft / already promoted / over limit /
    lost the claim race) is logged, never raised.
    """
    from datetime import datetime
    import httpx
    from app.services.subscription_service import subscription_service

    logger.info(f"🟢 promotion entered for user {user_id} (bill={bill_code})")

    headers = {
        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
    }
    websites_url = f"{settings.SUPABASE_URL}/rest/v1/websites"

    # A. Per-bill idempotency + capability probe for the claim column. If THIS
    #    bill already promoted a draft, stop here — this is what makes the
    #    callback/verify-payment/recover invocations for one payment converge on
    #    a single published site instead of each promoting a different draft.
    column_available = True
    if bill_code:
        async with httpx.AsyncClient() as client:
            already = await client.get(
                websites_url,
                headers=headers,
                params={
                    "promoted_bill_code": f"eq.{bill_code}",
                    "select": "id,status",
                    "limit": "1",
                },
            )
        if already.status_code == 400 and "promoted_bill_code" in already.text:
            column_available = False
            logger.warning(
                "⚠️ Promotion: promoted_bill_code column missing (migration 046 not "
                "applied) — per-bill race guard disabled; quota gate still applies."
            )
        elif already.status_code == 200 and already.json():
            logger.info(
                f"⏭️ Promotion no-op: bill {bill_code} already promoted draft "
                f"{already.json()[0].get('id')} for user {user_id}."
            )
            return

    # B. Quota gate — promotion is a create-website event, so it must respect the
    #    plan's website limit (a renewal must never silently publish an extra
    #    draft past the cap). Fail OPEN only on an unexpected check_limit error: a
    #    paid site going live matters more than a rare over-count; a definitive
    #    not-allowed result blocks and leaves the draft pending_payment.
    using_addon = False
    try:
        limit_result = await subscription_service.check_limit(user_id, "create_website")
        if not limit_result.get("allowed"):
            logger.warning(
                f"⛔ Promotion blocked for user {user_id}: website limit reached "
                f"({limit_result.get('current_usage')}/{limit_result.get('limit')}). "
                f"Draft stays pending_payment; user must upgrade or buy a website slot."
            )
            return
        using_addon = bool(limit_result.get("using_addon"))
    except Exception as limit_err:
        logger.error(
            f"⚠️ Promotion: check_limit failed for user {user_id}; proceeding "
            f"(fail-open so a paid site still goes live): {limit_err}"
        )

    # C. Most-recent UNCLAIMED pending_payment draft for this user.
    #    requested_subdomain (migration 044) is the user's build-time subdomain
    #    choice. Select it, but degrade gracefully if the column hasn't been
    #    applied to this database yet: a missing-column 400 would otherwise abort
    #    promotion for EVERY user. On that error we retry the legacy select so
    #    the working flow keeps publishing (just without the subdomain override).
    _base_select = "id,user_id,business_name,name,subdomain,html_content,status"
    base_params = {
        "user_id": f"eq.{user_id}",
        "status": "eq.pending_payment",
        "order": "created_at.desc",
        "limit": "1",
    }
    if column_available:
        # Only consider drafts not already claimed by another bill.
        base_params["promoted_bill_code"] = "is.null"
    async with httpx.AsyncClient() as client:
        # site_domain (migration 061): binaapp.my or mysyg.com, chosen in the
        # publish modal and saved on the draft by /api/draft/publish-intent.
        resp = await client.get(
            websites_url,
            headers=headers,
            params={**base_params, "select": f"{_base_select},requested_subdomain,site_domain"},
        )
        if resp.status_code == 400 and "site_domain" in resp.text:
            logger.warning("⚠️ Promotion: site_domain column missing (migration 061) — default domain.")
            resp = await client.get(
                websites_url,
                headers=headers,
                params={**base_params, "select": f"{_base_select},requested_subdomain"},
            )
        if resp.status_code == 400 and "requested_subdomain" in resp.text:
            logger.warning(
                "⚠️ Promotion: requested_subdomain column missing (migration 044 "
                "not applied yet) — falling back to legacy slug-from-name."
            )
            resp = await client.get(
                websites_url,
                headers=headers,
                params={**base_params, "select": _base_select},
            )

    if resp.status_code != 200:
        logger.warning(
            f"⚠️ Promotion: could not query drafts for user {user_id}: "
            f"{resp.status_code} {resp.text[:200]}"
        )
        return

    drafts = resp.json()
    if not drafts:
        logger.info(
            f"⏭️ Promotion no-op for user {user_id}: no unclaimed pending_payment "
            f"draft (renewal, already published, or all drafts already claimed)."
        )
        return

    draft = drafts[0]
    website_id = draft["id"]
    html_content = draft.get("html_content") or ""
    business_name = draft.get("business_name") or draft.get("name") or "Business"

    if not html_content:
        logger.warning(
            f"⚠️ Promotion: draft {website_id} for user {user_id} has empty "
            f"html_content — cannot publish. Leaving as pending_payment."
        )
        return

    # D. Atomically claim this draft for this bill. The conditional
    #    WHERE status='pending_payment' AND promoted_bill_code IS NULL means only
    #    the first of two concurrent invocations wins; the loser gets 0 rows back
    #    and no-ops here instead of going on to promote a *different* draft.
    if bill_code and column_available:
        async with httpx.AsyncClient() as client:
            claim_resp = await client.patch(
                websites_url,
                headers={**headers, "Prefer": "return=representation"},
                params={
                    "id": f"eq.{website_id}",
                    "status": "eq.pending_payment",
                    "promoted_bill_code": "is.null",
                },
                json={"promoted_bill_code": bill_code},
            )
        claimed = claim_resp.json() if claim_resp.status_code in (200, 201) else []
        if not claimed:
            logger.info(
                f"⏭️ Promotion no-op: draft {website_id} already claimed by a "
                f"concurrent promotion (user {user_id}, bill {bill_code})."
            )
            return

    # 2. Subdomain: prefer the subdomain the user explicitly chose at build time
    #    (saved on the draft as requested_subdomain by /api/draft/publish-intent).
    #    Only regenerate a slug from the business name when the user left the
    #    subdomain field blank. The collision-suffix logic below still applies as
    #    a safety net if the chosen subdomain is already taken by another site.
    requested_slug = _slugify_business_name(draft.get("requested_subdomain") or "")
    if len(requested_slug) >= 2:
        base_slug = requested_slug
    else:
        base_slug = _slugify_business_name(business_name)
        if len(base_slug) < 3:
            base_slug = f"site-{str(website_id).replace('-', '')[:8]}"

    subdomain = base_slug
    if await _subdomain_is_taken(subdomain, headers):
        subdomain = None
        for n in range(2, 12):
            candidate = f"{base_slug[:22]}-{n}"
            if not await _subdomain_is_taken(candidate, headers):
                subdomain = candidate
                break
        if subdomain is None:
            # Extremely unlikely; fall back to a uuid-derived unique slug.
            subdomain = f"{base_slug[:18]}-{str(website_id).replace('-', '')[:6]}"

    logger.info(
        f"🪪 Promoting pre-payment draft {website_id} → published for user "
        f"{user_id} (subdomain chosen: {subdomain})"
    )

    # 3. Ensure a chat entry point is present (every published site needs
    #    one — and only one: skip when the chat-widget.js script tag or the
    #    inline chat button from inject_ordering_system already exists).
    if "widgets/chat-widget.js" not in html_content and "binaapp-inline-chat-btn" not in html_content:
        chat_widget_tag = (
            "\n<!-- BinaApp Chat Widget - Customer to Owner Chat -->\n"
            '<script src="https://binaapp-backend.onrender.com/static/widgets/chat-widget.js"\n'
            f'        data-website-id="{website_id}"\n'
            '        data-api-url="https://binaapp-backend.onrender.com"></script>'
        )
        if "</body>" in html_content:
            html_content = insert_before_body(html_content, chat_widget_tag)
        else:
            html_content += chat_widget_tag

    # 4. Upload to Supabase Storage FIRST. The subdomain middleware serves from
    #    storage; if this fails we must NOT flip the DB to published (that would
    #    show a live site in the dashboard that 404s to visitors).
    storage_url = (
        f"{settings.SUPABASE_URL}/storage/v1/object/websites/{subdomain}/index.html"
    )
    storage_headers = {
        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "text/html; charset=utf-8",
        "x-upsert": "true",
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        upload_resp = await client.post(
            storage_url, headers=storage_headers, content=html_content.encode("utf-8")
        )

    if upload_resp.status_code not in [200, 201]:
        logger.error(
            f"❌ Promotion: storage upload failed for {subdomain} "
            f"(draft {website_id}, user {user_id}): "
            f"{upload_resp.status_code} {upload_resp.text[:200]}. "
            f"Leaving row as pending_payment so it can be retried/republished."
        )
        return

    logger.info(f"✅ Promotion: uploaded {subdomain}/index.html to storage")

    # 5. Flip the draft row to published with the real subdomain + url.
    from app.services.site_domains import site_url
    published_url = site_url(subdomain, draft.get("site_domain"))
    async with httpx.AsyncClient() as client:
        patch_resp = await client.patch(
            websites_url,
            headers={**headers, "Prefer": "return=minimal"},
            params={"id": f"eq.{website_id}", "status": "eq.pending_payment"},
            json={
                "status": "published",
                "subdomain": subdomain,
                "public_url": published_url,
                "html_content": html_content,
                "updated_at": datetime.utcnow().isoformat(),
            },
        )

    if patch_resp.status_code not in [200, 204]:
        logger.error(
            f"❌ Promotion: DB flip failed for draft {website_id} (user {user_id}): "
            f"{patch_resp.status_code} {patch_resp.text[:200]}"
        )
        return

    logger.info(
        f"✅ [WEBSITES PROMOTE] id={website_id} user_id={user_id} "
        f"status=published subdomain={subdomain} url={published_url}"
    )

    # I. Sync billing — a promoted draft is a first publish. Consume a website
    #    addon credit if this slot came from one (mirrors create_website), then
    #    increment the live-website counter.
    try:
        if using_addon:
            await subscription_service.use_addon_credit(user_id, "website")
            logger.info(f"🧾 Promotion: consumed website addon credit for user {user_id}")
        await subscription_service.increment_usage(user_id, "create_website")
        logger.info(f"📊 Promotion: incremented websites_count for user {user_id}")
    except Exception as usage_err:
        logger.warning(
            f"⚠️ Promotion: billing/usage sync failed for user {user_id} "
            f"(site is live regardless): {usage_err}"
        )


async def _process_addon_payment(user_id: str, transaction_id: str, metadata: dict, bill_code: str = None):
    """Process an addon purchase payment.

    Schema (production table - migration 015 + 024):
    id (PK), user_id, toyyibpay_bill_code, addon_type, quantity, status,
    transaction_id, reference_no, created_at, updated_at,
    quantity_used, unit_price, total_price, expires_at

    Status values: 'active', 'depleted', 'expired'

    This function is idempotent: if an addon_purchases record already exists
    for the given transaction_id, it will skip creation to prevent duplicates.
    """
    from datetime import datetime, timedelta

    addon_type = metadata.get("addon_type")
    quantity = metadata.get("quantity", 1)
    unit_price = metadata.get("unit_price", ADDON_PRICES.get(addon_type, 0))
    total_price = float(unit_price) * int(quantity)
    expires_at = (datetime.utcnow() + timedelta(days=365)).isoformat()

    logger.info(f"📝 Processing addon payment for user {user_id}: {addon_type} x{quantity}")

    try:
        url = f"{settings.SUPABASE_URL}/rest/v1/addon_purchases"
        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json"
        }

        import httpx

        # Idempotency check: skip if addon_purchases record already exists
        # for this transaction to prevent duplicates from callback + verify-payment race
        if transaction_id:
            async with httpx.AsyncClient() as client:
                check_resp = await client.get(
                    url,
                    headers=headers,
                    params={
                        "transaction_id": f"eq.{transaction_id}",
                        "select": "id"
                    }
                )
            if check_resp.status_code == 200 and check_resp.json():
                logger.info(f"⏭️ Addon purchase already exists for transaction {transaction_id}, skipping duplicate creation")
                return True  # already applied — treat as success (idempotent)

        insert_data = {
            "user_id": user_id,
            "addon_type": addon_type,
            "quantity": int(quantity),
            "quantity_used": 0,
            "unit_price": float(unit_price),
            "total_price": float(total_price),
            "status": "active",
            "expires_at": expires_at
        }

        # Link to transaction record if we have a valid UUID transaction_id
        if transaction_id:
            insert_data["transaction_id"] = transaction_id
        # Include toyyibpay_bill_code if available (migration 015 column)
        if bill_code:
            insert_data["toyyibpay_bill_code"] = bill_code

        async with httpx.AsyncClient() as client:
            response = await client.post(
                url,
                headers={**headers, "Prefer": "return=representation"},
                json=insert_data
            )

        if response.status_code in [200, 201]:
            addon_record = response.json()
            record_id = addon_record[0].get("id") if addon_record else "N/A"
            logger.info(f"✅ Addon credits added for user {user_id}: {addon_type} x{quantity}")
            logger.info(f"   Record ID: {record_id}")
            return True
        else:
            logger.error(f"❌ Failed to create addon purchase: {response.status_code}")
            logger.error(f"   Response: {response.text}")
            return False

    except Exception as e:
        logger.error(f"Error processing addon payment: {e}", exc_info=True)
        return False


async def _update_transaction_status(bill_code: str, status: str):
    """Update transaction status by bill code."""
    try:
        url = f"{settings.SUPABASE_URL}/rest/v1/transactions"
        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json",
            "Prefer": "return=minimal"
        }

        import httpx
        async with httpx.AsyncClient() as client:
            await client.patch(
                url,
                headers=headers,
                params={"toyyibpay_bill_code": f"eq.{bill_code}"},
                json={"payment_status": status}
            )

        logger.info(f"Updated transaction status for {bill_code} to {status}")
    except Exception as e:
        logger.error(f"Error updating transaction status: {e}")


async def _process_legacy_payment(bill_code: str, tp_transaction_id: str = None):
    """Fallback to process payment using legacy payments table."""
    try:
        # Query payments table by bill_code
        payment_records = await supabase_service.select_records("payments", {"bill_code": bill_code})

        if payment_records and len(payment_records) > 0:
            payment = payment_records[0]
            user_id = payment.get("user_id")
            tier = payment.get("tier")

            logger.info(f"📝 Found legacy payment record: user_id={user_id}, tier={tier}")

            if user_id and tier:
                # Update the payment record status
                await supabase_service.update_payment_status(payment.get("id"), "successful")

                # Upgrade user's subscription. Resolve plan_id from the tier so
                # the serve-time subdomain gate doesn't keep reading the stale
                # signup-default free plan_id and serve the paywall to a paid
                # user (the legacy /subscribe/{tier} path previously wrote tier
                # without plan_id, causing exactly that drift).
                tier_price = TIER_PRICES.get(tier, 0)
                sub_update = {
                    "tier": tier,
                    "status": "active",
                    "price": tier_price,
                    "toyyibpay_bill_code": bill_code
                }
                plan_id = await _resolve_plan_id_for_tier(tier)
                if plan_id:
                    sub_update["plan_id"] = plan_id
                else:
                    logger.error(
                        f"❌ Could not resolve plan_id for tier '{tier}' (user "
                        f"{user_id}, legacy callback); subscription keeps prior "
                        f"plan_id and may serve the paywall despite payment"
                    )
                upgrade_success = await supabase_service.update_user_subscription(user_id, sub_update)

                if upgrade_success:
                    logger.info(f"✅ Subscription upgraded for user {user_id} to {tier}")
                else:
                    logger.error(f"❌ Failed to upgrade subscription for user {user_id}")

                # Update usage limits based on tier
                await _update_usage_limits(user_id, tier)

                # Promote the user's pre-payment DRAFT to a live site. This is
                # the LEGACY callback path (bill recorded in the `payments`
                # table, not `transactions`) — the primary new-subscriber flow
                # (UpgradeModal → POST /subscribe/{tier}). Without this call a
                # paying customer here gets an active subscription but their
                # generated site never goes live. Idempotent + best-effort:
                # wrapped so it can never break activation.
                logger.info(f"🟢 promotion CALLED for user {user_id} (legacy callback)")
                try:
                    await _promote_pending_draft_for_user(user_id, bill_code)
                except Exception as promo_err:
                    import traceback
                    logger.error(
                        f"❌ Draft promotion failed for user {user_id} via legacy "
                        f"callback (subscription still active): {promo_err}\n"
                        f"{traceback.format_exc()}"
                    )

        else:
            logger.warning(f"⚠️ No payment record found in legacy table for bill_code: {bill_code}")
            # Try addon_purchases table as a last resort (for old records with bill_code field)
            await _process_legacy_addon_payment(bill_code, tp_transaction_id)
    except Exception as db_error:
        logger.error(f"❌ Database error processing legacy payment: {db_error}")


async def _process_legacy_addon_payment(bill_code: str, tp_transaction_id: str = None):
    """
    Fallback to process addon payment from legacy records.
    Note: Migration 005 schema doesn't have bill_code column, so this is a no-op.
    All addon payments should go through the main _process_addon_payment flow.
    """
    logger.info(f"⚠️ Legacy addon payment handler called for bill_code: {bill_code}")
    logger.info("   This is a no-op - addon_purchases table uses transaction_id, not bill_code")
    # No-op - the main flow handles everything via transactions table


async def _update_usage_limits(user_id: str, tier: str):
    """Update user's usage limits based on their subscription tier"""
    try:
        # Define limits for each tier
        tier_limits = {
            "starter": {
                "websites_limit": 1,
                "menu_items_limit": 20,
                "ai_hero_limit": 1,
                "ai_menu_limit": 5,
                "delivery_zones_limit": 1,
                "riders_limit": 0
            },
            "basic": {
                "websites_limit": 5,
                "menu_items_limit": None,  # Unlimited
                "ai_hero_limit": 10,
                "ai_menu_limit": 30,
                "delivery_zones_limit": 5,
                "riders_limit": 0
            },
            "pro": {
                "websites_limit": None,  # Unlimited
                "menu_items_limit": None,
                "ai_hero_limit": None,
                "ai_menu_limit": None,
                "delivery_zones_limit": None,
                "riders_limit": 10
            }
        }

        limits = tier_limits.get(tier, tier_limits["starter"])

        # Try to update usage_limits table
        try:
            # First check if record exists
            existing = await supabase_service.select_records("usage_limits", {"user_id": user_id})

            if existing and len(existing) > 0:
                # Update existing record
                url = f"{supabase_service.url}/rest/v1/usage_limits"
                params = {"user_id": f"eq.{user_id}"}

                import httpx
                async with httpx.AsyncClient() as client:
                    response = await client.patch(
                        url,
                        headers={**supabase_service.service_headers, "Prefer": "return=minimal"},
                        params=params,
                        json=limits
                    )

                if response.status_code in [200, 204]:
                    logger.info(f"✅ Updated usage limits for user {user_id}")
                else:
                    logger.warning(f"⚠️ Failed to update usage limits: {response.status_code}")
            else:
                # Create new record
                limits["user_id"] = user_id
                await supabase_service.insert_record("usage_limits", limits)
                logger.info(f"✅ Created usage limits for user {user_id}")

        except Exception as limits_error:
            logger.warning(f"⚠️ Could not update usage_limits table: {limits_error}")

    except Exception as e:
        logger.error(f"❌ Error updating usage limits: {e}")


@router.get("/toyyibpay/verify/{bill_code}")
async def verify_toyyibpay_payment(bill_code: str):
    """
    Verify payment status for a ToyyibPay bill
    Also processes the payment if successful but not yet processed
    """
    try:
        logger.info(f"🔍 Verifying payment for bill_code: {bill_code}")

        # Get transactions from ToyyibPay
        result = toyyibpay_service.get_bill_transactions(bill_code)

        if not result.get("success"):
            return result

        transactions = result.get("transactions", [])

        # Check if any transaction is successful (status == "1")
        payment_successful = False
        transaction_details = None

        for txn in transactions:
            if txn.get("billpaymentStatus") == "1":
                payment_successful = True
                transaction_details = txn
                break

        if payment_successful:
            logger.info(f"✅ Payment verified as successful for bill: {bill_code}")

            # Try to process the payment using new transactions table
            import httpx
            try:
                url = f"{settings.SUPABASE_URL}/rest/v1/transactions"
                headers = {
                    "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                    "Content-Type": "application/json"
                }

                async with httpx.AsyncClient() as client:
                    response = await client.get(
                        url,
                        headers=headers,
                        params={"toyyibpay_bill_code": f"eq.{bill_code}"}
                    )

                if response.status_code == 200:
                    tx_records = response.json()

                    if tx_records and len(tx_records) > 0:
                        tx = tx_records[0]

                        # If transaction is still pending, process it now
                        if tx.get("payment_status") == "pending":
                            logger.info(f"📝 Processing pending transaction: {tx.get('transaction_id')}")

                            # Process the successful payment
                            await _process_successful_payment(
                                bill_code,
                                transaction_details.get("billpaymentInvoiceNo")
                            )

                        return {
                            "success": True,
                            "status": "paid",
                            "bill_code": bill_code,
                            "transaction_type": tx.get("transaction_type"),
                            "amount": float(tx.get("amount", 0)),
                            "metadata": tx.get("metadata"),
                            "transaction": transaction_details
                        }

            except Exception as tx_error:
                logger.warning(f"⚠️ Could not check transactions table: {tx_error}")

            # Fallback to legacy payments table
            try:
                payment_records = await supabase_service.select_records("payments", {"bill_code": bill_code})

                if payment_records and len(payment_records) > 0:
                    payment = payment_records[0]

                    # If payment is still pending, process it now
                    if payment.get("status") == "pending":
                        user_id = payment.get("user_id")
                        tier = payment.get("tier")

                        logger.info(f"📝 Processing pending legacy payment: user_id={user_id}, tier={tier}")

                        if user_id and tier:
                            # Update payment status
                            await supabase_service.update_payment_status(payment.get("id"), "successful")

                            # Upgrade subscription. Resolve plan_id from the
                            # tier (same as the legacy callback) so the paid
                            # plan's features back the subdomain gate instead of
                            # the stale signup-default free plan_id.
                            tier_price = TIER_PRICES.get(tier, 0)
                            sub_update = {
                                "tier": tier,
                                "status": "active",
                                "price": tier_price,
                                "toyyibpay_bill_code": bill_code
                            }
                            plan_id = await _resolve_plan_id_for_tier(tier)
                            if plan_id:
                                sub_update["plan_id"] = plan_id
                            else:
                                logger.error(
                                    f"❌ Could not resolve plan_id for tier "
                                    f"'{tier}' (user {user_id}, legacy verify); "
                                    f"subscription keeps prior plan_id and may "
                                    f"serve the paywall despite payment"
                                )
                            await supabase_service.update_user_subscription(user_id, sub_update)

                            # Update usage limits
                            await _update_usage_limits(user_id, tier)

                            # Promote the user's pre-payment DRAFT (legacy
                            # late-verify path). Same idempotent + best-effort
                            # call so a bill that only landed in the `payments`
                            # table still publishes the generated site.
                            logger.info(f"🟢 promotion CALLED for user {user_id} (legacy verify)")
                            try:
                                await _promote_pending_draft_for_user(user_id, bill_code)
                            except Exception as promo_err:
                                import traceback
                                logger.error(
                                    f"❌ Draft promotion failed for user {user_id} via "
                                    f"legacy verify (subscription still active): {promo_err}\n"
                                    f"{traceback.format_exc()}"
                                )

                            logger.info(f"✅ Late payment processing completed for user {user_id}")

                    return {
                        "success": True,
                        "status": "paid",
                        "bill_code": bill_code,
                        "tier": payment.get("tier"),
                        "amount": float(payment.get("amount", 0)),
                        "transaction": transaction_details
                    }

            except Exception as db_error:
                logger.warning(f"⚠️ Could not check/update legacy payment record: {db_error}")

            return {
                "success": True,
                "status": "paid",
                "bill_code": bill_code,
                "transaction": transaction_details
            }

        else:
            # Check for pending transactions
            has_pending = any(txn.get("billpaymentStatus") == "2" for txn in transactions)

            return {
                "success": True,
                "status": "pending" if has_pending else "unpaid",
                "bill_code": bill_code,
                "transactions": transactions
            }

    except Exception as e:
        logger.error(f"Error verifying ToyyibPay payment: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to verify payment"
        )


@router.post("/recover-pending")
async def recover_pending_transactions(current_user: dict = Depends(get_current_user)):
    """
    Recovery endpoint: checks all pending transactions for the current user
    against ToyyibPay API and processes any that were actually paid.

    This fixes transactions that got stuck in 'pending' due to the previous
    callback/verify-payment bugs (wrong column names causing silent failures).
    Also handles free plan renewals (amount = 0) by auto-confirming them.
    """
    import httpx
    from datetime import datetime

    user_id = current_user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    logger.info(f"🔄 Starting pending transaction recovery for user {user_id}")

    headers = {
        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json"
    }

    # Step 1: Get all pending transactions for this user
    url = f"{settings.SUPABASE_URL}/rest/v1/transactions"
    params = {
        "user_id": f"eq.{user_id}",
        "payment_status": "eq.pending",
        "select": "*",
        "order": "created_at.asc"
    }

    async with httpx.AsyncClient() as client:
        response = await client.get(url, headers=headers, params=params)

    if response.status_code != 200:
        logger.error(f"Failed to query pending transactions: {response.status_code}")
        raise HTTPException(status_code=500, detail="Failed to query transactions")

    pending_txns = response.json()
    logger.info(f"Found {len(pending_txns)} pending transactions for user {user_id}")

    recovered = []
    failed = []
    still_pending = []

    for txn in pending_txns:
        txn_id = txn.get("transaction_id")
        bill_code = txn.get("toyyibpay_bill_code")
        amount = float(txn.get("amount", 0))
        txn_type = txn.get("transaction_type")
        description = txn.get("item_description", "")
        metadata = txn.get("metadata", {})

        logger.info(f"  Checking transaction {txn_id}: {description} (bill_code={bill_code}, amount={amount})")

        # Case 1: Free plan renewal (amount = 0) — auto-confirm
        if amount == 0:
            logger.info("  → Free transaction (RM 0.00), auto-confirming...")
            try:
                async with httpx.AsyncClient() as client:
                    patch_resp = await client.patch(
                        url,
                        headers={**headers, "Prefer": "return=minimal"},
                        params={"transaction_id": f"eq.{txn_id}"},
                        json={
                            "payment_status": "success",
                            "payment_date": datetime.utcnow().isoformat()
                        }
                    )

                if patch_resp.status_code in [200, 204]:
                    # Apply benefits
                    if txn_type == "renewal":
                        plan = metadata.get("plan", "starter")
                        from app.services.subscription_service import subscription_service
                        await subscription_service.renew_subscription(user_id)
                        logger.info(f"  ✅ Auto-confirmed free renewal for plan: {plan}")
                    elif txn_type == "subscription":
                        plan = metadata.get("plan", "starter")
                        from app.services.subscription_service import subscription_service
                        await subscription_service.create_subscription(user_id, plan)
                        logger.info(f"  ✅ Auto-confirmed free subscription: {plan}")

                    recovered.append({
                        "transaction_id": txn_id,
                        "description": description,
                        "amount": amount,
                        "method": "auto_confirm_free"
                    })
                else:
                    logger.error(f"  ❌ Failed to update free transaction: {patch_resp.status_code}")
                    failed.append({"transaction_id": txn_id, "description": description, "error": "DB update failed"})
            except Exception as e:
                logger.error(f"  ❌ Error auto-confirming free transaction: {e}")
                failed.append({"transaction_id": txn_id, "description": description, "error": str(e)})
            continue

        # Case 2: No bill_code — can't verify with ToyyibPay
        if not bill_code:
            logger.warning("  → No bill_code, skipping")
            still_pending.append({"transaction_id": txn_id, "description": description, "reason": "no_bill_code"})
            continue

        # Case 3: Has bill_code — check ToyyibPay API
        try:
            tp_result = toyyibpay_service.get_bill_transactions(bill_code)

            if not tp_result.get("success"):
                logger.warning(f"  → ToyyibPay API failed for {bill_code}")
                still_pending.append({"transaction_id": txn_id, "description": description, "reason": "toyyibpay_api_failed"})
                continue

            tp_transactions = tp_result.get("transactions", [])
            payment_found = False

            for tp_txn in (tp_transactions if isinstance(tp_transactions, list) else []):
                if tp_txn.get("billpaymentStatus") == "1":
                    payment_found = True
                    logger.info(f"  → ToyyibPay confirms PAID for {bill_code}")

                    # Process this payment using the existing flow
                    tp_transaction_id = tp_txn.get("billpaymentInvoiceNo", "")
                    await _process_successful_payment(bill_code, tp_transaction_id)

                    recovered.append({
                        "transaction_id": txn_id,
                        "description": description,
                        "amount": amount,
                        "bill_code": bill_code,
                        "method": "toyyibpay_verified"
                    })
                    break

            if not payment_found:
                # Check if ToyyibPay says failed
                is_failed = any(
                    tp_txn.get("billpaymentStatus") == "3"
                    for tp_txn in (tp_transactions if isinstance(tp_transactions, list) else [])
                )
                if is_failed:
                    logger.info(f"  → ToyyibPay confirms FAILED for {bill_code}")
                    async with httpx.AsyncClient() as client:
                        await client.patch(
                            url,
                            headers={**headers, "Prefer": "return=minimal"},
                            params={"transaction_id": f"eq.{txn_id}"},
                            json={"payment_status": "failed"}
                        )
                    failed.append({"transaction_id": txn_id, "description": description, "reason": "payment_failed"})
                else:
                    still_pending.append({"transaction_id": txn_id, "description": description, "reason": "still_pending_on_toyyibpay"})

        except Exception as e:
            logger.error(f"  ❌ Error checking ToyyibPay for {bill_code}: {e}")
            still_pending.append({"transaction_id": txn_id, "description": description, "reason": str(e)})

    summary = {
        "total_pending": len(pending_txns),
        "recovered": len(recovered),
        "failed": len(failed),
        "still_pending": len(still_pending)
    }

    logger.info(f"🔄 Recovery complete: {summary}")

    return {
        "success": True,
        "summary": summary,
        "recovered": recovered,
        "failed": failed,
        "still_pending": still_pending
    }


# ============================================
# Subscription & Addon Purchase Endpoints
# ============================================

# Subscription tier pricing (RM)
# "basic" stays here so the paid-verification path (/subscriptions/upgrade)
# can still amount-match in-flight or historical basic transactions, but NEW
# basic bills are blocked (see SubscriptionService.PURCHASABLE_TIERS).
TIER_PRICES = {
    "starter": 5,
    "basic": 29,
    "pro": 49
}

# Addon pricing (RM)
# MUST match subscription_service.ADDON_PRICES keys
ADDON_PRICES = {
    "ai_image": 1.00,
    "ai_hero": 2.00,
    "website": 5.00,
    "rider": 3.00,
    "zone": 2.00,
    "hero_video": 5.00,
}


@router.post("/subscribe/{tier}")
async def create_subscription_payment(
    tier: str,
    request: SubscriptionRequest
):
    """
    Create a ToyyibPay bill for subscription upgrade
    """
    try:
        # Validate tier
        if tier not in TIER_PRICES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid tier: {tier}. Valid tiers: {list(TIER_PRICES.keys())}"
            )

        # Basic was retired from sale — no NEW basic bills. Existing basic
        # subscribers keep their plan and renewals.
        from app.services.subscription_service import subscription_service
        if tier not in subscription_service.PURCHASABLE_TIERS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Pelan {tier} tidak lagi ditawarkan. Sila pilih pelan Pro."
            )

        user_id = request.user_id

        # Validate user_id is not empty
        if not user_id or not user_id.strip():
            logger.error("Subscription payment failed: user_id is empty")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User ID is required. Please log in again."
            )

        user_id = user_id.strip()

        # EMAIL VERIFICATION GATE: payment requires a verified email.
        if settings.EMAIL_VERIFICATION_ENABLED and not await supabase_service.is_email_verified(user_id):
            logger.warning(f"⛔ Subscription payment blocked: email not verified for user {user_id[:8]}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Sila sahkan e-mel anda sebelum membuat pembayaran. "
                    "/ Please verify your email before making a payment."
                ),
                headers={"X-Email-Verification-Required": "true"},
            )

        price = TIER_PRICES[tier]

        logger.info(f"Creating subscription payment: tier={tier}, user_id={user_id[:8]}...")

        # Get user email from database (try multiple sources)
        email = None

        # Try to get from users table
        user_data = await supabase_service.get_user_by_id(user_id)
        if user_data and user_data.get("email"):
            email = user_data.get("email")
            logger.info(f"Found email from users table: {email}")

        # Fallback: try to get from auth system
        if not email:
            auth_user = await supabase_service.get_user(user_id)
            if auth_user and hasattr(auth_user, 'email'):
                email = auth_user.email
                logger.info(f"Found email from auth: {email}")

        # Final fallback: generate email
        if not email:
            email = f"user{user_id[:8]}@binaapp.my"
            logger.warning(f"Using generated email for user {user_id[:8]}: {email}")

        # Truncate external reference to avoid ToyyibPay limits (max 50 chars)
        external_ref = f"SUB_{tier}_{user_id[:20]}"

        # Get user phone from database or use default
        user_phone = '0123456789'  # Default Malaysian phone format
        customer_name = email.split('@')[0] if email else 'Customer'

        if user_data:
            if user_data.get('phone'):
                user_phone = user_data.get('phone')
            if user_data.get('name'):
                customer_name = user_data.get('name')
            elif user_data.get('full_name'):
                customer_name = user_data.get('full_name')

        logger.info("📝 Creating subscription payment:")
        logger.info(f"   Tier: {tier}")
        logger.info(f"   Price: RM{price}")
        logger.info(f"   Email: {email}")
        logger.info(f"   Phone: {user_phone}")
        logger.info(f"   Name: {customer_name}")
        logger.info(f"   Ref: {external_ref}")

        # Create ToyyibPay bill
        result = toyyibpay_service.create_bill(
            bill_name=f"BinaApp {tier.upper()} Plan",
            bill_description=f"Langganan bulanan BinaApp {tier.upper()}",
            bill_amount=price,
            bill_email=email,
            bill_phone=user_phone,
            bill_name_customer=customer_name,
            bill_external_reference_no=external_ref
        )

        if result.get("success"):
            bill_code = result.get("bill_code")
            logger.info(f"ToyyibPay bill created: {bill_code}")

            # Store the payment record BEFORE handing out the payment URL.
            # If we can't record the bill, we must NOT return a payment URL: a
            # paid-but-unrecorded bill is unmatchable on the ToyyibPay callback
            # (money taken, nothing granted). Abort instead (audit C6). The bill
            # stays unpaid at ToyyibPay and the user simply retries.
            payment_record = None
            try:
                payment_record = await supabase_service.insert_record("payments", {
                    "user_id": str(user_id),
                    "bill_code": bill_code,
                    "amount": price,
                    "type": "subscription",
                    "tier": tier,
                    "status": "pending"
                })
            except Exception as db_error:
                logger.error(f"Could not store payment record for bill {bill_code}: {db_error}")

            if not payment_record:
                logger.error(
                    f"Aborting subscription payment: failed to record bill {bill_code} "
                    f"for user {user_id[:8]} — not returning a payment URL."
                )
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Tidak dapat merekod pembayaran. Sila cuba lagi."
                )

            payment_id = payment_record.get("id", bill_code)
            logger.info(f"Payment record stored: {payment_id}")
            logger.info(f"Subscription payment created for user {user_id[:8]}: {tier} - {bill_code}")

            return {
                "success": True,
                "payment_id": payment_id,
                "bill_code": bill_code,
                "payment_url": result.get("payment_url"),
                "tier": tier,
                "amount": price
            }
        else:
            error_msg = result.get("error", "Failed to create payment")
            error_details = result.get("details", "")
            logger.error(f"ToyyibPay bill creation failed: {error_msg} | Details: {error_details}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{error_msg}"
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating subscription payment: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create subscription payment: {str(e)}"
        )


@router.post("/addon/purchase")
async def purchase_addon(
    request: AddonPurchaseRequest
):
    """
    Create a ToyyibPay bill for addon purchase
    """
    try:
        user_id = request.user_id
        addon_type = request.addon_type
        # Clamp to >= 1: a zero/negative client quantity must not produce an
        # RM0 ToyyibPay bill.
        quantity = max(1, request.quantity)

        # Validate user_id
        if not user_id or not user_id.strip():
            logger.error("Addon purchase failed: user_id is empty")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User ID is required. Please log in again."
            )

        user_id = user_id.strip()

        # EMAIL VERIFICATION GATE: payment requires a verified email.
        if settings.EMAIL_VERIFICATION_ENABLED and not await supabase_service.is_email_verified(user_id):
            logger.warning(f"⛔ Addon purchase blocked: email not verified for user {user_id[:8]}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Sila sahkan e-mel anda sebelum membuat pembayaran. "
                    "/ Please verify your email before making a payment."
                ),
                headers={"X-Email-Verification-Required": "true"},
            )

        if addon_type not in ADDON_PRICES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid addon type: {addon_type}"
            )

        # AI images are free — paid AI image credits are no longer sold.
        from app.services.subscription_service import subscription_service
        if addon_type in subscription_service.DISCONTINUED_ADDONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Imej AI kini percuma — addon ini tidak lagi dijual."
            )

        # Rider slots are a Bisnes feature: the addon adds EXTRA slots on top
        # of a plan that already includes riders. Plans with riders_limit == 0
        # (Permulaan) must upgrade instead of buying slots à la carte.
        if addon_type == "rider":
            limits = await subscription_service.get_user_limits(user_id)
            if limits.get("riders_limit") == 0:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "Addon rider memerlukan pelan Bisnes (RM49). "
                        "Sila naik taraf dahulu."
                    )
                )

        # Website slots and hero video clips are useless on the preview-only
        # Free plan — refuse the sale and point at the Starter upgrade.
        from app.services import plan_features as _plan_features
        if await _plan_features.addon_requires_paid_plan(user_id, addon_type):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_plan_features.PAID_PLAN_ADDON_MESSAGE,
            )

        logger.info(f"Creating addon purchase: type={addon_type}, qty={quantity}, user={user_id[:8]}...")

        # Get user email from database (try multiple sources)
        email = None

        user_data = await supabase_service.get_user_by_id(user_id)
        if user_data and user_data.get("email"):
            email = user_data.get("email")

        if not email:
            auth_user = await supabase_service.get_user(user_id)
            if auth_user and hasattr(auth_user, 'email'):
                email = auth_user.email

        if not email:
            email = f"user{user_id[:8]}@binaapp.my"
            logger.warning(f"Using generated email for addon purchase: {email}")

        unit_price = ADDON_PRICES[addon_type]
        total_price = unit_price * quantity

        # Truncate external reference
        external_ref = f"ADDON_{addon_type}_{user_id[:16]}"

        # Get user phone from database or use default
        user_phone = '0123456789'  # Default Malaysian phone format
        customer_name = email.split('@')[0] if email else 'Customer'

        if user_data:
            if user_data.get('phone'):
                user_phone = user_data.get('phone')
            if user_data.get('name'):
                customer_name = user_data.get('name')
            elif user_data.get('full_name'):
                customer_name = user_data.get('full_name')

        logger.info("📝 Creating addon purchase:")
        logger.info(f"   Addon: {addon_type} x{quantity}")
        logger.info(f"   Price: RM{total_price}")
        logger.info(f"   Email: {email}")
        logger.info(f"   Phone: {user_phone}")

        # Create ToyyibPay bill
        result = toyyibpay_service.create_bill(
            bill_name=f"BinaApp Addon {addon_type}",
            bill_description=f"Pembelian {quantity}x {addon_type}",
            bill_amount=total_price,
            bill_email=email,
            bill_phone=user_phone,
            bill_name_customer=customer_name,
            bill_external_reference_no=external_ref
        )

        if result.get("success"):
            bill_code = result.get("bill_code")
            logger.info(f"ToyyibPay addon bill created: {bill_code}")

            # CRITICAL: Create transaction record so callback handler can find it
            # The callback handler looks for transactions by toyyibpay_bill_code
            # Record the transaction BEFORE returning the payment URL. A bill we
            # can't track is unmatchable on callback (money taken, nothing
            # granted), so abort instead of handing out an untrackable URL
            # (audit C6). There is no legacy fallback for addons.
            transaction_record = None
            try:
                from app.services.subscription_service import subscription_service
                invoice_number = await subscription_service.generate_invoice_number()

                transaction_record = await supabase_service.insert_record("transactions", {
                    "user_id": str(user_id),
                    "transaction_type": "addon",
                    "item_description": f"{addon_type} x{quantity}",
                    "amount": total_price,
                    "toyyibpay_bill_code": bill_code,
                    "payment_status": "pending",
                    "invoice_number": invoice_number,
                    "metadata": {
                        "addon_type": addon_type,
                        "quantity": quantity,
                        "unit_price": unit_price
                    }
                })
            except Exception as db_error:
                logger.error(f"❌ Failed to create addon transaction record for bill {bill_code}: {db_error}")

            if not transaction_record:
                logger.error(
                    f"Aborting addon purchase: failed to record bill {bill_code} "
                    f"for user {user_id[:8]} — not returning a payment URL."
                )
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Tidak dapat merekod pembayaran. Sila cuba lagi."
                )

            transaction_id = transaction_record.get("transaction_id")
            logger.info(f"✅ Transaction record created: {transaction_id}")
            logger.info(f"Addon purchase created for user {user_id[:8]}: {addon_type} x{quantity}")

            return {
                "success": True,
                "transaction_id": transaction_id,
                "payment_id": bill_code,
                "bill_code": bill_code,
                "payment_url": result.get("payment_url"),
                "addon_type": addon_type,
                "quantity": quantity,
                "amount": total_price
            }
        else:
            error_msg = result.get("error", "Failed to create payment")
            error_details = result.get("details", "")
            logger.error(f"ToyyibPay addon bill creation failed: {error_msg} | Details: {error_details}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{error_msg}"
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating addon purchase: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create addon purchase: {str(e)}"
        )


@router.post("/subscriptions/upgrade/{tier}")
async def upgrade_subscription(
    tier: str,
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Activate a subscription tier ONLY after the referenced ToyyibPay bill is
    verified paid server-to-server.

    Hardened (audit C1): previously this endpoint flipped tier/status to
    active on the caller's say-so — any authenticated user could POST
    /subscriptions/upgrade/pro and get Pro for free. It now:
      1. resolves the transaction row for the supplied bill (never trusts a
         client-supplied status),
      2. checks the transaction belongs to the caller,
      3. checks the transaction's recorded plan == the requested tier and its
         server-stored amount == TIER_PRICES[tier] (tier + amount match),
      4. calls ToyyibPay getBillTransactions and requires billpaymentStatus==1,
    and only then activates the tier. Any failure leaves the subscription
    untouched.
    """
    import httpx
    from datetime import datetime

    try:
        body = await request.json()
        # `payment_id` historically carried the ToyyibPay bill code from the
        # success page; accept an explicit `bill_code` too.
        payment_id = body.get("payment_id")
        bill_code = body.get("bill_code") or payment_id

        if tier not in TIER_PRICES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid tier: {tier}"
            )

        user_id = current_user.get("sub")

        if not bill_code:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing bill reference; cannot verify payment."
            )

        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json",
        }
        txn_url = f"{settings.SUPABASE_URL}/rest/v1/transactions"

        # 1. Resolve the transaction by bill_code (fall back to transaction_id).
        transaction = None
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                txn_url,
                headers=headers,
                params={"toyyibpay_bill_code": f"eq.{bill_code}", "select": "*"},
            )
            if resp.status_code == 200 and resp.json():
                transaction = resp.json()[0]
            elif payment_id:
                resp2 = await client.get(
                    txn_url,
                    headers=headers,
                    params={"transaction_id": f"eq.{payment_id}", "select": "*"},
                )
                if resp2.status_code == 200 and resp2.json():
                    transaction = resp2.json()[0]

        if not transaction:
            logger.warning(f"upgrade_subscription: no transaction for bill/id {bill_code}")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Transaksi tidak dijumpai"
            )

        resolved_bill_code = transaction.get("toyyibpay_bill_code") or bill_code

        # 2. Ownership.
        if transaction.get("user_id") != user_id:
            logger.warning(
                f"upgrade_subscription: transaction owner mismatch "
                f"{transaction.get('user_id')} != {user_id}"
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Transaksi tidak sah"
            )

        # 3. Tier + amount match against the server-stored transaction record.
        metadata = transaction.get("metadata") or {}
        txn_plan = metadata.get("plan")
        txn_amount = transaction.get("amount")
        if txn_plan != tier:
            logger.warning(
                f"upgrade_subscription: plan mismatch txn={txn_plan} requested={tier}"
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pelan pembayaran tidak sepadan"
            )
        try:
            if abs(float(txn_amount) - float(TIER_PRICES[tier])) > 0.01:
                raise ValueError("amount mismatch")
        except (TypeError, ValueError):
            logger.warning(
                f"upgrade_subscription: amount mismatch txn={txn_amount} "
                f"expected={TIER_PRICES[tier]}"
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Jumlah pembayaran tidak sepadan"
            )

        # 4. Server-to-server paid check. NEVER trust a client-supplied status.
        tp_result = toyyibpay_service.get_bill_transactions(resolved_bill_code)
        if not tp_result.get("success"):
            logger.error(
                f"upgrade_subscription: ToyyibPay verification unavailable for "
                f"{resolved_bill_code}: {tp_result.get('error')}"
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Tidak dapat mengesahkan pembayaran. Sila cuba sebentar lagi."
            )
        tp_txns = tp_result.get("transactions") or []
        paid = (
            isinstance(tp_txns, list)
            and len(tp_txns) > 0
            and tp_txns[0].get("billpaymentStatus") == "1"
        )
        if not paid:
            logger.warning(
                f"upgrade_subscription: bill {resolved_bill_code} not paid "
                f"(status={tp_txns[0].get('billpaymentStatus') if tp_txns else 'none'})"
            )
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail="Pembayaran belum disahkan"
            )

        # Verified. Activate the tier and mark the transaction success.
        await supabase_service.update_user_subscription(user_id, {
            "tier": tier,
            "status": "active",
            "price": TIER_PRICES[tier]
        })
        async with httpx.AsyncClient() as client:
            await client.patch(
                txn_url,
                headers={**headers, "Prefer": "return=minimal"},
                params={"transaction_id": f"eq.{transaction.get('transaction_id')}"},
                json={
                    "payment_status": "success",
                    "payment_date": datetime.utcnow().isoformat(),
                },
            )

        logger.info(
            f"Subscription upgraded for user {user_id} to {tier} "
            f"(verified bill {resolved_bill_code})"
        )

        return {
            "success": True,
            "subscription": {
                "tier": tier,
                "status": "active",
                "price": TIER_PRICES[tier]
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error upgrading subscription: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to upgrade subscription"
        )


@router.get("/subscriptions/current")
async def get_current_subscription(current_user: dict = Depends(get_current_user)):
    """
    Get user's current subscription details
    """
    try:
        user_id = current_user.get("sub")

        subscription = await supabase_service.get_user_subscription(user_id)

        if not subscription:
            return {
                "tier": "free",
                "price": 0,
                "status": "active",
                "limits": {
                    "websites": "1",
                    "menu_items": "20",
                    "ai_hero": "1",
                    "ai_images": "5",
                    "delivery_zones": "1"
                }
            }

        return {
            "tier": subscription.get("tier", "free"),
            "price": subscription.get("price", 0),
            "status": subscription.get("status", "active"),
            "valid_until": subscription.get("current_period_end")
        }

    except Exception as e:
        logger.error(f"Error getting subscription: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get subscription"
        )
