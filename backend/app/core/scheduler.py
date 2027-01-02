"""
Background Task Scheduler for BinaApp
Uses APScheduler to run periodic tasks like email polling
"""
import asyncio
import os
import random
import time
from datetime import datetime
from typing import Optional, Dict, Any
from loguru import logger

try:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.interval import IntervalTrigger
    from apscheduler.jobstores.memory import MemoryJobStore
    from apscheduler.executors.asyncio import AsyncIOExecutor
    APSCHEDULER_AVAILABLE = True
except ImportError:
    APSCHEDULER_AVAILABLE = False
    logger.warning("apscheduler package not installed. Background scheduling will be disabled.")

from app.core.config import settings

# Maximum time (seconds) a single poll cycle is allowed to run before being cancelled
POLL_TIMEOUT_SECONDS = 180

#: Longest wait between two attempts while the support inbox is unreachable.
POLL_BACKOFF_CAP_SECONDS = 900
#: While the inbox stays down the operator is reminded this often.
INBOX_ALERT_REPEAT_SECONDS = 6 * 3600


def inbox_alert_after_failures() -> int:
    """Failed polls in a row before the operator is alerted. With the
    backoff below, the default of 4 is about a quarter of an hour."""
    try:
        return max(1, int(os.getenv("SUPPORT_INBOX_ALERT_AFTER_FAILURES", "4")))
    except ValueError:
        return 4


def poll_backoff_seconds(consecutive_failures: int, interval_seconds: float, jitter: Optional[float] = None) -> float:
    """How long to leave the mail server alone after a run of failed polls.

    One failure is usually a dropped connection, so the next scheduled poll
    goes ahead (0). From the second failure the wait doubles each time
    (2x, 4x, 8x the poll interval) up to POLL_BACKOFF_CAP_SECONDS, with
    +/-10% jitter so retries do not land on a fixed beat.
    """
    if consecutive_failures <= 1:
        return 0.0
    wait = min(interval_seconds * (2 ** (consecutive_failures - 1)), POLL_BACKOFF_CAP_SECONDS)
    return wait * (jitter if jitter is not None else random.uniform(0.9, 1.1))


