"""
Regression tests for the security hotfix.

Each class pins one hole that was open on main:

* maintenance, diagnostic and "admin" routes that took no credentials, or
  accepted any signed-up merchant;
* merchant data and merchant actions reachable without being that merchant;
* upload routes that needed no login and believed the browser's label;
* the founder page's client-side password (now a backend admin check);
* cron task routes that were open because their secret was never read;
* the inbound email webhook, an open relay into the support mailbox.

The last test freezes the set of routes that carry no credentials at all,
so a new unauthenticated route cannot be added without someone looking.
"""

import io
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core import upload_safety
from app.core.security import create_access_token
from app.core.supabase import get_supabase_client
from app.main import app

ADMIN_EMAIL = "boss@example.com"
OWNER_ID = "11111111-1111-1111-1111-111111111111"
OTHER_ID = "22222222-2222-2222-2222-222222222222"
WEBSITE_ID = "33333333-3333-3333-3333-333333333333"
RIDER_ID = "44444444-4444-4444-4444-444444444444"
ORDER_ID = "55555555-5555-5555-5555-555555555555"


def bearer(user_id: str, email: str = "merchant@example.com") -> dict:
    token = create_access_token(data={"sub": user_id, "email": email})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def admin_setup(monkeypatch):
    """One known admin (by email); nobody is admin by role."""
    from app.services.subscription_service import subscription_service

    async def not_admin(_user_id):
        return False

    monkeypatch.setenv("ADMIN_EMAILS", ADMIN_EMAIL)
    monkeypatch.setattr(subscription_service, "_is_admin", not_admin)
    monkeypatch.delenv("CRON_SECRET", raising=False)
    monkeypatch.delenv("EMAIL_WEBHOOK_SECRET", raising=False)
    upload_safety.ledger.reset()
    yield
    upload_safety.ledger.reset()


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def merchant():
    return bearer(OTHER_ID)


@pytest.fixture
def admin():
    return bearer("admin-1", ADMIN_EMAIL)


# ---------------------------------------------------------------------------
# 1. Admin-style routes
# ---------------------------------------------------------------------------

ADMIN_ROUTES = [
    # websites.py maintenance and diagnostics (had no auth at all)
    ("POST", "/api/v1/websites/fix-all-widgets"),
    ("GET", f"/api/v1/websites/{WEBSITE_ID}/health"),
    ("POST", f"/api/v1/websites/{WEBSITE_ID}/repair-delivery"),
    ("POST", "/api/v1/websites/repair-all-delivery"),
    ("POST", "/api/v1/websites/admin/sync-storage-db"),
    ("GET", "/api/v1/websites/admin/check-website/some-shop"),
    ("GET", "/api/v1/websites/admin/orphan-check"),
    ("POST", "/api/v1/websites/admin/fix-orphans"),
    ("GET", "/api/v1/websites/health/data-integrity"),
    # main.py
    ("GET", "/api/admin/migration-sql"),
    ("POST", "/api/v1/admin/republish-websites"),  # was: any signed-in user
    ("GET", "/api/keys"),
    ("GET", "/api/test-ai"),
    ("GET", "/api/usage"),
    # diagnostics that run a subprocess, message Telegram, bill ToyyibPay or call a model
    ("GET", "/health/detailed"),
    ("POST", "/health/trigger"),
    ("GET", "/health/telegram-test"),
    ("GET", "/api/v1/payments/test"),
    ("GET", "/api/v1/payments/test-credentials"),
    ("GET", "/api/chat/test"),
    ("POST", "/api/v2/generate-test"),
    ("POST", "/api/v2/generate-test/preview"),
    # support mailbox (was: any signed-in user)
    ("GET", "/api/v1/email/threads"),
    ("GET", "/api/v1/email/threads/t-1"),
    ("POST", "/api/v1/email/threads/t-1/reply"),
    ("PUT", "/api/v1/email/threads/t-1/status"),
    ("GET", "/api/v1/email/escalations"),
    ("POST", "/api/v1/email/escalations/e-1/acknowledge"),
    ("GET", "/api/v1/email/settings"),
    ("PUT", "/api/v1/email/settings"),
    ("GET", "/api/v1/email/analytics"),
    # mailbox polling controls (was: any signed-in user)
    ("GET", "/api/v1/email/polling/status"),
    ("POST", "/api/v1/email/polling/start"),
    ("POST", "/api/v1/email/polling/stop"),
    ("POST", "/api/v1/email/polling/restart"),
    ("POST", "/api/v1/email/polling/trigger"),
    ("GET", "/api/v1/email/polling/test-connection"),
    # founder sign-in check
    ("GET", "/api/v1/me/admin"),
]


