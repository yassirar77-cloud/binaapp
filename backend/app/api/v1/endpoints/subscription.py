"""
Subscription Management Endpoints
Handles subscription status, usage tracking, limits, transactions, and addons
"""

import asyncio
from fastapi import APIRouter, HTTPException, status, Depends
from typing import Optional
from pydantic import BaseModel
from datetime import datetime
from loguru import logger

from app.services.subscription_service import subscription_service
from app.services import plan_features
from app.services.supabase_client import supabase_service
from app.services.toyyibpay_service import toyyibpay_service
from app.core.security import get_current_user, require_verified_email
from app.core.config import settings

router = APIRouter()


def _service_headers() -> dict:
    """Supabase service-role headers (same pattern as the rest of this file)."""
    return {
        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
    }


# =============================================================================
# Pydantic Models
# =============================================================================

class CheckLimitRequest(BaseModel):
    action: str  # 'create_website', 'add_menu_item', 'generate_ai_hero', etc.


class UpgradeRequest(BaseModel):
    new_plan: str  # 'basic' or 'pro'
    prorate: bool = False


class AddonPurchaseRequest(BaseModel):
    addon_type: str  # 'ai_image', 'ai_hero', 'website', 'rider', 'zone'
    quantity: int = 1


class UseAddonRequest(BaseModel):
    addon_type: str
    quantity: int = 1


class RedeemPromoRequest(BaseModel):
    code: str


# =============================================================================
# Subscription Status Endpoints
# =============================================================================

@router.get("/status")
async def get_subscription_status(current_user: dict = Depends(get_current_user)):
    """
    Get current subscription status
    Returns plan name, status, dates, and days remaining
    """
    try:
        user_id = current_user.get("sub")
        status_data = await subscription_service.get_subscription_status(user_id)
        # 7-day publish trial (Free plan): lets the dashboard offer publishing.
        if isinstance(status_data, dict):
            from app.services.publish_trial import get_publish_trial, trial_summary
            status_data["publish_trial"] = trial_summary(await get_publish_trial(user_id))
        return status_data
    except Exception as e:
        logger.error(f"Error getting subscription status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mendapatkan status langganan"
        )


@router.get("/usage")
async def get_usage_with_limits(current_user: dict = Depends(get_current_user)):
    """
    Get current usage vs limits
    Returns usage data for all tracked resources with percentages
    """
    try:
        user_id = current_user.get("sub")
        usage_data = await subscription_service.get_usage_with_limits(user_id)
        return usage_data
    except Exception as e:
        logger.error(f"Error getting usage with limits: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mendapatkan data penggunaan"
        )


@router.post("/check-limit")
async def check_limit(
    request: CheckLimitRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Check if user can perform a specific action
    Returns whether action is allowed and relevant limit info
    """
    try:
        user_id = current_user.get("sub")
        result = await subscription_service.check_limit(user_id, request.action)
        return result
    except Exception as e:
        logger.error(f"Error checking limit: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal menyemak had"
        )


# =============================================================================
# Subscription Plans Endpoints
# =============================================================================

@router.get("/plans")
async def get_subscription_plans():
    """
    Get all available subscription plans with pricing and features
    """
    try:
        plans = await subscription_service.get_subscription_plans()

        # Add feature descriptions. AI images are free product-wide, so no
        # plan advertises an image count. Pro is positioned as the business
        # plan: the pitch is delivery operations, not website count.
        # The cart belongs to the Delivery ordering flow (orders land on the
        # Pesanan dashboard); a site without Delivery has one WhatsApp order
        # button per item. Never list the two as one "WhatsApp + troli".
        feature_descriptions = {
            "starter": [
                "1 laman web",
                "20 item menu",
                "Imej AI percuma",
                "Butang pesanan WhatsApp",
                "Subdomain percuma",
                "Sokongan e-mel"
            ],
            # Grandfathered display only — basic is no longer sold
            # (is_public=False) but existing subscribers still see it.
            "basic": [
                "5 laman web",
                "Item menu tanpa had",
                "Imej AI percuma",
                "5 zon penghantaran",
                "Subdomain tersuai",
                "Analitik",
                "Pembayaran QR",
                "Borang hubungi",
                "Sokongan keutamaan"
            ],
            "pro": [
                "Semua dalam Permulaan",
                "Laman web & item menu tanpa had",
                "Imej AI percuma",
                "Zon penghantaran tanpa had",
                "10 rider sendiri + GPS tracking",
                "Dashboard order & chat pelanggan",
                "Analitik penuh",
                "Sokongan keutamaan"
            ]
        }

        # Enhance plans with features + purchasability. Plans outside
        # PURCHASABLE_TIERS are hidden from pricing UIs but still returned so
        # grandfathered subscribers keep their plan's display data.
        enhanced_plans = []
        for plan in plans:
            plan_name = plan.get("plan_name", "starter")
            enhanced_plans.append({
                **plan,
                "is_public": plan_name in subscription_service.PURCHASABLE_TIERS,
                "feature_list": feature_descriptions.get(plan_name, [])
            })

        return {"plans": enhanced_plans}
    except Exception as e:
        logger.error(f"Error getting plans: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mendapatkan pelan langganan"
        )


@router.post("/upgrade")
async def upgrade_subscription(
    request: UpgradeRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Create payment for subscription upgrade
    Returns ToyyibPay payment URL
    """
    try:
        user_id = current_user.get("sub")
        email = current_user.get("email")
        new_plan = request.new_plan.lower()

        # Validate plan
        valid_plans = ["starter", "basic", "pro"]
        if new_plan not in valid_plans:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Pelan tidak sah: {new_plan}"
            )

        # Basic was retired from sale — existing basic subscribers keep their
        # plan and renewals, but no NEW basic purchases/upgrades are created.
        if new_plan not in subscription_service.PURCHASABLE_TIERS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Pelan {new_plan} tidak lagi ditawarkan. Sila pilih pelan Pro."
            )

        # Get current subscription
        current_sub = await subscription_service.get_subscription_status(user_id)
        current_plan = current_sub.get("plan_name", "starter")

        # Check if upgrade is valid
        plan_order = {"starter": 1, "basic": 2, "pro": 3}
        if plan_order.get(new_plan, 0) <= plan_order.get(current_plan, 0):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Anda hanya boleh naik taraf ke pelan yang lebih tinggi"
            )

        price = subscription_service.TIER_PRICES.get(new_plan, 29.00)

        # Get user details
        user_data = await supabase_service.get_user_by_id(user_id)
        user_phone = user_data.get("phone", "0123456789") if user_data else "0123456789"
        customer_name = user_data.get("full_name", email.split("@")[0]) if user_data else "Customer"

        # Create ToyyibPay bill
        external_ref = f"UPGRADE_{new_plan}_{user_id[:16]}"

        result = await asyncio.to_thread(
            toyyibpay_service.create_bill,
            bill_name=f"BinaApp {new_plan.upper()} Plan Upgrade",
            bill_description=f"Naik taraf ke pelan {new_plan.upper()}",
            bill_amount=price,
            bill_email=email,
            bill_phone=user_phone,
            bill_name_customer=customer_name,
            bill_external_reference_no=external_ref
        )

        if result.get("success"):
            bill_code = result.get("bill_code")

            # Record the transaction BEFORE returning the payment URL — a bill we
            # can't track is unmatchable on callback (audit C6). Abort on failure.
            txn_record = None
            try:
                invoice_number = await subscription_service.generate_invoice_number()
                txn_record = await supabase_service.insert_record("transactions", {
                    "user_id": user_id,
                    "transaction_type": "subscription",
                    "item_description": f"Upgrade to {new_plan.upper()} Plan",
                    "amount": price,
                    "toyyibpay_bill_code": bill_code,
                    "payment_status": "pending",
                    "invoice_number": invoice_number,
                    "metadata": {"plan": new_plan, "previous_plan": current_plan}
                })
            except Exception as db_error:
                logger.error(f"Could not store transaction for bill {bill_code}: {db_error}")

            if not txn_record:
                logger.error(f"Aborting upgrade: failed to record bill {bill_code}; not returning payment URL.")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Tidak dapat merekod pembayaran. Sila cuba lagi."
                )

            return {
                "success": True,
                "payment_url": result.get("payment_url"),
                "bill_code": bill_code,
                "new_plan": new_plan,
                "amount": price
            }
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result.get("error", "Gagal mencipta pembayaran")
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error upgrading subscription: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal memproses naik taraf"
        )


