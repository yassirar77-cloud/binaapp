"""'Terbitkan ke subdomain': publish one of my drafts from My Projects.

Over one of my live sites: swap the live page, never create a second row,
never promote the draft, never charge the quota. To a subdomain of its own:
promote the draft row itself, as a new website (quota checked and counted)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.draft_replace import resolve_own_subdomain_request, resolve_replace_request

USER = "u-1"
DRAFT_ID = "a1df9b79-abc4-4ea2-a0e5-40d81bdff709"
LIVE_ID = "3103bded-f220-419e-bc1d-7df5fab12c80"
DRAFT_HTML = (
    "<!DOCTYPE html><html><head><title>AGP</title></head><body><h1>Ayam Gepuk Panglima</h1>"
    + "<p>menu</p>" * 80
    + f'<div data-website-id="{DRAFT_ID}"></div><script src="/static/widgets/chat-widget.js" data-website-id="{DRAFT_ID}"></script>'
    + "</body></html>"
)


class _Table:
    def __init__(self, rows):
        self.rows, self._col, self._val = rows, "id", None

    def select(self, *a, **k):
        return self

    def eq(self, col, val):
        self._col, self._val = col, val
        return self

    def limit(self, n):
        return self

    def execute(self):
        found = [r for r in self.rows.values() if r.get(self._col) == self._val]
        return MagicMock(data=found[:1])


class _Supa:
    def __init__(self, rows):
        self.rows = rows

    def table(self, name):
        return _Table(self.rows)


def _rows(**over):
    draft = {"id": DRAFT_ID, "user_id": USER, "status": "pending_payment", "subdomain": f"draft-{DRAFT_ID}",
             "html_content": DRAFT_HTML, "business_name": "Ayam Gepuk Panglima", "name": None,
             "description": "Ayam gepuk di Klang", "business_type": "food",
             "location_address": "No. 44-1, Jalan Bayu Impian 4A/KS9, Kota Bayu Emas, 41200 Klang, Selangor",
             "hero_image_prompt": "ayam gepuk"}
    live = {"id": LIVE_ID, "user_id": USER, "status": "published", "subdomain": "agp", "business_name": "Ayam Gepuk Panglima", "name": "agp"}
    draft.update(over.get("draft", {}))
    live.update(over.get("live", {}))
    return {DRAFT_ID: draft, LIVE_ID: live}


MENU = [{"name": "Set A – Ayam Gepuk", "price": "12.50", "category": "Set Ayam"}]


class TestResolve:
    def test_builds_a_republish_of_the_live_row(self):
        with patch("app.services.menu_persistence.load_menu_items", return_value=MENU):
            fields, err = resolve_replace_request(_Supa(_rows()), USER, DRAFT_ID, LIVE_ID)
        assert err is None
        assert fields["website_id"] == LIVE_ID and fields["subdomain"] == "agp" and fields["replace_existing"] is True
        assert DRAFT_ID not in fields["html_content"] and fields["html_content"].count(LIVE_ID) == 2
        assert fields["menu_items"] == MENU and fields["address"].startswith("No. 44-1")
        assert fields["business_name"] == "Ayam Gepuk Panglima" and fields["description"] == "Ayam gepuk di Klang"

    @pytest.mark.parametrize("over,status,code", [
        ({"draft": {"user_id": "someone-else"}}, 403, "replace_not_owner"),
        ({"live": {"user_id": "someone-else"}}, 403, "replace_not_owner"),
        ({"draft": {"status": "published"}}, 409, "replace_not_a_draft"),
        ({"live": {"status": "pending_payment"}}, 409, "replace_target_not_live"),
        ({"live": {"subdomain": "draft-x"}}, 409, "replace_target_not_live"),
        ({"draft": {"html_content": "<p>x</p>"}}, 409, "replace_draft_empty"),
    ])
    def test_refusals(self, over, status, code):
        fields, err = resolve_replace_request(_Supa(_rows(**over)), USER, DRAFT_ID, LIVE_ID)
        assert fields is None and err[0] == status and err[1]["error"] == code

    def test_missing_rows_and_same_row(self):
        assert resolve_replace_request(_Supa({}), USER, DRAFT_ID, LIVE_ID)[1][0] == 404
        assert resolve_replace_request(_Supa(_rows()), USER, LIVE_ID, LIVE_ID)[1][0] == 400


def _publish_mocks(test_user_id):
    existing = MagicMock(data=[{"id": LIVE_ID, "user_id": test_user_id, "status": "published", "subdomain": "agp"}])
    table = MagicMock()
    for m in ("select", "insert", "update", "upsert", "delete", "eq", "neq", "limit", "single", "order"):
        getattr(table, m).return_value = table
    table.execute.return_value = existing
    supa = MagicMock()
    supa.table.return_value = table
    storage = MagicMock(status_code=201, text="")
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.post = AsyncMock(return_value=storage)
    return supa, client


def test_endpoint_republishes_the_live_row_without_quota(client, auth_headers, test_user_id):
    supa, http = _publish_mocks(test_user_id)
    html = DRAFT_HTML.replace(DRAFT_ID, LIVE_ID)
    fields = {"html_content": html, "subdomain": "agp", "website_id": LIVE_ID, "project_name": "Ayam Gepuk Panglima",
              "business_name": "Ayam Gepuk Panglima", "description": "Ayam gepuk di Klang", "business_type": "food",
              "hero_image_prompt": None, "menu_items": [], "replace_existing": True}
    check_limit = AsyncMock(return_value={"allowed": True})
    with (
        patch("app.main.supabase", supa),
        patch("app.services.draft_replace.resolve_replace_request", return_value=(fields, None)) as resolve,
        patch("app.main.sub_service.check_limit", new=check_limit),
        patch("app.main.sub_service.increment_usage", new=AsyncMock(return_value=True)),
        patch("app.services.plan_features.can_publish_subdomain", new=AsyncMock(return_value=True)),
        patch("app.main.supabase_service.is_email_verified", new=AsyncMock(return_value=True)),
        patch("app.main.httpx.AsyncClient", return_value=http),
    ):
        resp = client.post("/api/publish", headers=auth_headers, json={
            "draft_id": DRAFT_ID, "replace_website_id": LIVE_ID,
            "html_content": "<html>client html is ignored</html>", "subdomain": "evil",
        })
    assert resp.status_code == 200, resp.text
    resolve.assert_called_once()
    assert resolve.call_args.args[2:] == (DRAFT_ID, LIVE_ID)
    check_limit.assert_not_called()  # a republish of an existing site, not a new one
    upserts = [c.args[0] for c in supa.table.return_value.upsert.call_args_list if c.args and isinstance(c.args[0], dict)]
    row = next(u for u in upserts if u.get("subdomain"))
    assert row["id"] == LIVE_ID and row["subdomain"] == "agp" and row["status"] == "published"
    uploaded = http.post.call_args_list[0]
    assert "/websites/agp/index.html" in str(uploaded)


def test_endpoint_returns_the_refusal(client, auth_headers):
    with (
        patch("app.main.supabase", MagicMock()),
        patch("app.services.draft_replace.resolve_replace_request",
              return_value=(None, (403, {"success": False, "error": "replace_not_owner"}))),
    ):
        resp = client.post("/api/publish", headers=auth_headers, json={"draft_id": DRAFT_ID, "replace_website_id": LIVE_ID})
    assert resp.status_code == 403 and resp.json()["error"] == "replace_not_owner"


class TestListedDrafts:
    def _list(self, client, auth_headers, rows):
        with patch("app.api.v1.endpoints.websites.supabase_service.get_user_websites", new=AsyncMock(return_value=rows)):
            resp = client.get("/api/v1/websites/", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        return resp.json()

    def _row(self, i, status, sub=None):
        return {"id": f"w{i}", "status": status, "subdomain": sub or f"draft-w{i}", "business_name": "AGP",
                "created_at": f"2026-11-0{i}T10:00:00+00:00"}

    def test_free_user_without_a_live_site_sees_no_generated_drafts(self, client, auth_headers):
        with patch("app.services.plan_features.can_publish_subdomain", new=AsyncMock(return_value=False)):
            assert self._list(client, auth_headers, [self._row(1, "pending_payment")]) == []

    def test_user_who_can_publish_sees_drafts_without_a_live_site(self, client, auth_headers):
        # A paid account whose first site was built from Claude: nothing is
        # live yet, and the draft must still be there to publish.
        with patch("app.services.plan_features.can_publish_subdomain", new=AsyncMock(return_value=True)):
            out = self._list(client, auth_headers, [self._row(1, "pending_payment")])
        assert [w["id"] for w in out] == ["w1"] and out[0]["replaceable_draft"] is True

    def test_a_draft_carries_the_address_to_offer(self, client, auth_headers):
        rows = [self._row(1, "published", "nasi-kandar-majid"), self._row(2, "pending_payment"),
                self._row(3, "pending_payment")]
        rows[1].update(business_name="Maison Dahlia Couture")
        rows[2].update(business_name="Kopi Seksyen Tujuh", requested_subdomain="KopiSeksyen7")
        out = {w["id"]: w for w in self._list(client, auth_headers, rows)}
        assert out["w2"]["suggested_subdomain"] == "maison-dahlia-couture"  # from the name
        assert out["w3"]["suggested_subdomain"] == "kopiseksyen7"  # the one asked for at generation
        assert out["w1"]["suggested_subdomain"] is None  # a live site has its address already

    def test_list_still_works_without_the_newer_columns(self, client, auth_headers):
        # Migration 044 / 061 not applied: the fuller selects come back None.
        get = AsyncMock(side_effect=[None, None, [self._row(1, "published", "agp")]])
        with patch("app.api.v1.endpoints.websites.supabase_service.get_user_websites", new=get):
            resp = client.get("/api/v1/websites/", headers=auth_headers)
        assert resp.status_code == 200 and [w["id"] for w in resp.json()] == ["w1"]
        assert "requested_subdomain" not in get.call_args.kwargs["columns"]

    def test_user_with_a_live_site_sees_their_newest_drafts_flagged(self, client, auth_headers):
        rows = [self._row(1, "published", "agp")] + [self._row(i, "pending_payment") for i in range(2, 9)]
        out = self._list(client, auth_headers, rows)
        drafts = [w for w in out if w["replaceable_draft"]]
        assert {w["id"] for w in drafts} == {"w8", "w7", "w6", "w5", "w4"}  # the newest five
        assert all(w["status"] == "draft" and w["subdomain"] is None and w["full_url"] is None for w in drafts)
        live = next(w for w in out if w["id"] == "w1")
        assert live["replaceable_draft"] is False and live["subdomain"] == "agp"

    def test_publishable_drafts_come_first_then_newest_site(self, client, auth_headers):
        # agp's account: ~150 sites came back in PostgREST's arbitrary order
        # and the draft to publish sat mid-list on mobile.
        rows = [self._row(1, "published", "agp"), self._row(3, "pending_payment"),
                self._row(2, "published", "kuih"), self._row(4, "pending_payment")]
        rows[0]["updated_at"] = "2026-11-07T16:41:00+00:00"  # just edited
        out = self._list(client, auth_headers, rows)
        assert [w["id"] for w in out] == ["w4", "w3", "w1", "w2"]

    def test_list_does_not_select_page_html(self, client, auth_headers):
        get = AsyncMock(return_value=[self._row(1, "published", "agp")])
        with patch("app.api.v1.endpoints.websites.supabase_service.get_user_websites", new=get):
            client.get("/api/v1/websites/", headers=auth_headers)
        columns = get.call_args.kwargs.get("columns") or ""
        assert "html_content" not in columns and "status" in columns and "subdomain" in columns


class TestHeroVideoCarriedOver:
    """agp: publishing the draft dropped the hero video the merchant had put
    on the live page (the clip lives in the page HTML; a draft has none)."""

    HERO_PAGE = (
        "<!DOCTYPE html><html><head><title>AGP</title></head><body>"
        '<section id="hero" class="relative min-h-[70vh] overflow-hidden"><h1>Ayam Gepuk Panglima</h1>'
        "<p>Makin Pedas, Rasa Makin Padu.</p></section>"
        + "<p>menu</p>" * 80
        + f'<div data-website-id="{DRAFT_ID}"></div></body></html>'
    )
    CLIP = "https://res.cloudinary.com/dpisgucmw/video/upload/v1/binaapp/hero_videos/agp.mp4"

    def _live_with_clip(self):
        from app.services.hero_video_patcher import apply_hero_video, build_settings
        return apply_hero_video(self.HERO_PAGE, build_settings(video_url=self.CLIP, overlay="dark", text_mode="light")).html

    def test_live_clip_and_look_go_onto_the_draft(self):
        from app.services.hero_video_patcher import detect_hero_video
        rows = _rows(draft={"html_content": self.HERO_PAGE}, live={"html_content": self._live_with_clip()})
        with patch("app.services.menu_persistence.load_menu_items", return_value=[]):
            fields, err = resolve_replace_request(_Supa(rows), USER, DRAFT_ID, LIVE_ID)
        assert err is None
        video = detect_hero_video(fields["html_content"])
        assert video and video["video_url"].endswith("agp.mp4")
        assert video["overlay"] == "dark" and video["text_mode"] == "light"
        assert "Makin Pedas, Rasa Makin Padu." in fields["html_content"]

    def test_no_clip_on_the_live_page_leaves_the_draft_alone(self):
        rows = _rows(draft={"html_content": self.HERO_PAGE}, live={"html_content": self.HERO_PAGE})
        with patch("app.services.menu_persistence.load_menu_items", return_value=[]):
            fields, _ = resolve_replace_request(_Supa(rows), USER, DRAFT_ID, LIVE_ID)
        assert "binaapp:hero-video" not in fields["html_content"]

    def test_a_broken_live_page_never_blocks_the_publish(self):
        from app.services.draft_replace import carry_hero_video
        with patch("app.services.hero_video_patcher.detect_hero_video", side_effect=RuntimeError("boom")):
            assert carry_hero_video("<html>", self.HERO_PAGE) == self.HERO_PAGE


class TestDraftOverADifferentBusiness:
    """A draft for one shop published over the live page of another: the old
    shop's clip, address and other details stay behind."""

    def _rows(self, **live):
        base = {"business_name": "Kopi Senja", "name": "kopi-senja",
                "html_content": TestHeroVideoCarriedOver()._live_with_clip()}
        base.update(live)
        return _rows(draft={"html_content": TestHeroVideoCarriedOver.HERO_PAGE, "location_address": None}, live=base)

    def test_the_other_shops_clip_is_not_carried(self):
        with patch("app.services.menu_persistence.load_menu_items", return_value=[]):
            fields, err = resolve_replace_request(_Supa(self._rows()), USER, DRAFT_ID, LIVE_ID)
        assert err is None
        assert "binaapp:hero-video" not in fields["html_content"] and "agp.mp4" not in fields["html_content"]
        assert fields["replaces_other_site"] is True
        assert fields["address"] == ""  # states "no address now", so the old street is cleared

    def test_the_same_shop_keeps_its_clip_and_is_not_a_replacement(self):
        rows = self._rows(business_name="ayam gepuk panglima")
        with patch("app.services.menu_persistence.load_menu_items", return_value=[]):
            fields, _ = resolve_replace_request(_Supa(rows), USER, DRAFT_ID, LIVE_ID)
        assert "agp.mp4" in fields["html_content"]
        assert fields["replaces_other_site"] is False and "address" not in fields

    def test_a_draft_with_its_own_address_keeps_it(self):
        rows = self._rows()
        rows[DRAFT_ID]["location_address"] = "12 Jalan Baru, Klang"
        with patch("app.services.menu_persistence.load_menu_items", return_value=[]):
            fields, _ = resolve_replace_request(_Supa(rows), USER, DRAFT_ID, LIVE_ID)
        assert fields["address"] == "12 Jalan Baru, Klang"


