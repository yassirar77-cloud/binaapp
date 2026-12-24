"""
"Laman anda sudah siap" — one email when a build finishes and the merchant
is no longer on the page.

A build takes minutes. The create page tells the merchant they may leave
and will be emailed; this module is what keeps that promise.

How "no longer on the page" is decided: the create page polls
``/api/generate/status/<job>`` every few seconds while it is open, and the
status endpoint records each poll here (``note_status_poll``). When the job
completes we wait a short while and then look: if the page asked for the
status after the job was done, it has shown the result and no email is
needed; if nobody asked, the merchant has left (closed the tab, locked the
phone, went to another app) and the email is sent.

Rules:
  * at most one email per job;
  * never for a visitor without an account (anonymous / demo builds);
  * never for a failed job — this is only called on success;
  * nothing here may fail the job: every path is wrapped and returns an
    outcome word instead of raising;
  * the log line carries the job id and the outcome only — never the
    address or the business name.

The poll record and the sent list live in process memory. The backend is
one uvicorn process, and a restart in the middle of the short wait simply
means that one email is not sent.

Switch off with SITE_READY_EMAIL_ENABLED=false (default: on).
"""
import asyncio
import os
import time
import uuid
from html import escape
from typing import Dict, Optional, Set, Tuple

import httpx
from loguru import logger

from app.core.config import settings

#: How long after completion we look for a poll. The page polls every 3
#: seconds, so an open page will have asked several times by then; a phone
#: that suspended the tab will not have.
GRACE_SECONDS = 45.0
_MAX_TRACKED_JOBS = 5_000
_ANONYMOUS_IDS = frozenset({"", "anonymous", "demo-user", "guest", "none"})

_last_poll: Dict[str, float] = {}
_handled: Set[str] = set()
_tasks: Set["asyncio.Task"] = set()


def _now() -> float:
    return time.monotonic()


