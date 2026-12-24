"""One image queue for every build on this server.

Measured in production (24 Dec 2026): one Z.ai image takes 47-79 s and
only a few may be in flight at once, so the image provider is the
narrowest point of the whole product. Five builds took 105-320 s of image
time each, and the two slowest were the two that overlapped.

What this queue guarantees:

- **A global limit.** At most ``limit()`` images are in flight across all
  users (the provider answers 429 / code 1302 above its own limit).
- **Fair ordering.** Builds take turns: a build that wants seven pictures
  does not hold the build behind it until all seven are done. Within one
  build the order is kept (the hero is asked for first, so every build's
  hero is served before anyone's second picture).
- **Backoff with jitter, shared.** When the provider says "rate limit",
  the image that was refused waits a randomised time that grows with
  repeated refusals, and no new image is started during that wait,
  instead of every waiting image retrying at the same instant.
- **A time limit per image.** ``run`` gives up on one image after
  ``time_limit`` seconds; its slot goes to the next build.
- **Numbers.** Queue wait, run time, retries and outcome of every image
  are recorded, per build and for the process.

In-process (asyncio). The backend runs as one process on one instance;
with more than one, each would hold its own limit (see ``limit()``).
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional

from loguru import logger

#: Each rate-limit wait is multiplied by a random factor in this range, so
#: images refused together do not come back together.
JITTER = (0.5, 1.5)


def jittered(base: float, rng: Callable[[], float] = random.random) -> float:
    """``base`` seconds spread over the JITTER range."""
    low, high = JITTER
    return max(0.0, base) * (low + (high - low) * rng())


@dataclass
class ImageRecord:
    owner: str
    queued_for: float = 0.0
    ran_for: float = 0.0
    outcome: str = ""  # ok | failed | timeout | cancelled

    def as_dict(self) -> Dict[str, Any]:
        return {"owner": self.owner, "queued_for": round(self.queued_for, 3), "ran_for": round(self.ran_for, 3), "outcome": self.outcome}


@dataclass
class QueueStats:
    """Counters for one owner (a build) or for the whole process."""
    images: int = 0
    ok: int = 0
    failed: int = 0
    timeouts: int = 0
    rate_limited: int = 0
    queued_total: float = 0.0
    queued_max: float = 0.0
    ran_total: float = 0.0
    ran_max: float = 0.0

    def add(self, rec: ImageRecord) -> None:
        self.images += 1
        if rec.outcome == "ok":
            self.ok += 1
        elif rec.outcome == "timeout":
            self.timeouts += 1
            self.failed += 1
        else:
            self.failed += 1
        self.queued_total += rec.queued_for
        self.queued_max = max(self.queued_max, rec.queued_for)
        self.ran_total += rec.ran_for
        self.ran_max = max(self.ran_max, rec.ran_for)

    def as_dict(self) -> Dict[str, float]:
        n = max(1, self.images)
        return {
            "images": self.images, "ok": self.ok, "failed": self.failed, "timeouts": self.timeouts,
            "rate_limited": self.rate_limited,
            "queue_wait_avg": round(self.queued_total / n, 2), "queue_wait_max": round(self.queued_max, 2),
            "run_avg": round(self.ran_total / n, 2), "run_max": round(self.ran_max, 2),
        }


@dataclass
class _Waiter:
    future: "asyncio.Future[None]"
    since: float = field(default_factory=time.monotonic)


class FairImageQueue:
    """Round-robin across owners, first-in-first-out within one owner."""

    def __init__(self, limit: Callable[[], int], *, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._clock = clock
        self._active = 0
        self._waiting: "OrderedDict[str, Deque[_Waiter]]" = OrderedDict()
        self._resume_at = 0.0
        self.stats = QueueStats()
        self._by_owner: Dict[str, QueueStats] = {}

    # ── introspection ───────────────────────────────────────────────────

    @property
    def active(self) -> int:
        return self._active

    @property
    def waiting(self) -> int:
        return sum(len(q) for q in self._waiting.values())

    def owners_waiting(self) -> List[str]:
        return list(self._waiting.keys())

    def stats_for(self, owner: str) -> QueueStats:
        stats = self._by_owner.get(owner)
        if stats is None:
            if len(self._by_owner) >= 500:  # finished builds: keep the newest
                for old in list(self._by_owner)[:100]:
                    self._by_owner.pop(old, None)
            stats = self._by_owner[owner] = QueueStats()
        return stats

    def forget(self, owner: str) -> None:
        self._by_owner.pop(owner, None)

    def snapshot(self) -> Dict[str, Any]:
        return {"active": self._active, "waiting": self.waiting, "builds_waiting": len(self._waiting),
                "limit": self._limit(), "paused_for": round(max(0.0, self._resume_at - self._clock()), 2),
                **self.stats.as_dict()}

    # ── slots ───────────────────────────────────────────────────────────

    def _grant_next(self) -> None:
        while self._active < max(1, self._limit()) and self._waiting:
            owner, line = next(iter(self._waiting.items()))
            waiter = line.popleft()
            # The owner goes to the back of the rotation while it still
            # has pictures waiting: everyone else gets a turn first.
            del self._waiting[owner]
            if line:
                self._waiting[owner] = line
            if waiter.future.done():  # cancelled while waiting
                continue
            self._active += 1
            waiter.future.set_result(None)

    async def _acquire(self, owner: str) -> float:
        started = self._clock()
        if self._active < max(1, self._limit()) and not self._waiting:
            self._active += 1
            return 0.0
        waiter = _Waiter(asyncio.get_running_loop().create_future())
        self._waiting.setdefault(owner, deque()).append(waiter)
        try:
            await waiter.future
        except asyncio.CancelledError:
            if waiter.future.done() and not waiter.future.cancelled():
                self._release()  # the slot was granted as we were cancelled
            else:
                line = self._waiting.get(owner)
                if line and waiter in line:
                    line.remove(waiter)
                    if not line:
                        self._waiting.pop(owner, None)
            raise
        return self._clock() - started

    def _release(self) -> None:
        self._active = max(0, self._active - 1)
        self._grant_next()

    # ── rate limit ──────────────────────────────────────────────────────

    def note_rate_limited(self, base_wait: float, owner: str = "") -> float:
        """The provider refused a request for rate. Hold every image that
        has not started yet for a jittered ``base_wait`` (the caller's own
        backoff step, which grows while refusals keep coming). Returns the
        wait the caller should sleep before its retry."""
        wait = jittered(base_wait)
        self._resume_at = max(self._resume_at, self._clock() + wait)
        self.stats.rate_limited += 1
        if owner:
            self.stats_for(owner).rate_limited += 1
        logger.warning(f"🚦 Image queue: provider rate limit — holding new images {wait:.1f}s")
        return wait

    async def _wait_until_resumed(self) -> None:
        while True:
            wait = self._resume_at - self._clock()
            if wait <= 0:
                return
            await asyncio.sleep(wait)

    # ── the one entry point ─────────────────────────────────────────────

    async def run(
        self,
        owner: str,
        work: Callable[[], Awaitable[Any]],
        *,
        time_limit: Optional[float] = None,
        before_start: Optional[Callable[[], Awaitable[None]]] = None,
        should_skip: Optional[Callable[[], bool]] = None,
    ) -> Any:
        """Run ``work`` in this owner's turn. Returns its result, or None
        when it timed out or ``should_skip`` said the turn is no longer
        wanted (checked once the slot is ours). Exceptions pass through."""
        rec = ImageRecord(owner=owner or "anon")
        rec.queued_for = await self._acquire(rec.owner)
        started = None
        try:
            await self._wait_until_resumed()
            rec.queued_for = max(rec.queued_for, 0.0)
            if should_skip and should_skip():
                rec.outcome = "skipped"
                return None
            if before_start:
                await before_start()
            started = self._clock()
            try:
                if time_limit and time_limit > 0:
                    result = await asyncio.wait_for(work(), timeout=time_limit)
                else:
                    result = await work()
            except asyncio.TimeoutError:
                rec.outcome = "timeout"
                logger.error(f"⏱️ Image queue: one image passed its {time_limit:.0f}s limit — slot released")
                return None
            rec.outcome = "ok" if result else "failed"
            return result
        except asyncio.CancelledError:
            rec.outcome = "cancelled"
            raise
        except Exception:
            rec.outcome = "failed"
            raise
        finally:
            if started is not None:
                rec.ran_for = self._clock() - started
            if rec.outcome != "skipped":
                self.stats.add(rec)
                self.stats_for(rec.owner).add(rec)
            self._release()


_queues: Dict[str, FairImageQueue] = {}


def get_queue(name: str, limit: Callable[[], int]) -> FairImageQueue:
    """The process-wide queue called ``name`` (created on first use)."""
    q = _queues.get(name)
    if q is None:
        q = _queues[name] = FairImageQueue(limit)
    return q


def reset_queues() -> None:
    """Tests only: forget every queue (a queue belongs to one event loop)."""
    _queues.clear()
