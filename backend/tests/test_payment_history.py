"""The payment history shows a plan bought from the upgrade dialog.

That purchase is recorded in the legacy `payments` table only, and the
history read `transactions` only: a merchant who had just paid RM 5 for
Starter saw "Belum ada transaksi" (live, 2026-12-24)."""

import asyncio
from unittest.mock import patch

from app.api.v1.endpoints import subscription as sub

PAID = {"id": 20, "user_id": "user-1", "tier": "starter", "type": "subscription", "amount": 5, "status": "successful",
        "bill_code": "pud7yfr5", "payment_method": "toyyibpay", "paid_at": None, "created_at": "2026-12-24T04:54:00+00:00"}


def test_a_paid_legacy_payment_reads_as_a_history_row():
    row = sub.legacy_payment_as_transaction(PAID)
    # The fields the billing page needs to draw a row at all.
    assert row["transaction_id"] == "payment-20" and row["amount"] == 5 and row["created_at"] == PAID["created_at"]
    assert row["payment_status"] == "success" and row["transaction_type"] == "subscription"
    assert row["item_description"] == "STARTER Plan" and row["toyyibpay_bill_code"] == "pud7yfr5"


def test_an_unpaid_or_incomplete_payment_is_not_history():
    assert sub.legacy_payment_as_transaction({**PAID, "status": "pending"}) is None
    assert sub.legacy_payment_as_transaction({**PAID, "status": "failed"}) is None
    assert sub.legacy_payment_as_transaction({**PAID, "amount": None}) is None
    assert sub.legacy_payment_as_transaction({**PAID, "created_at": None}) is None


def test_history_is_merged_newest_first_without_doubles():
    txns = [
        {"transaction_id": "t-new", "amount": 3, "payment_status": "success", "created_at": "2026-12-25T00:00:00+00:00",
         "toyyibpay_bill_code": "addon1"},
        {"transaction_id": "t-same", "amount": 5, "payment_status": "success", "created_at": "2026-12-24T04:54:01+00:00",
         "toyyibpay_bill_code": "dup"},
    ]
    legacy = [PAID, {**PAID, "id": 21, "bill_code": "dup"}, {**PAID, "id": 22, "status": "pending", "bill_code": "x"}]
    rows = sub.merge_payment_history(txns, legacy, limit=10, offset=0)
    assert [r["transaction_id"] for r in rows] == ["t-new", "t-same", "payment-20"]
    assert [r["transaction_id"] for r in sub.merge_payment_history(txns, legacy, limit=1, offset=2)] == ["payment-20"]


class _Resp:
    def __init__(self, data, status_code=200):
        self._data, self.status_code = data, status_code

    def json(self):
        return self._data


class _Client:
    """Stands in for httpx.AsyncClient: answers by table."""

    def __init__(self, tables, calls):
        self.tables, self.calls = tables, calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, headers=None, params=None):
        table = url.rsplit("/", 1)[-1]
        self.calls.append((table, dict(params or {})))
        answer = self.tables[table]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _history(tables, **kwargs):
    calls = []
    with patch("httpx.AsyncClient", lambda *a, **k: _Client(tables, calls)):
        out = asyncio.run(sub.get_transactions(current_user={"sub": "user-1"}, **kwargs))
    return out, calls


def test_the_endpoint_lists_the_plan_payment_and_counts_it():
    out, calls = _history({"transactions": _Resp([]), "payments": _Resp([PAID])})
    assert out["count"] == 1 and out["total_spent"] == 5
    assert out["transactions"][0]["transaction_id"] == "payment-20"
    by_table = dict(calls)
    assert by_table["payments"]["user_id"] == "eq.user-1" and "successful" in by_table["payments"]["status"]


def test_an_addon_filter_leaves_plan_payments_out_and_a_failed_read_breaks_nothing():
    out, calls = _history({"transactions": _Resp([]), "payments": _Resp([PAID])}, transaction_type="addon")
    assert out["transactions"] == [] and [t for t, _ in calls] == ["transactions"]
    txn = {"transaction_id": "t-1", "amount": 3, "payment_status": "success", "created_at": "2026-12-25T00:00:00+00:00"}
    out, _ = _history({"transactions": _Resp([txn]), "payments": RuntimeError("down")})
    assert [r["transaction_id"] for r in out["transactions"]] == ["t-1"]
    out, _ = _history({"transactions": _Resp([txn]), "payments": _Resp({"message": "no"}, 500)})
    assert out["count"] == 1
