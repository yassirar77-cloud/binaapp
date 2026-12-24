"""
Fix 3: generation is too slow.

Measured in production (24 Dec 2026): five builds took 133-347 s, of
which 102-320 s was pictures; one image takes 47-79 s at the provider and
three run at once for the whole server; the two slowest builds were the
two that overlapped.

What is pinned here:
- one shared image queue: a global limit, builds taking turns, a time
  limit per image, a jittered hold when the provider refuses for rate;
- two builds running at once never read each other's state;
- a preview with tidy placeholders goes out while the pictures are drawn,
  the finished page never carries a placeholder, and a preview cannot be
  published;
- pictures that arrive after the build are added to the draft and to the
  live page, without touching anything else;
- a different brief sent while one is still building gets a clear
  message, not the first job's id.
"""

import asyncio
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services import ai_service as svc
from app.services import build_preview, generation_access, image_queue, late_images
from tests.conftest import generation_auth

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))


# ── the shared image queue ───────────────────────────────────────────────


def _queue(limit=3):
    return image_queue.FairImageQueue(lambda: limit)


def test_never_more_than_the_limit_in_flight_across_builds():
    async def go():
        q = _queue(3)
        state = {"now": 0, "max": 0}

        async def work():
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
            await asyncio.sleep(0.01)
            state["now"] -= 1
            return "url"

        results = await asyncio.gather(*[q.run(f"build-{i % 7}", work) for i in range(40)])
        return state["max"], results, q
    most, results, q = asyncio.run(go())
    assert most == 3 and results == ["url"] * 40
    assert q.active == 0 and q.waiting == 0 and q.stats.ok == 40


def test_builds_take_turns_and_keep_their_own_order():
    """Build A asks for six pictures, then B and C ask for two each. With
    one slot the order is A1, then A/B/C in turn: B and C do not wait for
    all six of A."""
    async def go():
        q = _queue(1)
        order = []
        everyone_queued = asyncio.Event()

        def job(tag):
            async def work():
                order.append(tag)
                if tag == "A1":
                    await everyone_queued.wait()  # A1 is being drawn while the others arrive
                await asyncio.sleep(0)
                return tag
            return work

        tasks = [asyncio.ensure_future(q.run("A", job(f"A{i}"))) for i in range(1, 7)]
        await asyncio.sleep(0)  # A1 is running, A2..A6 wait
        tasks += [asyncio.ensure_future(q.run("B", job(f"B{i}"))) for i in (1, 2)]
        tasks += [asyncio.ensure_future(q.run("C", job(f"C{i}"))) for i in (1, 2)]
        await asyncio.sleep(0)
        assert q.waiting == 9
        everyone_queued.set()
        await asyncio.gather(*tasks)
        return order
    order = asyncio.run(go())
    assert order[0] == "A1"
    assert order[1:7] == ["A2", "B1", "C1", "A3", "B2", "C2"]
    assert [o for o in order if o.startswith("A")] == [f"A{i}" for i in range(1, 7)]  # own order kept


def test_one_image_cannot_hold_a_slot_past_its_time_limit():
    async def go():
        q = _queue(1)

        async def stuck():
            await asyncio.sleep(5)
            return "never"

        async def quick():
            return "ok"

        slow = asyncio.ensure_future(q.run("A", stuck, time_limit=0.05))
        fast = asyncio.ensure_future(q.run("B", quick))
        return await slow, await fast, q
    slow, fast, q = asyncio.run(go())
    assert slow is None and fast == "ok"
    assert q.stats.timeouts == 1 and q.active == 0


def test_a_rate_limit_holds_new_images_for_a_jittered_wait():
    waits = {round(image_queue.jittered(10, rng=lambda r=r: r), 3) for r in (0.0, 0.5, 0.999)}
    assert min(waits) == 5.0 and max(waits) < 15.0 and len(waits) == 3  # spread, not one instant

    async def go():
        q = _queue(2)
        wait = q.note_rate_limited(0.2, "A")
        started = asyncio.get_running_loop().time()

        async def work():
            return asyncio.get_running_loop().time() - started

        return wait, await q.run("B", work), q
    wait, began_after, q = asyncio.run(go())
    assert 0.1 <= wait <= 0.3 and began_after >= wait * 0.9  # B did not start during the hold
    assert q.stats.rate_limited == 1 and q.stats_for("A").rate_limited == 1


