"""Small AI edits on a whole page, without the model retyping the page.

2026-12-25, site kedaifarzana: "Tukar warna jadi merah" sent a 114,562-char
page and asked for all of it back under an 8,192-token cap. 6,123 chars came
back, cut off inside the <head>'s <style>; the endpoint answered success, the
editor saved it, and the live shop was a blank page.

A finished page is several times larger than any sensible output cap, so the
model now returns only the changes, as FIND/REPLACE blocks applied here:

  * scripts and embedded images are swapped for short tokens first, so they
    are neither paid for nor editable;
  * the edit is all-or-nothing: a block that does not match exactly one place
    (or at least one, for FIND_ALL) fails the whole edit;
  * the result must still be a complete page (:func:`page_problem`).

Pure string work, no network. The caller owns the model call.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from app.utils.html_balance import has_renderable_body, is_html_balanced

#: Longest page (after tokens are swapped in) sent to the model. A longer one
#: is refused: cutting it would hide the end of the page from the model.
MAX_PROMPT_HTML = 200_000

#: A whole page is accepted as an answer only if it kept this much of the text.
MIN_REWRITE_RATIO = 0.5

_HIDE_RE = re.compile(
    r"<script\b[^>]*>.*?</script\s*>|data:[a-zA-Z0-9.+/-]+;base64,[A-Za-z0-9+/=]+",
    re.DOTALL | re.IGNORECASE,
)
_TOKEN_RE = re.compile(r"\[\[BINAAPP_KEEP_\d+\]\]")
# The git conflict shape, because models fall back to it whatever is asked for.
_BLOCK_RE = re.compile(
    r"^<{5,}[ \t]*(FIND_ALL|FIND)[ \t]*\r?\n(.*?)\r?\n={5,}[ \t]*(?:REPLACE)?[ \t]*\r?\n(.*?)(?:\r?\n)?^>{5,}",
    re.DOTALL | re.MULTILINE,
)
_BLOCK_OPEN_RE = re.compile(r"^<{5,}[ \t]*FIND", re.MULTILINE)
_DOCUMENT_RE = re.compile(r"(?:<!DOCTYPE[^>]*>\s*)?<html\b.*</html\s*>", re.DOTALL | re.IGNORECASE)
_HTML_CLOSE_RE = re.compile(r"</\s*html\s*>", re.IGNORECASE)


class EditError(Exception):
    """The answer cannot be applied. The message is feedback for the model."""


def page_problem(html: str) -> Optional[str]:
    """Why ``html`` must not replace a merchant's page, or None when it may.

    Only a page that is cut off or shows nothing is refused. A mild nesting
    slip still renders, and older pages carry them, so it does not count.
    """
    if not _HTML_CLOSE_RE.search(html or ""):
        return "cut_off"
    if not has_renderable_body(html):
        return "empty_body"
    return None


#: Every page this product has built has at least one of these. A page with
#: none is a failed build carrying only the floating button and the QR code.
_CONTENT_RE = re.compile(r"<(?:h1|h2|section|main)[\s>]", re.IGNORECASE)

BLANK_BUILD_MESSAGE = "Laman web gagal dijana dengan lengkap. Sila cuba jana semula."


def is_blank_build(html: str) -> bool:
    """True when a freshly generated page has no content of its own.

    Stricter than :func:`page_problem`, for generation only: buttons added by
    our own post-processing make an empty page count as "showing something".
    """
    body = (html or "").lower().find("<body")
    return body == -1 or not _CONTENT_RE.search(html, body)


def hide_blocks(html: str) -> Tuple[str, Dict[str, str]]:
    """Swap scripts and embedded images for tokens. Returns (html, kept)."""
    kept: Dict[str, str] = {}

    def _swap(match: "re.Match[str]") -> str:
        token = f"[[BINAAPP_KEEP_{len(kept)}]]"
        kept[token] = match.group(0)
        return token

    return _HIDE_RE.sub(_swap, html), kept


def show_blocks(html: str, kept: Dict[str, str]) -> str:
    return _TOKEN_RE.sub(lambda m: kept.get(m.group(0), ""), html)


def build_prompt(html: str, instruction: str, feedback: str = "") -> str:
    retry = (
        f"\nYOUR PREVIOUS ANSWER COULD NOT BE APPLIED: {feedback}\nAnswer again with corrected blocks.\n"
        if feedback
        else ""
    )
    return f"""Edit this web page. Do NOT output the page. Output ONLY the changes, as one or more blocks in exactly this format:

