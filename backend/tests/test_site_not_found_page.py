"""/api/site/{name} redirects to the site's own host, and the "site not found"
page prints a name taken from the URL: never as markup."""
from unittest.mock import patch
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app import main
from app.middleware.subdomain import _get_not_found_html

PAYLOAD = "<img src=x onerror=alert(1)>"


def _get(name):
    return TestClient(main.app).get("/api/site/" + quote(name, safe=""), follow_redirects=False)


@pytest.mark.parametrize("name", ["kedai-ali", "Kedai-Ali", " kedai-ali "])
def test_api_site_redirects_to_the_sites_own_address(name):
    res = _get(name)
    assert res.status_code == 302
    assert res.headers["location"] == "https://kedai-ali.binaapp.my"


def test_api_site_never_touches_the_database():
    with patch.object(main, "supabase", None):
        assert _get("kedai-ali").status_code == 302


@pytest.mark.parametrize("name", ["evil.com#", "evil.com?", "evil.com\\", "user@evil.com", "a.b", "-ali", "kedai\nali"])
def test_api_site_cannot_redirect_anywhere_else(name):
    res = _get(name)
    assert res.status_code == 404
    assert "location" not in res.headers


def test_api_site_404_escapes_the_name():
    res = _get(PAYLOAD)
    assert res.status_code == 404
    assert "<img" not in res.text
    assert "&lt;img src=x onerror=alert(1)&gt;.binaapp.my" in res.text


def test_subdomain_host_404_escapes_both_parts():
    page = _get_not_found_html(PAYLOAD, "<b>evil</b>")
    assert "<img" not in page and "<b>" not in page