class EmailPollingScheduler:
    """Scheduler for email polling background tasks"""

    JOB_ID = "email_polling_job"

    def __init__(self):
        """Initialize the scheduler"""
        self.scheduler: Optional[Any] = None
        self._is_running = False
        self._started_at: Optional[datetime] = None
        self._last_job_run: Optional[datetime] = None
        self._job_run_count = 0
        self._consecutive_failures = 0
        #: time.monotonic() before which scheduled polls are skipped (backoff).
        self._backoff_until = 0.0
        self._outage_started: Optional[float] = None
        self._outage_alerted_at: Optional[float] = None

        self._create_scheduler()

    def _poll_succeeded(self) -> None:
        """The inbox was read: end the backoff and, if the operator was told
        it was down, tell them it is back."""
        if self._outage_alerted_at is not None:
            from app.services import ops_alerts
            minutes = max(1, round((time.monotonic() - (self._outage_started or time.monotonic())) / 60))
            ops_alerts.alert(
                "support_inbox_recovered",
                reason=(f"The support inbox is readable again after {self._consecutive_failures} failed polls "
                        f"(about {minutes} minutes). Emails that arrived meanwhile stayed unread and are being answered now."),
            )
        self._consecutive_failures = 0
        self._backoff_until = 0.0
        self._outage_started = None
        self._outage_alerted_at = None

    def _poll_failed(self, error: str) -> None:
        """Count the failure, back off, and alert once it keeps failing."""
        now = time.monotonic()
        self._consecutive_failures += 1
        if self._outage_started is None:
            self._outage_started = now
        wait = poll_backoff_seconds(self._consecutive_failures, settings.EMAIL_POLLING_INTERVAL_SECONDS)
        self._backoff_until = now + wait
        if wait:
            logger.warning(f"Support inbox: {self._consecutive_failures} failed polls in a row, next attempt in about {wait:.0f}s")

        if self._consecutive_failures < inbox_alert_after_failures():
            return
        if self._outage_alerted_at is not None and now - self._outage_alerted_at < INBOX_ALERT_REPEAT_SECONDS:
            return
        from app.services import ops_alerts
        minutes = max(1, round((now - self._outage_started) / 60))
        self._outage_alerted_at = now
        ops_alerts.alert(
            "support_inbox_down",
            reason=(f"{self._consecutive_failures} polls in a row failed over about {minutes} minutes. "
                    f"Customer emails are not being answered. Last error: {str(error)[:200]}"),
            details={
                "What to do": "Check the mailbox login and the mail provider's status. Emails stay unread "
                              "in the inbox and are answered automatically when the connection returns.",
                "Next attempt": f"in about {max(wait, settings.EMAIL_POLLING_INTERVAL_SECONDS) / 60:.0f} minutes",
            },
        )

    def _create_scheduler(self):
        """Create a fresh APScheduler instance (needed after shutdown)"""
        if not APSCHEDULER_AVAILABLE:
            logger.warning("APScheduler not available - scheduling disabled")
            return

        try:
            jobstores = {
                'default': MemoryJobStore()
            }
            executors = {
                'default': AsyncIOExecutor()
            }
            job_defaults = {
                'coalesce': True,  # Combine multiple pending executions into one
                'max_instances': 1,  # Only one instance of each job at a time
                'misfire_grace_time': 120  # Allow 120 seconds grace time for missed jobs
            }

            self.scheduler = AsyncIOScheduler(
                jobstores=jobstores,
                executors=executors,
                job_defaults=job_defaults,
                timezone='UTC'
            )
            logger.info("APScheduler initialized successfully")
        except Exception as e:
            logger.error(f"Failed to create APScheduler: {e}")
            self.scheduler = None

    def is_available(self) -> bool:
        """Check if scheduler is available"""
        return APSCHEDULER_AVAILABLE and self.scheduler is not None

    @property
    def is_running(self) -> bool:
        """Check if scheduler is currently running"""
        return self._is_running and self.scheduler is not None and self.scheduler.running

    async def _poll_job(self):
        """The actual polling job that runs periodically.
        Wraps poll_inbox in a timeout to prevent hanging forever."""
        from app.services.email_polling_service import email_polling_service

        remaining = self._backoff_until - time.monotonic()
        if remaining > 0:
            logger.debug(f"Email polling skipped: backing off for another {remaining:.0f}s")
            return

        self._last_job_run = datetime.utcnow()
        self._job_run_count += 1

        logger.info(f"Email polling job #{self._job_run_count} starting...")

        try:
            email_polling_service.is_running = True

            # Wrap the poll in a timeout so a hanging IMAP/AI call can't block forever
            result = await asyncio.wait_for(
                email_polling_service.poll_inbox(),
                timeout=POLL_TIMEOUT_SECONDS
            )

            if result.get("success"):
                self._poll_succeeded()
                logger.info(
                    f"Polling job #{self._job_run_count} completed: "
                    f"{result.get('emails_processed', 0)} emails processed"
                )
            else:
                self._poll_failed(str(result.get("error")))
                logger.error(
                    f"Polling job #{self._job_run_count} failed: {result.get('error')} "
                    f"(consecutive failures: {self._consecutive_failures})"
                )

        except asyncio.TimeoutError:
            self._poll_failed(f"the poll did not finish within {POLL_TIMEOUT_SECONDS}s")
            logger.error(
                f"Polling job #{self._job_run_count} TIMED OUT after {POLL_TIMEOUT_SECONDS}s "
                f"(consecutive failures: {self._consecutive_failures})"
            )
        except Exception as e:
            self._poll_failed(str(e))
            logger.error(
                f"Error in polling job #{self._job_run_count}: {e} "
                f"(consecutive failures: {self._consecutive_failures})"
            )
        finally:
            from app.services.email_polling_service import email_polling_service
            email_polling_service.is_running = False

    def start(self) -> bool:
        """Start the email polling scheduler"""
        if not APSCHEDULER_AVAILABLE:
            logger.error("Cannot start scheduler - APScheduler not available")
            return False

        if self.is_running:
            logger.warning("Scheduler is already running")
            return True

        # Recreate the scheduler if it was shut down previously
        if self.scheduler is None or not self.scheduler.running:
            try:
                if self.scheduler and hasattr(self.scheduler, 'state'):
                    # Scheduler exists but stopped - need fresh instance
                    self._create_scheduler()
            except Exception:
                self._create_scheduler()

        if not self.is_available():
            logger.error("Cannot start scheduler - scheduler creation failed")
            return False

        try:
            interval_seconds = settings.EMAIL_POLLING_INTERVAL_SECONDS

            self.scheduler.add_job(
                self._poll_job,
                trigger=IntervalTrigger(seconds=interval_seconds),
                id=self.JOB_ID,
                name="Email Polling Job",
                replace_existing=True
            )

            self.scheduler.start()
            self._is_running = True
            self._started_at = datetime.utcnow()
            self._consecutive_failures = 0
            self._backoff_until = 0.0

            logger.info(f"Email polling scheduler started (interval: {interval_seconds}s)")
            return True

        except Exception as e:
            logger.error(f"Failed to start scheduler: {e}")
            # If start failed, recreate for next attempt
            self._create_scheduler()
            return False

    def stop(self) -> bool:
        """Stop the email polling scheduler"""
        if not self.is_available():
            self._is_running = False
            return False

        if not self.is_running:
            logger.warning("Scheduler is not running")
            return True

        try:
            try:
                self.scheduler.remove_job(self.JOB_ID)
            except Exception:
                pass

            self.scheduler.shutdown(wait=False)
            self._is_running = False

            logger.info("Email polling scheduler stopped")

            # Recreate scheduler instance for future start() calls
            self._create_scheduler()

            return True

        except Exception as e:
            logger.error(f"Failed to stop scheduler: {e}")
            self._is_running = False
            self._create_scheduler()
            return False

    def restart(self) -> bool:
        """Restart the email polling scheduler"""
        self.stop()
        return self.start()

    def pause(self) -> bool:
        """Pause the polling job without stopping the scheduler"""
        if not self.is_running:
            return False

        try:
            self.scheduler.pause_job(self.JOB_ID)
            logger.info("Email polling job paused")
            return True
        except Exception as e:
            logger.error(f"Failed to pause job: {e}")
            return False

    def resume(self) -> bool:
        """Resume the paused polling job"""
        if not self.is_available():
            return False

        try:
            self.scheduler.resume_job(self.JOB_ID)
            logger.info("Email polling job resumed")
            return True
        except Exception as e:
            logger.error(f"Failed to resume job: {e}")
            return False

    async def trigger_now(self) -> Dict[str, Any]:
        """Manually trigger an immediate poll"""
        from app.services.email_polling_service import email_polling_service

        logger.info("Manual email polling triggered")

        try:
            result = await asyncio.wait_for(
                email_polling_service.poll_inbox(),
                timeout=POLL_TIMEOUT_SECONDS
            )
            if result.get("success"):
                # A manual poll is never held back by the backoff, and one
                # that works ends it.
                self._poll_succeeded()
            return {
                "success": True,
                "message": "Manual poll completed",
                "result": result
            }
        except asyncio.TimeoutError:
            logger.error(f"Manual poll timed out after {POLL_TIMEOUT_SECONDS}s")
            return {
                "success": False,
                "message": f"Manual poll timed out after {POLL_TIMEOUT_SECONDS}s",
                "error": "timeout"
            }
        except Exception as e:
            logger.error(f"Manual poll failed: {e}")
            return {
                "success": False,
                "message": f"Manual poll failed: {str(e)}",
                "error": str(e)
            }

    def get_status(self) -> Dict[str, Any]:
        """Get scheduler status"""
        job_info = None
        next_run_time = None

        if self.is_available() and self.scheduler.running:
            job = self.scheduler.get_job(self.JOB_ID)
            if job:
                job_info = {
                    "id": job.id,
                    "name": job.name,
                    "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
                    "pending": job.pending
                }
                next_run_time = job.next_run_time.isoformat() if job.next_run_time else None

        return {
            "scheduler_available": self.is_available(),
            "is_running": self.is_running,
            "started_at": self._started_at.isoformat() if self._started_at else None,
            "last_job_run": self._last_job_run.isoformat() if self._last_job_run else None,
            "job_run_count": self._job_run_count,
            "consecutive_failures": self._consecutive_failures,
            "backoff_seconds_remaining": max(0, round(self._backoff_until - time.monotonic())),
            "outage_alert_sent": self._outage_alerted_at is not None,
            "next_run_time": next_run_time,
            "polling_interval_seconds": settings.EMAIL_POLLING_INTERVAL_SECONDS,
            "job_info": job_info
        }

    def shutdown(self):
        """Gracefully shutdown the scheduler"""
        if self.scheduler and self.scheduler.running:
            try:
                self.scheduler.shutdown(wait=False)
                logger.info("Scheduler shutdown complete")
            except Exception as e:
                logger.error(f"Error during scheduler shutdown: {e}")
        self._is_running = False