class TestAdminRoutes:
    @pytest.mark.parametrize("method,path", ADMIN_ROUTES)
    def test_no_token_is_401(self, client, method, path):
        response = client.request(method, path, json={})
        assert response.status_code == 401, response.text

    @pytest.mark.parametrize("method,path", ADMIN_ROUTES)
    def test_garbage_token_is_401(self, client, method, path):
        response = client.request(method, path, json={}, headers={"Authorization": "Bearer not-a-token"})
        assert response.status_code == 401, response.text

    @pytest.mark.parametrize("method,path", ADMIN_ROUTES)
    def test_signed_in_merchant_is_403(self, client, merchant, method, path):
        response = client.request(method, path, json={}, headers=merchant)
        assert response.status_code == 403, response.text

    def test_merchant_claiming_admin_email_in_other_case_is_still_matched_by_token_only(self, client):
        # The email comes from the verified token, never from the request.
        headers = bearer(OTHER_ID, "merchant@example.com")
        response = client.get("/api/keys", headers=headers, params={"email": ADMIN_EMAIL})
        assert response.status_code == 403

    @pytest.mark.parametrize("path", ["/api/keys", "/api/test-ai", "/api/admin/migration-sql", "/api/v1/me/admin"])
    def test_admin_is_let_through(self, client, admin, path):
        response = client.get(path, headers=admin)
        assert response.status_code == 200, response.text

    def test_admin_by_role_is_let_through(self, client, monkeypatch):
        from app.services.subscription_service import subscription_service

        async def is_admin(user_id):
            return user_id == "role-admin"

        monkeypatch.setattr(subscription_service, "_is_admin", is_admin)
        assert client.get("/api/v1/me/admin", headers=bearer("role-admin", "x@example.com")).status_code == 200

    def test_public_health_checks_stay_public(self, client):
        # Render's health check and the uptime monitor must keep working.
        assert client.get("/health").status_code == 200
        assert client.get("/api/health").status_code == 200


# ---------------------------------------------------------------------------
# Cron task routes
# ---------------------------------------------------------------------------

TASK_ROUTES = [
    "/api/v1/tasks/subscription-reminders",
    "/api/v1/tasks/cleanup-expired-addons",
    "/api/v1/tasks/reset-monthly-usage",
]


class TestCronTasks:
    @pytest.mark.parametrize("path", TASK_ROUTES)
    def test_open_request_is_refused_even_with_no_secret_configured(self, client, path):
        # The old guard let everyone in when CRON_SECRET was unset, and it
        # was always unset because it was read from the wrong place.
        assert client.post(path).status_code == 401

    @pytest.mark.parametrize("path", TASK_ROUTES)
    def test_wrong_secret_is_refused(self, client, monkeypatch, path):
        monkeypatch.setenv("CRON_SECRET", "right-secret")
        assert client.post(path, headers={"X-Cron-Secret": "wrong"}).status_code == 401
        assert client.post(path, headers={"X-Cron-Secret": ""}).status_code == 401

    @pytest.mark.parametrize("path", TASK_ROUTES)
    def test_merchant_is_403(self, client, merchant, path):
        assert client.post(path, headers=merchant).status_code == 403

    def test_secret_from_process_environment_is_accepted(self, client, monkeypatch):
        monkeypatch.setenv("CRON_SECRET", "right-secret")
        response = client.post("/api/v1/tasks/reset-monthly-usage", headers={"X-Cron-Secret": "right-secret"})
        assert response.status_code == 200

    def test_admin_is_accepted(self, client, admin):
        assert client.post("/api/v1/tasks/reset-monthly-usage", headers=admin).status_code == 200


