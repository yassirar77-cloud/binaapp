"""
Signup-to-publish funnel: anonymous daily counters, nothing else.

Why it exists: in December 20 people signed up, 18 verified, 1 generated and
0 published, and nobody could say at which step the other 17 stopped. This
module counts how many times each step of the create flow is reached per
day, so the drop-off can be seen in the admin screen.

What is stored: one row per (day, event) with a number
(``funnel_daily_counts``, migration 079). That is all.

What is NOT stored, by construction:
  * no user id, email, phone, business name or any text the visitor typed —
    the endpoint accepts one field, ``event``, from the fixed list below;
  * no IP address and no user agent. The IP is used in memory only, to
    limit how fast one address can send events, and is kept there as a
    salted hash that changes on every process start and is dropped after a
    minute. It is never written to the database or to a log;
  * no cookie and no identifier in the browser.

Do-Not-Track / Global Privacy Control visitors and bots are not counted, the
same rule the site analytics follow (Polisi Privasi, section 11).
"""
import hashlib
import secrets
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

import httpx
from loguru import logger

from app.services.analytics_tracking import myt_today

#: The steps, in the order a new merchant walks them. The order is what the
#: admin screen uses for "% of the previous step".
FUNNEL_EVENTS = (
    "create_viewed",
    "name_filled",
    "story_filled",
    "generate_clicked",
    "preview_ready",
    "publish_clicked",
    "payment_started",
    "payment_success",
)

#: What happened after "Generate" was pressed: the build started, or the page
#: stopped and why (migration 081). A reason name only — never the value that
#: was missing or wrong. Kept apart from the steps above because these are
#: side exits, not steps everybody walks, and would break the "% of the
#: previous step" column. Somebody can be stopped, fix it and then start, so
#: the reasons and the starts do not add up to the clicks.
GENERATE_OUTCOMES = (
    "generate_started",
    "stop_name",
    "stop_story",
    "stop_whatsapp_missing",
    "stop_whatsapp_invalid",
    "stop_menu",
    "stop_signed_out",
    "stop_account_loading",
    "stop_no_plan",
    "stop_site_limit",
    "stop_build_cap",
    "stop_location",
    "stop_questions",
    "stop_error",
)
_EVENT_SET = frozenset(FUNNEL_EVENTS + GENERATE_OUTCOMES)

TABLE = "funnel_daily_counts"
RPC = "increment_funnel_count"

#: One tab sends each name at most once (22 in all, and nobody meets every
#: stop reason). 40 a minute leaves
#: room for a shared office or mobile-carrier address without letting a
#: script inflate the numbers.
RATE_LIMIT_EVENTS = 40
RATE_LIMIT_WINDOW_SECONDS = 60.0
_MAX_TRACKED_KEYS = 20_000

# Changes on every process start, so the in-memory keys cannot be matched
# to an address afterwards — not even by someone holding a memory dump and
# the list of candidate IPs from another day.
_PROCESS_SALT = secrets.token_hex(16)
_recent: Dict[str, List[float]] = {}


def is_funnel_event(event: Any) -> bool:
    return isinstance(event, str) and event in _EVENT_SET


def _rate_key(ip: str) -> str:
    return hashlib.sha256(f"{_PROCESS_SALT}|{ip}".encode("utf-8")).hexdigest()[:24]


def allow_event(ip: str, now: Optional[float] = None) -> bool:
    """True when this address may send another event right now.

    Sliding one-minute window per address. Only the salted hash of the
    address is kept, and only for the length of the window.
    """
    now = time.monotonic() if now is None else now
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS
    if len(_recent) > _MAX_TRACKED_KEYS:
        for key in [k for k, stamps in _recent.items() if not stamps or stamps[-1] < cutoff]:
            _recent.pop(key, None)
        if len(_recent) > _MAX_TRACKED_KEYS:
            _recent.clear()
    key = _rate_key(ip or "unknown")
    stamps = [t for t in _recent.get(key, []) if t >= cutoff]
    if len(stamps) >= RATE_LIMIT_EVENTS:
        _recent[key] = stamps
        return False
    stamps.append(now)
    _recent[key] = stamps
    return True


def reset_rate_limit() -> None:
    """For tests."""
    _recent.clear()


def _service():
    from app.services.supabase_client import supabase_service

    return supabase_service


