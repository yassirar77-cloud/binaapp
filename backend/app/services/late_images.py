"""Pictures that arrive after the page was built.

The image provider is the slow part of a build (one image 47-79 s, a few
at a time for the whole server). So:

1. The merchant sees a **preview** as soon as the layout and the words are
   ready. Pictures still being drawn show as tidy placeholders
   (``pending_image_url``). A preview is never saved as a draft and never
   published: ``has_pending_images`` is the check, and every door that
   stores or publishes HTML uses it.
2. The build waits a bounded time for its pictures and then finishes with
   the ones it has. That finished page has no placeholder in it: a card
   whose picture is not there yet is the ordinary no-photo card.
3. The pictures that were still being drawn are **added when they
   arrive** (``LateImages`` waits for them, ``apply_late_images`` puts
   them in): into the job's page, the saved draft, and the live site if
   it was published meanwhile.

``apply_late_images`` changes only the menu, gallery and about sections
and the hero picture, by splicing text: the rest of the document stays
byte for byte as it was (widgets, tracking and edits made at publish
time). A section whose words differ from the ones this build wrote was
edited by someone, and is left alone.
"""

from __future__ import annotations

import asyncio
import html as _html
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from loguru import logger

PENDING_IMAGE_MARK = "binaapp-pending-image"

_PENDING_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 800 600' preserveAspectRatio='xMidYMid slice'>"
    f"<title>{PENDING_IMAGE_MARK}</title>"
    "<rect width='800' height='600' fill='#ECEAE4'/>"
    "<g fill='none' stroke='#B9B5AA' stroke-width='10' stroke-linecap='round' stroke-linejoin='round'>"
    "<rect x='330' y='245' width='140' height='110' rx='14'/><circle cx='372' cy='285' r='12'/>"
    "<path d='M340 345l42-42 30 28 22-20 32 34'/>"
    "<animate attributeName='opacity' values='0.45;1;0.45' dur='1.6s' repeatCount='indefinite'/></g></svg>"
)


def pending_image_url() -> str:
    """A tidy placeholder for a picture that is still being drawn: a soft
    tile with a small pulsing picture mark, no words."""
    return "data:image/svg+xml;charset=utf-8," + quote(_PENDING_SVG, safe="")


def is_pending_image(url: Any) -> bool:
    return isinstance(url, str) and PENDING_IMAGE_MARK in url


def has_pending_images(html: Optional[str]) -> bool:
    """True for a preview page: it must not be saved as a draft or published."""
    return bool(html) and PENDING_IMAGE_MARK in html


def preview_not_publishable(language: Any = "ms") -> Dict[str, Any]:
    """The answer to an attempt to publish a preview."""
    english = str(language or "ms").lower().startswith("en")
    return {
        "success": False,
        "error": "images_still_generating",
        "message": (
            "The pictures are still being made. Please wait until your site is ready, then publish."
            if english else
            "Gambar masih sedang dijana. Sila tunggu sehingga laman anda siap, kemudian terbitkan."
        ),
    }


# ── splicing sections ────────────────────────────────────────────────────

LATE_SECTIONS: Tuple[str, ...] = ("menu", "gallery", "about")
HERO_SECTION = "home"
_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1>", re.IGNORECASE | re.DOTALL)


def section_span(html: str, section_id: str) -> Optional[Tuple[int, int]]:
    """(start, end) of ``<section … id="section_id" …> … </section>``."""
    m = re.search(rf"<section\b[^>]*\bid\s*=\s*[\"']{re.escape(section_id)}[\"'][^>]*>", html or "", re.IGNORECASE)
    if not m:
        return None
    depth, pos = 1, m.end()
    for t in re.finditer(r"<(/?)section\b[^>]*>", html[pos:], re.IGNORECASE):
        depth += -1 if t.group(1) else 1
        if depth == 0:
            return m.start(), pos + t.end()
    return None


# The small "Gambar hiasan" tag a generated photo carries: it comes with
# the picture, it is not a word the merchant wrote or changed.
_AI_LABEL_RE = re.compile(
    r"<(span|div|small|figcaption)\b[^>]*\bclass\s*=\s*[\"'][^\"']*ai-label[^\"']*[\"'][^>]*>.*?</\1>",
    re.IGNORECASE | re.DOTALL,
)


def _words(fragment: str) -> str:
    text = _AI_LABEL_RE.sub(" ", _SCRIPT_RE.sub(" ", fragment or ""))
    text = _TAG_RE.sub(" ", text)
    return re.sub(r"\s+", " ", _html.unescape(text)).strip().lower()