# ---------------------------------------------------------------------------
# Inbound email webhook
# ---------------------------------------------------------------------------

class TestEmailWebhook:
    EMAIL = {"from": "victim@example.com", "subject": "hi", "text": "hello"}

    @pytest.fixture
    def processed(self, monkeypatch):
        from app.api.v1.endpoints import email_support

        calls = []

        async def fake_process(**kwargs):
            calls.append(kwargs)

        monkeypatch.setattr(email_support.ai_email_support, "process_incoming_email", fake_process)
        return calls

    def test_disabled_when_no_secret_is_configured(self, client, processed):
        response = client.post("/api/v1/email/webhook", json=self.EMAIL)
        assert response.status_code == 503
        assert processed == []

    def test_wrong_or_missing_secret_is_401(self, client, monkeypatch, processed):
        monkeypatch.setenv("EMAIL_WEBHOOK_SECRET", "s3cret")
        assert client.post("/api/v1/email/webhook", json=self.EMAIL).status_code == 401
        assert client.post("/api/v1/email/webhook?token=nope", json=self.EMAIL).status_code == 401
        assert client.post("/api/v1/email/webhook", json=self.EMAIL, headers={"X-Webhook-Secret": "nope"}).status_code == 401
        assert processed == []

    def test_header_or_url_token_is_accepted(self, client, monkeypatch, processed):
        monkeypatch.setenv("EMAIL_WEBHOOK_SECRET", "s3cret")
        assert client.post("/api/v1/email/webhook", json=self.EMAIL, headers={"X-Webhook-Secret": "s3cret"}).status_code == 200
        assert client.post("/api/v1/email/webhook?token=s3cret", json=self.EMAIL).status_code == 200
        assert len(processed) == 2
        assert processed[0]["sender_email"] == "victim@example.com"


# ---------------------------------------------------------------------------
# Cross-merchant access
# ---------------------------------------------------------------------------

def _table(data):
    response = MagicMock()
    response.data = data
    response.error = None
    table = MagicMock()
    for method in ("select", "insert", "update", "delete", "eq", "in_", "is_", "order", "limit", "gte"):
        getattr(table, method).return_value = table
    table.execute.return_value = response
    return table


class OwnedWebsites:
    """A ``websites`` table that answers ownership the way the API asks:
    ``.eq("id", …).eq("user_id", …)`` returns a row only for the owner."""

    def __init__(self, owner_by_website):
        self.owner_by_website = owner_by_website

    def table(self):
        owners = self.owner_by_website
        filters = {}
        table = MagicMock()

        def eq(column, value):
            filters[column] = str(value)
            return table

        def execute():
            response = MagicMock()
            website_id = filters.get("id")
            user_id = filters.get("user_id")
            if user_id is not None and website_id is not None:
                response.data = [{"id": website_id}] if owners.get(website_id) == user_id else []
            elif user_id is not None:
                response.data = [{"id": w} for w, o in owners.items() if o == user_id]
            elif website_id is not None:
                response.data = [{"id": website_id, "user_id": owners[website_id]}] if website_id in owners else []
            else:
                response.data = []
            return response

        table.eq.side_effect = eq
        for method in ("select", "limit", "order"):
            getattr(table, method).return_value = table
        table.execute.side_effect = execute
        return table


@pytest.fixture
def shop():
    """One website owned by OWNER_ID, with one rider and one order."""
    websites = OwnedWebsites({WEBSITE_ID: OWNER_ID})
    riders = _table([{
        "id": RIDER_ID, "name": "Ali", "phone": "0192745521", "email": None, "photo_url": None,
        "vehicle_type": "motorcycle", "vehicle_plate": "WXY 1234", "vehicle_model": None,
        "website_id": WEBSITE_ID, "is_active": True, "is_online": True,
        "current_latitude": None, "current_longitude": None, "last_location_update": None,
        "total_deliveries": 0, "rating": 5.0, "total_ratings": 0,
        "created_at": "2026-01-01T00:00:00+00:00",
    }])
    orders = _table([{"id": ORDER_ID, "order_number": "BNA-1", "website_id": WEBSITE_ID, "status": "pending"}])
    supabase = MagicMock()
    supabase.table.side_effect = lambda name: {
        "websites": websites.table(),
        "riders": riders,
        "delivery_orders": orders,
    }.get(name, _table([]))
    app.dependency_overrides[get_supabase_client] = lambda: supabase
    try:
        yield {"supabase": supabase, "riders": riders, "orders": orders}
    finally:
        app.dependency_overrides.pop(get_supabase_client, None)