@router.post("/renew")
async def renew_subscription(current_user: dict = Depends(get_current_user)):
    """
    Create payment for subscription renewal.
    Returns ToyyibPay payment URL for paid plans.
    Auto-confirms immediately for free plans (RM 0.00).
    """
    try:
        user_id = current_user.get("sub")
        email = current_user.get("email")

        # Get current subscription
        sub_status = await subscription_service.get_subscription_status(user_id)
        plan_name = sub_status.get("plan_name", "starter")
        price = subscription_service.TIER_PRICES.get(plan_name, 5.00)

        # Normalize legacy "free" tier to "starter" for display,
        # but keep price as 0.00 for auto-confirmation
        display_plan = plan_name if plan_name != "free" else "starter"

        # FREE plan renewal: auto-confirm without ToyyibPay
        if price <= 0:
            logger.info(f"Free plan renewal for user {user_id}, auto-confirming...")

            # Renew subscription directly
            renewal_result = await subscription_service.renew_subscription(user_id)

            # Record the transaction as immediately successful
            try:
                invoice_number = await subscription_service.generate_invoice_number()
                await supabase_service.insert_record("transactions", {
                    "user_id": user_id,
                    "transaction_type": "renewal",
                    "item_description": f"{display_plan.upper()} Plan Renewal (Percuma)",
                    "amount": 0,
                    "payment_status": "success",
                    "payment_date": datetime.utcnow().isoformat(),
                    "invoice_number": invoice_number,
                    "metadata": {"plan": plan_name, "auto_confirmed": True}
                })
            except Exception as db_error:
                logger.warning(f"Could not store free renewal transaction: {db_error}")

            return {
                "success": True,
                "payment_url": None,
                "auto_confirmed": True,
                "amount": 0,
                "plan": display_plan,
                "message": "Pembaharuan percuma berjaya!"
            }

        # PAID plan renewal: create ToyyibPay bill
        # Get user details
        user_data = await supabase_service.get_user_by_id(user_id)
        user_phone = user_data.get("phone", "0123456789") if user_data else "0123456789"
        customer_name = user_data.get("full_name", email.split("@")[0]) if user_data else "Customer"

        # Create ToyyibPay bill
        external_ref = f"RENEW_{plan_name}_{user_id[:16]}"

        result = await asyncio.to_thread(
            toyyibpay_service.create_bill,
            bill_name=f"BinaApp {display_plan.upper()} Renewal",
            bill_description=f"Perbaharui langganan {display_plan.upper()}",
            bill_amount=price,
            bill_email=email,
            bill_phone=user_phone,
            bill_name_customer=customer_name,
            bill_external_reference_no=external_ref
        )

        if result.get("success"):
            bill_code = result.get("bill_code")

            # Record the transaction BEFORE returning the payment URL — a bill we
            # can't track is unmatchable on callback (audit C6). Abort on failure.
            txn_record = None
            try:
                invoice_number = await subscription_service.generate_invoice_number()
                txn_record = await supabase_service.insert_record("transactions", {
                    "user_id": user_id,
                    "transaction_type": "renewal",
                    "item_description": f"{display_plan.upper()} Plan Renewal",
                    "amount": price,
                    "toyyibpay_bill_code": bill_code,
                    "payment_status": "pending",
                    "invoice_number": invoice_number,
                    "metadata": {"plan": plan_name}
                })
            except Exception as db_error:
                logger.error(f"Could not store renewal transaction for bill {bill_code}: {db_error}")

            if not txn_record:
                logger.error(f"Aborting renewal: failed to record bill {bill_code}; not returning payment URL.")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Tidak dapat merekod pembayaran. Sila cuba lagi."
                )

            return {
                "success": True,
                "payment_url": result.get("payment_url"),
                "bill_code": bill_code,
                "amount": price,
                "plan": display_plan
            }
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result.get("error", "Gagal mencipta pembayaran")
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error renewing subscription: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal memproses pembaharuan"
        )