def _publish_with(client, auth_headers, test_user_id, resolved_flag, extra_body=None):
    supa, http = _publish_mocks(test_user_id)
    html = DRAFT_HTML.replace(DRAFT_ID, LIVE_ID)
    fields = {"html_content": html, "subdomain": "agp", "website_id": LIVE_ID, "project_name": "Restoran Mamak Ceria",
              "business_name": "Restoran Mamak Ceria", "description": None, "business_type": None,
              "hero_image_prompt": None, "menu_items": [], "replace_existing": True, "address": "",
              "replaces_other_site": resolved_flag}
    with (
        patch("app.main.supabase", supa),
        patch("app.services.draft_replace.resolve_replace_request", return_value=(fields, None)),
        patch("app.main.sub_service.check_limit", new=AsyncMock(return_value={"allowed": True})),
        patch("app.main.sub_service.increment_usage", new=AsyncMock(return_value=True)),
        patch("app.services.plan_features.can_publish_subdomain", new=AsyncMock(return_value=True)),
        patch("app.main.supabase_service.is_email_verified", new=AsyncMock(return_value=True)),
        patch("app.main.httpx.AsyncClient", return_value=http),
    ):
        resp = client.post("/api/publish", headers=auth_headers, json={
            "draft_id": DRAFT_ID, "replace_website_id": LIVE_ID, **(extra_body or {}),
        })
    assert resp.status_code == 200, resp.text
    table = supa.table.return_value
    upserts = [c.args[0] for c in table.upsert.call_args_list if c.args and isinstance(c.args[0], dict)]
    row = next(u for u in upserts if u.get("subdomain"))
    updates = [c.args[0] for c in table.update.call_args_list if c.args and isinstance(c.args[0], dict)]
    return row, updates