RIDER_WRITES = [
    ("PUT", f"/api/v1/delivery/website/{WEBSITE_ID}/riders/{RIDER_ID}", {"name": "Hijacked"}),
    ("PUT", f"/api/v1/delivery/website/{WEBSITE_ID}/riders/{RIDER_ID}/status", {"status": "inactive"}),
    ("DELETE", f"/api/v1/delivery/website/{WEBSITE_ID}/riders/{RIDER_ID}", None),
]


class TestCrossMerchantDelivery:
    @pytest.mark.parametrize("method,path,body", RIDER_WRITES)
    def test_rider_writes_need_a_login(self, client, shop, method, path, body):
        assert client.request(method, path, json=body).status_code == 401
        shop["riders"].update.assert_not_called()
        shop["riders"].delete.assert_not_called()

    @pytest.mark.parametrize("method,path,body", RIDER_WRITES)
    def test_another_merchant_cannot_touch_my_riders(self, client, shop, method, path, body):
        response = client.request(method, path, json=body, headers=bearer(OTHER_ID))
        assert response.status_code == 403, response.text
        shop["riders"].update.assert_not_called()
        shop["riders"].delete.assert_not_called()

    @pytest.mark.parametrize("method,path,body", RIDER_WRITES)
    def test_the_owner_still_can(self, client, shop, method, path, body):
        response = client.request(method, path, json=body, headers=bearer(OWNER_ID))
        assert response.status_code == 200, response.text

    def test_business_orders_need_a_login(self, client, shop):
        assert client.get(f"/api/v1/delivery/orders/business/{OWNER_ID}").status_code == 401

    def test_business_orders_are_only_my_own(self, client, shop):
        response = client.get(f"/api/v1/delivery/orders/business/{OWNER_ID}", headers=bearer(OTHER_ID))
        assert response.status_code == 403
        shop["orders"].select.assert_not_called()

    def test_business_orders_for_myself_still_work(self, client, shop):
        shop["orders"].execute.return_value.data = []
        response = client.get(f"/api/v1/delivery/orders/business/{OWNER_ID}", headers=bearer(OWNER_ID))
        assert response.status_code == 200
        assert response.json() == []

    def test_assign_rider_needs_a_login(self, client, shop):
        response = client.put(f"/api/v1/delivery/orders/{ORDER_ID}/assign-rider", json={"rider_id": RIDER_ID})
        assert response.status_code == 401
        shop["orders"].update.assert_not_called()

    def test_another_merchant_cannot_assign_riders_to_my_order(self, client, shop):
        response = client.put(
            f"/api/v1/delivery/orders/{ORDER_ID}/assign-rider",
            json={"rider_id": RIDER_ID},
            headers=bearer(OTHER_ID),
        )
        assert response.status_code == 403, response.text
        shop["orders"].update.assert_not_called()


