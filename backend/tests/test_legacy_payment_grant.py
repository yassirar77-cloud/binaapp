"""A bill recorded in the legacy `payments` table (UpgradeModal →
POST /payments/subscribe/{tier}) must grant the plan the same way every
other payment does, exactly once."""

import asyncio
from unittest.mock import AsyncMock, patch

from app.api.v1.endpoints import payments


PAYMENT = {"id": "pay-1", "user_id": "user-1", "tier": "basic", "status": "pending"}


def _run(coro):
    return asyncio.run(coro)


def test_paid_legacy_bill_runs_the_full_grant():
    with patch.object(payments, "_claim_legacy_payment", AsyncMock(return_value=True)), \
         patch.object(payments, "_process_subscription_payment", AsyncMock(return_value=True)) as grant, \
         patch.object(payments, "_update_usage_limits", AsyncMock()) as limits:
        assert _run(payments._grant_legacy_payment(PAYMENT, "bill-1")) is True

    # The shared grant is what sets the end date and clears the lock.
    grant.assert_awaited_once_with("user-1", {"plan": "basic"}, "bill-1")
    limits.assert_awaited_once_with("user-1", "basic")


def test_second_arrival_for_the_same_bill_grants_nothing():
    with patch.object(payments, "_claim_legacy_payment", AsyncMock(return_value=False)), \
         patch.object(payments, "_process_subscription_payment", AsyncMock(return_value=True)) as grant:
        assert _run(payments._grant_legacy_payment(PAYMENT, "bill-1")) is False
    grant.assert_not_awaited()


def test_failed_grant_hands_the_payment_back_for_a_retry():
    with patch.object(payments, "_claim_legacy_payment", AsyncMock(return_value=True)), \
         patch.object(payments, "_process_subscription_payment", AsyncMock(return_value=False)), \
         patch.object(payments.supabase_service, "update_payment_status", AsyncMock()) as back, \
         patch.object(payments, "_update_usage_limits", AsyncMock()) as limits:
        assert _run(payments._grant_legacy_payment(PAYMENT, "bill-1")) is False
    back.assert_awaited_once_with("pay-1", "pending")
    limits.assert_not_awaited()


def test_incomplete_payment_row_is_ignored():
    with patch.object(payments, "_claim_legacy_payment", AsyncMock(return_value=True)) as claim:
        assert _run(payments._grant_legacy_payment({"id": "pay-1", "user_id": "user-1"}, "b")) is False
    claim.assert_not_awaited()
