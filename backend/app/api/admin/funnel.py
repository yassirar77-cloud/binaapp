"""
Admin: the signup-to-publish funnel.

  GET /api/v1/admin/funnel?days=30
      Counts per day for each step of the create flow, and totals with
      step-to-step conversion for the last 7 and 30 days.

Counts only — see app/services/funnel_counts.py. Requires an admin
(app.core.admin.require_admin).
"""
from fastapi import APIRouter, Depends, Query

from app.core.admin import require_admin
from app.services.funnel_counts import fetch_funnel_rows, summarize_funnel

router = APIRouter(prefix="/admin/funnel", tags=["Admin: Funnel"])


@router.get("")
async def get_funnel(days: int = Query(30, ge=1, le=90), _admin: dict = Depends(require_admin)):
    # The 30-day total needs 30 days of rows even when fewer are listed.
    rows = await fetch_funnel_rows(max(days, 30))
    summary = summarize_funnel(rows or [], days=days)
    # False means the table could not be read (migration 079 not applied
    # yet, or the database is down) — the zeros are then "unknown", not "none".
    summary["available"] = rows is not None
    return summary
