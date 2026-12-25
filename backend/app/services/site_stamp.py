"""The id of its own row, written into a generated page.

A build saves its page as a draft row and hands the same page to the
browser (or to Claude). When that page is published, the publish step has
to find the draft it came from so it can turn THAT row into the live site.
It used to read the id off a widget's ``data-website-id``; pages are no
longer built with a widget in them, so nothing carried the id, the draft
was never found, and every publish made a second row and left the draft
behind in My Projects (kedaijer, kedaifarzana, ujian-ikan-jeti: 25 Dec 2026).

The id now travels in one ``<meta>`` tag in the head, whatever widgets the
page has.
"""

from __future__ import annotations

import re
from typing import Any, Optional

STAMP_NAME = "binaapp-website-id"

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
# Any <meta> naming the stamp, attributes in either order: the publish
# step's HTML repair writes them back sorted (content before name).
_STAMP_RE = re.compile(
    r'<meta\b(?=[^>]*\bname=["\']' + re.escape(STAMP_NAME) + r'["\'])[^>]*>\s*',
    re.IGNORECASE,
)
_CONTENT_RE = re.compile(r'\bcontent=["\']([^"\']*)["\']', re.IGNORECASE)
_HEAD_RE = re.compile(r"<head\b[^>]*>", re.IGNORECASE)


def stamped_site_id(html: Any) -> Optional[str]:
    """The id a page was stamped with, or None."""
    tag = _STAMP_RE.search(str(html or ""))
    content = _CONTENT_RE.search(tag.group(0)) if tag else None
    if not content or not re.fullmatch(_UUID, content.group(1)):
        return None
    return content.group(1).lower()


def stamp_site_id(html: str, website_id: Any) -> str:
    """``html`` carrying ``website_id`` in its head, once. A page with no
    head, or an id that is not one, is returned as it came."""
    site_id = str(website_id or "")
    if not html or not re.fullmatch(_UUID, site_id):
        return html
    html = _STAMP_RE.sub("", html)
    head = _HEAD_RE.search(html)
    if not head:
        return html
    tag = f'<meta name="{STAMP_NAME}" content="{site_id}">'
    return html[:head.end()] + tag + html[head.end():]


def restamp_site_id(html: str, website_id: Any) -> str:
    """A stamped page saved under another row says so; an unstamped page
    stays unstamped."""
    if not html or not _STAMP_RE.search(html):
        return html
    return stamp_site_id(html, website_id)
