"""
A shop that sells RAW fish, meat or produce is not a restaurant.

Live test, 25 Dec 2026 ("Kedai ikan wee", a fresh fish shop): the shop was
classified as food because its only keyword was "ikan", so the photo
requests and the photo check both asked for restaurant food. "Ikan Kembung"
came back as fried fish in sambal, "Sotong" as a curry, and "Set A" (twice)
and "Biasa" as beef rendang with rice: names that describe nothing were
sent to the image model, which invented a dish.

Two rules, tested here:
  1. a seller of raw goods gets its own photo category (prompt and check
     from the same spec, and its goods being food is not a fault);
  2. an item whose name describes nothing gets no invented photo. It keeps
     its row, its name and its price.
"""

import json
import re
from unittest.mock import AsyncMock

import pytest

import app.services.ai_service as ai_service_module
from app.models.schemas import Language, MenuItemInput, WebsiteGenerationRequest
from app.services import image_subjects as isub
from app.services.ai_service import AIService
from app.services.business_types import detect_business_type, fresh_market_score

FISH_SHOP = (
    "Kedai ikan segar di Seksyen 7, Shah Alam sejak 2015. Ikan sampai terus dari jeti setiap pagi. "
    "Buka setiap hari 7 pagi hingga 2 petang, tutup hari Isnin. Penghantaran RM5 dalam 5 km."
)
FISH_ITEMS = [
    ("Ikan Kembung", "14.00"), ("Ikan Siakap", "22.00"), ("Udang Harimau", "45.00"), ("Sotong", "28.00"),
    ("Set A", "25.00"), ("Set A", "35.00"), ("Biasa", "10.00"), ("Special", "18.00"), ("Lain-lain", "5.00"),
]
COOKED_WORDS = re.compile(r"\b(cooked dish|plated|sambal|grilled|fried|curry|rice|food photo)", re.IGNORECASE)


# ── 1. what kind of business it is ─────────────────────────────────────


def test_a_fresh_fish_shop_is_a_shop_not_a_restaurant():
    assert detect_business_type(FISH_SHOP) == "general"
    assert isub.subject_for("general", "Kedai ikan wee", FISH_SHOP).key == "fishmonger"


@pytest.mark.parametrize("description, subject", [
    ("Kedai daging segar di Pasar Borong Selayang. Daging lembu tempatan dan ayam proses setiap hari.", "butcher"),
    ("Gerai sayur dan buah-buahan segar di Pasar Tani Bangi.", "greengrocer"),
    ("Pembekal ikan dan hasil laut segar untuk restoran sekitar Klang.", "fishmonger"),
])
def test_other_sellers_of_raw_goods(description, subject):
    assert detect_business_type(description) == "general"
    assert isub.subject_for("general", "", description).key == subject


@pytest.mark.parametrize("description", [
    # "kedai ikan bakar" is a restaurant: the goods are cooked.
    "Kedai ikan bakar Pak Din di Kuantan. Ikan segar dari jeti, dibakar dengan sambal kicap. Nasi putih percuma.",
    "Restoran seafood tepi pantai. Ikan segar, udang dan ketam dimasak ikut selera. Menu tom yam dan nasi goreng.",
    "Warung Pak Din. Ikan segar setiap hari.",
    "Restoran mamak 24 jam. Nasi kandar, roti canai, teh tarik.",
    "Kedai ayam goreng krispy di Bangi. Ayam segar digoreng setiap hari.",
])
def test_a_restaurant_that_says_its_fish_is_fresh_stays_a_restaurant(description):
    assert detect_business_type(description) == "food"
    assert isub.subject_for(detect_business_type(description), "", description) is None


def test_a_cooking_word_after_the_shop_phrase_cancels_it():
    assert fresh_market_score("Kedai ikan segar di Shah Alam") == 2
    assert fresh_market_score("Kedai ikan bakar Pak Din") == 0
    assert fresh_market_score("Kedai ayam goreng") == 0


def test_the_food_business_question_agrees(monkeypatch):
    svc = AIService()
    assert svc._is_food_business(FISH_SHOP) is False
    assert svc._autofill_prompt_category(FISH_SHOP) == "retail"
    # The restaurant path is untouched.
    assert svc._is_food_business("Warung Pak Din. Ikan segar setiap hari.") is True


