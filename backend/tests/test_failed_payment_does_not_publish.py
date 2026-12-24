"""A failed, cancelled, pending or forged payment must never publish a site.

The draft a merchant builds is published by `_promote_pending_draft_for_user`,
which only `_process_successful_payment` reaches. These tests drive the real
ToyyibPay callback and verify handlers and check that neither is reached
unless ToyyibPay itself says the bill was paid. The payment code is not
changed by this file: it pins down how it already behaves.
"""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app.api.v1.endpoints import payments
from app.services.toyyibpay_service import toyyibpay_service

BILL = "testbill01"
ORDER = "BINA-TEST-0001"
REF = "TP-TEST-0001"


class _Request:
    """The part of a Starlette request the callback reads."""

    client = None

    def __init__(self, form):
        self._form = form

    async def form(self):
        return self._form


def _callback(status, *, signed=True, bill=BILL):
    form = {"billcode": bill, "status": status, "order_id": ORDER, "refno": REF, "amount": "500", "transaction_id": "TXN-1"}
    if signed:
        form["hash"] = toyyibpay_service._compute_callback_signature(status, ORDER, REF)
    return _Request(form)


@pytest.fixture
def watched(monkeypatch):
    """The three things a callback can do, replaced by recorders."""
    monkeypatch.setattr(toyyibpay_service, "secret_key", "test-secret-not-real")
    spies = {
        "process": AsyncMock(),
        "promote": AsyncMock(),
        "mark": AsyncMock(),
    }
    monkeypatch.setattr(payments, "_process_successful_payment", spies["process"])
    monkeypatch.setattr(payments, "_promote_pending_draft_for_user", spies["promote"])
    monkeypatch.setattr(payments, "_update_transaction_status", spies["mark"])
    return spies


def test_a_paid_callback_is_processed(watched):
    """The control: with the same wiring, a real paid callback goes through."""
    assert asyncio.run(payments.toyyibpay_callback(_callback("1"))) == {"status": "OK"}
    watched["process"].assert_awaited_once_with(BILL, "TXN-1")
    watched["mark"].assert_not_awaited()


@pytest.mark.parametrize("status", ["3", "0", "", "4", "cancelled"])
def test_a_failed_or_cancelled_payment_publishes_nothing(watched, status):
    asyncio.run(payments.toyyibpay_callback(_callback(status)))
    watched["process"].assert_not_awaited()
    watched["promote"].assert_not_awaited()
    watched["mark"].assert_awaited_once_with(BILL, "failed")


def test_a_pending_payment_publishes_nothing(watched):
    asyncio.run(payments.toyyibpay_callback(_callback("2")))
    watched["process"].assert_not_awaited()
    watched["promote"].assert_not_awaited()
    watched["mark"].assert_not_awaited()


@pytest.mark.parametrize("request_", [_callback("1", signed=False), _Request({"billcode": BILL, "status": "1", "order_id": ORDER, "refno": REF, "hash": "0" * 32})])
def test_a_paid_callback_that_toyyibpay_did_not_sign_publishes_nothing(watched, request_):
    """Anyone can post status=1 to the callback address."""
    asyncio.run(payments.toyyibpay_callback(request_))
    watched["process"].assert_not_awaited()
    watched["promote"].assert_not_awaited()


@pytest.mark.parametrize("transactions,expected", [
    ([{"billpaymentStatus": "3"}], "unpaid"),      # failed at the bank
    ([], "unpaid"),                                # the customer closed the page
    ([{"billpaymentStatus": "2"}], "pending"),
    ([{"billpaymentStatus": "3"}, {"billpaymentStatus": "2"}], "pending"),
])
def test_the_return_page_check_publishes_nothing_for_an_unpaid_bill(watched, monkeypatch, transactions, expected):
    """The page a customer lands on after ToyyibPay asks the server to
    verify the bill. An unpaid bill must stay unpaid there too."""
    monkeypatch.setattr(toyyibpay_service, "get_bill_transactions", lambda bill: {"success": True, "transactions": transactions})
    grant = AsyncMock()
    monkeypatch.setattr(payments, "_grant_legacy_payment", grant)

    answer = asyncio.run(payments.verify_toyyibpay_payment(BILL))

    assert answer["status"] == expected
    watched["process"].assert_not_awaited()
    watched["promote"].assert_not_awaited()
    grant.assert_not_awaited()