def test_a_cancelled_waiter_does_not_leak_a_slot():
    async def go():
        q = _queue(1)
        gate = asyncio.Event()

        async def hold():
            await gate.wait()
            return "a"

        first = asyncio.ensure_future(q.run("A", hold))
        await asyncio.sleep(0)
        waiting = asyncio.ensure_future(q.run("B", hold))
        await asyncio.sleep(0)
        waiting.cancel()
        gate.set()
        await first
        return await q.run("C", hold), q
    last, q = asyncio.run(go())
    assert last == "a" and q.active == 0 and q.waiting == 0


def test_every_service_object_shares_the_one_queue():
    image_queue.reset_queues()
    assert svc.AIService()._get_image_queue() is svc.AIService()._get_image_queue()


# ── two builds at once ───────────────────────────────────────────────────


def test_two_builds_at_once_do_not_read_each_others_state():
    """AIService is one object for the whole process. Before, build B's
    ``_ai_image_urls`` / ``_last_color_mode`` replaced build A's between
    two awaits of A."""
    service = svc.AIService()

    async def build(name, mode):
        svc.start_build_state()
        service._ai_image_urls = {f"{name}.jpg"}
        service._last_color_mode = mode
        await asyncio.sleep(0.01)  # the other build runs here
        child = await asyncio.gather(asyncio.sleep(0, result=None), _read(service))
        service._note_ai_image(f"{name}-2.jpg")
        return service._ai_image_urls, service._last_color_mode, child[1]

    async def _read(s):
        return s._last_color_mode  # a task the build spawned sees the build's state

    async def go():
        return await asyncio.gather(build("a", "dark"), build("b", "light"))
    a, b = asyncio.run(go())
    assert a == ({"a.jpg", "a-2.jpg"}, "dark", "dark")
    assert b == ({"b.jpg", "b-2.jpg"}, "light", "light")


# ── the preview and the finished page ────────────────────────────────────


def test_placeholder_is_tidy_and_recognised():
    url = late_images.pending_image_url()
    assert url.startswith("data:image/svg+xml") and late_images.is_pending_image(url)
    page = f'<img src="{url}">'
    assert late_images.has_pending_images(page) and not late_images.has_pending_images('<img src="https://x/y.jpg">')
    assert late_images.preview_not_publishable("ms")["error"] == "images_still_generating"
    assert "Gambar masih sedang dijana" in late_images.preview_not_publishable("ms")["message"]
    assert "still being made" in late_images.preview_not_publishable("en")["message"]


# Simulated seconds per real second. The page composer's own CPU time is
# real, so it counts SCALE times over: the limits below leave room for it.
SCALE = 50.0


@pytest.fixture(scope="module")
def rounds():
    """Five simulated builds at once through the real build code with a
    mocked image provider (no network, nothing spent)."""
    import load_test_builds
    return {
        "new": asyncio.run(load_test_builds.run_round(5, flow="new", scale=SCALE, seed=3, spread=20.0)),
        "one": asyncio.run(load_test_builds.run_round(1, flow="new", scale=SCALE, seed=3, spread=0.0)),
    }


def test_a_preview_goes_out_long_before_the_pictures_are_done(rounds):
    for key in ("one", "new"):
        s = rounds[key]["summary"]
        assert s["builds_failed"] == 0, s["errors"]
        assert s["max_images_in_flight"] <= s["limit"]
        for row in rounds[key]["rows"]:
            assert row["preview_has_placeholders"] is True  # tidy placeholders, not broken images
            assert row["preview"] < row["done"]
    one = rounds["one"]["summary"]
    # Plan 12-27 s + copy 3-5 s, where one image alone takes 47-79 s: the
    # preview is there in about a third of the time the build takes.
    assert one["preview_p50"] < 75, one
    assert one["ready_to_publish_p50"] > one["preview_p50"] + 30


def test_the_finished_page_never_carries_a_placeholder(rounds):
    for key in ("one", "new"):
        assert rounds[key]["summary"]["placeholders_in_any_finished_page"] is False
        for row in rounds[key]["rows"]:
            assert row["placeholders_in_final"] is False


