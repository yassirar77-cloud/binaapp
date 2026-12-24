"""
Fix 2 (photos): the picture a prompt asks for and the picture the check
expects come from ONE spec, a retry changes the picture, and a site that
asked for AI pictures never ships with none.

Evidence: job ea5fff8d (a wedding photographer). The prompts drew wedding
couples; the check expected "a photography studio with equipment or
backdrop" and refuses faces. All five hero/gallery pictures were refused,
each was generated twice (320 s), and the page was published with none.
"""

import re
from unittest.mock import AsyncMock

import pytest

import app.services.ai_service as ai_service_module
from app.models.schemas import AIGenerationResponse, Language, WebsiteGenerationRequest
from app.services import image_subjects as isub
from app.services.ai_service import AIService

SUBJECTS = list(isub.SUBJECTS)
IDS = [s.key for s in SUBJECTS]
SLOTS = ["hero", "gallery1", "gallery2", "gallery3", "gallery4", "menuphoto1", "menuphoto2"]

#: Somebody in the frame. The check refuses a face, so no prompt may ask
#: for the person who would have one.
_PERSON = re.compile(
    r"\b(person|man|woman|customer|client|staff|worker|technician|mechanic|stylist|couple|bride|groom|"
    r"model|student|teacher|doctor|nurse|trainer|photographer|portrait|smiling|family)\b", re.I,
)


def _body(prompt: str) -> str:
    assert prompt.endswith(isub.NEGATIVE_PROMPT)
    return prompt[: -len(isub.NEGATIVE_PROMPT)]


def _all_prompts(subject):
    """Every prompt this category can send for a page: first attempts,
    second attempts (with and without an item card) and the last hero."""
    out = [("hero", isub.lock_prompt("hero", subject, context="Kedai contoh di Shah Alam"))]
    for n, item in enumerate(["Pakej Asas", "Servis Biasa", "Item 1", "Special", "Lain-lain", "Set A"], 1):
        first = isub.lock_prompt("item", subject, item=item, context="Kedai contoh di Shah Alam", variant=n)
        out.append((f"item{n}", first))
        out.append((f"retry{n}", isub.stricter_prompt(first, subject, n, item=item)))
        out.append((f"retry{n}-unnamed", isub.stricter_prompt(first, subject, n, named=False, item=item)))
    out.append(("hero-retry", isub.stricter_prompt(out[0][1], subject, 0)))
    out.append(("hero-last", isub.plain_hero_prompt(subject)))
    out += [(f"plain{v}", isub.plain_scene_prompt(subject, v)) for v in range(6)]
    return out


# ── one spec for the prompt and for the check ────────────────────────────


@pytest.mark.parametrize("subject", SUBJECTS, ids=IDS)
def test_the_check_expects_the_scene_its_own_prompt_asked_for(subject):
    for name, prompt in _all_prompts(subject):
        scene = isub.requested_scene(prompt)
        expected = isub.expected_subject(subject, prompt)
        # The category's label leads, then the very scene that was sent.
        assert expected.startswith(subject.vision_label), name
        assert scene and f'"{scene}"' in expected, name
        # Only the scene: not the exclusions, not the line about the business.
        assert "no watermark" not in scene and "for the business" not in scene, (name, scene)
        assert scene.lower() in prompt.lower().replace("\n", " "), name


@pytest.mark.parametrize("subject", SUBJECTS, ids=IDS)
def test_no_category_asks_for_a_person_the_check_would_refuse(subject):
    for name, prompt in _all_prompts(subject):
        body = _body(prompt).replace("no people", "").replace("for the business: Kedai contoh di Shah Alam", "")
        assert not _PERSON.search(body), (subject.key, name, _PERSON.search(body).group(0), body[:200])


def test_food_has_one_label_too():
    assert isub.expected_subject(None, "Nasi Lemak Ayam").startswith(isub.FOOD_VISION_LABEL)
    assert isub.expected_subject(None, None) == isub.FOOD_VISION_LABEL
    assert "food or drink" in isub.FOOD_VISION_LABEL


# ── the photographer from the evidence ───────────────────────────────────

WEEZEE = (
    "Weezee Photography ialah jurugambar perkahwinan dan majlis di Shah Alam. "
    "Browse my portfolio and book by email."
)