class TestCrossMerchantLegacyRoutes:
    """Routes defined in main.py that use the module-level Supabase client."""

    @pytest.fixture
    def legacy(self, monkeypatch):
        import app.main as main

        websites = OwnedWebsites({WEBSITE_ID: OWNER_ID})
        orders = _table([{"id": ORDER_ID, "website_id": WEBSITE_ID, "order_number": "ORD-ABCD1234", "status": "confirmed"}])
        conversations = _table([{"id": "c-1", "customer_name": "Siti", "customer_phone": "0192745521"}])
        supabase = MagicMock()
        supabase.table.side_effect = lambda name: {
            "websites": websites.table(),
            "delivery_orders": orders,
            "chat_conversations": conversations,
        }.get(name, _table([]))
        monkeypatch.setattr(main, "supabase", supabase)
        return {"orders": orders, "conversations": conversations}

    def test_order_status_needs_a_login(self, client, legacy):
        response = client.put("/api/orders/ORD-ABCD1234/status", json={"status": "cancelled"})
        assert response.status_code == 401
        legacy["orders"].update.assert_not_called()

    def test_another_merchant_cannot_change_my_order(self, client, legacy):
        response = client.put("/api/orders/ORD-ABCD1234/status", json={"status": "cancelled"}, headers=bearer(OTHER_ID))
        assert response.status_code == 403
        legacy["orders"].update.assert_not_called()

    def test_the_owner_can_change_their_order(self, client, legacy):
        response = client.put("/api/orders/ORD-ABCD1234/status", json={"status": "confirmed"}, headers=bearer(OWNER_ID))
        assert response.status_code == 200, response.text
        legacy["orders"].update.assert_called_once()

    def test_unknown_order_is_404_for_a_signed_in_user(self, client, legacy):
        legacy["orders"].execute.return_value.data = []
        response = client.put("/api/orders/ORD-NOPE/status", json={"status": "confirmed"}, headers=bearer(OWNER_ID))
        assert response.status_code == 404

    def test_conversation_list_needs_a_login(self, client, legacy):
        assert client.get(f"/api/chat/website/{WEBSITE_ID}/conversations").status_code == 401

    def test_another_merchant_cannot_read_my_customers(self, client, legacy):
        response = client.get(f"/api/chat/website/{WEBSITE_ID}/conversations", headers=bearer(OTHER_ID))
        assert response.status_code == 403
        assert "Siti" not in response.text
        legacy["conversations"].select.assert_not_called()

    def test_the_owner_reads_their_conversations(self, client, legacy):
        response = client.get(f"/api/chat/website/{WEBSITE_ID}/conversations", headers=bearer(OWNER_ID))
        assert response.status_code == 200
        assert response.json()["conversations"][0]["id"] == "c-1"


# ---------------------------------------------------------------------------
# 2. Uploads
# ---------------------------------------------------------------------------

def image_bytes(fmt: str = "PNG", size=(32, 24)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, format=fmt)
    return buffer.getvalue()


SVG = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(1)</script></svg>'
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
PHP = b"<?php system($_GET['c']); ?>"
HTML = b"<!doctype html><script>alert(document.cookie)</script>"
GIF = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
EXE = b"MZ\x90\x00" + b"\x00" * 64
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + PHP  # right signature, not an image


@pytest.fixture
def cloud(monkeypatch):
    """Cloudinary configured, with the network call recorded instead of made."""
    import app.api.upload as upload

    calls = []

    def fake_upload(data, **kwargs):
        calls.append({"data": data, **kwargs})
        return {
            "secure_url": f"https://res.cloudinary.com/demo/image/upload/{kwargs['folder']}/{kwargs['public_id']}.png",
            "public_id": f"{kwargs['folder']}/{kwargs['public_id']}",
        }

    monkeypatch.setattr(upload, "CLOUDINARY_CLOUD_NAME", "demo")
    monkeypatch.setattr(upload.cloudinary.uploader, "upload", fake_upload)
    return calls


def post_image(client, headers, data, filename="photo.png", content_type="image/png", path="/api/upload-image"):
    field = "files" if path == "/api/upload" else "file"
    return client.post(path, files={field: (filename, data, content_type)}, headers=headers)