def test_a_busy_server_finishes_on_time_and_adds_the_late_pictures(rounds):
    s = rounds["new"]["summary"]
    # 5 builds x 6 pictures at 3 at a time cannot all be drawn in the
    # 150 s a build waits: the builds still finish, and the rest follow.
    assert s["late_pictures"] > 0 and s["builds_with_late_pictures"] > 0
    assert s["ready_to_publish_max"] < 330, s  # 150 s of waiting for pictures + the checks, not 10 minutes
    assert s["all_pictures_max"] > s["ready_to_publish_max"]  # the rest arrived afterwards
    late_rows = [r for r in rounds["new"]["rows"] if r.get("late")]
    assert any(r.get("late_patched") for r in late_rows), late_rows
    assert all(not r.get("late_placeholders") for r in late_rows)


def test_a_page_whose_pictures_are_only_late_is_not_called_missing():
    """Fix 2 flags a build that asked for pictures and has none. On a busy
    server they may simply not be drawn yet: that is said, not flagged."""
    from app.models.schemas import AIGenerationResponse
    service = svc.AIService()
    svc.start_build_state()
    service._last_image_outcome = {"wanted": 6, "none_on_page": True, "late": 6}
    resp = service._flag_missing_images(AIGenerationResponse(html_content="<html></html>", meta_title="t", meta_description="d", sections=[], integrations_included=[]))
    assert resp.needs_manual_review is False
    assert any(w.startswith("images_late: 6") for w in resp.validation_warnings)
    service._last_image_outcome = {"wanted": 6, "none_on_page": True, "late": 0}
    resp = service._flag_missing_images(AIGenerationResponse(html_content="<html></html>", meta_title="t", meta_description="d", sections=[], integrations_included=[]))
    assert resp.needs_manual_review is True  # really missing: still flagged


# ── late pictures into a stored page ─────────────────────────────────────

BUILT = (
    '<html><head><title>Kedai</title><script>var a = "kept";</script></head><body>'
    '<section id="home"><img src="https://images.unsplash.com/photo-1?w=1200&amp;q=80"><h1>Kedai Ali</h1></section>'
    '<section id="menu"><h2>Menu</h2><ul><li class="bmf-card bmf-text-only"><h4>Nasi Lemak</h4><span>RM5.00</span></li></ul></section>'
    '<section id="location"><h2>Lokasi</h2></section>'
    '<!-- chat widget --><script src="/widgets/chat-widget.js"></script></body></html>'
)
LATE = (
    '<html><head><title>Kedai</title></head><body>'
    '<section id="home"><img src="https://res.cloudinary.com/d/hero.jpg"><h1>Kedai Ali</h1></section>'
    '<section id="menu"><h2>Menu</h2><ul><li class="bmf-card"><img src="https://res.cloudinary.com/d/1.jpg" alt="Nasi Lemak"><h4>Nasi Lemak</h4><span>RM5.00</span></li></ul></section>'
    '<section class="bs-gallery" id="gallery"><h2>Galeri</h2><img src="https://res.cloudinary.com/d/2.jpg"></section>'
    '<section id="location"><h2>Lokasi</h2></section></body></html>'
)
HERO = {"hero_from": "https://images.unsplash.com/photo-1?w=1200&q=80", "hero_to": "https://res.cloudinary.com/d/hero.jpg"}


def test_late_pictures_go_into_the_page_and_nothing_else_changes():
    out, report = late_images.apply_late_images(BUILT, LATE, **HERO)
    assert report.changed and report.updated == ["menu", "gallery (added)", "hero"]
    assert 'src="https://res.cloudinary.com/d/1.jpg"' in out and 'id="gallery"' in out
    assert "https://res.cloudinary.com/d/hero.jpg" in out and "unsplash" not in out
    assert out.index('id="menu"') < out.index('id="gallery"') < out.index('id="location"')
    # Everything outside those sections is byte for byte what it was.
    assert out.startswith(BUILT[:BUILT.index('<section id="home">')])
    assert out.endswith(BUILT[BUILT.index('<section id="location">'):])
    # A second delivery changes nothing.
    again, report2 = late_images.apply_late_images(out, LATE, **HERO)
    assert again == out and not report2.changed


def test_a_section_someone_edited_is_left_alone():
    edited = BUILT.replace("RM5.00", "RM6.00")
    out, report = late_images.apply_late_images(edited, LATE)
    assert "RM6.00" in out and "res.cloudinary.com/d/1.jpg" not in out
    assert report.skipped == ["menu: the section was edited"]
    assert 'id="gallery"' in out  # the gallery has no words of the merchant's: still added