def test_petang_is_not_a_pet_shop():
    # "pet" is inside "petang" and "karpet": a shop open "hingga 10 petang"
    # with no other keyword was given the pet-shop subject.
    assert isub.subject_for("general", "", "Kedai runcit di Kampung Baru. Buka 8 pagi hingga 10 petang.").key == "retail"
    assert isub.subject_for("general", "", "Kedai karpet dan langsir di Nilai.").key == "retail"
    assert isub.subject_for("general", "", "Pet shop di Bangi, grooming kucing.").key == "pets"
    # Longer keywords still match inside a word.
    assert isub.subject_for("services", "", "Servis aircond rumah").key == "aircond"


# ── 2. prompt and check come from the same spec, and it says RAW ───────


@pytest.mark.parametrize("key", ["fishmonger", "butcher", "greengrocer"])
def test_fresh_market_prompts_and_check_are_one_spec(key):
    subject = next(s for s in isub.SUBJECTS if s.key == key)
    hero = isub.lock_prompt("hero", subject)
    item = isub.lock_prompt("item", subject, item="Barang Satu")
    for prompt in (hero, item, isub.plain_hero_prompt(subject)):
        assert "uncooked" in prompt and "no people" in prompt
        assert not COOKED_WORDS.search(prompt), prompt
        assert not isub.has_fnb_wording(prompt), prompt
        assert prompt.endswith(isub.NEGATIVE_PROMPT)
    # The check is told what the prompt asked for, and that a cooked dish is wrong.
    label = isub.expected_subject(subject, item)
    assert subject.vision_label in label and "uncooked" in label
    assert "RAW" in subject.vision_note or "uncooked" in subject.vision_note
    assert "does NOT match" in subject.vision_note
    # Its goods are food: that alone must not fail the picture.
    assert subject.food_allowed is True
    # Never zero pictures: each has a hand-checked stock photo.
    assert isub.fallback_photo_urls(subject)


def test_a_fishmongers_items_are_drawn_as_the_raw_goods():
    fish = next(s for s in isub.SUBJECTS if s.key == "fishmonger")
    kembung = isub.lock_prompt("item", fish, item="Ikan Kembung", context="kedai ikan segar")
    assert kembung.startswith("Indian mackerel, fresh whole raw fish") and "Kembung" not in kembung
    prawns = isub.lock_prompt("item", fish, item="Udang Harimau")
    assert "raw whole prawns" in prawns
    # The colour is stated: "raw prawns" alone came back orange, the colour
    # of a boiled prawn (kedaijer, 25 Dec 2026).
    assert "grey-green" in prawns and "not orange" in prawns and "not pink" in prawns
    assert "raw whole squid" in isub.lock_prompt("item", fish, item="Sotong")
    assert "raw whole crabs" in isub.lock_prompt("item", fish, item="Ketam Bunga")
    # The second attempt is another picture, not the first one reworded.
    assert "{item}" not in fish.item_retry_clause and "uncooked" in fish.item_retry_clause


def test_only_the_fresh_market_categories_allow_food():
    assert {s.key for s in isub.SUBJECTS if s.food_allowed} == {"fishmonger", "butcher", "greengrocer"}


# ── 3. a name that describes nothing gets no invented photo ────────────


@pytest.mark.parametrize("name", [
    "Set A", "Biasa", "Special", "Lain-lain", "Item 1", "Pakej 1", "Normal Service", "Basic", "Servis Biasa",
    "Set B (2 pax)", "Combo 3", "",
])
def test_names_that_describe_nothing(name):
    assert isub.names_nothing(name) is True


@pytest.mark.parametrize("name", [
    "Ikan Kembung", "Set Sotong Krispy", "Teh O", "Nasi Lemak Biasa", "Set A – Ayam Gepuk", "Roti", "Kek Coklat",
    "Basuh 10kg", "Special Nasi Kandar",
])
def test_names_that_can_be_photographed(name):
    assert isub.names_nothing(name) is False


def _request(description, items, **kw) -> WebsiteGenerationRequest:
    base = dict(
        description=description, language=Language.MALAY, business_name="Kedai ikan wee", subdomain="kedai-ikan",
        whatsapp_number="0198765432", color_mode="light",
        menu_items=[MenuItemInput(name=n, price=p) for n, p in items],
    )
    base.update(kw)
    return WebsiteGenerationRequest(**base)


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setenv("IMAGE_CHECK_ENABLED", "true")
    monkeypatch.setattr(ai_service_module, "FREE_AI_IMAGES_PER_SITE", 10, raising=False)
    svc = AIService()
    svc.qwen_api_key = "qwen-key"
    svc.zai_api_key = None
    svc.stability_api_key = "st-key"
    return svc


