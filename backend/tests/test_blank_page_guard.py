"""No path may put a page that shows nothing over a merchant's site.

Follow-up to kedaifarzana (2026-12-25, tests/test_page_edit.py): the editor
was one of several writers. These cover the writers themselves.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.html_repair import repair_html
from app.services.storage_service import storage_service
from app.services.supabase_client import SupabaseService
from app.utils.html_balance import has_renderable_body, is_html_balanced

CUT_OFF = '<!DOCTYPE html><html lang="ms"><head><title>Kedai</title><style>.a{color:red}.b{border-ra'
WHOLE = "<!DOCTYPE html><html><head></head><body><h1>Kedai</h1></body></html>"


def _service():
    service = SupabaseService.__new__(SupabaseService)
    service.url, service.headers, service.service_key = "https://x.supabase.co", {}, "k"
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    ok = MagicMock(status_code=200, text="[1]")
    ok.json.return_value = [{"id": "w"}]
    client.patch, client.post = AsyncMock(return_value=ok), AsyncMock(return_value=ok)
    service._client = lambda: client
    return service, client


def test_auto_repair_makes_a_cut_off_page_balanced_but_empty():
    """Why the balance gate alone let a blank page through at publish."""
    repaired, _ = repair_html(CUT_OFF, context="t")
    assert is_html_balanced(repaired)[0]
    assert not has_renderable_body(repaired)


@pytest.mark.asyncio
async def test_database_write_is_refused():
    service, client = _service()
    assert await service.update_website("w", {"html_content": CUT_OFF, "status": "draft"}) is False
    client.patch.assert_not_awaited()
    assert await service.update_website("w", {"html_content": WHOLE}) is True
    assert await service.update_website("w", {"status": "draft"}) is True


@pytest.mark.asyncio
async def test_storage_write_is_refused():
    service, client = _service()
    html = "text/html; charset=utf-8"
    assert await service.upload_file("websites", "kedai/index.html", CUT_OFF.encode(), html) is None
    client.post.assert_not_awaited()
    assert await service.upload_file("websites", "kedai/index.html", WHOLE.encode(), html)
    assert await service.upload_file("websites", "kedai/.deleted", b"deleted", "text/plain")


@pytest.mark.asyncio
async def test_storage_service_says_so():
    with patch.object(storage_service.supabase, "upload_file", new=AsyncMock()) as upload:
        with pytest.raises(ValueError):
            await storage_service.publish_website("kedai", CUT_OFF, "w-1", "u-1")
    upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_direct_site_file_write_is_refused():
    from app.main import _site_file_put

    with patch("app.main.httpx.AsyncClient") as client:
        with pytest.raises(RuntimeError):
            await _site_file_put("kedai/index.html", CUT_OFF)
    client.assert_not_called()


@pytest.mark.parametrize("query", ["", "?force=true"])
def test_first_publish_is_refused_even_when_forced(client, auth_headers, query):
    resp = client.post(
        f"/api/publish{query}",
        headers=auth_headers,
        json={"html_content": CUT_OFF, "subdomain": "kedaiujian", "project_name": "Kedai"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"] == "page_empty"


def test_a_build_with_only_our_own_buttons_is_blank():
    """Draft f5e5177f (2026-09-18): 105,891 chars, a WhatsApp button and a QR."""
    from app.services.page_edit import is_blank_build

    button = '<a href="https://wa.me/60123456789"><span>x</span></a><img src="qr.png">'
    assert is_blank_build(f"<html><head><style>h1 {{}}</style></head>{button}</body></html>")
    assert is_blank_build(f"<html><head></head><body>{button}</body></html>")
    assert is_blank_build("")
    assert not is_blank_build(WHOLE)