def _hero_copy(section: str) -> str:
    """The headline and the line under it: what a merchant edits in a hero.
    (The no-photo hero also shows a card of items the photo hero does not
    have, so the two cannot be compared word for word.)"""
    parts = re.findall(r"<h1\b[^>]*>.*?</h1>|<p\b[^>]*\bbs-sub\b[^>]*>.*?</p>", section or "", re.IGNORECASE | re.DOTALL)
    return _words(" ".join(parts))


def _image_count(fragment: str) -> int:
    return len(re.findall(r"<img\b", fragment or "", re.IGNORECASE))


def _section_ids(html: str) -> List[str]:
    return re.findall(r"<section\b[^>]*\bid\s*=\s*[\"']([\w-]+)[\"']", html or "", re.IGNORECASE)


@dataclass
class LatePatch:
    changed: bool = False
    updated: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {"changed": self.changed, "updated": list(self.updated), "skipped": list(self.skipped)}


def apply_late_images(
    target: str,
    late: str,
    *,
    hero_from: Optional[str] = None,
    hero_to: Optional[str] = None,
) -> Tuple[str, LatePatch]:
    """Put the pictures of ``late`` (the page composed again, with the
    pictures that arrived) into ``target`` (the page as it is stored now).
    Idempotent: a second run changes nothing."""
    report = LatePatch()
    if not target or not late or has_pending_images(late):
        return target, report
    out = target
    for sid in LATE_SECTIONS:
        new_span = section_span(late, sid)
        if not new_span:
            continue
        new_sec = late[new_span[0]:new_span[1]]
        old_span = section_span(out, sid)
        if old_span:
            old_sec = out[old_span[0]:old_span[1]]
            if old_sec == new_sec or _image_count(new_sec) <= _image_count(old_sec):
                continue
            # The same words, in whatever order: the menu puts the items
            # that have a photo first, so a late photo moves its card. A
            # changed name, price or sentence is an edit, and is kept.
            if sorted(_words(old_sec).split()) != sorted(_words(new_sec).split()):
                report.skipped.append(f"{sid}: the section was edited")
                continue
            out = out[:old_span[0]] + new_sec + out[old_span[1]:]
            report.updated.append(sid)
            continue
        if sid != "gallery":
            continue  # a section the stored page does not have is not added, except the gallery
        # A gallery that had no picture at build time was left out: it goes
        # in before the section that follows it in the composed page.
        order = _section_ids(late)
        after = order[order.index(sid) + 1:] if sid in order else []
        anchor = next((section_span(out, nxt) for nxt in after if section_span(out, nxt)), None)
        if anchor is None:
            report.skipped.append("gallery: no place for it in the stored page")
            continue
        out = out[:anchor[0]] + new_sec + out[anchor[0]:]
        report.updated.append("gallery (added)")
    # A hero that was built without a photo (none had arrived, and the
    # category has no safe stock photo) gets its photo: the section as
    # composed with it, when the headline and the line under it are as built.
    new_span, old_span = section_span(late, HERO_SECTION), section_span(out, HERO_SECTION)
    if new_span and old_span:
        new_sec, old_sec = late[new_span[0]:new_span[1]], out[old_span[0]:old_span[1]]
        if _image_count(old_sec) == 0 and _image_count(new_sec) > 0:
            if _hero_copy(old_sec) and _hero_copy(old_sec) == _hero_copy(new_sec):
                out = out[:old_span[0]] + new_sec + out[old_span[1]:]
                report.updated.append("hero (photo added)")
            else:
                report.skipped.append("hero: the section was edited")
    if hero_from and hero_to and hero_from != hero_to:
        swapped = False
        for a, b in ((hero_from, hero_to), (_html.escape(hero_from, quote=True), _html.escape(hero_to, quote=True))):
            if a and a in out:
                out = out.replace(a, b)
                swapped = True
        if swapped:
            report.updated.append("hero")
    report.changed = out != target
    return out, report


# ── waiting for them ─────────────────────────────────────────────────────

Recompose = Callable[[Dict[str, Tuple[str, Optional[str], bool]]], Awaitable[Optional[Dict[str, Any]]]]
Deliver = Callable[[Dict[str, Any]], Awaitable[None]]