def test_a_late_menu_photo_may_move_its_card_and_bring_its_label():
    """Seen in the load test: the menu lists the items with a photo first
    and tags a generated photo "Gambar hiasan". Neither is an edit."""
    built = (
        '<body><section id="menu"><ul>'
        '<li><img src="https://res.cloudinary.com/d/a.jpg"><span class="bmf-ai-label">Gambar hiasan</span><h4>Roti Canai</h4><span>RM2.00</span></li>'
        '<li class="bmf-text-only"><h4>Nasi Lemak</h4><span>RM5.00</span></li>'
        '<li class="bmf-text-only"><h4>Teh Tarik</h4><span>RM2.50</span></li>'
        '</ul></section><section id="location"></section></body>'
    )
    late = (
        '<body><section id="menu"><ul>'
        '<li><img src="https://res.cloudinary.com/d/a.jpg"><span class="bmf-ai-label">Gambar hiasan</span><h4>Roti Canai</h4><span>RM2.00</span></li>'
        '<li><img src="https://res.cloudinary.com/d/c.jpg"><span class="bmf-ai-label">Gambar hiasan</span><h4>Teh Tarik</h4><span>RM2.50</span></li>'
        '<li class="bmf-text-only"><h4>Nasi Lemak</h4><span>RM5.00</span></li>'
        '</ul></section><section id="location"></section></body>'
    )
    out, report = late_images.apply_late_images(built, late)
    assert report.updated == ["menu"] and "d/c.jpg" in out
    # A changed price is still an edit, whatever the order.
    out, report = late_images.apply_late_images(built.replace("RM2.50", "RM3.00"), late)
    assert "RM3.00" in out and "d/c.jpg" not in out and report.skipped == ["menu: the section was edited"]


def test_a_hero_built_without_a_photo_gets_it_when_it_arrives():
    """A food page whose hero photo had not arrived was built with the
    no-photo hero (headline beside a card of items)."""
    built = (
        '<body><section class="bs-hero bs-hero-solid" id="home"><h1 class="bs-h1">Kek Sedap Shah Alam</h1>'
        '<p class="bs-sub">Kek buatan rumah</p><div class="bs-hero-card">Kek Coklat RM45</div></section>'
        '<section id="location"></section></body>'
    )
    late = (
        '<body><section class="bs-hero" id="home"><div class="bs-hero-media"><img src="https://res.cloudinary.com/d/hero.jpg">'
        '<span class="bs-ai-label">Gambar hiasan</span></div><h1 class="bs-h1">Kek Sedap Shah Alam</h1>'
        '<p class="bs-sub">Kek buatan rumah</p></section><section id="location"></section></body>'
    )
    out, report = late_images.apply_late_images(built, late)
    assert report.updated == ["hero (photo added)"] and "d/hero.jpg" in out and "bs-hero-solid" not in out
    assert late_images.apply_late_images(out, late)[0] == out  # once
    renamed = built.replace("Kek Sedap Shah Alam", "Kek Sedap Klang")  # the merchant changed the headline
    out, report = late_images.apply_late_images(renamed, late)
    assert out == renamed and report.skipped == ["hero: the section was edited"]


def test_late_pictures_are_added_as_they_arrive_not_all_at_the_end():
    async def go():
        rounds = []

        async def deliver(payload):
            rounds.append((sorted(payload["slots"]), payload["remaining"], payload["final"]))

        async def recompose(arrived):
            return {"html": "<html></html>", "slots": sorted(arrived)}

        async def picture(delay, url):
            await asyncio.sleep(delay)
            return url, True

        finished = []
        late = late_images.LateImages(deliver=deliver, wait_seconds=0.25, batch_seconds=0.01, on_done=lambda: finished.append(True))
        tasks = [
            ("hero", None, asyncio.ensure_future(picture(0.02, "h.jpg"))),
            ("gallery1", "Nasi", asyncio.ensure_future(picture(0.1, "g1.jpg"))),
            ("gallery2", "Teh", asyncio.ensure_future(picture(0.1, None))),   # refused by the check
            ("gallery3", "Roti", asyncio.ensure_future(picture(5, "never.jpg"))),  # past the limit
        ]
        late.set_recompose(recompose)
        late.hand_over(tasks, interim={})
        late.page_saved()
        outcome = await late.wait()
        return rounds, outcome, finished, tasks[3][2].cancelled()
    rounds, outcome, finished, abandoned = asyncio.run(go())
    assert rounds == [(["hero"], 3, False), (["gallery1", "hero"], 1, False)]
    assert outcome["arrived"] == 2 and outcome["gave_up"] == 1 and outcome["deliveries"] == 2
    assert finished == [True] and abandoned  # the one past the limit is stopped, not left running