class TestUploadAuth:
    @pytest.mark.parametrize("path,field", [("/api/upload", "files"), ("/api/upload-image", "file"), ("/api/upload-images", "hero")])
    def test_upload_needs_a_login(self, client, cloud, path, field):
        response = client.post(path, files={field: ("a.png", image_bytes(), "image/png")})
        assert response.status_code == 401
        assert cloud == []

    @pytest.mark.parametrize("path,field", [("/api/upload", "files"), ("/api/upload-image", "file"), ("/api/upload-images", "hero")])
    def test_a_forged_token_is_refused(self, client, cloud, path, field):
        response = client.post(
            path,
            files={field: ("a.png", image_bytes(), "image/png")},
            headers={"Authorization": "Bearer forged.token.value"},
        )
        assert response.status_code == 401
        assert cloud == []

    def test_refusal_happens_before_the_body_is_read(self):
        from app.api.upload import early_refusal

        # no token: refused whatever the size
        assert early_refusal("POST", "/api/upload-image", {"content-length": "10"})[0] == 401
        assert early_refusal("POST", "/api/upload-image", {"authorization": "Bearer ", "content-length": "10"})[0] == 401
        assert early_refusal("POST", "/api/upload", {"authorization": "Basic abc", "content-length": "10"})[0] == 401
        # token present: the declared size is checked next
        token = {"authorization": "Bearer abc"}
        assert early_refusal("POST", "/api/upload-image", {**token, "content-length": str(5 * 1024 ** 3)})[0] == 413
        assert early_refusal("POST", "/api/upload-image", token)[0] == 411
        assert early_refusal("POST", "/api/upload-image", {**token, "content-length": "abc"})[0] == 400
        assert early_refusal("POST", "/api/upload-image", {**token, "content-length": "2048"}) is None
        # other routes are none of its business
        assert early_refusal("POST", "/api/v1/chat/messages/upload-image", {}) is None
        assert early_refusal("GET", "/api/upload-image", {}) is None

    def test_the_refusal_is_readable_cross_origin(self, client, cloud):
        response = client.post(
            "/api/upload-image",
            files={"file": ("a.png", image_bytes(), "image/png")},
            headers={"Origin": "https://www.binaapp.my"},
        )
        assert response.status_code == 401
        assert response.headers.get("access-control-allow-origin") == "https://www.binaapp.my"


class TestUploadContents:
    def test_a_real_image_is_stored(self, client, cloud):
        response = post_image(client, bearer(OWNER_ID), image_bytes("PNG"))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["success"] is True
        assert body["url"].startswith("https://res.cloudinary.com/")
        assert set(body) >= {"success", "url", "filename", "cloudinary_public_id"}
        assert len(cloud) == 1

    @pytest.mark.parametrize("fmt,ext", [("JPEG", "jpg"), ("PNG", "png"), ("WEBP", "webp")])
    def test_jpeg_png_and_webp_are_the_accepted_formats(self, client, cloud, fmt, ext):
        # The browser's label is ignored: a JPEG labelled as text is still a JPEG.
        response = post_image(client, bearer(OWNER_ID), image_bytes(fmt), content_type="text/plain")
        assert response.status_code == 200, response.text
        assert response.json()["filename"].endswith(f".{ext}")

    @pytest.mark.parametrize(
        "name,data",
        [("svg", SVG), ("pdf", PDF), ("php", PHP), ("html", HTML), ("gif", GIF), ("exe", EXE)],
    )
    def test_anything_else_is_refused_whatever_it_claims_to_be(self, client, cloud, name, data):
        response = post_image(client, bearer(OWNER_ID), data, filename="photo.png", content_type="image/png")
        assert response.status_code == 415, response.text
        assert cloud == []

    def test_an_image_signature_on_a_script_is_refused(self, client, cloud):
        response = post_image(client, bearer(OWNER_ID), FAKE_PNG)
        assert response.status_code == 400
        assert cloud == []

    def test_a_truncated_image_is_refused(self, client, cloud):
        response = post_image(client, bearer(OWNER_ID), image_bytes("PNG", (64, 64))[:60])
        assert response.status_code == 400
        assert cloud == []

    def test_an_empty_file_is_refused(self, client, cloud):
        assert post_image(client, bearer(OWNER_ID), b"").status_code == 400
        assert cloud == []

    def test_size_is_enforced_on_the_bytes_received(self, client, cloud, monkeypatch):
        monkeypatch.setenv("UPLOAD_MAX_BYTES", "1024")
        big = image_bytes("PNG") + b"\x00" * 4096
        response = post_image(client, bearer(OWNER_ID), big)
        assert response.status_code == 413
        assert cloud == []

    def test_a_decompression_bomb_is_refused(self, client, cloud, monkeypatch):
        monkeypatch.setenv("UPLOAD_MAX_PIXELS", "10000")
        response = post_image(client, bearer(OWNER_ID), image_bytes("PNG", (400, 400)))
        assert response.status_code == 413
        assert cloud == []

    def test_refusals_do_not_echo_server_internals(self, client, cloud, monkeypatch):
        import app.api.upload as upload

        def boom(data, **kwargs):
            raise RuntimeError("cloudinary api_secret=abc123 rejected the request")

        monkeypatch.setattr(upload.cloudinary.uploader, "upload", boom)
        response = post_image(client, bearer(OWNER_ID), image_bytes())
        assert response.status_code == 502
        assert "abc123" not in response.text
        assert "api_secret" not in response.text


