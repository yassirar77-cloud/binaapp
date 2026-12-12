"""Stability's /v2beta/stable-image/generate/core answers 410 Gone
("endpoint_sunset") since the API moved to Comfy. Before this fix every
image the Z.ai deadline rerouted to Stability was lost: Kopi Senja Cafe
(Dec 2026) queued 5 photos, got 2 — the hero and one menu card.

What holds now:

* a 410 marks Stability retired for the current base URL;
* a retired Stability is never a reroute target — images wait for Z.ai;
* an image already rerouted when the 410 lands goes back to Z.ai;
* STABILITY_API_BASE_URL points the same path at a new host, which clears
  the retired mark.
"""

import asyncio

import pytest


@pytest.fixture(autouse=True)
def _fresh_retired_flag(monkeypatch):
    from app.services import ai_service as svc
    monkeypatch.setitem(svc._STABILITY_RETIRED, "value", False)
    monkeypatch.setitem(svc._STABILITY_RETIRED, "base", "")
    monkeypatch.delenv("STABILITY_API_BASE_URL", raising=False)
    yield


def test_a_410_marks_stability_retired_for_its_host_only(monkeypatch):
    from app.services import ai_service as svc
    assert not svc.stability_retired()
    svc.mark_stability_retired()
    assert svc.stability_retired()
    monkeypatch.setenv("STABILITY_API_BASE_URL", "https://stability.comfy.org/")
    assert svc.stability_api_base_url() == "https://stability.comfy.org"
    assert not svc.stability_retired()


def test_retired_stability_is_never_a_reroute_target(monkeypatch):
    from app.services import ai_service as svc
    monkeypatch.setenv("IMAGE_PHASE_TARGET_SECONDS", "100")
    monkeypatch.setenv("ZAI_IMAGE_EXPECTED_SECONDS", "40")
    s = svc.AIService()
    s.stability_api_key = "sk-test"
    phase = s._new_zai_image_phase()
    phase["queued"] = 2
    assert s._zai_turn_too_late(phase)              # 3rd image: ~120s > 100s
    svc.mark_stability_retired()
    assert not s._zai_turn_too_late(phase)          # nowhere to send it: wait
    phase["spent"] = phase["budget"] + 1
    assert not s._zai_phase_exhausted(phase)        # budget no longer drops photos


def test_kopi_senja_five_photos_all_arrive(monkeypatch):
    """The production run, scaled down: 5 images, Z.ai 'takes' 0.4s each,
    target 1s, Stability answers 410. All 5 must come from Z.ai."""
    from app.services import ai_service as svc
    monkeypatch.setenv("IMAGE_PROVIDER", "zai")
    monkeypatch.setenv("IMAGE_PHASE_TARGET_SECONDS", "1")
    monkeypatch.setenv("ZAI_IMAGE_EXPECTED_SECONDS", "0.4")
    monkeypatch.setenv("ZAI_IMAGE_REQUEST_DELAY_SECONDS", "0")
    s = svc.AIService()
    s.stability_api_key = "sk-test"
    s.zai_api_key = "zai-test"
    used = []

    async def _zai(prompt):
        await asyncio.sleep(0.4)
        used.append("zai")
        return f"https://res.cloudinary.com/x/image/upload/{len(used)}.jpg"

    async def _stab(prompt, food=True, doodle=False):
        used.append("stability-410")
        svc.mark_stability_retired()
        return None
    monkeypatch.setattr(s, "_generate_image_zai", _zai)
    monkeypatch.setattr(s, "_generate_stability_image", _stab)

    async def _run():
        phase = s._new_zai_image_phase()
        return await asyncio.gather(*[
            s._generate_image(name, food=True, zai_phase=phase)
            for name in ("hero", "Kopi Senja Signature", "Spanish Latte", "Americano", "Kopi O Kampung")
        ])
    urls = asyncio.run(_run())
    assert all(urls), urls
    assert used.count("zai") == 5
    # Stability is asked at most by the images rerouted before the first 410.
    assert used.count("stability-410") <= 3


def test_no_zai_key_means_no_retry_loop(monkeypatch):
    from app.services import ai_service as svc
    monkeypatch.setenv("IMAGE_PROVIDER", "zai")
    s = svc.AIService()
    s.stability_api_key = "sk-test"
    s.zai_api_key = ""
    calls = []

    async def _zai(prompt):
        calls.append("zai")
        return None

    async def _stab(prompt, food=True, doodle=False):
        calls.append("stab")
        svc.mark_stability_retired()
        return None
    monkeypatch.setattr(s, "_generate_image_zai", _zai)
    monkeypatch.setattr(s, "_generate_stability_image", _stab)
    assert asyncio.run(s._generate_image("x", food=False, zai_phase=s._new_zai_image_phase())) is None
    assert calls == ["zai", "stab"]