def test_endpoint_clears_the_previous_business_from_the_row(client, auth_headers, test_user_id):
    row, updates = _publish_with(client, auth_headers, test_user_id, True)
    assert "replaces_other_site" not in row
    for column in ("description", "business_type", "hero_image_prompt", "location_address", "lat", "lng"):
        assert column in row and row[column] is None, column
    cleared = [u for u in updates if "hero_video_url" in u]
    assert cleared == [{"hero_video_url": None, "hero_video_poster_url": None, "hero_video_settings": None}]


def test_endpoint_keeps_the_row_for_the_same_business(client, auth_headers, test_user_id):
    # The flag comes from the two rows; a client that sends it is ignored.
    row, updates = _publish_with(client, auth_headers, test_user_id, False, {"replaces_other_site": True})
    assert "replaces_other_site" not in row
    for column in ("description", "business_type", "hero_image_prompt"):
        assert column not in row, column
    assert not [u for u in updates if "hero_video_url" in u]


class TestOwnSubdomain:
    """A draft for a NEW business (built from Claude: Maison Dahlia Couture)
    could go live only by replacing an unrelated live site, and the dialog
    pre-picked nasi-kandar-majid. It now takes a subdomain of its own."""

    OTHER_USER_SITE = {"id": "o-1", "user_id": "someone-else", "status": "published", "subdomain": "butik",
                       "business_name": "Butik Orang Lain"}

    def _resolve(self, subdomain, rows=None):
        with patch("app.services.menu_persistence.load_menu_items", return_value=MENU):
            return resolve_own_subdomain_request(_Supa(rows or _rows()), USER, DRAFT_ID, subdomain)

    def test_promotes_the_draft_row_on_the_new_address(self):
        fields, err = self._resolve(" Maison-Dahlia ")
        assert err is None
        assert fields["website_id"] == DRAFT_ID and fields["subdomain"] == "maison-dahlia"
        assert fields["html_content"] == DRAFT_HTML  # the page already points at its own row
        assert fields["menu_items"] == MENU and fields["address"].startswith("No. 44-1")
        assert fields["business_name"] == "Ayam Gepuk Panglima" and fields["description"] == "Ayam gepuk di Klang"
        assert "replace_existing" not in fields and "replaces_other_site" not in fields

    def test_my_own_live_site_is_never_taken_over_this_way(self):
        fields, err = self._resolve("agp")
        assert fields is None and err[0] == 409 and err[1]["error"] == "subdomain_in_use"
        assert err[1]["existing_business_name"] == "Ayam Gepuk Panglima" and err[1]["existing_website_id"] == LIVE_ID

    def test_another_merchants_address_is_taken(self):
        rows = _rows()
        rows["o-1"] = self.OTHER_USER_SITE
        fields, err = self._resolve("butik", rows)
        assert fields is None and err[0] == 409 and err[1]["error"] == "subdomain_taken"
        assert "Butik Orang Lain" not in str(err[1])  # whose it is stays private

    @pytest.mark.parametrize("subdomain,status,code", [
        ("", 400, "invalid_subdomain"),
        ("!", 400, "invalid_subdomain"),
        ("www", 409, "subdomain_taken"),
        ("draft-abc", 409, "subdomain_taken"),
    ])
    def test_unusable_addresses(self, subdomain, status, code):
        fields, err = self._resolve(subdomain)
        assert fields is None and err[0] == status and err[1]["error"] == code

    @pytest.mark.parametrize("over,status,code", [
        ({"draft": {"user_id": "someone-else"}}, 403, "publish_not_owner"),
        ({"draft": {"status": "published"}}, 409, "publish_not_a_draft"),
        ({"draft": {"html_content": "<p>x</p>"}}, 409, "publish_draft_empty"),
    ])
    def test_refusals(self, over, status, code):
        fields, err = self._resolve("maison-dahlia", _rows(**over))
        assert fields is None and err[0] == status and err[1]["error"] == code

    def test_missing_draft(self):
        assert self._resolve("maison-dahlia", {LIVE_ID: _rows()[LIVE_ID]})[1][0] == 404


