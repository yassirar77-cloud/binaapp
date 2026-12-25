"""
A page published from the create page (or from Claude) turns its own draft
live. It does not add a second row and leave the draft in My Projects.

Live, 25 Dec 2026: kedaijer, kedaifarzana and ujian-ikan-jeti each ended
with two rows, a new published one and the draft still listed. The publish
step finds the draft by the id inside the page, and that id used to ride
on a widget's data-website-id. Pages are built without a widget now (0 of
27 recent drafts carried an id), so the draft was never found.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.main import _extract_embedded_website_id, fix_website_id_in_html
from app.mcp_server.server import draft_website_id
from app.services.sections import build_spec, compose_page, fallback_copy
from app.services.site_stamp import STAMP_NAME, restamp_site_id, stamp_site_id, stamped_site_id

from tests.test_studio_looks import _req, _theme  # the look tests' own builders

DRAFT_ID = "1f9e6b1f-bb83-4913-a6ce-c4abc11c9142"
OTHER_ID = "915d93b7-90b3-4890-9f43-d758b6225385"
FRESH_ID = "0a0a0a0a-1111-4222-8333-444444444444"  # what the browser mints for a publish


def _page() -> str:
    spec = build_spec(_req("kedai_telefon"), image_urls={})
    return compose_page(spec, _theme("tugu_hijau"), fallback_copy(spec))


# --- the stamp -------------------------------------------------------------

def test_a_composed_page_carries_no_id_of_its_own():
    # The cause: nothing in a page as it is built today names its row.
    page = _page()
    assert "data-website-id" not in page
    assert _extract_embedded_website_id(page) is None
    assert draft_website_id(page) is None


def test_a_stamped_page_names_its_draft_to_publish_and_to_the_connector():
    page = stamp_site_id(_page(), DRAFT_ID)
    assert page.count(STAMP_NAME) == 1
    assert stamped_site_id(page) == DRAFT_ID
    assert _extract_embedded_website_id(page) == DRAFT_ID
    assert draft_website_id(page) == DRAFT_ID


def test_the_stamp_is_in_the_head_and_changes_nothing_else():
    page = _page()
    stamped = stamp_site_id(page, DRAFT_ID)
    tag = f'<meta name="{STAMP_NAME}" content="{DRAFT_ID}">'
    assert stamped.replace(tag, "") == page
    assert stamped.index(tag) < stamped.lower().index("</head>")
    assert "data-website-id" not in stamped  # no widget is implied by it


def test_stamping_twice_keeps_one_stamp_with_the_last_id():
    page = stamp_site_id(stamp_site_id(_page(), DRAFT_ID), OTHER_ID)
    assert page.count(STAMP_NAME) == 1 and stamped_site_id(page) == OTHER_ID


@pytest.mark.parametrize("html, site_id", [
    ("", DRAFT_ID), (None, DRAFT_ID), ("<p>no head</p>", DRAFT_ID),
    ("<html><head></head><body></body></html>", ""),
    ("<html><head></head><body></body></html>", "not-an-id"),
    ("<html><head></head><body></body></html>", None),
])
def test_nothing_to_stamp_returns_the_page_as_it_came(html, site_id):
    assert stamp_site_id(html, site_id) == html


def test_a_widget_id_still_wins_over_the_stamp():
    page = stamp_site_id(_page(), DRAFT_ID).replace("</body>", f'<div data-website-id="{OTHER_ID}"></div></body>')
    assert _extract_embedded_website_id(page) == OTHER_ID


def test_a_stamp_that_is_not_an_id_is_ignored():
    assert stamped_site_id(f'<head><meta name="{STAMP_NAME}" content="draft"></head>') is None
    assert stamped_site_id("") is None and stamped_site_id(None) is None


@pytest.mark.parametrize("tag", [
    f'<meta content="{DRAFT_ID}" name="{STAMP_NAME}"/>',   # as the publish step's HTML repair rewrites it
    f"<meta name='{STAMP_NAME}' content='{DRAFT_ID}' />",
    f'<META NAME="{STAMP_NAME}" CONTENT="{DRAFT_ID.upper()}">',
])
def test_the_stamp_is_read_however_the_tag_is_written(tag):
    page = f"<html><head>{tag}<title>x</title></head><body></body></html>"
    assert stamped_site_id(page) == DRAFT_ID
    again = stamp_site_id(page, OTHER_ID)
    assert again.count(STAMP_NAME) == 1 and stamped_site_id(again) == OTHER_ID


def test_other_meta_tags_are_not_the_stamp():
    page = f'<html><head><meta name="description" content="{DRAFT_ID}"><meta name="viewport" content="width=device-width"></head></html>'
    assert stamped_site_id(page) is None
    assert stamp_site_id(page, OTHER_ID).count("<meta") == 3


def test_a_page_saved_under_another_row_says_so():
    page = stamp_site_id(_page(), DRAFT_ID)
    moved = fix_website_id_in_html(page, OTHER_ID)
    assert stamped_site_id(moved) == OTHER_ID and DRAFT_ID not in moved


def test_an_unstamped_page_is_not_stamped_at_publish():
    page = _page()
    assert restamp_site_id(page, OTHER_ID) == page
    assert STAMP_NAME not in fix_website_id_in_html(page, OTHER_ID)


# --- the publish endpoint ----------------------------------------------------

class _Table:
    """Rows keyed by id; remembers what was written."""

    def __init__(self, store, name):
        self.store, self.name, self._filters = store, name, []

    def select(self, *a, **k):
        return self

    def eq(self, col, val):
        self._filters.append((col, val))
        return self

    def limit(self, n):
        return self

    order = neq = single = lambda self, *a, **k: self

    def _op(self, kind, payload=None):
        self.store["ops"].append((self.name, kind, payload, list(self._filters)))
        self._pending = (kind, payload)
        return self

    def upsert(self, payload, **k):
        return self._op("upsert", payload)

    def insert(self, payload, **k):
        return self._op("insert", payload)

    def update(self, payload, **k):
        return self._op("update", payload)

    def delete(self, **k):
        return self._op("delete")

    def execute(self):
        if self.name != "websites":
            return MagicMock(data=[])
        kind, payload = getattr(self, "_pending", ("select", None))
        rows = self.store["websites"]
        if kind == "upsert" and isinstance(payload, dict) and payload.get("id"):
            rows[payload["id"]] = {**rows.get(payload["id"], {}), **payload}
            return MagicMock(data=[rows[payload["id"]]])
        found = [r for r in rows.values() if all(r.get(c) == v for c, v in self._filters)]
        return MagicMock(data=found[:1])


class _Supa:
    def __init__(self, rows):
        self.store = {"websites": {r["id"]: dict(r) for r in rows}, "ops": []}

    def table(self, name):
        return _Table(self.store, name)

    def website_upserts(self):
        return [p for (t, k, p, _f) in self.store["ops"] if t == "websites" and k == "upsert" and isinstance(p, dict)]


def _publish(client, auth_headers, supa, html, subdomain="ujian-ikan-jeti", **body):
    storage = MagicMock(status_code=201, text="")
    http = MagicMock()
    http.__aenter__ = AsyncMock(return_value=http)
    http.__aexit__ = AsyncMock(return_value=False)
    http.post = AsyncMock(return_value=storage)
    increment = AsyncMock(return_value=True)
    with (
        patch("app.main.supabase", supa),
        patch("app.main.sub_service.check_limit", new=AsyncMock(return_value={"allowed": True})),
        patch("app.main.sub_service.increment_usage", new=increment),
        patch("app.services.plan_features.can_publish_subdomain", new=AsyncMock(return_value=True)),
        patch("app.main.supabase_service.is_email_verified", new=AsyncMock(return_value=True)),
        patch("app.main.httpx.AsyncClient", return_value=http),
    ):
        resp = client.post("/api/publish", headers=auth_headers, json={
            "html_content": html, "subdomain": subdomain, "website_id": FRESH_ID,
            "project_name": "Kedai Telefon Ujian", "business_name": "Kedai Telefon Ujian", **body,
        })
    return resp, increment


def _draft(user_id, html, **over):
    row = {"id": DRAFT_ID, "user_id": user_id, "status": "pending_payment", "subdomain": f"draft-{DRAFT_ID}",
           "business_name": "Kedai Telefon Ujian", "html_content": html}
    row.update(over)
    return row


def test_publishing_a_stamped_page_turns_its_draft_live(client, auth_headers, test_user_id):
    html = stamp_site_id(_page(), DRAFT_ID)
    supa = _Supa([_draft(test_user_id, html)])

    resp, increment = _publish(client, auth_headers, supa, html)

    assert resp.status_code == 200, resp.text
    assert resp.json()["website_id"] == DRAFT_ID
    rows = supa.store["websites"]
    assert list(rows) == [DRAFT_ID]  # one row: the draft, now live. No second row, no draft left.
    assert rows[DRAFT_ID]["status"] == "published" and rows[DRAFT_ID]["subdomain"] == "ujian-ikan-jeti"
    assert stamped_site_id(rows[DRAFT_ID]["html_content"]) == DRAFT_ID
    increment.assert_awaited_once()  # a first publish still counts as one website


def test_the_same_page_without_a_stamp_leaves_its_draft_behind(client, auth_headers, test_user_id):
    # What production did: pins that the stamp is what makes the difference.
    html = _page()
    supa = _Supa([_draft(test_user_id, html)])

    resp, _ = _publish(client, auth_headers, supa, html)

    assert resp.status_code == 200, resp.text
    rows = supa.store["websites"]
    assert set(rows) == {DRAFT_ID, FRESH_ID} and rows[DRAFT_ID]["status"] == "pending_payment"


def test_a_rebuild_published_onto_its_own_live_address_republishes_that_site(client, auth_headers, test_user_id):
    # The same shop built again and published to the address it is already
    # live on: the live row is republished. The draft is not made live on an
    # address another row holds.
    html = stamp_site_id(_page(), DRAFT_ID)
    live = {"id": OTHER_ID, "user_id": test_user_id, "status": "published", "subdomain": "ujian-ikan-jeti",
            "business_name": "Kedai Telefon Ujian", "html_content": "<html><head></head><body>old</body></html>"}
    supa = _Supa([_draft(test_user_id, html), live])

    resp, increment = _publish(client, auth_headers, supa, html, replace_existing=True)

    assert resp.status_code == 200, resp.text
    assert resp.json()["website_id"] == OTHER_ID
    rows = supa.store["websites"]
    assert set(rows) == {DRAFT_ID, OTHER_ID}
    assert rows[OTHER_ID]["status"] == "published" and stamped_site_id(rows[OTHER_ID]["html_content"]) == OTHER_ID
    assert rows[DRAFT_ID]["status"] == "pending_payment" and rows[DRAFT_ID]["subdomain"] == f"draft-{DRAFT_ID}"
    increment.assert_not_awaited()  # a republish is not a new website


def test_another_account_s_draft_is_never_taken(client, auth_headers, test_user_id):
    html = stamp_site_id(_page(), DRAFT_ID)
    supa = _Supa([_draft("someone-else", html)])

    resp, _ = _publish(client, auth_headers, supa, html)

    rows = supa.store["websites"]
    assert rows[DRAFT_ID]["status"] == "pending_payment" and rows[DRAFT_ID]["user_id"] == "someone-else"
    if resp.status_code == 200:
        assert resp.json()["website_id"] != DRAFT_ID


def test_a_draft_already_live_is_not_promoted_twice(client, auth_headers, test_user_id):
    # After a payment has turned the draft live, the browser publishing the
    # page it holds is a republish of that site, not a second website.
    html = stamp_site_id(_page(), DRAFT_ID)
    supa = _Supa([_draft(test_user_id, html, status="published", subdomain="ujian-ikan-jeti")])

    resp, increment = _publish(client, auth_headers, supa, html)

    assert resp.status_code == 200, resp.text
    assert list(supa.store["websites"]) == [DRAFT_ID]
    increment.assert_not_awaited()