def note_status_poll(job_id: str) -> None:
    """Record that the create page just asked for this job. Never raises."""
    try:
        if not job_id:
            return
        if len(_last_poll) >= _MAX_TRACKED_JOBS:
            # Oldest half out; a build is polled for minutes, not hours.
            for stale in sorted(_last_poll, key=_last_poll.get)[: _MAX_TRACKED_JOBS // 2]:
                _last_poll.pop(stale, None)
        _last_poll[str(job_id)] = _now()
    except Exception:
        pass


def polled_since(job_id: str, moment: float) -> bool:
    last = _last_poll.get(str(job_id))
    return last is not None and last >= moment


def reset_state() -> None:
    """For tests."""
    _last_poll.clear()
    _handled.clear()


def _enabled() -> bool:
    return os.getenv("SITE_READY_EMAIL_ENABLED", "true").strip().lower() not in ("false", "0", "no", "off")


def _is_account(user_id: Optional[str]) -> bool:
    value = str(user_id or "").strip()
    if value.lower() in _ANONYMOUS_IDS:
        return False
    try:
        uuid.UUID(value)
        return True
    except ValueError:
        return False


def _site_url() -> str:
    url = (settings.FRONTEND_URL or "").rstrip("/")
    return url if url.startswith("https://") else "https://www.binaapp.my"


def build_site_ready_email(business_name: Optional[str], language: str = "ms") -> Tuple[str, str, str]:
    """(subject, html, text). Bahasa Malaysia unless the site was built in English."""
    name = " ".join(str(business_name or "").split())[:80]
    link = f"{_site_url()}/my-projects"
    if (language or "ms").lower().startswith("en"):
        subject = f"Your website for {name} is ready" if name else "Your website is ready"
        heading = "Your website is ready"
        line = (f"The website for <b>{escape(name)}</b> has been built." if name
                else "Your website has been built.")
        line_text = f"The website for {name} has been built." if name else "Your website has been built."
        step = "Open My Projects to see the draft. Check it, change anything you like, then publish when you are happy."
        action = "See my website"
        closing, sign = "Any questions? Just reply to this email.", "Regards,<br>The BinaApp team"
        closing_text, hello = "Any questions? Just reply to this email.\n\nRegards,\nThe BinaApp team\n", "Hi,"
    else:
        subject = f"Laman web {name} sudah siap" if name else "Laman web anda sudah siap"
        heading = "Laman web anda sudah siap"
        line = (f"Laman web untuk <b>{escape(name)}</b> sudah siap dibina." if name
                else "Laman web anda sudah siap dibina.")
        line_text = f"Laman web untuk {name} sudah siap dibina." if name else "Laman web anda sudah siap dibina."
        step = "Buka Projek Saya untuk melihat draf. Semak, ubah apa yang perlu, kemudian terbitkan bila anda berpuas hati."
        action = "Lihat laman web saya"
        closing, sign = "Ada soalan? Balas sahaja emel ini.", "Salam,<br>Pasukan BinaApp"
        closing_text, hello = "Ada soalan? Balas sahaja emel ini.\n\nSalam,\nPasukan BinaApp\n", "Hai,"
    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif;color:#1f2937;line-height:1.6">
  <div style="max-width:560px;margin:0 auto;padding:24px 16px">
    <div style="background:#4f3dff;color:#fff;padding:20px 24px;border-radius:12px 12px 0 0">
      <div style="font-size:20px;font-weight:bold">{heading}</div>
    </div>
    <div style="background:#fff;padding:24px;border-radius:0 0 12px 12px">
      <p>{hello}</p>
      <p>{line}</p>
      <p>{step}</p>
      <p style="text-align:center;margin:28px 0">
        <a href="{link}" style="background:#16a34a;color:#fff;text-decoration:none;padding:14px 28px;border-radius:8px;font-weight:bold;display:inline-block">{action}</a>
      </p>
      <p>{closing}</p>
      <p>{sign}</p>
    </div>
  </div>
</body></html>"""
    text = f"{hello}\n\n{line_text}\n\n{step}\n{action}: {link}\n\n{closing_text}"
    return subject, html, text


async def _account_email(user_id: str) -> Optional[str]:
    """The address on the account, when the token that started the build did
    not carry one."""
    try:
        key = settings.SUPABASE_SERVICE_ROLE_KEY
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(
                f"{settings.SUPABASE_URL}/auth/v1/admin/users/{user_id}",
                headers={"apikey": key, "Authorization": f"Bearer {key}"},
            )
        if resp.status_code == 200:
            return (resp.json() or {}).get("email") or None
    except Exception as e:
        logger.warning(f"[site_ready] address lookup failed for job owner: {type(e).__name__}")
    return None


async def notify_site_ready(
    job_id: str,
    user_id: Optional[str],
    user_email: Optional[str] = None,
    business_name: Optional[str] = None,
    language: str = "ms",
    completed_at: Optional[float] = None,
    wait_seconds: float = GRACE_SECONDS,
) -> str:
    """Send the email if the merchant has left. Returns what happened:
    sent | watching | anonymous | duplicate | no_email | failed | disabled.
    Never raises."""
    short = str(job_id or "")[:8]
    try:
        if not job_id:
            return "failed"
        if not _enabled():
            return "disabled"
        if not _is_account(user_id):
            return "anonymous"
        if job_id in _handled:
            return "duplicate"
        _handled.add(job_id)
        if len(_handled) > _MAX_TRACKED_JOBS * 4:
            _handled.clear()
            _handled.add(job_id)

        done_at = _now() if completed_at is None else completed_at
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)
        if polled_since(job_id, done_at):
            logger.info(f"[site_ready] job {short}: page still open, no email")
            return "watching"

        address = (user_email or "").strip() or await _account_email(str(user_id))
        if not address or "@" not in address:
            logger.info(f"[site_ready] job {short}: no address on the account, no email")
            return "no_email"

        from app.services.email_service import email_service

        subject, html, text = build_site_ready_email(business_name, language)
        sent = await email_service._send_email(
            to_email=address, subject=subject, html_content=html, text_content=text,
            reply_to=email_service.support_email,
        )
        logger.info(f"[site_ready] job {short}: {'email sent' if sent else 'email not sent'}")
        return "sent" if sent else "failed"
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning(f"[site_ready] job {short}: skipped ({type(e).__name__})")
        return "failed"


def schedule_site_ready_email(
    job_id: str,
    user_id: Optional[str],
    user_email: Optional[str] = None,
    business_name: Optional[str] = None,
    language: str = "ms",
) -> bool:
    """The job runner's single call. Returns at once; the wait and the send
    happen in their own task so the job is finished when it says it is.
    Never raises."""
    try:
        if not job_id or not _enabled() or not _is_account(user_id) or job_id in _handled:
            return False
        task = asyncio.get_running_loop().create_task(notify_site_ready(
            job_id=job_id, user_id=user_id, user_email=user_email, business_name=business_name,
            language=language, completed_at=_now(),
        ))
        # The loop keeps only a weak reference to a task.
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        return True
    except Exception as e:
        logger.warning(f"[site_ready] job {str(job_id or '')[:8]}: not scheduled ({type(e).__name__})")
        return False