class TestUploadNaming:
    @pytest.mark.parametrize(
        "filename",
        ["../../../etc/passwd", "..\\..\\windows\\win.ini", "shell.php", "photo.png.php", "a/b/c.png", "x\x00.png", ""],
    )
    def test_the_client_filename_never_reaches_storage(self, client, cloud, filename):
        response = client.post(
            "/api/upload-image",
            files={"file": (filename or "blank", image_bytes(), "image/png")},
            headers=bearer(OWNER_ID),
        )
        assert response.status_code == 200, response.text
        call = cloud[0]
        assert call["folder"] == f"binaapp/user_uploads/{OWNER_ID}"
        assert len(call["public_id"]) == 32 and all(c in "0123456789abcdef" for c in call["public_id"])
        assert call["resource_type"] == "image"
        assert call["overwrite"] is False
        stored = response.json()["filename"]
        assert stored == f"{call['public_id']}.png"
        assert ".." not in stored and "/" not in stored and "php" not in stored

    def test_names_are_random(self, client, cloud):
        for _ in range(3):
            post_image(client, bearer(OWNER_ID), image_bytes())
        assert len({call["public_id"] for call in cloud}) == 3

    def test_each_user_writes_to_their_own_folder(self, client, cloud):
        post_image(client, bearer(OWNER_ID), image_bytes())
        post_image(client, bearer(OTHER_ID), image_bytes())
        assert cloud[0]["folder"].endswith(OWNER_ID)
        assert cloud[1]["folder"].endswith(OTHER_ID)

    def test_a_hostile_user_id_cannot_escape_its_folder(self):
        assert upload_safety.safe_user_segment("../../other") == "other"
        assert upload_safety.safe_user_segment("a/b\\c") == "abc"
        assert upload_safety.safe_user_segment("") == "unknown"