<<<<<<< FIND
text copied exactly from the page
=======
the new text
>>>>>>> END

RULES:
- FIND is copied character for character from the page and is short, but long enough to appear only ONCE in it.
- To change every occurrence of something (a colour code, a phone number), open the block with "<<<<<<< FIND_ALL" instead of "<<<<<<< FIND".
- To add something, FIND the text next to it and repeat that text in the replacement. To delete, leave the replacement empty.
- Colours are usually CSS variables in :root (--primary-color and so on). Change the variables, together with the on-colour variables if the text on them would become hard to read.
- Keep every opening tag matched with its closing tag.
- [[BINAAPP_KEEP_n]] stands for a script or an embedded image. Leave those tokens where they are.
- Change only what the instruction asks for. Never invent facts, prices or phone numbers.

INSTRUCTION: {instruction}

MALAY WORDS: tukar = change, tambah = add, buang/padam = remove, warna = colour, tajuk = title, harga = price, telefon = phone, alamat = address, gambar = image
{retry}
PAGE:
{html}

OUTPUT THE BLOCKS NOW:"""


def _loose_pattern(find: str) -> "re.Pattern[str]":
    """``find`` with any run of whitespace matching any other."""
    return re.compile(r"\s+".join(re.escape(part) for part in find.split()))


def _apply_block(html: str, find: str, replace: str, everywhere: bool) -> str:
    if not find.strip():
        raise EditError("a FIND block was empty")
    pattern = re.compile(re.escape(find))
    count = len(pattern.findall(html))
    if count == 0:
        find, replace = find.strip(), replace.strip()
        pattern = _loose_pattern(find)
        count = len(pattern.findall(html))
    shown = " ".join(find.split())[:160]
    if count == 0:
        raise EditError(f'this FIND text is not in the page: "{shown}"')
    if count > 1 and not everywhere:
        raise EditError(f'this FIND text appears {count} times, it must be unique or use FIND_ALL: "{shown}"')
    return pattern.sub(lambda _m: replace, html)


def apply_answer(page: str, answer: str) -> str:
    """Apply the model's ``answer`` to ``page`` (the page with tokens in it).

    Raises :class:`EditError` when any part of it cannot be applied.
    """
    answer = answer or ""
    blocks: List[Tuple[str, str, str]] = _BLOCK_RE.findall(answer)
    if blocks:
        if len(blocks) != len(_BLOCK_OPEN_RE.findall(answer)):
            raise EditError("the answer was cut off before the last block ended")
        result = page
        for mode, find, replace in blocks:
            result = _apply_block(result, find, replace, mode == "FIND_ALL")
    else:
        # Some answers are still a whole page. Fine when it really is whole.
        document = _DOCUMENT_RE.search(answer)
        if not document:
            raise EditError("the answer held no complete FIND/REPLACE block")
        result = document.group(0)
        if len(result) < len(page) * MIN_REWRITE_RATIO:
            raise EditError("the answer dropped most of the page")

    if sorted(set(_TOKEN_RE.findall(page))) != sorted(set(_TOKEN_RE.findall(result))):
        raise EditError("a [[BINAAPP_KEEP_n]] token was removed or invented")
    if result == page:
        raise EditError("the answer changed nothing")
    if page_problem(result):
        raise EditError("the page was incomplete after the change")
    if is_html_balanced(page)[0] and not is_html_balanced(result)[0]:
        raise EditError("the change left an HTML tag without its closing tag")
    return result