def test_a_photographers_five_pictures_are_people_free_and_all_different():
    subject = isub.subject_for("services", "Weezee Photography", WEEZEE)
    assert subject.key == "photography"
    hero = isub.lock_prompt("hero", subject, context=WEEZEE)
    items = [
        isub.lock_prompt("item", subject, item=name, context=WEEZEE, variant=n)
        for n, name in enumerate(["Wedding Photography", "Event Coverage", "Pre-Wedding", "Portrait Session"], 1)
    ]
    assert len({hero, *items}) == 5
    for prompt in (hero, *items):
        body = _body(prompt)
        assert "no people" in body and not _PERSON.search(body.replace("no people", "").split("for the business")[0])
        # Package names stay out: they are what drew the couples.
        assert not re.search(r"wedding photography|event coverage|pre-wedding|portrait session", body, re.I)
    joined = " ".join(items + [hero]).lower()
    # Camera and lens, printed album, wedding details, venue decor.
    for word in ("camera", "lens", "album", "rings", "venue"):
        assert word in joined, word
    # The label names the same things, so the check cannot contradict them.
    for word in ("camera", "album", "venue"):
        assert word in subject.vision_label.lower()


# ── a retry changes the picture, not only the wording ────────────────────


@pytest.mark.parametrize("subject", SUBJECTS, ids=IDS)
def test_a_second_attempt_for_an_item_is_a_different_picture(subject):
    for n, item in enumerate(["Pakej Asas", "Servis Biasa", "Chemical Wash", "Baju Kurung Moden"], 1):
        first = isub.lock_prompt("item", subject, item=item, context="Kedai contoh", variant=n)
        second = isub.stricter_prompt(first, subject, n, item=item)
        one, two = isub.requested_scene(first), isub.requested_scene(second)
        assert two != one and not two.startswith(one), (subject.key, item)
        assert "nothing written or printed anywhere" in second


def test_weak_matches_from_the_live_test():
    # Salon: haircut, keratin and colour were three pictures of one chair.
    salon = isub.subject_for("salon", "Salon Seri", "salon rambut wanita")
    three = {isub.requested_scene(isub.lock_prompt("item", salon, item=i)) for i in ("Haircut", "Keratin Treatment", "Hair Colour")}
    assert len(three) == 3 and not any("salon chair, large mirror" in s for s in three)
    # "Baju Kurung Moden" came back as an open-front cardigan.
    words = isub.garment_words("Baju Kurung Moden")
    assert "closed-front pullover" in words and "no buttons or front opening" in words and "long skirt" in words
    # The boutique hero was a cropped black cloth: it is the whole rail now.
    clothing = isub.subject_for("clothing", "Butik", "butik baju kurung")
    assert "clothing rail" in clothing.hero_clause and "shoulder to hem" in clothing.hero_clause and "wide view" in clothing.hero_clause
    # An air-cond service is not a car workshop, and its services differ.
    ac = isub.subject_for("services", "CoolAir", "servis aircond rumah")
    assert ac.key == "aircond"
    scenes = {isub.requested_scene(isub.lock_prompt("item", ac, item=i)) for i in ("Normal Service", "Chemical Wash", "Gas Top-up")}
    assert len(scenes) == 3 and all("air-conditioner" in s or "air conditioner" in s or "gauge" in s for s in scenes)


# ── never zero pictures when AI pictures were asked for ──────────────────


def test_fallback_photos_exist_only_for_real_categories():
    keys = {s.key for s in SUBJECTS}
    assert set(isub.FALLBACK_PHOTOS) <= keys
    # Every category but the catch-all has at least one hand-checked photo.
    assert keys - set(isub.FALLBACK_PHOTOS) == {"services_generic"}
    for subject in SUBJECTS:
        for url in isub.fallback_photo_urls(subject):
            assert re.fullmatch(r"https://images\.unsplash\.com/photo-\d{10,13}-[0-9a-f]{12}\?w=1200&q=80", url), url
    assert isub.fallback_photo_urls(None) == []


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setenv("IMAGE_CHECK_ENABLED", "true")
    monkeypatch.setattr(ai_service_module, "FREE_AI_IMAGES_PER_SITE", 6, raising=False)
    svc = AIService()
    svc.qwen_api_key = "qwen-key"
    svc.zai_api_key = None
    return svc