class LateImages:
    """One build's pictures that missed the build.

    ``hand_over`` (the image phase) gives the still-running tasks.
    ``set_recompose`` (the build, once the page is composed) says how to
    compose the page again with more pictures. ``page_saved`` (the job,
    once the page is stored) lets the delivery start. ``deliver`` puts the
    result into the stored documents.
    """

    def __init__(
        self,
        deliver: Optional[Deliver] = None,
        *,
        wait_seconds: float = 3600.0,
        save_wait_seconds: float = 900.0,
        batch_seconds: float = 15.0,
        on_done: Optional[Callable[[], None]] = None,
    ) -> None:
        self.deliver = deliver
        self.wait_seconds = wait_seconds
        self.save_wait_seconds = save_wait_seconds
        self.batch_seconds = batch_seconds
        self.on_done = on_done
        self.pending: List[Tuple[str, Optional[str], "asyncio.Future"]] = []
        self.interim: Dict[str, Any] = {}
        self._recompose: Optional[Recompose] = None
        self._saved = asyncio.Event()
        self._task: Optional["asyncio.Task"] = None
        self.outcome: Dict[str, Any] = {}

    @property
    def count(self) -> int:
        return len(self.pending)

    def hand_over(self, late: List[Tuple[str, Optional[str], "asyncio.Future"]], *, interim: Dict[str, Any]) -> None:
        self.pending = list(late)
        self.interim = dict(interim)
        if self.pending and self._task is None:
            self._task = asyncio.ensure_future(self._run())

    def set_recompose(self, recompose: Recompose) -> None:
        self._recompose = recompose

    def page_saved(self) -> None:
        self._saved.set()

    def cancel(self) -> None:
        """The build failed: nothing to add pictures to."""
        for _, _, task in self.pending:
            task.cancel()
        if self._task is not None:
            self._task.cancel()

    async def wait(self) -> Dict[str, Any]:
        """Tests and scripts: wait until the late pictures were handled."""
        if self._task is not None:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        return self.outcome

    async def _run(self) -> None:
        """Pictures go into the page as they arrive, a few at a time: the
        first is not held back until the last one is drawn."""
        loop = asyncio.get_running_loop()
        waiting = {task: (slot, name) for slot, name, task in self.pending}
        arrived: Dict[str, Tuple[str, Optional[str], bool]] = {}
        self.outcome = {"late": len(waiting), "arrived": 0, "gave_up": 0, "deliveries": 0}
        try:
            try:
                await asyncio.wait_for(self._saved.wait(), timeout=self.save_wait_seconds or None)
            except asyncio.TimeoutError:
                logger.warning("⏳ Late images: the page was never saved — nothing to add them to")
                return
            deadline = loop.time() + self.wait_seconds if self.wait_seconds else None
            while waiting:
                left = None if deadline is None else deadline - loop.time()
                if left is not None and left <= 0:
                    break
                done, _ = await asyncio.wait(list(waiting), timeout=left, return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    break
                others = [t for t in waiting if t not in done]
                if others and self.batch_seconds > 0:
                    # Pictures that are nearly ready join this round.
                    more, _ = await asyncio.wait(others, timeout=self.batch_seconds)
                    done |= more
                fresh = 0
                for task in done:
                    slot, name = waiting.pop(task)
                    if task.cancelled() or task.exception() is not None:
                        continue
                    url, generated = task.result()
                    if url:
                        arrived[slot] = (url, name, bool(generated))
                        fresh += 1
                self.outcome["arrived"] = len(arrived)
                if not fresh or self._recompose is None or self.deliver is None:
                    continue
                payload = await self._recompose(dict(arrived))
                if not payload:
                    continue
                payload["remaining"] = len(waiting)
                payload["final"] = not waiting
                await self.deliver(payload)
                self.outcome["deliveries"] += 1
                self.outcome["delivered"] = True
                logger.info(
                    f"⏳ Late images: {len(arrived)} of {len(self.pending)} on the page "
                    f"({sorted(arrived)}), {len(waiting)} still being drawn"
                )
            if not arrived:
                logger.warning(f"⏳ Late images: none of {len(self.pending)} arrived — the page stays as it is")
        except asyncio.CancelledError:
            raise
        except Exception as err:  # never takes the server down
            logger.error(f"⏳ Late images failed: {err}")
            self.outcome["error"] = str(err)
        finally:
            self.outcome["gave_up"] = len(waiting)
            for task in waiting:
                task.cancel()
            if self.on_done is not None:
                try:
                    self.on_done()
                except Exception:
                    pass