def _verdict(**kw):
    base = {"has_text": False, "has_food": False, "has_face": False, "matches_category": True, "reason": "ok"}
    base.update(kw)
    return json.dumps(base)


def _capture(service):
    prompts = []

    async def _gen(prompt, **kw):
        prompts.append(prompt)
        return f"https://res.cloudinary.com/demo/image/upload/v1/{len(prompts)}.jpg"

    service._generate_image = _gen
    return prompts


@pytest.mark.asyncio
async def test_the_fish_shop_build_asks_for_raw_fish_and_nothing_invented(service):
    prompts = _capture(service)
    # The check sees food in every picture (it is fish): that must pass.
    service._call_image_check_model = AsyncMock(return_value=_verdict(has_food=True))
    image_urls = {}
    made = await service._autofill_missing_images(_request(FISH_SHOP, FISH_ITEMS), image_urls, max_ai_images=10)

    # Hero + the four items that can be shown. "Set A" (x2), "Biasa",
    # "Special" and "Lain-lain" are not sent to the image model at all.
    assert made == 5 and len(prompts) == 5
    assert prompts[0].startswith("fresh whole raw fish, grey-green raw prawns and squid laid out on crushed ice")
    for prompt in prompts:
        assert "uncooked" in prompt and not COOKED_WORDS.search(prompt), prompt
        assert not re.search(r"\b(set a|biasa|special|lain-lain)\b", prompt, re.IGNORECASE), prompt
    assert any(p.startswith("Indian mackerel") for p in prompts)
    assert any(p.startswith("sea bass") for p in prompts)
    assert any("raw whole prawns" in p for p in prompts)
    assert any("raw whole squid" in p for p in prompts)
    assert service._last_image_rejections == []
    # Every picture was checked against the fishmonger's label and note.
    sent = service._call_image_check_model.call_args.args[0][1]["content"][1]["text"]
    assert "fresh raw fish and seafood for sale" in sent and "does NOT match the category" in sent
    assert "restaurant" not in sent


@pytest.mark.asyncio
async def test_a_cooked_dish_is_refused_for_a_fish_shop(service):
    prompts = _capture(service)
    cooked = _verdict(has_food=True, matches_category=False, reason="a plate of fried fish in sambal")
    service._call_image_check_model = AsyncMock(side_effect=[cooked, _verdict(has_food=True)] + [_verdict(has_food=True)] * 8)
    image_urls = {}
    await service._autofill_missing_images(_request(FISH_SHOP, FISH_ITEMS[:1]), image_urls, max_ai_images=10)
    first = service._last_image_rejections[0]
    assert first["outcome"] == "retried" and "fried fish in sambal" in first["reason"]
    assert first["reasons"] and "food in a non-F&B image" not in first["reasons"]


@pytest.mark.asyncio
async def test_a_restaurants_unnamed_set_gets_no_invented_dish(service):
    prompts = _capture(service)
    service._call_image_check_model = AsyncMock(return_value=_verdict(has_food=True))
    mamak = "Restoran mamak 24 jam di Shah Alam. Nasi kandar, roti canai dan teh tarik."
    items = [("Nasi Lemak Ayam", "8.50"), ("Set A", "12.00"), ("Biasa", "6.00"), ("Roti Canai", "1.50")]
    image_urls = {}
    made = await service._autofill_missing_images(
        _request(mamak, items, business_name="Restoran Haji Salim"), image_urls, max_ai_images=10,
    )
    assert made == 3 and len(prompts) == 3  # hero, nasi lemak, roti canai
    assert not any(re.search(r"\b(set a|biasa)\b", p, re.IGNORECASE) for p in prompts)
    assert [image_urls.get(f"gallery{i}_name") for i in range(1, 5) if image_urls.get(f"gallery{i}")] == [
        "Nasi Lemak Ayam", "Roti Canai",
    ]


@pytest.mark.asyncio
async def test_a_set_the_merchant_described_keeps_its_photo(service):
    prompts = _capture(service)
    service._call_image_check_model = AsyncMock(return_value=_verdict(has_food=True))
    mamak = "Restoran mamak 24 jam di Shah Alam. Nasi kandar, roti canai dan teh tarik."
    request = _request(mamak, [("Roti Canai", "1.50")], business_name="Restoran Haji Salim")
    request.menu_items.append(MenuItemInput(name="Set A", price="12.00", description="Ayam goreng, nasi putih dan sambal"))
    image_urls = {}
    made = await service._autofill_missing_images(request, image_urls, max_ai_images=10)
    assert made == 3 and len(prompts) == 3  # hero, roti canai, the described set