def _publish_own(client, auth_headers, test_user_id, check_limit, body=None):
    supa, http = _publish_mocks(test_user_id)
    supa.table.return_value.execute.return_value = MagicMock(
        data=[{"id": DRAFT_ID, "user_id": test_user_id, "status": "pending_payment", "subdomain": f"draft-{DRAFT_ID}"}])
    fields = {"html_content": DRAFT_HTML, "subdomain": "maison-dahlia", "website_id": DRAFT_ID,
              "project_name": "Maison Dahlia Couture", "business_name": "Maison Dahlia Couture",
              "description": "Butik couture", "business_type": "clothing", "hero_image_prompt": None, "menu_items": []}
    increment = AsyncMock(return_value=True)
    with (
        patch("app.main.supabase", supa),
        patch("app.services.draft_replace.resolve_own_subdomain_request", return_value=(fields, None)) as resolve,
        patch("app.services.draft_replace.resolve_replace_request") as replace,
        patch("app.main.sub_service.check_limit", new=check_limit),
        patch("app.main.sub_service.increment_usage", new=increment),
        patch("app.services.plan_features.can_publish_subdomain", new=AsyncMock(return_value=True)),
        patch("app.main.supabase_service.is_email_verified", new=AsyncMock(return_value=True)),
        patch("app.main.httpx.AsyncClient", return_value=http),
    ):
        resp = client.post("/api/publish", headers=auth_headers, json=body or {
            "draft_id": DRAFT_ID, "subdomain": "maison-dahlia",
            "html_content": "<html>client html is ignored</html>", "business_name": "Bukan Nama Ini",
        })
    replace.assert_not_called()
    return resp, supa, http, resolve, increment


