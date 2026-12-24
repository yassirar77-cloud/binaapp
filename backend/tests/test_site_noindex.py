"""A site can be hidden from search engines without deleting it.

Junk test sites ("Vbbbb", "gggggg") are published on <name>.binaapp.my and
can sit in Google next to real merchants. ``websites.noindex`` (migration
078) makes the served page say "noindex" in a meta tag and a response
header and keeps it out of its sitemap. Nothing is deleted or unpublished,
the stored page is not changed, and the code works before the column
exists.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree

import pytest

from app.middleware import subdomain as mw

PAGE = (
    '<!DOCTYPE html><html lang="ms"><head><meta charset="utf-8"><title>Gggggg</title></head>'
    '<body><nav><a href="#menu">Menu</a></nav><section id="menu">menu</section><footer>f</footer></body></html>'
)
META = '<meta name="robots" content="noindex,nofollow">'


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

def test_noindex_meta_goes_first_in_the_head():
    out = mw._inject_noindex_meta(PAGE)
    assert out.count(META) == 1
    assert out.index('<head>') + len('<head>') == out.index(META)
    assert out.replace(META, "") == PAGE  # nothing else on the page changes


def test_an_existing_robots_tag_is_replaced_not_contradicted():
    page = PAGE.replace("<title>", '<meta content="index, follow" name="ROBOTS"><title>')
    out = mw._inject_noindex_meta(page)
    assert out.lower().count('name="robots"') == 1
    assert "index, follow" not in out and META in out


def test_a_page_without_a_head_still_gets_the_tag():
    assert mw._inject_noindex_meta("<body>hello</body>") == META + "<body>hello</body>"


def _plain_request(headers=None):
    from starlette.requests import Request

    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "headers": raw, "path": "/"})


def test_page_response_sends_the_header_on_200_and_on_304():
    resp = mw._page_response(PAGE, _plain_request(), "ws-1", noindex=True)
    assert resp.status_code == 200 and resp.headers["x-robots-tag"] == "noindex, nofollow"
    again = mw._page_response(PAGE, _plain_request({"If-None-Match": resp.headers["etag"]}), "ws-1", noindex=True)
    assert again.status_code == 304 and again.headers["x-robots-tag"] == "noindex, nofollow"


def test_an_ordinary_site_gets_no_robots_header():
    resp = mw._page_response(PAGE, _plain_request(), "ws-1")
    assert "x-robots-tag" not in resp.headers


# ---------------------------------------------------------------------------
# robots.txt and sitemap.xml
# ---------------------------------------------------------------------------

def test_hidden_site_robots_txt_allows_crawling_and_names_no_sitemap():
    """A crawler obeys "noindex" only if it may fetch the page, so a hidden
    site must NOT be disallowed (that would freeze its old listing)."""
    resp = mw._seo_file_response("/robots.txt", "gggggg", html=PAGE, noindex=True)
    body = resp.body.decode()
    assert "Disallow" not in body and "Allow: /" in body
    assert "Sitemap" not in body
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"


def test_hidden_site_sitemap_lists_nothing():
    resp = mw._seo_file_response("/sitemap.xml", "gggggg", html=PAGE, noindex=True)
    root = ElementTree.fromstring(resp.body.decode())
    assert len(list(root)) == 0
    ordinary = ElementTree.fromstring(mw._seo_file_response("/sitemap.xml", "kedaiali", html=PAGE).body.decode())
    assert len(list(ordinary)) == 2  # the page and its #menu section, as before


# ---------------------------------------------------------------------------
# The lookup: works before migration 078 (and 061) has been applied
# ---------------------------------------------------------------------------

class _FakeSupabase:
    """Answers like PostgREST: a select naming a column the table does not
    have raises; otherwise returns the row with the selected columns."""

    def __init__(self, row, missing=()):
        self.row, self.missing, self.selects = row, set(missing), []

    def table(self, name):
        assert name == "websites"
        return self

    def select(self, columns):
        self.selects.append(columns)
        self._columns = [c.strip() for c in columns.split(",")]
        return self

    def eq(self, column, value):
        assert (column, value) == ("subdomain", self.row["subdomain"])
        return self

    def limit(self, _n):
        return self

    def execute(self):
        for column in self._columns:
            if column in self.missing:
                raise Exception(f"{{'code': '42703', 'message': 'column websites.{column} does not exist'}}")
        return SimpleNamespace(data=[{c: self.row.get(c) for c in self._columns}])


ROW = {"id": "w-1", "user_id": "u-1", "name": "Gggggg", "subdomain": "gggggg", "site_domain": "binaapp.my", "noindex": True}


def test_lookup_reads_the_flag_when_the_column_exists():
    sb = _FakeSupabase(ROW)
    rows = asyncio.run(mw._lookup_website_row(sb, "gggggg"))
    assert rows[0]["noindex"] is True and rows[0]["site_domain"] == "binaapp.my"
    assert sb.selects == ["id, user_id, name, site_domain, noindex"]


def test_lookup_still_finds_the_site_before_the_migration_is_applied():
    sb = _FakeSupabase(ROW, missing={"noindex"})
    rows = asyncio.run(mw._lookup_website_row(sb, "gggggg"))
    assert rows == [{"id": "w-1", "user_id": "u-1", "name": "Gggggg", "site_domain": "binaapp.my"}]
    assert sb.selects == ["id, user_id, name, site_domain, noindex", "id, user_id, name, site_domain"]


def test_lookup_survives_both_optional_columns_missing():
    sb = _FakeSupabase(ROW, missing={"noindex", "site_domain"})
    rows = asyncio.run(mw._lookup_website_row(sb, "gggggg"))
    assert rows == [{"id": "w-1", "user_id": "u-1", "name": "Gggggg"}]
    assert sb.selects[-1] == "id, user_id, name"


def test_lookup_does_not_swallow_other_database_errors():
    class Down(_FakeSupabase):
        def execute(self):
            raise Exception("connection reset by peer")

    with pytest.raises(Exception, match="connection reset"):
        asyncio.run(mw._lookup_website_row(Down(ROW), "gggggg"))


# ---------------------------------------------------------------------------
# End to end through the middleware
# ---------------------------------------------------------------------------

def _serve(row, path="/", cached=False):
    if not cached:
        mw._website_lookup_cache.clear()
    request = SimpleNamespace(headers={"host": f"{row['subdomain']}.binaapp.my"}, url=SimpleNamespace(path=path, query=""))

    async def lookup(_sb, _sub):
        return [row]

    async def call_next(_req):
        return "NEXT"

    with patch.object(mw, "_get_supabase_client", return_value=object()), \
         patch.object(mw, "_lookup_website_row", side_effect=lookup) as looked_up, \
         patch.object(mw, "_check_website_lock", AsyncMock(return_value=False)), \
         patch.object(mw, "can_publish_subdomain", AsyncMock(return_value=True)), \
         patch.object(mw, "_fetch_html_from_storage", AsyncMock(return_value=PAGE)):
        response = asyncio.run(mw.subdomain_middleware(request, call_next))
    return response, looked_up.call_count


def test_a_hidden_site_is_served_with_the_tag_and_the_header():
    resp, _ = _serve(ROW)
    body = resp.body.decode()
    assert resp.status_code == 200  # still live: nothing deleted or unpublished
    assert body.count(META) == 1 and "<title>Gggggg</title>" in body and 'id="menu"' in body
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"


def test_the_flag_survives_the_lookup_cache():
    _serve(ROW)
    resp, lookups = _serve(ROW, cached=True)
    assert lookups == 0  # answered from the 60s cache
    assert META in resp.body.decode() and resp.headers["x-robots-tag"] == "noindex, nofollow"


@pytest.mark.parametrize("flag", [None, False, "absent"])
def test_an_ordinary_site_is_served_exactly_as_before(flag):
    row = {k: v for k, v in ROW.items() if k != "noindex"}
    if flag != "absent":
        row["noindex"] = flag
    resp, _ = _serve(row)
    assert resp.status_code == 200
    assert "noindex" not in resp.body.decode().lower()
    assert "x-robots-tag" not in resp.headers


def test_a_hidden_site_answers_robots_and_sitemap_without_advertising_itself():
    robots, _ = _serve(ROW, "/robots.txt")
    assert "Disallow" not in robots.body.decode() and "Sitemap" not in robots.body.decode()
    sitemap, _ = _serve(ROW, "/sitemap.xml")
    assert "<loc>" not in sitemap.body.decode()
    ordinary, _ = _serve({**ROW, "noindex": False}, "/sitemap.xml")
    assert "<loc>https://gggggg.binaapp.my/</loc>" in ordinary.body.decode()
