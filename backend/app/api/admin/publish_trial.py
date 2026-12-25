"""
Admin: offer Free-plan users a 7-day publish trial by email.

  GET  /api/v1/admin/publish-trial/candidates?since=YYYY-MM-DD
       Free-plan users who joined on or after `since`, with email, site
       counts and trial state.
  GET  /api/v1/admin/publish-trial/email-preview?has_draft=false
       The email as it will be sent.
  POST /api/v1/admin/publish-trial/send  {"user_ids": [...], "resend": false}
       Grants the trial (app.services.publish_trial) and emails each user.
       With "kind": "fixed" it sends the follow-up instead ("we fixed it,
       your free site is still waiting") to people whose offer is unused,
       and gives that offer a fresh 30 days.
       At most MAX_PER_REQUEST per call so one request stays well inside
       the platform timeout; the admin screen sends in small batches.

Every route requires an admin (app.core.admin.require_admin).
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field

from app.core.admin import require_admin
from app.core.config import settings
from app.services import publish_trial as pt
from app.services.email_service import email_service
from app.services.plan_features import has_paid_publish_plan

router = APIRouter(prefix="/admin/publish-trial", tags=["Admin: Publish trial"])

MAX_PER_REQUEST = 10
MAX_CANDIDATES = 200
#: Pause between emails so Zoho does not treat the batch as bulk mail.
SEND_GAP_SECONDS = 1.0


def _headers() -> Dict[str, str]:
    key = settings.SUPABASE_SERVICE_ROLE_KEY
    return {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


async def _auth_email(client: httpx.AsyncClient, user_id: str) -> Optional[str]:
    try:
        resp = await client.get(f"{settings.SUPABASE_URL}/auth/v1/admin/users/{user_id}", headers=_headers())
        if resp.status_code == 200:
            return resp.json().get("email")
    except Exception as e:
        logger.warning(f"[publish_trial admin] email lookup failed for {user_id}: {e}")
    return None


async def _site_counts(client: httpx.AsyncClient, user_ids: List[str]) -> Dict[str, Dict[str, int]]:
    counts: Dict[str, Dict[str, int]] = {u: {"published": 0, "drafts": 0} for u in user_ids}
    if not user_ids:
        return counts
    resp = await client.get(
        f"{settings.SUPABASE_URL}/rest/v1/websites",
        headers=_headers(),
        params={"user_id": f"in.({','.join(user_ids)})", "select": "user_id,status"},
    )
    if resp.status_code == 200:
        bucket_for = {"published": "published", "pending_payment": "drafts"}
        for w in resp.json():
            bucket = bucket_for.get(w.get("status"))
            if bucket and w.get("user_id") in counts:
                counts[w["user_id"]][bucket] += 1
    return counts


async def _profiles_since(client: httpx.AsyncClient, since: date) -> List[Dict[str, Any]]:
    resp = await client.get(
        f"{settings.SUPABASE_URL}/rest/v1/profiles",
        headers=_headers(),
        params={
            "created_at": f"gte.{since.isoformat()}T00:00:00+08:00",  # Malaysia day
            "select": "id,full_name,business_name,created_at",
            "order": "created_at.desc",
            "limit": str(MAX_CANDIDATES),
        },
    )
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail="Could not read users")
    return resp.json()


async def _free_only(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    sem = asyncio.Semaphore(8)

    async def paid(uid: str) -> bool:
        async with sem:
            return await has_paid_publish_plan(uid)

    flags = await asyncio.gather(*(paid(r["id"]) for r in rows))
    return [r for r, is_paid in zip(rows, flags) if not is_paid]


@router.get("/candidates")
async def list_candidates(
    since: date = Query(..., description="Joined on or after this date (Malaysia time)"),
    _admin: dict = Depends(require_admin),
):
    async with httpx.AsyncClient(timeout=20.0) as client:
        free = await _free_only(await _profiles_since(client, since))
        ids = [r["id"] for r in free]
        counts = await _site_counts(client, ids)
        sem = asyncio.Semaphore(8)

        async def email_of(uid: str) -> Optional[str]:
            async with sem:
                return await _auth_email(client, uid)

        emails = await asyncio.gather(*(email_of(u) for u in ids))
    trials = await pt.get_publish_trials(ids)
    users = []
    for r, email in zip(free, emails):
        users.append({
            "id": r["id"],
            "full_name": r.get("full_name"),
            "business_name": r.get("business_name"),
            "created_at": r.get("created_at"),
            "email": email,
            "published_sites": counts[r["id"]]["published"],
            "draft_sites": counts[r["id"]]["drafts"],
            "trial": pt.trial_summary(trials.get(r["id"])),
            # The follow-up is for someone who has made nothing at all.
            "follow_up_ok": (
                counts[r["id"]]["published"] == 0 and pt.follow_up_allowed(trials.get(r["id"]))
            ),
        })
    return {"since": since.isoformat(), "count": len(users), "users": users}


@router.get("/email-preview")
async def email_preview(
    has_draft: bool = False,
    name: str = "Aminah",
    kind: Literal["offer", "fixed"] = "offer",
    days: int = Query(pt.TRIAL_DAYS, ge=1, le=90, description="Free days, as on the offers to be emailed"),
    _admin: dict = Depends(require_admin),
):
    if kind == "fixed":
        # The follow-up prints each offer's own number of free days, so the
        # preview is shown with the number the chosen people will read.
        ends = datetime.now(timezone.utc) + timedelta(days=pt.OFFER_VALID_DAYS)
        subject, html, text = pt.build_fixed_email(name, has_draft, days, ends)
    else:
        subject, html, text = pt.build_trial_email(name, has_draft)
    return {"subject": subject, "html": html, "text": text}


class SendRequest(BaseModel):
    user_ids: List[str] = Field(..., min_length=1, max_length=MAX_PER_REQUEST)
    resend: bool = False
    #: "offer" is the first email. "fixed" is the follow-up for an unused offer.
    kind: Literal["offer", "fixed"] = "offer"


@router.post("/send")
async def send_trial_emails(body: SendRequest, admin: dict = Depends(require_admin)):
    admin_id = admin.get("sub") or admin.get("id")
    results = []
    async with httpx.AsyncClient(timeout=20.0) as client:
        profiles_resp = await client.get(
            f"{settings.SUPABASE_URL}/rest/v1/profiles",
            headers=_headers(),
            params={"id": f"in.({','.join(body.user_ids)})", "select": "id,full_name"},
        )
        names = {p["id"]: p.get("full_name") for p in (profiles_resp.json() if profiles_resp.status_code == 200 else [])}
        counts = await _site_counts(client, body.user_ids)

        for i, uid in enumerate(body.user_ids):
            res: Dict[str, Any] = {"user_id": uid}
            try:
                if await has_paid_publish_plan(uid):
                    res["result"] = "skipped_paid"
                    results.append(res)
                    continue
                row = await pt.grant_publish_trial(uid, admin_id)
                state = pt.trial_state(row)
                follow_up = body.kind == "fixed"
                if follow_up:
                    # Not to someone whose site is live or whose trial has
                    # run, and never twice in a row: the last email's date
                    # is the only record, and this send moves it to now.
                    if counts.get(uid, {}).get("published", 0) > 0:
                        res["result"] = "skipped_has_site"
                        results.append(res)
                        continue
                    if state in ("active", "ended"):
                        res["result"] = f"skipped_{state}"
                        results.append(res)
                        continue
                    if not pt.follow_up_allowed(row):
                        res["result"] = "skipped_recently_emailed"
                        results.append(res)
                        continue
                    row = await pt.renew_publish_trial_offer(uid) or row
                elif state in ("ended", "lapsed"):
                    res["result"] = f"skipped_{state}"
                    results.append(res)
                    continue
                elif row.get("emailed_at") and not body.resend:
                    res["result"] = "skipped_already_emailed"
                    results.append(res)
                    continue
                email = await _auth_email(client, uid)
                if not email:
                    await pt.mark_trial_emailed(uid, "no email address")
                    res["result"] = "no_email"
                    results.append(res)
                    continue
                if i:
                    await asyncio.sleep(SEND_GAP_SECONDS)
                has_draft = counts.get(uid, {}).get("drafts", 0) > 0
                if follow_up:
                    subject, html, text = pt.build_fixed_email(
                        names.get(uid), has_draft, row.get("trial_days"), pt._parse(row.get("offer_expires_at")),
                    )
                else:
                    subject, html, text = pt.build_trial_email(names.get(uid), has_draft)
                sent = await email_service._send_email(
                    to_email=email,
                    subject=subject,
                    html_content=html,
                    text_content=text,
                    reply_to=email_service.support_email,
                )
                if sent:
                    await pt.mark_trial_emailed(uid)
                    res["result"] = "sent"
                else:
                    await pt.mark_trial_emailed(uid, "send failed")
                    res["result"] = "send_failed"
            except Exception as e:
                logger.error(f"[publish_trial admin] {uid}: {e}")
                res["result"] = "error"
                res["error"] = str(e)[:200]
            results.append(res)

    logger.info(
        f"[publish_trial admin] {admin_id} sent batch at {datetime.now(timezone.utc).isoformat()}: "
        + ", ".join(f"{r['user_id'][:8]}={r['result']}" for r in results)
    )
    return {"results": results}