def test_a_preview_is_never_used_as_the_source_of_late_pictures():
    preview = LATE.replace("https://res.cloudinary.com/d/1.jpg", late_images.pending_image_url())
    out, report = late_images.apply_late_images(BUILT, preview)
    assert out == BUILT and not report.changed


class _Table:
    def __init__(self, db, name):
        self.db, self.name, self._eq, self._update = db, name, {}, None

    def select(self, *_a):
        return self

    def update(self, values):
        self._update = values
        return self

    def eq(self, key, value):
        self._eq[key] = value
        return self

    def execute(self):
        rows = [r for r in self.db[self.name] if all(r.get(k) == v for k, v in self._eq.items())]
        if self._update is not None:
            for r in rows:
                r.update(self._update)
        return type("R", (), {"data": [dict(r) for r in rows]})()


class _Supabase:
    def __init__(self, **tables):
        self.db = tables

    def table(self, name):
        return _Table(self.db, name)


def _deliver(status, storage):
    db = _Supabase(
        generation_jobs=[{"job_id": "j1", "status": "completed", "html": BUILT}],
        websites=[{"id": "w1", "user_id": "u1", "subdomain": "kedai-ali" if status == "published" else "draft-w1",
                   "status": status, "html_content": BUILT}],
    )

    async def _get(path):
        return storage.get(path)

    async def _put(path, html):
        storage[path] = html

    done = asyncio.run(build_preview.deliver_late_images(
        {"html": LATE, **HERO}, job_id="j1", website_id="w1", supabase=db,
        storage_get=_get, storage_put=_put, recheck_after=0,
    ))
    return db.db, done


def test_pictures_that_finish_before_publishing_update_the_draft():
    storage = {}
    db, done = _deliver("pending_payment", storage)
    assert "res.cloudinary.com/d/1.jpg" in db["generation_jobs"][0]["html"]
    assert "res.cloudinary.com/d/1.jpg" in db["websites"][0]["html_content"]  # what a payment will publish
    assert storage == {} and done["live"] is None


def test_pictures_that_finish_after_publishing_update_the_live_page():
    live = BUILT.replace("</body>", "<script>window.DELIVERY=1</script></body>")  # as changed at publish time
    storage = {"kedai-ali/index.html": live, "u1/kedai-ali/index.html": live}
    db, done = _deliver("published", storage)
    for path in ("kedai-ali/index.html", "u1/kedai-ali/index.html"):
        assert "res.cloudinary.com/d/1.jpg" in storage[path] and 'id="gallery"' in storage[path]
        assert "window.DELIVERY=1" in storage[path]  # what publishing added is still there
    assert [r["path"] for r in done["live"]] == ["kedai-ali/index.html", "u1/kedai-ali/index.html"]


def test_a_browser_that_still_holds_the_old_page_publishes_the_new_pictures():
    """The build ended at 150 s with two pictures still being drawn; they
    arrived a minute later; the merchant then pressed Publish in a tab
    that fetched the page before they arrived."""
    storage = {}
    _deliver("pending_payment", storage)  # the late pictures arrive (site w1)
    sent_by_browser = BUILT
    out = build_preview.with_late_images(sent_by_browser, "w1")
    assert "res.cloudinary.com/d/1.jpg" in out and "res.cloudinary.com/d/hero.jpg" in out
    edited = BUILT.replace("RM5.00", "RM7.00")  # the merchant changed a price in the editor
    assert "RM7.00" in build_preview.with_late_images(edited, "w1")
    assert build_preview.with_late_images(BUILT, "another-site") == BUILT
    assert build_preview.with_late_images(BUILT, None) == BUILT


# ── the endpoints ────────────────────────────────────────────────────────


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app)