# Create singleton instance
email_polling_scheduler = EmailPollingScheduler()


async def start_email_polling():
    """Helper function to start email polling on application startup"""
    from app.services.email_polling_service import email_polling_service

    if not settings.EMAIL_POLLING_ENABLED:
        logger.info("Email polling is disabled in settings")
        return False

    if not email_polling_service.is_available():
        logger.warning("Email polling service not available (check configuration)")
        return False

    # Test connection first (now non-blocking via thread pool)
    try:
        test_result = await email_polling_service.test_connection()
        if not test_result.get("success"):
            logger.error(f"Email polling connection test failed: {test_result.get('message')}")
            # Start the scheduler anyway - the connection may recover
            logger.warning("Starting scheduler despite connection test failure (will retry on each poll)")
        else:
            logger.info(
                f"Email polling connection test successful. "
                f"Inbox: {test_result.get('inbox_messages', 0)} messages, "
                f"{test_result.get('inbox_unseen', 0)} unseen"
            )
    except Exception as e:
        logger.error(f"Email polling connection test error: {e}")
        logger.warning("Starting scheduler despite connection test error (will retry on each poll)")

    # Start the scheduler
    return email_polling_scheduler.start()


def stop_email_polling():
    """Helper function to stop email polling on application shutdown"""
    email_polling_scheduler.shutdown()


