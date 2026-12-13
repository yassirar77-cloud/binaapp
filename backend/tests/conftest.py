"""
Shared pytest fixtures and mocks for BinaApp backend tests.

Provides:
- Mock Supabase client (intercepts all .table() calls)
- FastAPI TestClient fixture
- Fake JWT tokens for authenticated requests
- Mock environment variables
"""

import os
import pytest
from unittest.mock import AsyncMock, MagicMock
from datetime import datetime, timedelta

# Set test environment variables BEFORE any app imports
os.environ.setdefault("SUPABASE_URL", "https://test.supabase.co")
os.environ.setdefault("SUPABASE_ANON_KEY", "test-anon-key")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-testing-only")
os.environ.setdefault("SUPABASE_JWT_SECRET", "test-supabase-jwt-secret")
os.environ.setdefault("STRIPE_SECRET_KEY", "sk_test_fake")
os.environ.setdefault("STRIPE_WEBHOOK_SECRET", "whsec_test_fake")
os.environ.setdefault("DEEPSEEK_API_KEY", "test-deepseek-key")
os.environ.setdefault("APP_ENV", "testing")
# The two-pass critique gate renders screenshots and calls a vision model;
# tests that exercise it patch it explicitly. Everywhere else it stays off
# so no test reaches for a browser or the network.
os.environ.setdefault("DESIGN_CRITIQUE_ENABLED", "false")
os.environ.setdefault("DESIGN_PLAN_STORE_ENABLED", "false")
# The post-generation image check calls a vision model; tests that cover it
# enable it and mock the call.
os.environ.setdefault("IMAGE_CHECK_ENABLED", "false")
# The generator tests below were written against the freeform pipeline (the
# model writes the page, the guards repair it). Production composes pages
# from the merchant's data by default (BINAAPP_PAGE_MODE=deterministic);
# the composed path's own tests (test_sections_compose.py) set the mode
# explicitly, and test_page_mode_flag checks the production default.
os.environ.setdefault("BINAAPP_PAGE_MODE", "freeform")
# The visual QA gate renders every generated page in a browser and calls a
# vision model; its own tests (test_visual_gate.py) turn it on explicitly.
os.environ.setdefault("VISUAL_GATE_MODE", "off")
# Site-document generations measure each concept in a browser; the browser
# checks have their own test (test_sitedoc_preview.py) and stay off elsewhere.
os.environ.setdefault("SITEDOC_PREVIEW_CHECKS", "false")


def generation_auth(user_id: str = "u-1", email: str = "") -> dict:
    """Authorization header for /api/generate/start and /refine, which take
    the merchant from a verified token (never the body)."""
    from app.core.security import create_access_token
    return {"Authorization": f"Bearer {create_access_token(data={'sub': user_id, 'email': email})}"}


@pytest.fixture(autouse=True)
def _reset_generation_rate_windows():
    """Generation rate limits live in process memory; no test may inherit
    another's starts."""
    from app.services.generation_access import reset_windows
    reset_windows()
    yield
    reset_windows()


@pytest.fixture
def mock_settings():
    """Provide test settings without touching real config."""
    from app.core.config import settings
    return settings


@pytest.fixture
def jwt_secret():
    """The JWT secret used in tests."""
    return os.environ["JWT_SECRET_KEY"]


@pytest.fixture
def supabase_jwt_secret():
    """The Supabase JWT secret used in tests."""
    return os.environ["SUPABASE_JWT_SECRET"]


@pytest.fixture
def test_user_id():
    return "test-user-id-12345"


@pytest.fixture
def test_user_email():
    return "testuser@example.com"


@pytest.fixture
def valid_token(test_user_id, test_user_email):
    """Create a valid JWT token for testing."""
    from app.core.security import create_access_token
    return create_access_token(data={"sub": test_user_id, "email": test_user_email})


@pytest.fixture
def expired_token(test_user_id, test_user_email):
    """Create an expired JWT token for testing."""
    from app.core.security import create_access_token
    return create_access_token(
        data={"sub": test_user_id, "email": test_user_email},
        expires_delta=timedelta(seconds=-1),
    )


@pytest.fixture
def valid_supabase_token(test_user_id, test_user_email, supabase_jwt_secret):
    """Create a valid Supabase-style JWT token."""
    from jose import jwt

    payload = {
        "sub": test_user_id,
        "email": test_user_email,
        "aud": "authenticated",
        "exp": datetime.utcnow() + timedelta(hours=1),
        "iat": datetime.utcnow(),
    }
    return jwt.encode(payload, supabase_jwt_secret, algorithm="HS256")


@pytest.fixture
def auth_headers(valid_token):
    """HTTP headers with a valid Bearer token."""
    return {"Authorization": f"Bearer {valid_token}"}


@pytest.fixture
def mock_supabase_table():
    """
    Mock Supabase table operations.

    Returns a factory that creates chainable mock table objects.
    Usage in tests:
        table = mock_supabase_table(data=[{"id": "1", "name": "test"}])
        with patch("app.core.supabase.get_supabase_client") as mock_client:
            mock_client.return_value.table.return_value = table
    """

    def _factory(data=None, error=None):
        mock_response = MagicMock()
        mock_response.data = data or []
        mock_response.error = error

        # Create a chainable mock
        table_mock = MagicMock()
        for method in [
            "select", "insert", "update", "delete", "upsert",
            "eq", "neq", "gt", "gte", "lt", "lte",
            "like", "ilike", "is_", "in_",
            "order", "limit", "offset", "range",
            "single", "maybeSingle",
        ]:
            getattr(table_mock, method).return_value = table_mock

        table_mock.execute.return_value = mock_response
        return table_mock

    return _factory


@pytest.fixture
def mock_supabase_service():
    """Mock the supabase_service used in auth endpoints."""
    mock = AsyncMock()
    mock.create_user = AsyncMock()
    mock.create_user_profile = AsyncMock()
    mock.delete_user = AsyncMock(return_value=True)
    mock.create_verification_code = AsyncMock(return_value=True)
    mock.sign_in = AsyncMock()
    mock.get_user = AsyncMock()
    mock.get_user_subscription = AsyncMock()
    mock.get_user_websites = AsyncMock()
    mock.update_subscription = AsyncMock()
    return mock


@pytest.fixture
def client():
    """FastAPI TestClient for integration tests."""
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app)


@pytest.fixture(autouse=True)
def _no_ops_alert_delivery(monkeypatch):
    """Alerts are recorded and formatted in tests, never delivered: no
    Supabase insert, no Telegram call (tests/test_ops_alerts.py covers
    delivery with fakes)."""
    from app.services import ops_alerts
    delivered = []

    async def _fake_deliver(kind, text, row):
        delivered.append((kind, text, row))
    monkeypatch.setattr(ops_alerts, "_deliver", _fake_deliver)
    monkeypatch.setattr(ops_alerts, "_recent", {})
    return delivered


@pytest.fixture(autouse=True)
def _no_version_history_network(monkeypatch):
    """Version snapshots are taken on every page overwrite; in tests the
    table is an in-memory no-op so no save path reaches for Supabase
    (tests/test_website_versions.py installs its own fake table)."""
    from app.services import website_versions

    async def _select(params):
        return []

    async def _insert(row):
        return None

    async def _delete(ids):
        return None

    async def _update(version_id, website_id, data):
        return None

    monkeypatch.setattr(website_versions, "_select", _select)
    monkeypatch.setattr(website_versions, "_insert", _insert)
    monkeypatch.setattr(website_versions, "_delete", _delete)
    monkeypatch.setattr(website_versions, "_update", _update)
