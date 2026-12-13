"""Site documents: storage, generation runs and the HTTP API.

The store runs on its in-memory backend and the model is a MockProvider,
so nothing here touches a database, a browser or the network.
"""

import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints import site_documents as endpoint
from app.core.security import create_access_token
from app.services.sitedoc import service, store
from app.services.sitedoc.ai import MockProvider
from app.services.sitedoc.compose import build_document
from app.services.sitedoc.content import SiteIntake, build_content
from app.services.sitedoc.worlds import DEFAULT_WORLD, direction

DESCRIPTION = (
    "Kedai mamak kami Restoran Haji Ali Maju kat Seksyen 7 Shah Alam, bukak 24 jam. Roti canai kosong RM1.50, roti telur RM2.80, "
    "nasi kandar ayam goreng RM9.50, mee goreng mamak RM7, teh tarik RM2.50, milo ais RM3.50. Order WhatsApp 019-274 5521. "
    "Alamat: 12, Jalan Plumbum 7/101, Seksyen 7, 40000 Shah Alam, Selangor."
)
OWNER = "test-user-id-12345"
OTHER = "someone-else-67890"


def run(coro):
    return asyncio.run(coro)


def headers_for(user_id, email="merchant@example.com"):
    return {"Authorization": f"Bearer {create_access_token(data={'sub': user_id, 'email': email})}"}


@pytest.fixture
def memory():
    backend = store.MemoryBackend()
    previous = store.use_backend(backend)
    yield backend
    store.use_backend(previous)


