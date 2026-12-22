"""The "site not found" pages print a name taken from the URL: never as markup."""
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from fastapi.testclient import TestClient

from app import main
from app.middleware.subdomain import _get_not_found_html

PAYLOAD = "<img src=x onerror=alert(1)>"


def _get(name, *, query_error=None):
    db = MagicMock()
    query = db.table.return_value.select.return_value.eq.return_value.eq.return_value
    query.execute.return_value.data = []
    query.execute.side_effect = query_error
    db.storage.from_.return_value.download.side_effect = Exception("missing")
    with patch.object(main, "supabase", db):
        return TestClient(main.app).get("/api/site/" + quote(name, safe=""))


def test_api_site_404_escapes_the_name():
    res = _get(PAYLOAD)
    assert res.status_code == 404
    assert "<img" not in res.text
    assert "&lt;img src=x onerror=alert(1)&gt;.binaapp.my" in res.text


def test_api_site_404_still_names_an_ordinary_site():
    res = _get("kedai-ali")
    assert res.status_code == 404
    assert "kedai-ali.binaapp.my" in res.text


def test_api_site_error_does_not_echo_the_exception():
    res = _get("kedai-ali", query_error=RuntimeError(f"bad value {PAYLOAD}"))
    assert res.status_code == 500
    assert "<img" not in res.text and "bad value" not in res.text


def test_subdomain_host_404_escapes_both_parts():
    page = _get_not_found_html(PAYLOAD, "<b>evil</b>")
    assert "<img" not in page and "<b>" not in page
