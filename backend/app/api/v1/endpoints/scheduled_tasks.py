"""
Scheduled Tasks Endpoints
For running periodic maintenance tasks
"""

import hmac
import os

from fastapi import APIRouter, Depends, HTTPException, status, Header
from fastapi.security import HTTPAuthorizationCredentials
from typing import Optional
from loguru import logger
from datetime import datetime

from app.core.admin import require_admin
from app.core.config import settings
from app.core.security import get_current_user, optional_security
from app.services.subscription_reminder_service import subscription_reminder_service

router = APIRouter()


async def require_cron_or_admin(
    x_cron_secret: Optional[str] = Header(None),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
) -> bool:
    """Let a scheduler through on ``X-Cron-Secret``, or an admin on their
    Bearer token. Anyone else is refused.

    This used to allow every request when ``CRON_SECRET`` was unset, and it
    read the secret from ``settings``, which has no such field, so on Render
    (where the value is a process variable, not a ``.env`` line) it was
    always unset: the three task routes were open to the internet. The
    Render cron jobs do not use these routes (they run ``cron_runner.py``
    in-process), so nothing scheduled depends on the old behaviour.
    """
    expected = (os.getenv("CRON_SECRET") or getattr(settings, "CRON_SECRET", None) or "").strip()
    if expected and x_cron_secret and hmac.compare_digest(x_cron_secret.strip(), expected):
        return True

    if credentials is not None:
        await require_admin(await get_current_user(credentials))
        return True

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Cron secret or admin login required",
    )


@router.post("/subscription-reminders", dependencies=[Depends(require_cron_or_admin)])
async def run_subscription_reminders():
    """
    Run daily subscription reminder checks.

    This endpoint should be called by a cron job once daily (e.g., 9 AM).

    Actions performed:
    - Send 7-day expiry reminders
    - Send 3-day expiry reminders
    - Send 1-day expiry reminders
    - Suspend expired subscriptions

    Security: X-Cron-Secret header (CRON_SECRET) or an admin login.
    """
    try:
        logger.info("Starting scheduled subscription reminder checks...")

        results = await subscription_reminder_service.run_daily_checks()

        logger.info(f"Subscription reminder check completed: {results}")

        return {
            "success": True,
            "timestamp": results["timestamp"],
            "summary": {
                "reminders_sent": {
                    "7_days": results["reminders_7_days"],
                    "3_days": results["reminders_3_days"],
                    "1_day": results["reminders_1_day"]
                },
                "subscriptions_suspended": results["suspensions"],
                "errors": len(results["errors"])
            }
        }

    except Exception as e:
        logger.error(f"Error in subscription reminder task: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Task failed: {str(e)}"
        )


@router.post("/cleanup-expired-addons", dependencies=[Depends(require_cron_or_admin)])
async def cleanup_expired_addons():
    """
    Clean up expired addon purchases.

    This endpoint marks addons that have expired as 'expired'.
    Should be run daily.
    """
    try:
        from app.core.config import settings
        import httpx

        now = datetime.utcnow().isoformat()

        url = f"{settings.SUPABASE_URL}/rest/v1/addon_purchases"
        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json",
            "Prefer": "return=minimal"
        }

        async with httpx.AsyncClient() as client:
            response = await client.patch(
                url,
                headers=headers,
                params={
                    "status": "eq.active",
                    "expires_at": f"lt.{now}"
                },
                json={"status": "expired"}
            )

        if response.status_code in [200, 204]:
            logger.info("Expired addons cleanup completed")
            return {"success": True, "message": "Expired addons marked successfully"}
        else:
            logger.warning(f"Addon cleanup returned {response.status_code}")
            return {"success": True, "message": "No expired addons found"}

    except Exception as e:
        logger.error(f"Error cleaning up expired addons: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Cleanup failed: {str(e)}"
        )


@router.post("/reset-monthly-usage", dependencies=[Depends(require_cron_or_admin)])
async def reset_monthly_usage():
    """
    Reset monthly usage counters.

    This should be run at the start of each billing cycle (1st of month).
    Note: The system uses billing_period column, so old records are preserved.
    This endpoint is mainly for cleanup of very old records.
    """
    try:
        logger.info("Monthly usage reset is handled automatically via billing_period")

        # The usage_tracking table uses billing_period (YYYY-MM) to track usage
        # New periods automatically get fresh counters when get_or_create_usage_tracking is called
        # This endpoint can be used to clean up records older than 12 months if needed

        return {
            "success": True,
            "message": "Monthly usage is tracked by billing_period - no reset needed"
        }

    except Exception as e:
        logger.error(f"Error in monthly usage reset: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Reset failed: {str(e)}"
        )


@router.post("/publish-trial-reminders", dependencies=[Depends(require_cron_or_admin)])
async def run_publish_trial_reminders():
    """Send the "trial ends in 2 days" email now (normally run daily by the
    subscription cron). Each trial is reminded once."""
    from app.services.publish_trial import send_trial_ending_reminders

    return await send_trial_ending_reminders()


@router.get("/health")
async def scheduled_tasks_health():
    """Health check for scheduled tasks service"""
    return {
        "status": "healthy",
        "service": "scheduled_tasks",
        "timestamp": datetime.utcnow().isoformat()
    }
