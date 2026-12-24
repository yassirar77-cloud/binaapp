"""
Email Polling Service for BinaApp
Polls IMAP inbox (Zoho Mail) for new support emails and processes them with AI

NO EMAIL IS LOST. "Unread and not starred" in the inbox means "nobody has
dealt with this yet", and only this service or a person changes that:

  answered by the AI ............ marked read
  escalated to the admin ........ left unread and starred
  needs a person (no reply could
  be sent, empty body, failed
  three times) .................. left unread and starred, operator alerted
  failed this time .............. left unread, tried again next poll

Emails are fetched WITHOUT marking them read (the IMAP default marks every
fetched message read, so a timeout, a restart or an AI error after the
fetch used to leave a customer's email read and unanswered). A message is
marked only after it has been dealt with. If that last step fails the
message is fetched again, recognised, and only the mark is retried, so a
customer is not answered twice (see _handled; it is in memory, so a restart
between the reply and the mark can still repeat one reply).
"""
import asyncio
import hashlib
import time
from datetime import datetime
from typing import Optional, Dict, Any, List
from loguru import logger

try:
    from imap_tools import MailBox, MailMessage, AND, OR  # noqa: F401  (availability guard / re-export)
    IMAP_TOOLS_AVAILABLE = True
except ImportError:
    IMAP_TOOLS_AVAILABLE = False
    logger.warning("imap-tools package not installed. Email polling will be disabled.")

try:
    import html2text
    HTML2TEXT_AVAILABLE = True
except ImportError:
    HTML2TEXT_AVAILABLE = False
    logger.warning("html2text package not installed. HTML emails will use basic parsing.")

from app.core.config import settings
from app.core.pii import mask_email
from app.services.ai_email_support import ai_email_support

# Timeout for IMAP operations (seconds)
IMAP_TIMEOUT = 30
#: Connection attempts per IMAP step (fetch, mark), with 2s then 4s between.
IMAP_CONNECT_ATTEMPTS = 3
#: A poll stops starting new emails after this long, so the marking step
#: still runs inside the scheduler's 180s limit. The rest stay unread and
#: are picked up by the next poll.
POLL_SOFT_BUDGET_SECONDS = 110
#: Failed attempts on one email before it is handed to a person.
MAX_EMAIL_ATTEMPTS = 3

# What to do with a message in the inbox once it has been dealt with.
MARK_READ = "read"                # answered, or deliberately skipped
MARK_ESCALATED = "escalated"      # admin notified: stays unread, starred
MARK_NEEDS_HUMAN = "needs_human"  # nobody answered: stays unread, starred

#: Quiet polls between heartbeat lines. At the two-minute poll interval, 30
#: is roughly hourly: often enough to prove the poller is alive, rare enough
#: that a real warning is not buried under it.
QUIET_POLL_HEARTBEAT_EVERY = 30
# Maximum time for a single poll cycle (seconds)
POLL_TIMEOUT = 180