# =============================================================================
# Addon Endpoints
# =============================================================================

@router.get("/addons/available")
async def get_available_addons():
    """
    Get available addons with pricing
    """
    try:
        # ai_image / ai_hero were removed from sale: AI images are free
        # product-wide (see SubscriptionService.DISCONTINUED_ADDONS).
        addons = [
            {
                "type": "website",
                "name": "Laman Web Tambahan",
                "description": "Tambah 1 slot laman web",
                "price": 5.00
            },
            {
                "type": "rider",
                "name": "Rider Tambahan",
                "description": "Tambah 1 slot rider",
                "price": 3.00,
                "requires_plan": "pro"
            },
            {
                "type": "zone",
                "name": "Zon Penghantaran Tambahan",
                "description": "Tambah 1 zon penghantaran",
                "price": 2.00,
                "requires_plan": "pro"
            },
            {
                "type": "hero_video",
                "name": "Video Latar Hero",
                "description": "1 klip video AI (5 saat) untuk latar hero laman web anda",
                "price": 5.00
            }
        ]

        return {"addons": addons}
    except Exception as e:
        logger.error(f"Error getting addons: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mendapatkan senarai addon"
        )


@router.get("/addons/credits")
async def get_addon_credits(current_user: dict = Depends(get_current_user)):
    """
    Get user's available addon credits
    """
    try:
        user_id = current_user.get("sub")
        credits = await subscription_service.get_available_addon_credits(user_id)
        return {"credits": credits}
    except Exception as e:
        logger.error(f"Error getting addon credits: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mendapatkan kredit addon"
        )


@router.post("/addons/purchase")
async def purchase_addon(
    request: AddonPurchaseRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Purchase addon credits
    Returns ToyyibPay payment URL
    """
    try:
        user_id = current_user.get("sub")
        email = current_user.get("email")
        addon_type = request.addon_type
        quantity = max(1, request.quantity)

        # Validate addon type
        if addon_type not in subscription_service.ADDON_PRICES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Jenis addon tidak sah: {addon_type}"
            )

        # AI images are free — paid AI image credits are no longer sold.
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

        # Zones and riders do nothing without the delivery system.
        if await plan_features.addon_requires_delivery_plan(user_id, addon_type):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=plan_features.DELIVERY_PLAN_ADDON_MESSAGE,
            )

        # Website slots and hero video clips are useless on the preview-only
        # Free plan — refuse the sale and point at the Starter upgrade.
        if await plan_features.addon_requires_paid_plan(user_id, addon_type):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=plan_features.PAID_PLAN_ADDON_MESSAGE,
            )

        unit_price = subscription_service.ADDON_PRICES[addon_type]
        total_price = unit_price * quantity

        # Get user details
        user_data = await supabase_service.get_user_by_id(user_id)
        user_phone = user_data.get("phone", "0123456789") if user_data else "0123456789"
        customer_name = user_data.get("full_name", email.split("@")[0]) if user_data else "Customer"

        # Addon names in Malay
        addon_names = {
            "ai_image": "Imej AI",
            "ai_hero": "Penjanaan AI Hero",
            "website": "Laman Web Tambahan",
            "rider": "Rider Tambahan",
            "zone": "Zon Penghantaran",
            "hero_video": "Video Latar Hero"
        }

        addon_name = addon_names.get(addon_type, addon_type)

        # Create ToyyibPay bill
        external_ref = f"ADDON_{addon_type}_{user_id[:12]}"

        result = await asyncio.to_thread(
            toyyibpay_service.create_bill,
            bill_name=f"BinaApp {addon_name} x{quantity}",
            bill_description=f"Pembelian {quantity}x {addon_name}",
            bill_amount=total_price,
            bill_email=email,
            bill_phone=user_phone,
            bill_name_customer=customer_name,
            bill_external_reference_no=external_ref
        )

        if result.get("success"):
            bill_code = result.get("bill_code")

            # Record the transaction BEFORE returning the payment URL — a bill we
            # can't track is unmatchable on callback (audit C6). Abort on failure.
            transaction_record = None
            try:
                invoice_number = await subscription_service.generate_invoice_number()
                transaction_record = await supabase_service.insert_record("transactions", {
                    "user_id": user_id,
                    "transaction_type": "addon",
                    "item_description": f"{addon_name} x{quantity}",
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
                logger.error(f"Could not store addon transaction for bill {bill_code}: {db_error}")

            if not transaction_record:
                logger.error(f"Aborting addon purchase: failed to record bill {bill_code}; not returning payment URL.")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Tidak dapat merekod pembayaran. Sila cuba lagi."
                )

            transaction_id = transaction_record.get("transaction_id")

            return {
                "success": True,
                "payment_url": result.get("payment_url"),
                "bill_code": bill_code,
                "transaction_id": transaction_id,
                "addon_type": addon_type,
                "quantity": quantity,
                "total_amount": total_price
            }
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result.get("error", "Gagal mencipta pembayaran")
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error purchasing addon: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal memproses pembelian addon"
        )


@router.post("/addons/use")
async def use_addon(
    request: UseAddonRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Use addon credits
    Called when user performs an action that exceeds their plan limit
    """
    try:
        user_id = current_user.get("sub")
        addon_type = request.addon_type
        quantity = max(1, request.quantity)

        # Check available credits
        credits = await subscription_service.get_available_addon_credits(user_id, addon_type)
        available = credits.get(addon_type, 0)

        if available < quantity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Kredit tidak mencukupi. Baki: {available}"
            )

        # Use credits
        success_count = 0
        for _ in range(quantity):
            if await subscription_service.use_addon_credit(user_id, addon_type):
                success_count += 1

        if success_count == quantity:
            return {
                "success": True,
                "used": success_count,
                "remaining": available - success_count
            }
        else:
            return {
                "success": False,
                "used": success_count,
                "remaining": available - success_count,
                "message": f"Hanya {success_count} daripada {quantity} kredit berjaya digunakan"
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error using addon: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal menggunakan kredit addon"
        )