# ============================================================
# Stuck-generation sweeper
# ============================================================
#
# Watches for websites stuck on status='generating' when the background
# task that owned them has gone silent (worker restart, OOM, etc.).
# Mirrors EmailPollingScheduler's lifecycle so main.py can start/stop
# it the same way.

_STUCK_SWEEP_INTERVAL_DEFAULT_SECONDS = 300  # 5 minutes


def _stuck_sweep_interval_seconds() -> int:
    """Resolve the sweep interval from env, with a 5-minute floor."""
    raw = os.getenv("STUCK_SWEEP_INTERVAL_SECONDS")
    if not raw:
        return _STUCK_SWEEP_INTERVAL_DEFAULT_SECONDS
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return _STUCK_SWEEP_INTERVAL_DEFAULT_SECONDS
    # Don't allow values that would hammer Supabase. 60s floor is plenty
    # tight given the 5-minute stuck threshold.
    return max(60, value)


class StuckGenerationScheduler:
    """APScheduler wrapper around `sweep_stuck_generations`.

    Runs every STUCK_SWEEP_INTERVAL_SECONDS (default 300s). On each tick
    it queries Supabase for websites stuck on 'generating' with a stale
    heartbeat AND stale updated_at, and flips them to 'failed' with an
    explanatory error_message.
    """

    JOB_ID = "stuck_generation_sweep_job"

    def __init__(self) -> None:
        self.scheduler: Optional[Any] = None
        self._is_running = False
        self._started_at: Optional[datetime] = None
        self._last_job_run: Optional[datetime] = None
        self._job_run_count = 0
        self._consecutive_failures = 0
        self._last_flipped_count = 0
        self._last_hero_video_count = 0
        self._create_scheduler()

    def _create_scheduler(self) -> None:
        if not APSCHEDULER_AVAILABLE:
            return
        try:
            self.scheduler = AsyncIOScheduler(
                jobstores={"default": MemoryJobStore()},
                executors={"default": AsyncIOExecutor()},
                job_defaults={
                    "coalesce": True,
                    "max_instances": 1,
                    "misfire_grace_time": 60,
                },
                timezone="UTC",
            )
        except Exception as e:
            logger.error(f"Failed to create stuck-sweep scheduler: {e}")
            self.scheduler = None

    def is_available(self) -> bool:
        return APSCHEDULER_AVAILABLE and self.scheduler is not None

    @property
    def is_running(self) -> bool:
        return (
            self._is_running
            and self.scheduler is not None
            and self.scheduler.running
        )

    async def _sweep_job(self) -> None:
        # Local import keeps the module import graph clean (this file
        # is imported very early on startup, before Supabase is wired).
        from app.services.generation_heartbeat import sweep_stuck_generations

        self._last_job_run = datetime.utcnow()
        self._job_run_count += 1
        try:
            result = await sweep_stuck_generations()
            self._last_flipped_count = int(result.get("count") or 0)
            self._consecutive_failures = 0
            if self._last_flipped_count > 0:
                logger.warning(
                    f"[stuck-sweep] job #{self._job_run_count} flipped "
                    f"{self._last_flipped_count} stuck website(s) to "
                    f"failed: {result.get('ids')}"
                )
            else:
                logger.debug(
                    f"[stuck-sweep] job #{self._job_run_count} clean — "
                    f"no stuck rows"
                )
        except Exception as e:
            self._consecutive_failures += 1
            logger.error(
                f"[stuck-sweep] job #{self._job_run_count} errored: {e} "
                f"(consecutive failures: {self._consecutive_failures})"
            )
        # Hero-video jobs are a separate ledger (hero_video_jobs) and are
        # swept on their own terms — a job is stuck when it has outlived the
        # hard timeout, whatever the website's status is. The website query
        # above only ever saw status='generating', so a hung clip on a
        # published site read as "clean". Its own try: a failure in one
        # sweep must not skip the other.
        try:
            self._last_hero_video_count = await self._sweep_hero_video_jobs()
        except Exception as e:
            logger.error(f"[stuck-sweep] job #{self._job_run_count} hero-video sweep errored: {e}")
        # generation_jobs rows a restarted worker left 'processing' (job
        # 7f29bbb4 sat at 55% after a redeploy): failed with a retry
        # message, never left hanging. Own try, same reason as above.
        try:
            from app.services.generation_heartbeat import sweep_stale_jobs
            _stale = await sweep_stale_jobs()
            if _stale.get("count"):
                logger.warning(f"[stuck-sweep] job #{self._job_run_count} failed {_stale['count']} interrupted generation job(s): {_stale.get('ids')}")
        except Exception as e:
            logger.error(f"[stuck-sweep] job #{self._job_run_count} stale-job sweep errored: {e}")

    async def _sweep_hero_video_jobs(self) -> int:
        from app.services.zai_video_service import hero_video_enabled

        if not hero_video_enabled():
            return 0
        from app.api.v1.endpoints.hero_video import sweep_stuck_hero_video_jobs

        result = await sweep_stuck_hero_video_jobs()
        count = int(result.get("count") or 0)
        if count > 0:
            logger.warning(
                f"[stuck-sweep] job #{self._job_run_count} failed {count} "
                f"hero-video job(s) that outlived the timeout: {result.get('ids')}"
            )
        else:
            logger.debug(
                f"[stuck-sweep] job #{self._job_run_count} hero-video ledger clean "
                f"({result.get('checked_rows', 0)} in-flight row(s) checked)"
            )
        return count

    def start(self) -> bool:
        if not APSCHEDULER_AVAILABLE:
            logger.warning(
                "[stuck-sweep] APScheduler not installed — sweeper disabled"
            )
            return False
        if self.is_running:
            return True
        if self.scheduler is None:
            self._create_scheduler()
        if not self.is_available():
            return False
        try:
            interval = _stuck_sweep_interval_seconds()
            self.scheduler.add_job(
                self._sweep_job,
                trigger=IntervalTrigger(seconds=interval),
                id=self.JOB_ID,
                name="Stuck Generation Sweep",
                replace_existing=True,
            )
            self.scheduler.start()
            self._is_running = True
            self._started_at = datetime.utcnow()
            self._consecutive_failures = 0
            logger.info(
                f"[stuck-sweep] scheduler started (interval: {interval}s)"
            )
            return True
        except Exception as e:
            logger.error(f"[stuck-sweep] failed to start: {e}")
            self._create_scheduler()
            return False

    def shutdown(self) -> None:
        if self.scheduler and self.scheduler.running:
            try:
                self.scheduler.shutdown(wait=False)
                logger.info("[stuck-sweep] scheduler shutdown complete")
            except Exception as e:
                logger.error(f"[stuck-sweep] error during shutdown: {e}")
        self._is_running = False

    def get_status(self) -> Dict[str, Any]:
        return {
            "scheduler_available": self.is_available(),
            "is_running": self.is_running,
            "started_at": self._started_at.isoformat()
            if self._started_at
            else None,
            "last_job_run": self._last_job_run.isoformat()
            if self._last_job_run
            else None,
            "job_run_count": self._job_run_count,
            "consecutive_failures": self._consecutive_failures,
            "last_flipped_count": self._last_flipped_count,
            "last_hero_video_count": self._last_hero_video_count,
            "interval_seconds": _stuck_sweep_interval_seconds(),
        }