def test_status_hands_out_the_preview_only_while_the_job_is_running(client, monkeypatch):
    import app.main as main
    job = {"job_id": "job-prev", "status": "processing", "progress": 40, "html": None, "updated_at": None}

    async def _job(_id):
        return dict(job)
    monkeypatch.setattr(main, "get_job_from_supabase", _job)
    preview = f'<html><body><img src="{late_images.pending_image_url()}"></body></html>'
    build_preview.put("job-prev", preview, {"images_total": 5, "seconds": 31.2})
    data = client.get("/api/generate/status/job-prev").json()
    assert data["status"] == "processing" and data["html"] is None  # nothing publishable yet
    assert data["preview_html"] == preview and data["preview"] == {"ready": True, "images_pending": 5, "seconds": 31.2}
    # Finished with two pictures still being drawn: the finished page, and a count.
    job.update(status="completed", progress=100, html="<html><body>done</body></html>")
    build_preview.note_late("job-prev", 2)
    data = client.get("/api/generate/status/job-prev").json()
    assert data["html"] == "<html><body>done</body></html>" and "preview_html" not in data and data["images_late"] == 2
    build_preview.drop("job-prev")
    assert "images_late" not in client.get("/api/generate/status/job-prev").json()


def test_a_preview_cannot_be_published(client):
    from app.core.security import get_current_user
    from app.main import app
    app.dependency_overrides[get_current_user] = lambda: {"sub": "11111111-1111-1111-1111-111111111111"}
    try:
        resp = client.post("/api/publish", json={
            "html_content": f'<html><body><img src="{late_images.pending_image_url()}"></body></html>',
            "subdomain": "kedai-ali", "project_name": "Kedai Ali",
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 409 and resp.json()["error"] == "images_still_generating"


# ── a second, different brief while one is building ──────────────────────

FIRST = {"business_name": "Kedai Ali", "description": "Nasi lemak dan kuih di Shah Alam"}


def test_same_brief_is_recognised_whatever_the_spacing_or_case():
    assert generation_access.same_brief(FIRST, {"business_name": " kedai  ali ", "description": "NASI lemak dan kuih di Shah Alam"})
    assert generation_access.same_brief('{"business_name": "Kedai Ali", "description": "Nasi lemak dan kuih di Shah Alam"}', FIRST)
    assert not generation_access.same_brief(FIRST, {"business_name": "Salon Seri", "description": "Salon rambut wanita"})
    assert not generation_access.same_brief(FIRST, {**FIRST, "description": "Kedai baju kurung"})
    assert generation_access.same_brief(None, FIRST)  # an old job with no stored brief: still double-click protection
    assert '"Kedai Ali"' in generation_access.still_building_message("ms", "Kedai Ali")
    assert "masih sedang dibina" in generation_access.still_building_message("ms")
    assert "still being built" in generation_access.still_building_message("en", "Kedai Ali")


class _Jobs:
    """The slice of the Supabase client the debounce reads."""
    def __init__(self, rows):
        self.rows = rows

    def table(self, _name):
        return self

    def select(self, *_a):
        return self

    def eq(self, *_a):
        return self

    def gte(self, *_a):
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a):
        return self

    def execute(self):
        return type("R", (), {"data": list(self.rows)})()


def _start(client, monkeypatch, body, recent):
    import app.main as main
    monkeypatch.setattr(main, "supabase", _Jobs(recent))
    return client.post(
        "/api/generate/start",
        json={"whatsapp_number": "0126973105", "user_id": "u-two", "language": "ms", **body},
        headers=generation_auth("u-two"),
    )


def test_a_double_click_still_gets_the_same_job_back(client, monkeypatch):
    recent = [{"job_id": "job-1", "status": "processing", "created_at": "now", "input_payload": FIRST}]
    resp = _start(client, monkeypatch, FIRST, recent)
    assert resp.status_code == 200
    assert resp.json() == {"success": True, "job_id": "job-1", "status": "processing", "deduplicated": True}


def test_a_different_brief_is_told_one_is_still_building(client, monkeypatch):
    recent = [{"job_id": "job-1", "status": "processing", "created_at": "now", "input_payload": FIRST}]
    resp = _start(client, monkeypatch, {"business_name": "Salon Seri", "description": "Salon rambut wanita di Klang"}, recent)
    assert resp.status_code == 409
    data = resp.json()
    assert data["error"] == "build_in_progress" and data["job_id"] == "job-1" and data["business_name"] == "Kedai Ali"
    assert 'Satu laman "Kedai Ali" masih sedang dibina' in data["message"]
    assert data.get("deduplicated") is None  # never the first job passed off as this one