async def record_funnel_event(event: str, day: Optional[str] = None) -> bool:
    """Add one to today's counter for ``event``. Never raises.

    Returns False (and logs the error class only) when the event is not on
    the list or the database refuses — for instance before migration 079
    has been applied.
    """
    if not is_funnel_event(event):
        return False
    try:
        service = _service()
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{service.url}/rest/v1/rpc/{RPC}",
                json={"p_day": day or myt_today(), "p_event": event},
                headers=service.service_headers,
            )
        if resp.status_code >= 400:
            logger.warning(f"[funnel] count not saved for {event}: HTTP {resp.status_code} (migrations 079 and 081 applied?)")
            return False
        return True
    except Exception as e:
        logger.warning(f"[funnel] count not saved for {event}: {type(e).__name__}")
        return False


async def fetch_funnel_rows(days: int, today: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
    """Rows for the last ``days`` days (today included), or None when the
    table cannot be read (migration 079 not applied, database down)."""
    end = date.fromisoformat(today or myt_today())
    start = end - timedelta(days=max(1, days) - 1)
    try:
        service = _service()
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{service.url}/rest/v1/{TABLE}",
                params={
                    "select": "day,event,count",
                    "day": f"gte.{start.isoformat()}",
                    "order": "day.desc",
                    "limit": "5000",
                },
                headers=service.service_headers,
            )
        if resp.status_code >= 400:
            logger.warning(f"[funnel] read failed: HTTP {resp.status_code} (migration 079 applied?)")
            return None
        rows = resp.json()
        return rows if isinstance(rows, list) else None
    except Exception as e:
        logger.warning(f"[funnel] read failed: {type(e).__name__}")
        return None


def _steps(counts: Dict[str, int]) -> List[Dict[str, Any]]:
    """Each step with its count and the share of the step before it and of
    the first step. A rate is None when there is nothing to divide by."""
    out: List[Dict[str, Any]] = []
    first = counts.get(FUNNEL_EVENTS[0], 0)
    previous: Optional[int] = None
    for event in FUNNEL_EVENTS:
        n = int(counts.get(event, 0) or 0)
        out.append({
            "event": event,
            "count": n,
            "from_previous_pct": None if not previous else round(100.0 * n / previous, 1),
            "from_first_pct": None if not first else round(100.0 * n / first, 1),
        })
        previous = n
    return out


def summarize_funnel(rows: List[Dict[str, Any]], days: int = 30, today: Optional[str] = None) -> Dict[str, Any]:
    """Counts per day, and totals with step-to-step conversion for the last
    7 and 30 days. Rows for unknown events or bad dates are ignored."""
    end = date.fromisoformat(today or myt_today())
    days = max(1, min(int(days or 30), 90))
    by_day: Dict[str, Dict[str, int]] = {}
    for row in rows or []:
        if not isinstance(row, dict) or not is_funnel_event(row.get("event")):
            continue
        try:
            day = date.fromisoformat(str(row.get("day"))[:10])
            n = int(row.get("count") or 0)
        except (TypeError, ValueError):
            continue
        if day > end or n < 0:
            continue
        slot = by_day.setdefault(day.isoformat(), {})
        slot[row["event"]] = slot.get(row["event"], 0) + n

    def outcomes(window: int) -> List[Dict[str, Any]]:
        sums = total(window)
        return [{"event": event, "count": sums[event]} for event in GENERATE_OUTCOMES]

    def total(window: int) -> Dict[str, int]:
        start = end - timedelta(days=window - 1)
        sums = {event: 0 for event in FUNNEL_EVENTS + GENERATE_OUTCOMES}
        for day_str, counts in by_day.items():
            if date.fromisoformat(day_str) >= start:
                for event, n in counts.items():
                    sums[event] += n
        return sums

    daily = []
    for offset in range(days):
        day_str = (end - timedelta(days=offset)).isoformat()
        counts = by_day.get(day_str, {})
        daily.append({"day": day_str, "counts": {event: counts.get(event, 0) for event in FUNNEL_EVENTS}})

    return {
        "events": list(FUNNEL_EVENTS),
        "today": end.isoformat(),
        "days": daily,
        "windows": {
            "7": {"steps": _steps(total(7)), "generate_outcomes": outcomes(7)},
            "30": {"steps": _steps(total(30)), "generate_outcomes": outcomes(30)},
        },
    }