class TestUploadLimits:
    def test_per_user_burst_limit(self, client, cloud, monkeypatch):
        monkeypatch.setenv("UPLOAD_RATE_FILES_PER_10MIN", "2")
        headers = bearer(OWNER_ID)
        assert post_image(client, headers, image_bytes()).status_code == 200
        assert post_image(client, headers, image_bytes()).status_code == 200
        assert post_image(client, headers, image_bytes()).status_code == 429
        assert len(cloud) == 2

    def test_one_user_cannot_spend_another_users_allowance(self, client, cloud, monkeypatch):
        monkeypatch.setenv("UPLOAD_RATE_FILES_PER_10MIN", "1")
        assert post_image(client, bearer(OWNER_ID), image_bytes()).status_code == 200
        assert post_image(client, bearer(OWNER_ID), image_bytes()).status_code == 429
        assert post_image(client, bearer(OTHER_ID), image_bytes()).status_code == 200

    def test_daily_file_quota(self):
        ledger = upload_safety.UploadLedger()
        os.environ["UPLOAD_QUOTA_FILES_PER_DAY"] = "3"
        os.environ["UPLOAD_RATE_FILES_PER_10MIN"] = "100"
        try:
            for hour in range(3):
                ledger.check("u", now=1000.0 + hour * 3600)
                ledger.record("u", 10, now=1000.0 + hour * 3600)
            with pytest.raises(upload_safety.UploadRejected) as refused:
                ledger.check("u", now=1000.0 + 4 * 3600)
            assert refused.value.status_code == 429
            # a day later the allowance is back
            ledger.check("u", now=1000.0 + 26 * 3600)
        finally:
            os.environ.pop("UPLOAD_QUOTA_FILES_PER_DAY")
            os.environ.pop("UPLOAD_RATE_FILES_PER_10MIN")

    def test_daily_byte_quota(self, monkeypatch):
        monkeypatch.setenv("UPLOAD_QUOTA_BYTES_PER_DAY", "1000")
        ledger = upload_safety.UploadLedger()
        ledger.check("u", size=600, now=10.0)
        ledger.record("u", 600, now=10.0)
        with pytest.raises(upload_safety.UploadRejected):
            ledger.check("u", size=600, now=20.0)
        ledger.check("u", size=300, now=20.0)

    def test_refused_files_do_not_count(self, client, cloud, monkeypatch):
        monkeypatch.setenv("UPLOAD_RATE_FILES_PER_10MIN", "1")
        headers = bearer(OWNER_ID)
        assert post_image(client, headers, SVG).status_code == 415
        assert post_image(client, headers, image_bytes()).status_code == 200

    def test_too_many_files_in_one_request(self, client, cloud):
        files = [("files", (f"{i}.png", image_bytes(), "image/png")) for i in range(11)]
        response = client.post("/api/upload", files=files, headers=bearer(OWNER_ID))
        assert response.status_code == 400
        assert cloud == []

    def test_multi_upload_keeps_its_response_shape(self, client, cloud):
        files = [("files", (f"{i}.png", image_bytes(), "image/png")) for i in range(2)]
        response = client.post("/api/upload", files=files, headers=bearer(OWNER_ID))
        assert response.status_code == 200
        body = response.json()
        assert body["count"] == 2 and body["files"] == body["urls"] and len(body["urls"]) == 2

    def test_slot_upload_skips_bad_files_and_says_so(self, client, cloud):
        response = client.post(
            "/api/upload-images",
            files={"hero": ("h.png", image_bytes(), "image/png"), "gallery1": ("g.png", SVG, "image/png")},
            headers=bearer(OWNER_ID),
        )
        assert response.status_code == 200
        body = response.json()
        assert list(body["uploaded_urls"]) == ["hero"]
        assert body["skipped"] == {"gallery1": "unsupported_type"}


# ---------------------------------------------------------------------------
# 4 and 5. Founder page and the committed database file
# ---------------------------------------------------------------------------

REPO = Path(__file__).resolve().parents[2]


class TestRepositoryHygiene:
    def test_founder_page_holds_no_password_and_sets_no_cookie(self):
        page = (REPO / "frontend/src/app/founder-login/page.tsx").read_text()
        assert "FOUNDER_PASSWORD" not in page
        assert "document.cookie" not in page
        assert 'type="password"' not in page
        assert "checkFounderAccess" in page

    def test_no_database_file_is_tracked(self):
        try:
            tracked = subprocess.run(
                ["git", "ls-files", "*.db", "*.sqlite", "*.sqlite3"],
                cwd=REPO, capture_output=True, text=True, timeout=20, check=True,
            ).stdout.split()
        except (OSError, subprocess.SubprocessError):
            pytest.skip("git is not available here")
        assert tracked == []


# ---------------------------------------------------------------------------
# The public surface, frozen
# ---------------------------------------------------------------------------

def credential_free_routes() -> set:
    """Every documented operation that declares no credential scheme.

    Read from the OpenAPI document, which is where FastAPI records a
    route's security dependencies.
    """
    found = set()
    for path, operations in app.openapi()["paths"].items():
        for method, operation in operations.items():
            if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"} and not operation.get("security"):
                found.add(f"{method.upper()} {path}")
    return found


def test_no_new_route_is_reachable_without_credentials():
    """A route that takes no credentials must be on the reviewed list.

    To add a public route on purpose, add it to
    ``tests/security_public_routes.txt`` in the same change, where a
    reviewer will see it. Removing a line is always fine.
    """
    allowed = {
        line.strip()
        for line in (Path(__file__).parent / "security_public_routes.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    }
    unexpected = sorted(credential_free_routes() - allowed)
    assert unexpected == [], "New unauthenticated routes (review, then list them): " + ", ".join(unexpected)


def test_guarded_routes_are_not_on_the_public_list():
    allowed = (Path(__file__).parent / "security_public_routes.txt").read_text()
    for method, path in ADMIN_ROUTES:
        assert f"{method} {path}\n" not in allowed