@pytest.fixture
def client(memory, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    monkeypatch.setenv("AI_TEXT_PROVIDER", "mock")

    def run_now(coro):
        # Run the background generation to completion on its own loop so
        # the test sees the finished state on the next request.
        import threading
        thread = threading.Thread(target=lambda: asyncio.run(coro))
        thread.start()
        thread.join()

    monkeypatch.setattr(service, "schedule", run_now)

    async def plan(user_id):
        return "starter"

    monkeypatch.setattr(endpoint, "_plan_name", plan)
    app = FastAPI()
    app.include_router(endpoint.router, prefix="/api/v1/site-documents")
    return TestClient(app)


def document():
    content, assets, integrations = build_content(SiteIntake(description=DESCRIPTION))
    return build_document(content, assets, integrations, direction(DEFAULT_WORLD, "kaunter"))[0]


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

class TestStore:
    def test_versions_are_numbered_and_selectable(self, memory):
        async def flow():
            site = await store.create_site(OWNER, "Restoran Haji Ali Maju")
            first = await store.save_version(site["id"], OWNER, document())
            second = await store.save_version(site["id"], OWNER, document(), source="edit", label="Tukar tajuk")
            assert (first["version_no"], second["version_no"]) == (1, 2)
            listed = await store.list_versions(site["id"], OWNER)
            assert [v["version_no"] for v in listed] == [2, 1]
            assert "document" not in listed[0]                       # metadata only
            chosen = await store.select_version(site["id"], first["id"], OWNER)
            assert chosen["selected_version_id"] == first["id"] and chosen["status"] == "selected"
            loaded = await store.get_version(site["id"], first["id"], OWNER)
            assert loaded["document"].concept.key == "kaunter"
            return site

        site = run(flow())
        events = [e for e in memory.tables[store.EVENTS] if e["site_id"] == site["id"]]
        assert [e["action"] for e in events] == ["version_selected"]

    def test_another_users_site_reads_as_missing(self, memory):
        async def flow():
            site = await store.create_site(OWNER, "Restoran Haji Ali Maju")
            version = await store.save_version(site["id"], OWNER, document())
            for call in (store.get_site(site["id"], OTHER), store.list_versions(site["id"], OTHER),
                         store.get_version(site["id"], version["id"], OTHER), store.select_version(site["id"], version["id"], OTHER),
                         store.save_version(site["id"], OTHER, document()), store.update_site(site["id"], OTHER, {"name": "x"})):
                with pytest.raises(store.NotFound):
                    await call
            assert (await store.get_site(site["id"], OWNER))["selected_version_id"] is None
            assert len(memory.tables[store.VERSIONS]) == 1

        run(flow())

    def test_a_version_of_another_site_cannot_be_selected(self, memory):
        async def flow():
            mine = await store.create_site(OWNER, "A")
            other = await store.create_site(OWNER, "B")
            version = await store.save_version(other["id"], OWNER, document())
            with pytest.raises(store.NotFound):
                await store.select_version(mine["id"], version["id"], OWNER)

        run(flow())

    def test_a_stored_document_is_revalidated_when_read(self, memory):
        async def flow():
            site = await store.create_site(OWNER, "A")
            version = await store.save_version(site["id"], OWNER, document())
            row = memory.tables[store.VERSIONS][0]
            row["document"]["pages"][0]["sections"].append({"id": "evil", "type": "raw_html", "variant": "x", "props": {}})
            with pytest.raises(ValueError):
                await store.get_version(site["id"], version["id"], OWNER)

        run(flow())


# ---------------------------------------------------------------------------
# Generation run
# ---------------------------------------------------------------------------

class TestRun:
    def test_a_run_saves_three_versions_and_reports_real_stages(self, memory):
        async def flow():
            site = await store.create_site(OWNER, "Restoran")
            generation = await store.create_generation(OWNER, site["id"])
            final = await service.run_generation(generation["id"], site["id"], OWNER, SiteIntake(description=DESCRIPTION), MockProvider())
            return site, generation, final

        site, generation, final = run(flow())
        assert final["status"] == "completed"
        assert [s["key"] for s in final["stages"]] == list(service.RUN_STAGES)
        concepts = final["result"]["concepts"]
        assert [c["key"] for c in concepts] == ["papan_tanda", "meja_marmar", "kaunter"]
        assert [c["version_no"] for c in concepts] == [1, 2, 3]
        assert all(c["checks"]["passed"] for c in concepts)
        stored = memory.tables[store.SITES][0]
        assert stored["name"] == "Restoran Haji Ali Maju" and stored["brief"]["source"] == "fallback"
        actions = [e["action"] for e in memory.tables[store.EVENTS]]
        assert actions == ["generation_completed"]
        # the audit log holds ids and counts, never the merchant's text
        assert "Haji Ali" not in json.dumps(memory.tables[store.EVENTS])

    def test_a_bad_description_fails_with_a_message_not_an_exception(self, memory):
        async def flow():
            site = await store.create_site(OWNER, "Restoran")
            generation = await store.create_generation(OWNER, site["id"])
            return await service.run_generation(generation["id"], site["id"], OWNER,
                                                SiteIntake(description="sedap dan murah, datang la makan sini selalu ok"), MockProvider())

        final = run(flow())
        assert final["status"] == "failed" and final["error"]["code"] == "business_name_required"
        assert memory.tables.get(store.VERSIONS, []) == []

    def test_plan_caps_are_configurable(self, monkeypatch):
        assert service.daily_cap("pro") > service.daily_cap("starter") > 0
        monkeypatch.setenv("SITEDOC_DAILY_GENERATIONS", "starter=2,pro=50")
        assert service.daily_cap("starter") == 2 and service.daily_cap("PRO") == 50
        assert service.daily_cap("unknown-plan") == service.DEFAULT_DAILY_CAPS["default"]


# ---------------------------------------------------------------------------
# HTTP API
# ---------------------------------------------------------------------------

def start(client, user=OWNER, **body):
    return client.post("/api/v1/site-documents/generate", json={"description": DESCRIPTION, **body}, headers=headers_for(user))


class TestApi:
    def test_every_route_requires_a_signed_in_user(self, client):
        for method, path in (("post", "/generate"), ("get", ""), ("get", "/abc"), ("get", "/generations/abc"),
                             ("get", "/abc/versions/def"), ("get", "/abc/versions/def/preview"), ("post", "/abc/select"), ("get", "/directions")):
            response = getattr(client, method)("/api/v1/site-documents" + path)
            assert response.status_code in (401, 403), path

    def test_generate_then_preview_then_select(self, client, memory):
        started = start(client)
        assert started.status_code == 202
        body = started.json()
        assert body["stages"] == list(service.RUN_STAGES)

        status_ = client.get(f"/api/v1/site-documents/generations/{body['generation_id']}", headers=headers_for(OWNER)).json()
        assert status_["status"] == "completed" and status_["stage"] == "done"
        concepts = status_["result"]["concepts"]
        assert len(concepts) == 3 and len({c["name"] for c in concepts}) == 3
        assert all(c["rationale"] for c in concepts)

        site_id, version_id = body["site_id"], concepts[2]["version_id"]
        preview = client.get(f"/api/v1/site-documents/{site_id}/versions/{version_id}/preview", headers=headers_for(OWNER))
        assert preview.status_code == 200 and preview.headers["cache-control"] == "no-store"
        html = preview.json()["html"]
        assert "Restoran Haji Ali Maju" in html and "https://wa.me/60192745521" in html and "noindex" in html

        doc = client.get(f"/api/v1/site-documents/{site_id}/versions/{version_id}", headers=headers_for(OWNER)).json()["document"]
        assert doc["schemaVersion"] == 1 and doc["concept"]["key"] == "kaunter"

        chosen = client.post(f"/api/v1/site-documents/{site_id}/select", json={"version_id": version_id}, headers=headers_for(OWNER))
        assert chosen.status_code == 200 and chosen.json()["site"]["selected_version_id"] == version_id

        site = client.get(f"/api/v1/site-documents/{site_id}", headers=headers_for(OWNER)).json()
        assert site["site"]["status"] == "selected" and len(site["versions"]) == 3
        assert [s["id"] for s in client.get("/api/v1/site-documents", headers=headers_for(OWNER)).json()["sites"]] == [site_id]
        actions = [e["action"] for e in memory.tables[store.EVENTS]]
        assert actions == ["generation_started", "generation_completed", "version_selected"]

    def test_html_preview_is_sandboxed_and_private(self, client):
        body = start(client).json()
        generation = client.get(f"/api/v1/site-documents/generations/{body['generation_id']}", headers=headers_for(OWNER)).json()
        version_id = generation["result"]["concepts"][0]["version_id"]
        page = client.get(f"/api/v1/site-documents/{body['site_id']}/versions/{version_id}/preview?html=1", headers=headers_for(OWNER))
        assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
        assert "sandbox" in page.headers["content-security-policy"] and "allow-same-origin" not in page.headers["content-security-policy"]
        assert page.headers["x-robots-tag"].startswith("noindex") and page.headers["cache-control"] == "no-store"

    def test_an_unexpected_failure_is_reported_without_details(self, client, monkeypatch):
        async def boom(*args, **kwargs):
            raise RuntimeError("secret internal detail sk-live-123")

        monkeypatch.setattr(service, "generate_concepts", boom)
        body = start(client).json()
        failed = client.get(f"/api/v1/site-documents/generations/{body['generation_id']}", headers=headers_for(OWNER))
        assert failed.json()["status"] == "failed" and failed.json()["error"]["code"] == "generation_failed"
        assert "secret internal detail" not in failed.text and "sk-live-123" not in failed.text

    def test_another_merchant_gets_404_everywhere(self, client):
        body = start(client).json()
        generation = client.get(f"/api/v1/site-documents/generations/{body['generation_id']}", headers=headers_for(OWNER)).json()
        site_id, version_id = body["site_id"], generation["result"]["concepts"][0]["version_id"]
        intruder = headers_for(OTHER, "other@example.com")
        assert client.get(f"/api/v1/site-documents/generations/{body['generation_id']}", headers=intruder).status_code == 404
        assert client.get(f"/api/v1/site-documents/{site_id}", headers=intruder).status_code == 404
        assert client.get(f"/api/v1/site-documents/{site_id}/versions/{version_id}", headers=intruder).status_code == 404
        assert client.get(f"/api/v1/site-documents/{site_id}/versions/{version_id}/preview", headers=intruder).status_code == 404
        assert client.post(f"/api/v1/site-documents/{site_id}/select", json={"version_id": version_id}, headers=intruder).status_code == 404
        assert client.get("/api/v1/site-documents", headers=intruder).json()["sites"] == []
        owner_site = client.get(f"/api/v1/site-documents/{site_id}", headers=headers_for(OWNER)).json()["site"]
        assert owner_site["selected_version_id"] is None

    def test_a_site_cannot_be_attached_to_someone_elses_website(self, client, monkeypatch):
        async def get_website(website_id):
            return {"id": website_id, "user_id": OTHER}

        monkeypatch.setattr(endpoint.supabase_service, "get_website", get_website)
        assert start(client, website_id="11111111-2222-3333-4444-555555555555").status_code == 404

    def test_images_must_come_from_our_own_storage(self, client, memory):
        hotlinked = start(client, uploaded_images=[{"url": "https://evil.example/tracker.png", "name": "hero"}])
        assert hotlinked.status_code == 422 and hotlinked.json()["detail"]["error"] == "asset_not_allowed"
        assert start(client, logo="http://res.cloudinary.com/x/logo.png").status_code == 422      # https only
        assert memory.tables == {}
        own = start(client, uploaded_images=[{"url": "https://res.cloudinary.com/demo/image/upload/roti.jpg", "name": "hero"}])
        assert own.status_code == 202

    def test_plan_limit_is_enforced(self, client, monkeypatch):
        monkeypatch.setenv("SITEDOC_DAILY_GENERATIONS", "starter=2")
        assert start(client).status_code == 202
        assert start(client).status_code == 202
        limited = start(client)
        assert limited.status_code == 429 and limited.json()["error"] == "plan_limit_reached"
        assert start(client, user=OTHER).status_code == 202        # per merchant, not global

    def test_rate_limit_is_enforced(self, client, monkeypatch):
        monkeypatch.setenv("GENERATE_RATE_USER_PER_10MIN", "1")
        monkeypatch.setenv("SITEDOC_DAILY_GENERATIONS", "starter=50")
        assert start(client).status_code == 202
        limited = start(client)
        assert limited.status_code == 429 and limited.json()["error"] == "rate_limited" and "retry-after" in limited.headers

    def test_a_second_generation_cannot_start_while_one_is_running(self, client, memory, monkeypatch):
        monkeypatch.setattr(service, "schedule", lambda coro: coro.close())     # never finishes
        assert start(client).status_code == 202
        blocked = start(client)
        assert blocked.status_code == 409 and blocked.json()["error"] == "generation_in_progress"

    def test_invalid_input_is_rejected_before_any_work(self, client, memory):
        assert client.post("/api/v1/site-documents/generate", json={"description": "x"}, headers=headers_for(OWNER)).status_code == 422
        assert client.post("/api/v1/site-documents/generate", json={"description": "y" * 6000}, headers=headers_for(OWNER)).status_code == 422
        assert memory.tables == {}

    def test_responses_carry_no_provider_details(self, client, monkeypatch):
        monkeypatch.setenv("AI_TEXT_API_KEY", "sk-live-should-never-appear")
        body = start(client).json()
        status_ = client.get(f"/api/v1/site-documents/generations/{body['generation_id']}", headers=headers_for(OWNER))
        assert "sk-live-should-never-appear" not in status_.text and "usage" not in status_.json()

    def test_feature_flag_hides_the_api(self, client, monkeypatch):
        monkeypatch.setenv("SITE_DOCUMENTS_ENABLED", "false")
        assert start(client).status_code == 404
        assert client.get("/api/v1/site-documents", headers=headers_for(OWNER)).status_code == 404

    def test_router_is_mounted_in_the_application(self):
        from app.api.v1.router import api_router
        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        mounted = TestClient(app)
        # 401/403 (auth required) rather than 404 (no such route)
        assert mounted.get("/api/v1/site-documents").status_code in (401, 403)
        assert mounted.post("/api/v1/site-documents/generate", json={}).status_code in (401, 403)