# =============================================================================
# Transaction History Endpoints
# =============================================================================

_LEGACY_PAYMENT_STATUS = {"successful": "success", "success": "success", "paid": "success"}


def legacy_payment_as_transaction(payment: dict) -> Optional[dict]:
    """A paid row of the legacy `payments` table in the shape the payment
    history shows. None for a row that was never paid.

    A plan bought from the upgrade dialog (POST /payments/subscribe/{tier})
    is recorded in `payments` only, and the history read `transactions`
    only: a merchant who had just paid RM 5 for Starter saw "Belum ada
    transaksi"."""
    status = _LEGACY_PAYMENT_STATUS.get(str(payment.get("status") or "").strip().lower())
    if status is None or payment.get("id") is None or payment.get("amount") is None or not payment.get("created_at"):
        return None
    tier = str(payment.get("tier") or "").strip()
    return {
        "transaction_id": f"payment-{payment['id']}",
        "transaction_type": "subscription",
        "item_description": f"{tier.upper()} Plan" if tier else "Subscription",
        "amount": payment["amount"],
        "payment_status": status,
        "created_at": payment["created_at"],
        "paid_at": payment.get("paid_at"),
        "payment_method": payment.get("payment_method"),
        "toyyibpay_bill_code": payment.get("bill_code") or payment.get("toyyibpay_bill_code"),
    }


def merge_payment_history(transactions: list, legacy_payments: list, *, limit: int, offset: int) -> list:
    """The history newest first: the `transactions` rows and the paid
    legacy payments that are not already among them (same bill code)."""
    known = {t.get("toyyibpay_bill_code") for t in transactions if t.get("toyyibpay_bill_code")}
    rows = list(transactions)
    for payment in legacy_payments:
        row = legacy_payment_as_transaction(payment)
        if row and row["toyyibpay_bill_code"] not in known:
            rows.append(row)
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return rows[max(offset, 0):max(offset, 0) + max(limit, 0)]


@router.get("/transactions")
async def get_transactions(
    current_user: dict = Depends(get_current_user),
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    transaction_type: Optional[str] = None,
    limit: int = 50,
    offset: int = 0
):
    """
    Get user's transaction history
    """
    try:
        user_id = current_user.get("sub")

        url = f"{settings.SUPABASE_URL}/rest/v1/transactions"
        # Both tables are read from the newest row down to the end of the
        # page asked for, then merged and cut to the page.
        window = str(max(limit, 0) + max(offset, 0))
        params = {
            "user_id": f"eq.{user_id}",
            "order": "created_at.desc",
            "limit": window,
        }
        legacy_params = {
            "user_id": f"eq.{user_id}",
            "status": "in.(successful,success,paid)",
            "order": "created_at.desc",
            "limit": window,
        }

        if from_date:
            params["created_at"] = legacy_params["created_at"] = f"gte.{from_date}"
        if to_date:
            params["created_at"] = legacy_params["created_at"] = f"lte.{to_date}"
        if transaction_type and transaction_type != "all":
            params["transaction_type"] = f"eq.{transaction_type}"

        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json"
        }

        import httpx
        async with httpx.AsyncClient() as client:
            response = await client.get(url, headers=headers, params=params)
            legacy_payments: list = []
            if not transaction_type or transaction_type in ("all", "subscription"):
                try:
                    legacy = await client.get(
                        f"{settings.SUPABASE_URL}/rest/v1/payments", headers=headers, params=legacy_params,
                    )
                    if legacy.status_code == 200:
                        legacy_payments = legacy.json() or []
                    else:
                        logger.warning(f"Payment history: legacy payments not read ({legacy.status_code})")
                except Exception as legacy_err:
                    logger.warning(f"Payment history: legacy payments not read ({legacy_err})")

        if response.status_code == 200:
            transactions = merge_payment_history(response.json() or [], legacy_payments, limit=limit, offset=offset)

            # Calculate total spent
            total_spent = sum(
                t.get("amount", 0) for t in transactions
                if t.get("payment_status") == "success"
            )

            return {
                "transactions": transactions,
                "total_spent": total_spent,
                "count": len(transactions)
            }

        return {"transactions": [], "total_spent": 0, "count": 0}

    except Exception as e:
        logger.error(f"Error getting transactions: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mendapatkan sejarah transaksi"
        )


@router.get("/transactions/{transaction_id}")
async def get_transaction_detail(
    transaction_id: str,
    current_user: dict = Depends(get_current_user)
):
    """
    Get transaction detail
    """
    try:
        user_id = current_user.get("sub")

        url = f"{settings.SUPABASE_URL}/rest/v1/transactions"
        params = {
            "transaction_id": f"eq.{transaction_id}",
            "user_id": f"eq.{user_id}"
        }

        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json"
        }

        import httpx
        async with httpx.AsyncClient() as client:
            response = await client.get(url, headers=headers, params=params)

        if response.status_code == 200:
            records = response.json()
            if records:
                return records[0]

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaksi tidak dijumpai"
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting transaction detail: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mendapatkan butiran transaksi"
        )


# =============================================================================
# Payment Verification Endpoint
# =============================================================================

async def _transaction_is_success(transaction_id: Optional[str], headers: dict) -> bool:
    """Fresh read of a transaction's status (used inside the bill lock)."""
    if not transaction_id:
        return False
    import httpx
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{settings.SUPABASE_URL}/rest/v1/transactions",
                headers=headers,
                params={"transaction_id": f"eq.{transaction_id}", "select": "payment_status"},
            )
        rows = resp.json() if resp.status_code == 200 else []
        return bool(rows) and rows[0].get("payment_status") == "success"
    except Exception as e:
        logger.warning(f"Could not re-read transaction {transaction_id}: {e}")
        return False