def _photographer(**kw):
    base = dict(
        description=WEEZEE, language=Language.MALAY, business_name="Weezee Photography",
        business_type="services", subdomain="weezee-test", whatsapp_number="0123456789",
    )
    base.update(kw)
    return WebsiteGenerationRequest(**base)


def _response():
    return AIGenerationResponse(
        html_content="<html></html>", meta_title="t", meta_description="d", sections=[], integrations_included=[],
    )


OK = '{"has_text": false, "has_food": false, "has_face": false, "matches_category": true, "reason": "ok"}'
FACE = '{"has_text": false, "has_food": false, "has_face": true, "matches_category": true, "reason": "a couple facing the camera"}'


@pytest.mark.asyncio
async def test_when_every_generated_picture_is_refused_the_page_still_has_pictures(service):
    """The live failure: five pictures, five refusals, an empty page."""
    made = []

    async def _gen(prompt, **_kw):
        made.append(prompt)
        return f"https://res.cloudinary.com/demo/image/upload/v1/gen{len(made)}.jpg"

    async def _check(messages):
        url = messages[1]["content"][0]["image_url"]["url"]
        return FACE if "res.cloudinary.com" in url else OK  # every generated picture has a face

    service._generate_image = _gen
    service._call_image_check_model = _check
    service.extract_service_names = AsyncMock(return_value=["Wedding Photography", "Event Coverage"])
    urls = {}
    generated = await service._autofill_missing_images(_photographer(), urls, max_ai_images=6)

    assert generated == 0  # stock is never counted (or billed) as an AI image
    stock = isub.fallback_photo_urls(isub.subject_for("services", "", WEEZEE))
    assert urls["hero"] == stock[0]
    assert urls["gallery1"] in stock and urls["gallery2"] in stock and len({urls["hero"], urls["gallery1"], urls["gallery2"]}) == 3
    assert urls["gallery1_name"] == "Wedding Photography"
    outcome = service._last_image_outcome
    assert outcome["stock_fallback"] == 3 and outcome["none_on_page"] is False
    # Attempts: hero three (the third is the plain scene), each item two.
    assert len(made) == 3 + 3 + 1
    # And the response says a stock photo stood in.
    response = service._flag_missing_images(_response())
    assert any(w.startswith("images_stock_fallback") for w in response.validation_warnings)
    assert response.needs_manual_review is False


@pytest.mark.asyncio
async def test_item_cards_keep_their_text_tile_rather_than_a_stock_photo(service):
    """A card that names the merchant's own item is never given a stock
    picture of something else: only the hero is filled."""
    from app.models.schemas import MenuItemInput

    service._generate_image = AsyncMock(return_value=None)  # provider down
    service._call_image_check_model = AsyncMock(return_value=OK)
    urls = {}
    req = _photographer(menu_items=[MenuItemInput(name="Pakej Nikah", price="1500"), MenuItemInput(name="Pakej Sanding", price="2500")])
    await service._autofill_missing_images(req, urls, max_ai_images=6)
    assert urls.get("hero") and not any(k.startswith("gallery") for k in urls)


@pytest.mark.asyncio
async def test_a_page_left_with_no_picture_is_flagged_not_passed(service):
    """A category with no checked stock photo (the catch-all) and a provider
    that is down: nothing can be shown, so a human is told."""
    service._generate_image = AsyncMock(return_value=None)
    service._call_image_check_model = AsyncMock(return_value=OK)
    urls = {}
    req = _photographer(description="Perkhidmatan am untuk komuniti setempat", business_name="Khidmat Am")
    assert isub.subject_for("services", req.business_name, req.description).key == "services_generic"
    service.extract_service_names = AsyncMock(return_value=["Khidmat A"])
    await service._autofill_missing_images(req, urls, max_ai_images=6)
    assert not urls.get("hero") and service._last_image_outcome["none_on_page"] is True

    response = service._flag_missing_images(_response())
    assert response.needs_manual_review is True
    assert any(w.startswith("images_missing") for w in response.validation_warnings)


def test_the_flag_survives_a_rebuild_that_reuses_the_images(service):
    service._last_image_outcome = {"wanted": 5, "generated": 0, "stock_fallback": 0, "none_on_page": True}
    bundle = {"image_outcome": dict(service._last_image_outcome)}
    service._last_image_outcome = {}
    service._last_image_outcome = dict(bundle.get("image_outcome") or {})
    assert service._flag_missing_images(_response()).needs_manual_review is True