stuck_generation_scheduler = StuckGenerationScheduler()


def start_stuck_generation_sweeper() -> bool:
    """Startup helper — mirrors start_email_polling."""
    return stuck_generation_scheduler.start()


def stop_stuck_generation_sweeper() -> None:
    """Shutdown helper — mirrors stop_email_polling."""
    stuck_generation_scheduler.shutdown()


# ============================================================
# Analytics visitor-hash retention purge
# ============================================================
#
# The PDPA analytics pipeline (migration 050) keeps per-day visitor-hash
# dedup rows only long enough to count uniques. This job calls the
# cleanup_analytics_visitor_hashes() RPC once a day to purge rows older
# than the 2-day retention window. Mirrors StuckGenerationScheduler's
# lifecycle so main.py can start/stop it the same way.

_ANALYTICS_CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60


class AnalyticsCleanupScheduler:
    """APScheduler wrapper around the visitor-hash retention purge."""

    JOB_ID = "analytics_hash_cleanup_job"

    def __init__(self) -> None:
        self.scheduler: Optional[Any] = None
        self._is_running = False
        self._last_job_run: Optional[datetime] = None
        self._job_run_count = 0
        self._last_deleted_count = 0
        self._create_scheduler()

    def _create_scheduler(self) -> None:
        if not APSCHEDULER_AVAILABLE:
            return
        try:
            self.scheduler = AsyncIOScheduler(
                jobstores={"default": MemoryJobStore()},
                executors={"default": AsyncIOExecutor()},
                job_defaults={
                    "coalesce": True,
                    "max_instances": 1,
                    "misfire_grace_time": 3600,
                },
                timezone="UTC",
            )
        except Exception as e:
            logger.error(f"Failed to create analytics-cleanup scheduler: {e}")
            self.scheduler = None

    def is_available(self) -> bool:
        return APSCHEDULER_AVAILABLE and self.scheduler is not None

    @property
    def is_running(self) -> bool:
        return (
            self._is_running
            and self.scheduler is not None
            and self.scheduler.running
        )

    async def _cleanup_job(self) -> None:
        import httpx

        from app.services.supabase_client import supabase_service

        self._last_job_run = datetime.utcnow()
        self._job_run_count += 1
        try:
            url = f"{supabase_service.url}/rest/v1/rpc/cleanup_analytics_visitor_hashes"
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    url, json={}, headers=supabase_service.service_headers
                )
                resp.raise_for_status()
                self._last_deleted_count = int(resp.json() or 0)
            logger.info(
                f"[analytics-cleanup] job #{self._job_run_count} purged "
                f"{self._last_deleted_count} visitor-hash row(s)"
            )
        except Exception as e:
            logger.error(
                f"[analytics-cleanup] job #{self._job_run_count} errored: "
                f"{type(e).__name__}: {e}"
            )
        # Same daily slot: free Raya cards that closed over a month ago.
        try:
            from app.services.raya_cards import purge_closed

            removed = await purge_closed()
            if removed:
                logger.info(f"[raya-cards] deleted {removed} closed card(s)")
        except Exception as e:
            logger.error(f"[raya-cards] cleanup errored: {type(e).__name__}: {e}")

    def start(self) -> bool:
        if not APSCHEDULER_AVAILABLE:
            logger.warning(
                "[analytics-cleanup] APScheduler not installed — purge disabled"
            )
            return False
        if self.is_running:
            return True
        if self.scheduler is None:
            self._create_scheduler()
        if not self.is_available():
            return False
        try:
            self.scheduler.add_job(
                self._cleanup_job,
                trigger=IntervalTrigger(seconds=_ANALYTICS_CLEANUP_INTERVAL_SECONDS),
                id=self.JOB_ID,
                name="Analytics Visitor-Hash Cleanup",
                replace_existing=True,
            )
            self.scheduler.start()
            self._is_running = True
            logger.info("[analytics-cleanup] scheduler started (daily)")
            return True
        except Exception as e:
            logger.error(f"[analytics-cleanup] failed to start: {e}")
            self._create_scheduler()
            return False

    def shutdown(self) -> None:
        if self.scheduler and self.scheduler.running:
            try:
                self.scheduler.shutdown(wait=False)
                logger.info("[analytics-cleanup] scheduler shutdown complete")
            except Exception as e:
                logger.error(f"[analytics-cleanup] error during shutdown: {e}")
        self._is_running = False


analytics_cleanup_scheduler = AnalyticsCleanupScheduler()


def start_analytics_cleanup() -> bool:
    """Startup helper — mirrors start_stuck_generation_sweeper."""
    return analytics_cleanup_scheduler.start()


def stop_analytics_cleanup() -> None:
    """Shutdown helper — mirrors stop_stuck_generation_sweeper."""
    analytics_cleanup_scheduler.shutdown()