def test_endpoint_publishes_the_draft_as_a_new_site(client, auth_headers, test_user_id):
    check_limit = AsyncMock(return_value={"allowed": True})
    resp, supa, http, resolve, increment = _publish_own(client, auth_headers, test_user_id, check_limit)
    assert resp.status_code == 200, resp.text
    assert resp.json()["url"] == "https://maison-dahlia.binaapp.my" and resp.json()["website_id"] == DRAFT_ID
    assert resolve.call_args.args[2:] == (DRAFT_ID, "maison-dahlia")
    # A first publish: it takes a website slot like any new site.
    check_limit.assert_awaited_once()
    increment.assert_awaited_once()
    upserts = [c.args[0] for c in supa.table.return_value.upsert.call_args_list if c.args and isinstance(c.args[0], dict)]
    row = next(u for u in upserts if u.get("subdomain"))
    assert row["id"] == DRAFT_ID and row["subdomain"] == "maison-dahlia" and row["status"] == "published"
    assert row["business_name"] == "Maison Dahlia Couture"  # from the draft row, not the client
    assert "/websites/maison-dahlia/index.html" in str(http.post.call_args_list[0])
    assert "client html is ignored" not in str(http.post.call_args_list[0])


def test_endpoint_refuses_the_new_site_at_the_plan_limit(client, auth_headers, test_user_id):
    check_limit = AsyncMock(return_value={"allowed": False, "message": "Had website dicapai."})
    resp, supa, http, _, increment = _publish_own(client, auth_headers, test_user_id, check_limit)
    assert resp.status_code == 403 and resp.json()["error"] == "subscription_limit_reached"
    increment.assert_not_awaited()
    assert not supa.table.return_value.upsert.call_args_list and not http.post.call_args_list


def test_endpoint_returns_the_own_subdomain_refusal(client, auth_headers):
    refusal = (409, {"success": False, "error": "subdomain_in_use", "message": "sudah digunakan"})
    with (
        patch("app.main.supabase", MagicMock()),
        patch("app.services.draft_replace.resolve_own_subdomain_request", return_value=(None, refusal)),
    ):
        resp = client.post("/api/publish", headers=auth_headers, json={"draft_id": DRAFT_ID, "subdomain": "agp"})
    assert resp.status_code == 409 and resp.json()["error"] == "subdomain_in_use"


def test_generation_keeps_the_address_asked_for():
    from app.main import _input_payload_for_job, _requested_subdomain

    assert _requested_subdomain({"requested_subdomain": " Maison-Dahlia! "}) == "maison-dahlia"
    assert _requested_subdomain({"requested_subdomain": "www"}) is None
    assert _requested_subdomain({}) is None
    assert _input_payload_for_job({"requested_subdomain": "kopiseksyen7"})["requested_subdomain"] == "kopiseksyen7"
