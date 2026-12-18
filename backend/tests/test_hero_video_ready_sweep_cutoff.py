"""The ready-clip sweep picks clips by when they started, not by when
their row was last written.

Job 61e19b4a (Homestay Bukit Damai, 2026-12-17): a clip prepared with an
MCP draft was stored at 01:45; the draft was published from My Projects at
09:48 without the job id, past the 3-hour id-less claim. The sweep is the
backstop for exactly that, but it asked for rows whose ``updated_at`` was
over 10 minutes old, and the driver holding the clip re-saves the row
every ~2.5 minutes to renew its lease. The row was never old enough, and
the live site stayed static.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app.services import hero_video_jobs as ledger


@pytest.mark.asyncio
async def test_grace_is_measured_from_the_job_start_not_the_lease_heartbeat():
    select = AsyncMock(return_value=[])
    before = datetime.now(timezone.utc)
    with patch.object(ledger, "_select", select):
        await ledger.load_ready_unapplied(600)
    params = select.await_args.args[0]
    assert "updated_at" not in params
    assert params["status"] == "eq.ready" and params["applied"] == "is.false"
    op, _, stamp = params["created_at"].partition(".")
    assert op == "lt"
    cutoff = datetime.fromisoformat(stamp)
    assert timedelta(seconds=590) <= before - cutoff <= timedelta(seconds=615)


@pytest.mark.asyncio
async def test_no_grace_selects_every_ready_clip():
    select = AsyncMock(return_value=[])
    with patch.object(ledger, "_select", select):
        await ledger.load_ready_unapplied()
    params = select.await_args.args[0]
    assert "created_at" not in params and "updated_at" not in params