class VerifyPaymentRequest(BaseModel):
    bill_code: str
    status_id: Optional[str] = None


@router.post("/verify-payment")
async def verify_payment(
    request: VerifyPaymentRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Verify payment status from ToyyibPay and process if successful.
    Called by frontend after returning from payment gateway.

    1. Get bill status from ToyyibPay API
    2. Find transaction in database by bill_code
    3. If paid (status_id = 1), update transaction to 'completed'
    4. Apply subscription upgrade or addon credits
    5. Return success
    """
    try:
        user_id = current_user.get("sub")
        bill_code = request.bill_code
        status_id = request.status_id

        logger.info(f"Verifying payment for user {user_id}, bill_code: {bill_code}, status_id: {status_id}")

        # Step 1: Get bill status from ToyyibPay API
        toyyibpay_result = await asyncio.to_thread(toyyibpay_service.get_bill_transactions, bill_code)

        payment_status = "unknown"
        toyyibpay_status = None

        if toyyibpay_result.get("success"):
            transactions = toyyibpay_result.get("transactions", [])
            if isinstance(transactions, list) and len(transactions) > 0:
                # Get the latest transaction
                latest_txn = transactions[0]
                toyyibpay_status = latest_txn.get("billpaymentStatus")

                # ToyyibPay status: 1 = Paid, 2 = Pending, 3 = Failed
                if toyyibpay_status == "1":
                    payment_status = "paid"
                elif toyyibpay_status == "2":
                    payment_status = "pending"
                elif toyyibpay_status == "3":
                    payment_status = "failed"

                logger.info(f"ToyyibPay transaction status: {toyyibpay_status} -> {payment_status}")
        else:
            # The gateway could not be asked. The status_id in the request is
            # whatever the browser sent, so it proves nothing: believing it
            # let anyone turn an unpaid bill into a paid plan by calling this
            # address with status_id=1 while the gateway was slow or down.
            # The bill stays "unknown"; the gateway's own callback, or a later
            # check, settles it.
            logger.warning(f"ToyyibPay API failed for bill {bill_code}; not trusting client status_id={status_id}")

        # Step 2: Find transaction in database by bill_code
        import httpx

        url = f"{settings.SUPABASE_URL}/rest/v1/transactions"
        params = {
            "toyyibpay_bill_code": f"eq.{bill_code}",
            "select": "*"
        }
        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json"
        }

        async with httpx.AsyncClient() as client:
            response = await client.get(url, headers=headers, params=params)

        transaction = None
        if response.status_code == 200:
            records = response.json()
            if records:
                transaction = records[0]
                logger.info(f"Found transaction: {transaction.get('transaction_id')}")

        if not transaction:
            logger.warning(f"No transaction found for bill_code: {bill_code}")
            return {
                "success": False,
                "payment_status": payment_status,
                "message": "Transaksi tidak dijumpai"
            }

        # Verify transaction belongs to current user
        if transaction.get("user_id") != user_id:
            logger.warning(f"Transaction user mismatch: {transaction.get('user_id')} != {user_id}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Transaksi tidak sah"
            )

        # Step 3: If paid, apply benefits FIRST, then mark the transaction
        # success LAST (audit C5). If a benefit step fails we leave
        # payment_status unchanged (pending) so callback/recover-pending can
        # retry — instead of marking success up-front and letting the
        # idempotency guard permanently skip a grant that never happened.
        if payment_status == "paid" and transaction.get("payment_status") != "success":
            # One bill at a time: the gateway callback usually arrives within
            # moments of this request, and both used to grant the same payment.
            from app.core.bill_lock import bill_lock
            async with bill_lock(bill_code):
                if await _transaction_is_success(transaction.get("transaction_id"), headers):
                    return {
                        "success": True,
                        "payment_status": "paid",
                        "transaction_type": transaction.get("transaction_type"),
                        "message": "Pembayaran berjaya disahkan"
                    }
                logger.info(f"Processing successful payment for transaction {transaction.get('transaction_id')}")

                transaction_id = transaction.get("transaction_id")
                update_url = f"{settings.SUPABASE_URL}/rest/v1/transactions"
                update_params = {"transaction_id": f"eq.{transaction_id}"}

                # Step 3a: Apply subscription upgrade or addon credits.
                transaction_type = transaction.get("transaction_type")
                metadata = transaction.get("metadata", {})
                benefits_ok = True

                if transaction_type == "subscription":
                    plan = metadata.get("plan", "basic")
                    # The same code the gateway's callback runs. The shorter copy
                    # that used to run here set the plan and its end date but left
                    # the lock from an expired plan in place, so a locked merchant
                    # who renewed and landed on this page first kept a locked
                    # public site (the callback then skipped the bill as done).
                    from app.api.v1.endpoints.payments import _process_subscription_payment
                    benefits_ok = await _process_subscription_payment(user_id, {**(metadata or {}), "plan": plan}, bill_code)
                    if benefits_ok:
                        logger.info(f"Applied subscription upgrade to {plan} for user {user_id}")
                    else:
                        logger.error(f"Failed to apply subscription upgrade to {plan} for user {user_id}")

                elif transaction_type == "renewal":
                    plan = metadata.get("plan", "starter")
                    from app.api.v1.endpoints.payments import _process_subscription_payment
                    benefits_ok = await _process_subscription_payment(user_id, {**(metadata or {}), "plan": plan}, bill_code)
                    if benefits_ok:
                        logger.info(f"Applied subscription renewal for {plan} for user {user_id}")
                    else:
                        logger.error(f"Failed to apply subscription renewal for {plan} for user {user_id}")

                elif transaction_type == "addon":
                    addon_type = metadata.get("addon_type")
                    quantity = metadata.get("quantity", 1)
                    benefits_ok = await _apply_addon_credits(user_id, addon_type, quantity, headers, transaction_id, bill_code)
                    if benefits_ok:
                        logger.info(f"Applied {quantity}x {addon_type} addon for user {user_id}")
                    else:
                        logger.error(f"Failed to apply addon credits for user {user_id}")

                # Step 3b: only NOW mark the transaction success — and only if the
                # benefit actually applied. Otherwise leave it pending for retry.
                if not benefits_ok:
                    logger.error(
                        f"Benefits not applied for transaction {transaction_id} "
                        f"(bill_code={bill_code}); leaving payment_status pending for retry."
                    )
                    return {
                        "success": False,
                        "payment_status": "pending",
                        "message": "Pembayaran diterima tetapi belum diproses sepenuhnya. Sila cuba sebentar lagi."
                    }

                update_data = {
                    "payment_status": "success",
                    "payment_date": datetime.utcnow().isoformat()
                }
                async with httpx.AsyncClient() as client:
                    patch_resp = await client.patch(
                        update_url,
                        headers={**headers, "Prefer": "return=minimal"},
                        params=update_params,
                        json=update_data
                    )

                if patch_resp.status_code not in [200, 204]:
                    logger.error(f"Benefits applied but failed to mark transaction {transaction_id} success: {patch_resp.status_code} {patch_resp.text}")
                else:
                    logger.info(f"Transaction {transaction_id} marked as success")

                # Backup promotion path. The primary promotion runs from the
                # ToyyibPay webhook callback (_process_subscription_payment), but
                # webhooks are not 100% reliable — a customer could be confirmed
                # here via verify_payment without the webhook ever landing, and
                # never get their draft promoted. _promote_pending_draft_for_user
                # is idempotent (status-scoped flip), so whichever path runs first
                # promotes and the other is a safe no-op. Best-effort: a promotion
                # failure must never break payment confirmation.
                if transaction_type in ("subscription", "renewal"):
                    logger.info(f"🟢 promotion CALLED for user {user_id} (verify_payment)")
                    try:
                        from app.api.v1.endpoints.payments import _promote_pending_draft_for_user
                        await _promote_pending_draft_for_user(user_id, bill_code)
                    except Exception as promo_err:
                        import traceback
                        logger.error(
                            f"❌ Draft promotion failed for user {user_id} via "
                            f"verify_payment (payment still confirmed): {promo_err}\n"
                            f"{traceback.format_exc()}"
                        )

                return {
                    "success": True,
                    "payment_status": "paid",
                    "transaction_type": transaction_type,
                    "message": "Pembayaran berjaya disahkan"
                }

        elif payment_status == "paid":
            # Transaction already marked as success — but addon credits may
            # not have been applied if the callback marked the transaction as
            # success before _process_addon_payment ran (race condition).
            # Verify addon_purchases actually exist; create them if missing.
            transaction_type = transaction.get("transaction_type")
            if transaction_type == "addon":
                metadata = transaction.get("metadata", {})
                addon_type = metadata.get("addon_type")
                quantity = metadata.get("quantity", 1)
                transaction_id = transaction.get("transaction_id")

                if addon_type:
                    # Check if addon_purchases record exists for this transaction
                    existing = await _check_addon_purchases_exist(
                        user_id, transaction_id, headers
                    )
                    if not existing:
                        logger.warning(
                            f"⚠️ Transaction {transaction_id} is 'success' but no addon_purchases found. "
                            f"Applying addon credits now (race condition recovery)."
                        )
                        await _apply_addon_credits(
                            user_id, addon_type, quantity, headers, transaction_id, bill_code
                        )

            return {
                "success": True,
                "payment_status": "paid",
                "message": "Pembayaran sudah diproses"
            }

        else:
            return {
                "success": False,
                "payment_status": payment_status,
                "message": "Pembayaran belum selesai" if payment_status == "pending" else "Pembayaran gagal"
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error verifying payment: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mengesahkan pembayaran"
        )


async def _apply_subscription_upgrade(user_id: str, plan: str, headers: dict):
    """Apply subscription upgrade for user"""
    import httpx
    from datetime import timedelta
    from app.api.v1.endpoints.payments import _resolve_plan_id_for_tier

    # Calculate new end date (30 days from now)
    end_date = (datetime.utcnow() + timedelta(days=30)).isoformat()

    # Resolve plan_id from the tier so the serve-time subdomain gate reads the
    # paid plan's features, not the stale signup-default free plan_id.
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
        "end_date": end_date,
        "auto_renew": True,
        # A real payment is never a comp sub — clear is_promo so a promo user
        # converting to paid via this fallback path reports as paid (the
        # ToyyibPay callback may never have landed; that's why this path exists).
        "is_promo": False,
    }
    if plan_id:
        subscription_data["plan_id"] = plan_id

    # Check if subscription exists
    url = f"{settings.SUPABASE_URL}/rest/v1/subscriptions"
    params = {"user_id": f"eq.{user_id}"}

    async with httpx.AsyncClient() as client:
        response = await client.get(url, headers=headers, params=params)

        if response.status_code == 200 and response.json():
            # Update existing subscription
            resp = await client.patch(
                url,
                headers={**headers, "Prefer": "return=minimal"},
                params=params,
                json=subscription_data
            )
            if resp.status_code not in [200, 204]:
                logger.error(f"Failed to update subscription for {user_id}: {resp.status_code} {resp.text}")
                return False
            return True
        else:
            # Create new subscription
            resp = await client.post(
                url,
                headers={**headers, "Prefer": "return=minimal"},
                json={"user_id": user_id, **subscription_data}
            )
            if resp.status_code not in [200, 201, 204]:
                logger.error(f"Failed to create subscription for {user_id}: {resp.status_code} {resp.text}")
                return False
            return True


async def _apply_subscription_renewal(user_id: str, plan: str, headers: dict):
    """Apply subscription renewal for user"""
    import httpx
    from datetime import timedelta
    from app.api.v1.endpoints.payments import _resolve_plan_id_for_tier

    # Calculate new end date (30 days from now)
    end_date = (datetime.utcnow() + timedelta(days=30)).isoformat()

    # Resolve plan_id from the tier so a renewal also heals any prior plan_id
    # drift (tier and plan_id must never disagree at serve time).
    plan_id = await _resolve_plan_id_for_tier(plan)
    if not plan_id:
        logger.error(
            f"❌ Could not resolve plan_id for tier '{plan}' (user {user_id}, renewal); "
            f"leaving plan_id unchanged — site may serve the paywall despite payment"
        )

    url = f"{settings.SUPABASE_URL}/rest/v1/subscriptions"
    params = {"user_id": f"eq.{user_id}"}

    async with httpx.AsyncClient() as client:
        response = await client.get(url, headers=headers, params=params)

        if response.status_code == 200 and response.json():
            # Update existing subscription - extend end date
            existing = response.json()[0]
            current_end = existing.get("end_date")

            # If current subscription hasn't expired, extend from current end date
            if current_end:
                try:
                    current_end_dt = datetime.fromisoformat(current_end.replace("Z", "+00:00"))
                    if current_end_dt > datetime.utcnow().replace(tzinfo=current_end_dt.tzinfo):
                        end_date = (current_end_dt + timedelta(days=30)).isoformat()
                except Exception:
                    pass

            renewal_data = {
                "status": "active",
                "end_date": end_date,
                "auto_renew": True,
                # Patches the user's existing row (which may be a promo comp sub);
                # clear is_promo so a paid renewal stops reporting as a comp sub.
                "is_promo": False,
            }
            if plan_id:
                renewal_data["plan_id"] = plan_id

            resp = await client.patch(
                url,
                headers={**headers, "Prefer": "return=minimal"},
                params=params,
                json=renewal_data
            )
            if resp.status_code not in [200, 204]:
                logger.error(f"Failed to renew subscription for {user_id}: {resp.status_code} {resp.text}")
                return False
            return True
        else:
            # Create new subscription if doesn't exist
            create_data = {
                "user_id": user_id,
                "tier": plan,
                "status": "active",
                "start_date": datetime.utcnow().isoformat(),
                "end_date": end_date,
                "auto_renew": True,
                "is_promo": False,
            }
            if plan_id:
                create_data["plan_id"] = plan_id

            resp = await client.post(
                url,
                headers={**headers, "Prefer": "return=minimal"},
                json=create_data
            )
            if resp.status_code not in [200, 201, 204]:
                logger.error(f"Failed to create subscription for {user_id}: {resp.status_code} {resp.text}")
                return False
            return True


async def _apply_addon_credits(user_id: str, addon_type: str, quantity: int, headers: dict, transaction_id: str = None, bill_code: str = None):
    """
    Apply addon credits for user.
    Creates a record in addon_purchases table with status 'active'.

    Schema (production table - migration 015 + 024):
    id (PK), user_id, toyyibpay_bill_code, addon_type, quantity, status,
    transaction_id, reference_no, created_at, updated_at,
    quantity_used, unit_price, total_price, expires_at

    Status values: 'active', 'depleted', 'expired'
    """
    import httpx
    from datetime import datetime, timedelta

    # Addon prices - must match subscription_service.ADDON_PRICES
    ADDON_PRICES = {
        "ai_image": 1.00,
        "ai_hero": 2.00,
        "website": 5.00,
        "rider": 3.00,
        "zone": 2.00
    }

    unit_price = ADDON_PRICES.get(addon_type, 1.00)
    total_price = unit_price * quantity
    expires_at = (datetime.utcnow() + timedelta(days=365)).isoformat()

    url = f"{settings.SUPABASE_URL}/rest/v1/addon_purchases"

    logger.info(f"📝 Applying addon credits for user {user_id}: {addon_type} x{quantity}")
    logger.info(f"   Unit price: RM{unit_price}, Total: RM{total_price}")

    try:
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
                return True

        insert_data = {
            "user_id": user_id,
            "addon_type": addon_type,
            "quantity": quantity,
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
            result = response.json()
            record_id = result[0].get("id") if result else "N/A"
            logger.info(f"✅ Addon credits applied successfully for user {user_id}")
            logger.info(f"   Record ID: {record_id}, Type: {addon_type}, Qty: {quantity}")
            return True
        else:
            logger.error(f"❌ Failed to apply addon credits for user {user_id}")
            logger.error(f"   Status: {response.status_code}")
            logger.error(f"   Response: {response.text}")
            return False

    except Exception as e:
        logger.error(f"❌ Error applying addon credits for user {user_id}: {e}", exc_info=True)
        return False


async def _check_addon_purchases_exist(user_id: str, transaction_id: str, headers: dict) -> bool:
    """
    Check if addon_purchases record(s) exist for a given transaction.
    Used to detect the race condition where the callback marked a transaction
    as 'success' but failed to create the addon_purchases record.
    """
    import httpx

    if not transaction_id:
        return False

    url = f"{settings.SUPABASE_URL}/rest/v1/addon_purchases"
    params = {
        "user_id": f"eq.{user_id}",
        "transaction_id": f"eq.{transaction_id}",
        "select": "id"
    }

    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(url, headers=headers, params=params)

        if response.status_code == 200:
            records = response.json()
            return len(records) > 0

        return False
    except Exception as e:
        logger.error(f"Error checking addon_purchases: {e}")
        return False


# =============================================================================
# Promo Code Redemption Endpoints
# =============================================================================
# Launch promo: the first N users (default 20) to redeem the configured code get
# the RM5 Starter tier FREE for 1 month. No ToyyibPay bill is created. The comp
# sub is written with status='active' + end_date = now + duration, so the daily
# subscription cron downgrades/locks it exactly like an unpaid sub once it
# expires. The slot cap is enforced atomically inside the redeem_promo_code()
# DB function (advisory lock + count), never by app-level counting.

# Machine-readable failure reason -> user-facing Malay message.
_PROMO_FAIL_MESSAGES = {
    "inactive": "Promosi ini tidak aktif buat masa ini.",
    "invalid_code": "Kod promosi tidak sah.",
    "already_redeemed": "Anda telah pun menebus kod promosi sebelum ini.",
    "has_active_plan": "Anda sudah mempunyai pelan langganan aktif.",
    "previously_subscribed": "Promosi ini hanya untuk pengguna baharu. Akaun anda pernah melanggan pelan berbayar.",
    "promo_full": "Maaf, slot promosi telah penuh. Sila langgan seperti biasa.",
}


@router.post("/redeem-promo")
async def redeem_promo(
    request: RedeemPromoRequest,
    current_user: dict = Depends(require_verified_email),
):
    """
    Redeem a promo code for a free Starter month.

    Requires a verified email (same gate as payment) so the limited promo slots
    can't be drained with disposable accounts. All validation + the atomic slot
    cap live in the redeem_promo_code() DB function; this endpoint just forwards
    the call and maps the result to a clear message.

    Returns HTTP 200 even for business failures (invalid/used/full) so the
    frontend can react gracefully — e.g. fall back to normal checkout when the
    promo is full — using the `reason` field.
    """
    import httpx

    user_id = current_user.get("sub")
    code = (request.code or "").strip()

    if not code:
        return {
            "success": False,
            "reason": "invalid_code",
            "message": _PROMO_FAIL_MESSAGES["invalid_code"],
        }

    try:
        url = f"{settings.SUPABASE_URL}/rest/v1/rpc/redeem_promo_code"
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                url,
                headers=_service_headers(),
                json={"p_user_id": user_id, "p_code": code},
            )

        if resp.status_code != 200:
            logger.error(
                f"redeem_promo_code RPC failed for user {user_id}: "
                f"{resp.status_code} {resp.text[:300]}"
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Gagal menebus kod promosi. Sila cuba lagi.",
            )

        result = resp.json()
        # PostgREST returns the function's JSONB result directly (a dict).
        if isinstance(result, list):
            result = result[0] if result else {}

        if result.get("success"):
            expires_at = result.get("expires_at")
            expires_date = (expires_at or "")[:10]
            logger.info(
                f"✅ Promo redeemed by user {user_id} — Starter free until {expires_date}"
            )
            return {
                "success": True,
                "tier": "starter",
                "expires_at": expires_at,
                "slots_remaining": result.get("slots_remaining"),
                "message": f"Tahniah! Pelan Starter percuma sehingga {expires_date}.",
            }

        reason = result.get("status", "invalid_code")
        logger.info(f"Promo redemption rejected for user {user_id}: {reason}")
        return {
            "success": False,
            "reason": reason,
            "message": _PROMO_FAIL_MESSAGES.get(
                reason, _PROMO_FAIL_MESSAGES["invalid_code"]
            ),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error redeeming promo for user {user_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal menebus kod promosi",
        )


@router.get("/promo/status")
async def get_promo_availability(current_user: dict = Depends(get_current_user)):
    """
    Lightweight promo availability for the billing page.

    Returns whether the promo is active, how many slots remain, and whether the
    current user has already redeemed — so the UI can show the input, show
    "slots penuh", or hide it. The code string itself is never returned.
    """
    import httpx

    user_id = current_user.get("sub")
    try:
        url = f"{settings.SUPABASE_URL}/rest/v1/rpc/get_promo_status"
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                url, headers=_service_headers(), json={"p_user_id": user_id}
            )

        if resp.status_code != 200:
            logger.warning(
                f"get_promo_status RPC failed: {resp.status_code} {resp.text[:200]}"
            )
            return {"active": False, "remaining": 0, "max": 0, "already_redeemed": False}

        result = resp.json()
        if isinstance(result, list):
            result = result[0] if result else {}
        return {
            "active": bool(result.get("active", False)),
            "remaining": int(result.get("remaining", 0)),
            "max": int(result.get("max", 0)),
            "used": int(result.get("used", 0)),
            "already_redeemed": bool(result.get("already_redeemed", False)),
        }
    except Exception as e:
        logger.error(f"Error getting promo status: {e}")
        # Fail closed (no promo shown) rather than erroring the billing page.
        return {"active": False, "remaining": 0, "max": 0, "already_redeemed": False}


@router.get("/promo/admin")
async def get_promo_admin(current_user: dict = Depends(get_current_user)):
    """
    Admin visibility: slots used / remaining and the full list of who redeemed.

    Admin-only (role='admin' in public.users). The same data is available via
    SQL through the public.promo_redemptions_admin view.
    """
    import httpx

    user_id = current_user.get("sub")
    if not await subscription_service._is_admin(user_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required for this operation.",
        )

    try:
        headers = _service_headers()
        async with httpx.AsyncClient() as client:
            # Config row (code + cap).
            config_resp = await client.get(
                f"{settings.SUPABASE_URL}/rest/v1/promo_config",
                headers=headers,
                params={"id": "eq.1", "select": "*", "limit": "1"},
            )
            # Who redeemed (joined to emails via the admin view).
            redemptions_resp = await client.get(
                f"{settings.SUPABASE_URL}/rest/v1/promo_redemptions_admin",
                headers=headers,
                params={"select": "*"},
            )

        config = {}
        if config_resp.status_code == 200 and config_resp.json():
            config = config_resp.json()[0]

        redemptions = (
            redemptions_resp.json() if redemptions_resp.status_code == 200 else []
        )

        used = len(redemptions)
        max_slots = int(config.get("max_redemptions", 0))

        return {
            "code": config.get("code"),
            "is_active": config.get("is_active"),
            "max_redemptions": max_slots,
            "duration_days": config.get("duration_days"),
            "used": used,
            "remaining": max(0, max_slots - used),
            "redemptions": redemptions,
        }
    except Exception as e:
        logger.error(f"Error getting promo admin stats: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mendapatkan statistik promosi",
        )