class EmailPollingService:
    """Service for polling IMAP inbox and processing emails with AI"""

    # Custom IMAP flags for tracking processed emails
    FLAG_PROCESSED_BY_AI = "PROCESSED_BY_AI"
    FLAG_ESCALATED = "ESCALATED"
    FLAG_NEEDS_HUMAN = "NEEDS_HUMAN"
    #: The standard "starred" flag. Unlike the custom keywords above every
    #: IMAP server stores it, so it is what keeps an email that is waiting
    #: for a person out of the next poll, also after a restart.
    FLAG_STARRED = "\\Flagged"

    def __init__(self):
        """Initialize the Email Polling Service"""
        self.enabled = settings.EMAIL_POLLING_ENABLED
        self.polling_interval = settings.EMAIL_POLLING_INTERVAL_SECONDS
        self.imap_server = settings.IMAP_SERVER
        self.imap_port = settings.IMAP_PORT
        self.email = settings.SUPPORT_EMAIL
        self.password = settings.SUPPORT_EMAIL_PASSWORD

        # Polling state
        self.is_running = False
        self.last_poll_time: Optional[datetime] = None
        self.last_poll_status: str = "never_run"
        self.last_error: Optional[str] = None
        self.imap_connection_status: str = "disconnected"
        self.emails_processed_today: int = 0
        self.errors_today: List[Dict[str, Any]] = []
        #: email hash -> the mark it must get. Remembers what has been dealt
        #: with until the inbox shows it, so a failed marking step is retried
        #: without answering the customer again.
        self._handled: Dict[str, str] = {}
        #: email hash -> failed attempts so far.
        self._attempts: Dict[str, int] = {}
        self._last_reset_date: Optional[datetime] = None

        # Rate limiting
        self._last_email_sent_time: Optional[datetime] = None
        self._min_email_interval_seconds: int = 5  # Minimum 5 seconds between sends

        #: Consecutive polls that found nothing. Drives the hourly heartbeat
        #: so an idle poller is still visibly alive without narrating it.
        self._quiet_polls = 0
        self._last_logged_status: Optional[str] = None

        logger.info("=" * 60)
        logger.info("EMAIL POLLING SERVICE INITIALIZATION")
        logger.info("=" * 60)
        logger.info(f"Enabled: {self.enabled}")
        logger.info(f"IMAP Server: {self.imap_server}:{self.imap_port}")
        logger.info(f"Email Account: {self.email}")
        logger.info(f"Polling Interval: {self.polling_interval} seconds")
        logger.info(f"Password configured: {'Yes' if self.password else 'NO - MISSING!'}")
        logger.info("=" * 60)

    def is_available(self) -> bool:
        """Check if email polling is available and properly configured"""
        if not IMAP_TOOLS_AVAILABLE:
            return False
        if not self.enabled:
            return False
        if not self.email or not self.password:
            return False
        if not self.imap_server or not self.imap_port:
            return False
        return True

    def _reset_daily_stats(self):
        """Reset daily statistics at midnight"""
        now = datetime.utcnow()
        if self._last_reset_date is None or self._last_reset_date.date() != now.date():
            self.emails_processed_today = 0
            self.errors_today = []
            self._last_reset_date = now
            logger.info("Daily email polling statistics reset")

    def _generate_email_hash(self, msg: Any) -> str:
        """Generate a unique hash for an email to prevent duplicate processing"""
        # Use message ID, subject, sender, and date to create a unique identifier
        unique_str = f"{msg.uid}:{msg.subject}:{msg.from_}:{msg.date}"
        return hashlib.md5(unique_str.encode()).hexdigest()

    def _extract_plain_text(self, msg: Any) -> str:
        """Extract plain text content from email message"""
        # Try to get plain text first
        if msg.text:
            return msg.text.strip()

        # Fall back to HTML parsing
        if msg.html:
            if HTML2TEXT_AVAILABLE:
                h = html2text.HTML2Text()
                h.ignore_links = False
                h.ignore_images = True
                h.body_width = 0  # Don't wrap text
                return h.handle(msg.html).strip()
            else:
                # Basic HTML stripping
                import re
                text = re.sub(r'<script[^>]*>.*?</script>', '', msg.html, flags=re.DOTALL | re.IGNORECASE)
                text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL | re.IGNORECASE)
                text = re.sub(r'<[^>]+>', ' ', text)
                text = re.sub(r'\s+', ' ', text)
                return text.strip()

        return ""

    def _extract_sender_name(self, from_address: str) -> tuple[str, str]:
        """Extract name and email from sender address"""
        # Format can be: "Name <email@domain.com>" or just "email@domain.com"
        import re
        match = re.match(r'^"?([^"<]+)"?\s*<([^>]+)>$', from_address)
        if match:
            name = match.group(1).strip().strip('"')
            email = match.group(2).strip()
            return name, email
        else:
            # Just an email address
            email = from_address.strip()
            name = email.split('@')[0]
            return name, email

    async def _rate_limit_check(self):
        """Ensure we don't send emails too quickly"""
        if self._last_email_sent_time:
            elapsed = (datetime.utcnow() - self._last_email_sent_time).total_seconds()
            if elapsed < self._min_email_interval_seconds:
                wait_time = self._min_email_interval_seconds - elapsed
                logger.debug(f"Rate limiting: waiting {wait_time:.1f} seconds before next email")
                await asyncio.sleep(wait_time)
        self._last_email_sent_time = datetime.utcnow()

    def _connect(self) -> Any:
        """Open the inbox, reconnecting up to IMAP_CONNECT_ATTEMPTS times.

        Zoho drops or refuses a connection now and then ("The read operation
        timed out", "socket error: EOF", "Connection refused"). One dropped
        handshake must not cost a whole poll.
        """
        last_error: Optional[Exception] = None
        for attempt in range(IMAP_CONNECT_ATTEMPTS):
            mailbox = None
            try:
                logger.debug(f"[IMAP] Connection attempt {attempt + 1}/{IMAP_CONNECT_ATTEMPTS}")
                mailbox = MailBox(self.imap_server, self.imap_port, timeout=IMAP_TIMEOUT)
                mailbox.login(self.email, self.password)
                mailbox.folder.set("INBOX")
                self.imap_connection_status = "connected"
                return mailbox
            except Exception as conn_error:
                last_error = conn_error
                self.imap_connection_status = "failed"
                logger.warning(f"[IMAP] Connection attempt {attempt + 1}/{IMAP_CONNECT_ATTEMPTS} failed: {conn_error}")
                if mailbox:
                    try:
                        mailbox.logout()
                    except Exception:
                        pass
                if attempt < IMAP_CONNECT_ATTEMPTS - 1:
                    time.sleep(2 ** (attempt + 1))
        raise last_error

    def _fetch_unseen_emails_sync(self) -> List[Dict[str, Any]]:
        """
        Synchronous IMAP fetch - runs in thread pool to avoid blocking event loop.
        Connects to IMAP, fetches unseen emails, extracts data, and disconnects.

        Nothing is marked read here (mark_seen=False): an email becomes read
        only after it has been dealt with, in _mark_emails_in_imap_sync.

        Returns:
            List of dicts with extracted email data
        """
        fetched = []
        mailbox = None
        try:
            logger.debug(f"[IMAP] Connecting to {self.imap_server}:{self.imap_port} (timeout={IMAP_TIMEOUT}s)")
            self.imap_connection_status = "connecting"
            mailbox = self._connect()

            logger.debug("[IMAP] Fetching unread emails (limit: 20)...")
            # Starred emails are waiting for a person (escalated, or the AI
            # could not answer): they stay unread but are not picked up again.
            messages = list(mailbox.fetch(AND(seen=False, flagged=False), limit=20, reverse=True, mark_seen=False))
            logger.debug(f"[IMAP] Found {len(messages)} unread emails")

            for msg in messages:
                if self.FLAG_STARRED in (getattr(msg, "flags", None) or ()):
                    continue
                # Extract all data from IMAP message while connection is open
                email_hash = self._generate_email_hash(msg)
                sender_name, sender_email = self._extract_sender_name(msg.from_)
                body_text = self._extract_plain_text(msg)
                html_body = msg.html if msg.html else None

                fetched.append({
                    "uid": msg.uid,
                    "subject": msg.subject or "(No Subject)",
                    "from": msg.from_,
                    "sender_name": sender_name,
                    "sender_email": sender_email,
                    "body_text": body_text,
                    "html_body": html_body,
                    "email_hash": email_hash,
                    "date": str(msg.date) if msg.date else None,
                })

        finally:
            if mailbox:
                try:
                    mailbox.logout()
                    self.imap_connection_status = "disconnected"
                except Exception as e:
                    logger.warning(f"[IMAP] Error closing fetch connection: {e}")

        return fetched

    def _mark_emails_in_imap_sync(self, uid_actions: List[Dict[str, Any]]) -> List[str]:
        """
        Synchronous IMAP flag update - runs in thread pool.
        Reconnects to IMAP and marks the emails that have been dealt with.

        Returns the UIDs that were marked. One that could not be marked stays
        unread and is marked on a later poll (it is not answered again).
        """
        marked: List[str] = []
        if not uid_actions:
            return marked

        mailbox = None
        try:
            mailbox = self._connect()

            for action in uid_actions:
                uid = action["uid"]
                mark = action.get("mark") or (MARK_ESCALATED if action.get("escalated") else MARK_READ)
                try:
                    if mark == MARK_READ:
                        mailbox.flag(uid, ['\\Seen'], True)
                        keyword = self.FLAG_PROCESSED_BY_AI
                    else:
                        # Left unread for a person; the star keeps it out of
                        # the next poll.
                        mailbox.flag(uid, [self.FLAG_STARRED], True)
                        keyword = self.FLAG_ESCALATED if mark == MARK_ESCALATED else self.FLAG_NEEDS_HUMAN
                    marked.append(uid)
                    try:
                        mailbox.flag(uid, [keyword], True)  # a label only; not every server keeps it
                    except Exception:
                        pass
                except Exception as flag_err:
                    logger.warning(f"[IMAP] Could not mark UID {uid} (will retry next poll): {flag_err}")

        except Exception as e:
            logger.warning(f"[IMAP] Failed to mark {len(uid_actions) - len(marked)} emails (will retry next poll): {e}")
        finally:
            if mailbox:
                try:
                    mailbox.logout()
                except Exception:
                    pass
        return marked

    def _needs_human(self, email_data: Dict[str, Any], why: str) -> None:
        """Tell the operator about an email nobody has answered. The email
        itself stays unread and starred in the support inbox."""
        from app.services import ops_alerts

        uid = email_data["uid"]
        logger.warning(f"[EMAIL] UID {uid} needs a person: {why}")
        ops_alerts.alert(
            "support_email_stuck",
            reason=f"Support email UID {uid} was not answered: {why}",
            details={
                "From": mask_email(email_data.get("sender_email")),
                "Received": email_data.get("date"),
                "Where": f"Unread and starred in the {self.email} inbox",
            },
        )

    def _remember_handled(self, email_hash: str, mark: str) -> None:
        self._handled[email_hash] = mark
        self._attempts.pop(email_hash, None)
        if len(self._handled) > 1000:
            self._handled = dict(list(self._handled.items())[-500:])

    async def process_email_data(self, email_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process a single email from extracted data (async-safe, no IMAP calls).

        Args:
            email_data: Dict with extracted email fields from _fetch_unseen_emails_sync

        Returns:
            Dict with processing results
        """
        result = {
            "success": False,
            "uid": email_data["uid"],
            "subject": email_data["subject"],
            "from": email_data["from"],
            "processed": False,
            "escalated": False,
            #: MARK_READ / MARK_ESCALATED / MARK_NEEDS_HUMAN once the email
            #: has been dealt with; None = leave it unread and try again.
            "mark": None,
            "error": None
        }
        uid = email_data["uid"]
        email_hash = email_data["email_hash"]

        def needs_human(why: str) -> Dict[str, Any]:
            self._needs_human(email_data, why)
            self._remember_handled(email_hash, MARK_NEEDS_HUMAN)
            result["mark"] = MARK_NEEDS_HUMAN
            result["error"] = why
            return result

        try:
            if email_hash in self._handled:
                # Dealt with on an earlier poll but the inbox could not be
                # marked then: mark it now, do not answer again.
                logger.info(f"Skipping already processed email UID {uid} (marking it now)")
                result["success"] = True
                result["processed"] = True
                result["mark"] = self._handled[email_hash]
                return result

            sender_name = email_data["sender_name"]
            sender_email = email_data["sender_email"]

            # Skip self-emails to prevent loops
            if sender_email.lower() == self.email.lower():
                logger.debug(f"Skipping email from self: UID {uid}")
                result["success"] = True
                result["mark"] = MARK_READ
                return result

            # Skip noreply addresses
            if "noreply" in sender_email.lower() or "no-reply" in sender_email.lower():
                logger.debug(f"Skipping noreply email: UID {uid}")
                result["success"] = True
                result["mark"] = MARK_READ
                return result

            body_text = email_data["body_text"]
            html_body = email_data["html_body"]

            if not body_text and not html_body:
                # e.g. a photo or a PDF with no text. The AI cannot read it,
                # a person can.
                return needs_human("the email has no text (attachment only?)")

            logger.info(f"Processing email UID {uid} from {mask_email(sender_email)}")

            # Apply rate limiting
            await self._rate_limit_check()

            # Process with AI email support (fully async)
            ai_result = await ai_email_support.process_incoming_email(
                sender_email=sender_email,
                sender_name=sender_name,
                subject=email_data["subject"],
                body=body_text,
                html_body=html_body
            )

            result["thread_id"] = ai_result.get("thread_id")
            result["ai_response_sent"] = bool(ai_result.get("ai_response_sent", False))
            result["escalated"] = bool(ai_result.get("escalated", False))
            replied, escalated = result["ai_response_sent"], result["escalated"]

            if not ai_result.get("success") and not replied and not escalated:
                # Nothing went out to the customer or the admin: leave the
                # email unread and try again on the next poll.
                raise RuntimeError(ai_result.get("error") or "the email could not be processed")

            result["success"] = True
            result["processed"] = True
            self.emails_processed_today += 1

            if not ai_result.get("success"):
                # Failed part-way, after the reply or the escalation started.
                # Not retried (the customer must not be answered twice).
                return needs_human(
                    f"processing failed part-way ({'a reply was sent' if replied else 'no reply was sent'}): "
                    f"{str(ai_result.get('error') or 'unknown error')[:200]}"
                )
            if not replied and not escalated:
                # The AI was unavailable, unsure, or the reply could not be
                # sent. This used to be marked read and forgotten.
                return needs_human("no reply was sent and it was not escalated")

            result["mark"] = MARK_ESCALATED if escalated else MARK_READ
            self._remember_handled(email_hash, result["mark"])

            logger.info(
                f"Email processed successfully: UID {uid} | "
                f"AI Response: {replied} | "
                f"Escalated: {escalated}"
            )

        except Exception as e:
            attempts = self._attempts.get(email_hash, 0) + 1
            self._attempts[email_hash] = attempts
            if len(self._attempts) > 1000:
                self._attempts = dict(list(self._attempts.items())[-500:])
            logger.error(f"Error processing email {uid} (attempt {attempts}/{MAX_EMAIL_ATTEMPTS}): {e}")
            result["error"] = str(e)
            self.errors_today.append({
                "time": datetime.utcnow().isoformat(),
                "uid": uid,
                "error": str(e)
            })
            if len(self.errors_today) > 50:
                self.errors_today = self.errors_today[-50:]
            if attempts >= MAX_EMAIL_ATTEMPTS:
                return needs_human(f"failed {attempts} times: {str(e)[:200]}")

        return result

    async def poll_inbox(self) -> Dict[str, Any]:
        """
        Poll the IMAP inbox for new unread emails and process them.
        IMAP operations run in a thread pool to avoid blocking the event loop.

        Returns:
            Dict with polling results
        """
        poll_result = {
            "success": False,
            "started_at": datetime.utcnow().isoformat(),
            "completed_at": None,
            "emails_found": 0,
            "emails_processed": 0,
            "emails_escalated": 0,
            "emails_left_unread": 0,   # will be tried again on the next poll
            "emails_need_human": 0,    # unread and starred, operator alerted
            "errors": []
        }
        poll_started = time.monotonic()

        if not self.is_available():
            poll_result["error"] = "Email polling service not available"
            logger.warning("Email polling attempted but service not available")
            return poll_result

        self._reset_daily_stats()
        self.last_poll_time = datetime.utcnow()
        self.last_poll_status = "in_progress"
        self.last_error = None

        logger.debug("[EMAIL] Poll starting at %s", self.last_poll_time.isoformat())

        try:
            # Step 1: Fetch emails via thread pool (non-blocking)
            logger.debug("[POLL] Fetching emails from IMAP (in thread pool)...")
            fetched_emails = await asyncio.to_thread(self._fetch_unseen_emails_sync)
            poll_result["emails_found"] = len(fetched_emails)

            if not fetched_emails:
                logger.debug("[EMAIL] No unread emails to process")
            else:
                logger.info(f"[EMAIL] Found {len(fetched_emails)} emails, starting processing...")

            # Step 2: Process each email asynchronously (AI + DB, no IMAP blocking)
            uid_actions = []
            for idx, email_data in enumerate(fetched_emails, 1):
                if time.monotonic() - poll_started > POLL_SOFT_BUDGET_SECONDS:
                    left = len(fetched_emails) - idx + 1
                    poll_result["emails_left_unread"] += left
                    logger.warning(f"[EMAIL] Poll is taking long: {left} emails left unread for the next poll")
                    break
                logger.info(f"[EMAIL {idx}/{len(fetched_emails)}] Processing UID {email_data['uid']} | From: {mask_email(email_data['sender_email'])}")
                try:
                    email_result = await self.process_email_data(email_data)
                    mark = email_result.get("mark")
                    if mark:
                        uid_actions.append({"uid": email_data["uid"], "mark": mark, "email_hash": email_data["email_hash"]})
                    else:
                        poll_result["emails_left_unread"] += 1
                    if mark == MARK_NEEDS_HUMAN:
                        poll_result["emails_need_human"] += 1
                    if email_result.get("processed"):
                        poll_result["emails_processed"] += 1
                    if email_result.get("escalated"):
                        poll_result["emails_escalated"] += 1
                    if email_result.get("error"):
                        poll_result["errors"].append({
                            "uid": email_data["uid"],
                            "error": email_result["error"]
                        })
                except Exception as email_error:
                    poll_result["emails_left_unread"] += 1
                    logger.error(f"Failed to process email {email_data['uid']}: {email_error}")
                    poll_result["errors"].append({
                        "uid": email_data["uid"],
                        "error": str(email_error)
                    })

            # Step 3: Mark the emails that were dealt with (thread pool, non-blocking)
            if uid_actions:
                logger.info(f"[IMAP] Marking {len(uid_actions)} emails as processed...")
                marked: List[str] = []
                try:
                    marked = await asyncio.to_thread(self._mark_emails_in_imap_sync, uid_actions) or []
                except Exception as flag_err:
                    logger.warning(f"[IMAP] Marking failed (will retry next poll): {flag_err}")
                for action in uid_actions:
                    if action["uid"] in marked:
                        # The inbox now shows it; nothing left to remember.
                        self._handled.pop(action["email_hash"], None)

            poll_result["success"] = True
            self.last_poll_status = "success"
            logger.debug("[EMAIL] Polling completed successfully")

        except Exception as e:
            logger.error("=" * 60)
            logger.error("EMAIL POLLING - ERROR OCCURRED")
            logger.error("=" * 60)
            logger.error(f"Error polling inbox: {e}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")
            poll_result["error"] = str(e)
            self.last_poll_status = "error"
            self.last_error = str(e)
            self.imap_connection_status = "error"
            self.errors_today.append({
                "time": datetime.utcnow().isoformat(),
                "error": f"Polling error: {str(e)}"
            })

        poll_result["completed_at"] = datetime.utcnow().isoformat()

        # A poll that found nothing, every two minutes, was nineteen lines of
        # banner around the word "0". At that rate the log is 13,000 lines a
        # day of nothing, and a real warning in the middle of it is invisible
        # — which is the only reason any of this matters.
        #
        # So: a quiet poll says nothing (DEBUG), except once an hour so the
        # poller can still be seen to be alive, and on the poll where the
        # state CHANGES — idle to busy, working to failing and back. A poll
        # that found, processed, escalated or failed anything is always loud.
        quiet = (
            poll_result["emails_found"] == 0
            and not poll_result["errors"]
            and self.last_poll_status == "success"
        )
        changed = self.last_poll_status != self._last_logged_status
        self._quiet_polls = (self._quiet_polls + 1) if quiet else 0
        heartbeat = quiet and self._quiet_polls >= QUIET_POLL_HEARTBEAT_EVERY

        if not quiet or changed or heartbeat:
            summary = (
                f"[EMAIL] poll {self.last_poll_status}: "
                f"found={poll_result['emails_found']} "
                f"processed={poll_result['emails_processed']} "
                f"escalated={poll_result['emails_escalated']} "
                f"left_unread={poll_result['emails_left_unread']} "
                f"need_human={poll_result['emails_need_human']} "
                f"errors={len(poll_result['errors'])} "
                f"today={self.emails_processed_today}"
            )
            if poll_result["errors"] or self.last_poll_status != "success":
                logger.warning(summary)
            else:
                logger.info(summary + (" (hourly heartbeat)" if heartbeat else ""))
            if heartbeat:
                self._quiet_polls = 0
        else:
            logger.debug(
                f"[EMAIL] poll idle (0 unread, {self._quiet_polls} quiet in a row)"
            )
        self._last_logged_status = self.last_poll_status

        return poll_result

    def get_status(self) -> Dict[str, Any]:
        """Get current status of the email polling service"""
        return {
            "is_available": self.is_available(),
            "is_running": self.is_running,
            "enabled": self.enabled,
            "last_poll_time": self.last_poll_time.isoformat() if self.last_poll_time else None,
            "last_poll_status": self.last_poll_status,
            "last_error": self.last_error,
            "imap_connection_status": self.imap_connection_status,
            "emails_processed_today": self.emails_processed_today,
            "errors_today_count": len(self.errors_today),
            "recent_errors": self.errors_today[-5:] if self.errors_today else [],
            "polling_interval_seconds": self.polling_interval,
            "imap_server": self.imap_server,
            "imap_port": self.imap_port,
            "email_account": self.email
        }

    def _test_connection_sync(self) -> Dict[str, Any]:
        """Synchronous IMAP connection test - runs in thread pool."""
        result = {
            "success": False,
            "message": "",
            "server": self.imap_server,
            "port": self.imap_port,
            "email": self.email
        }

        mailbox = None
        try:
            mailbox = MailBox(self.imap_server, self.imap_port, timeout=IMAP_TIMEOUT)
            mailbox.login(self.email, self.password)

            folder_status = mailbox.folder.status("INBOX")
            result["inbox_messages"] = folder_status.get("MESSAGES", 0)
            result["inbox_unseen"] = folder_status.get("UNSEEN", 0)

            result["success"] = True
            result["message"] = "Connection successful"

        except Exception as e:
            result["message"] = f"Connection failed: {str(e)}"

        finally:
            if mailbox:
                try:
                    mailbox.logout()
                except Exception:
                    pass

        return result

    async def test_connection(self) -> Dict[str, Any]:
        """Test IMAP connection without processing emails (non-blocking)."""
        if not IMAP_TOOLS_AVAILABLE:
            return {"success": False, "message": "imap-tools package not installed",
                    "server": self.imap_server, "port": self.imap_port, "email": self.email}

        if not self.email or not self.password:
            return {"success": False, "message": "Email credentials not configured",
                    "server": self.imap_server, "port": self.imap_port, "email": self.email}

        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._test_connection_sync),
                timeout=IMAP_TIMEOUT + 10
            )
        except asyncio.TimeoutError:
            return {"success": False, "message": f"Connection timed out after {IMAP_TIMEOUT + 10}s",
                    "server": self.imap_server, "port": self.imap_port, "email": self.email}


# Create singleton instance
email_polling_service = EmailPollingService()
