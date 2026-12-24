"""Category-locked image prompts and the vision check (Round 2, §A), with
the Dobi Layan Diri brief as the fixture."""

import json
import re
from unittest.mock import AsyncMock

import pytest

from app.services import image_subjects as isub
from app.services import image_vision_check as ivc

DOBI = "Dobi Layan Diri Seksyen 18 — dobi layan diri 24 jam di Seksyen 18, Shah Alam. Mesin basuh 10kg dan 20kg, pengering panas."


def test_subject_for_dobi_is_laundry_and_prompts_are_locked():
    subject = isub.subject_for("services", "Dobi Layan Diri Seksyen 18", DOBI)
    assert subject.key == "laundry"
    hero = isub.lock_prompt("hero", subject, context="Dobi Layan Diri Seksyen 18: dobi layan diri 24 jam")
    assert hero.startswith("self-service laundromat interior, front-load washing machines" if False else "self-service laundromat interior")
    assert "front-load washing machines" in hero and hero.endswith(isub.NEGATIVE_PROMPT)
    item = isub.lock_prompt("item", subject, item="Basuh 10kg", context=DOBI)
    assert item.startswith("Basuh 10kg in a self-service laundromat")
    assert not isub.has_fnb_wording(hero) and not isub.has_fnb_wording(item)
    # Idempotent negative.
    assert isub.with_negative(hero) == hero


def test_subjects_by_vertical_and_words():
    assert isub.subject_for("salon", "Salon rambut wanita").key == "salon"
    assert isub.subject_for("salon", "Barbershop lelaki, fade").key == "barber"
    # An air-cond service is a category of its own (it was drawn as a car workshop).
    assert isub.subject_for("services", "Bengkel aircond dan paip").key == "aircond"
    assert isub.subject_for("services", "Bengkel kereta dan tayar").key == "workshop"
    assert isub.subject_for("clothing", "Butik baju kurung").key == "clothing"
    assert isub.subject_for("general", "Kedai gadget dan telefon").key == "retail"
    assert isub.subject_for("services", "Perkhidmatan am").key == "services_generic"
    assert isub.subject_for("food", "Nasi kandar") is None
    assert isub.subject_for("bakery", "Kek") is None


def test_homestay_gets_the_place_not_tools_of_the_trade():
    # A homestay used to fall through to services_generic ("tools and
    # equipment"); the photos came back as toy houses with printed names
    # and were all rejected.
    brief = "Homestay Bukit Damai — homestay keluarga di Bentong, chalet kayu tepi sungai"
    subject = isub.subject_for("services", "Homestay Bukit Damai", brief)
    assert subject.key == "lodging"
    hero = isub.lock_prompt("hero", subject, context=brief)
    item = isub.lock_prompt("item", subject, item="Chalet Kayu", context=brief)
    for prompt in (hero, item):
        assert "tools" not in prompt and "equipment" not in prompt
        assert prompt.endswith(isub.NEGATIVE_PROMPT)
    assert "veranda" in hero and "guest room" in item
    for words in ("Chalet tepi pantai", "Villa percutian", "Resort dan glamping", "Penginapan murah", "Inap desa Kampung"):
        assert isub.subject_for("services", words).key == "lodging", words
    # A laundry is still a laundry, and the generic fallback is unchanged.
    assert isub.subject_for("services", "Dobi Village").key == "laundry"
    assert isub.subject_for("services", "Perkhidmatan am").key == "services_generic"


def test_fnb_wording_is_scrubbed_from_non_fnb_prompts():
    dirty = "Skilled chef plating a dish, restaurant kitchen, appetizing food photography, for the business: Dobi Layan Diri"
    clean = isub.scrub_fnb_wording(dirty)
    assert not isub.has_fnb_wording(clean)
    assert "Dobi Layan Diri" in clean
    subject = isub.subject_for("services", DOBI)
    locked = isub.lock_prompt("item", subject, item="Cuci selimut", context="restaurant-grade chef service dobi")
    assert "chef" not in locked and "restaurant" not in locked and "Cuci selimut" in locked


def test_stricter_prompt_is_stricter_and_keeps_negative():
    p = isub.lock_prompt("hero", isub.subject_for("services", DOBI))
    s = isub.stricter_prompt(p)
    assert "no people at all" in s and "absolutely no text" in s and s.endswith(isub.NEGATIVE_PROMPT)
    assert s.count("no people's faces") == 1


def test_negative_terms_cover_the_brief():
    for word in ("text", "letters", "logo", "watermark", "faces"):
        assert word in isub.NEGATIVE_TERMS
    assert isub.NEGATIVE_PROMPT.startswith("no text, no letters") and isub.NEGATIVE_PROMPT.endswith("no people's faces")


# ---- vision check -------------------------------------------------------------

def test_verdict_parsing_and_failures():
    raw = json.dumps({"has_text": True, "has_food": False, "has_face": False, "matches_category": True, "reason": "the sign says 10 kg"})
    v = ivc.parse_verdict(raw)
    assert v.failures(food_allowed=False) == ["rendered text in the image"]
    v = ivc.parse_verdict('```json\n{"has_text": "no", "has_food": "yes", "has_face": "no", "matches_category": "no"}\n```')
    assert v.failures(food_allowed=False) == ["food in a non-F&B image", "does not match the category"]
    assert v.passes(food_allowed=True) is False  # category mismatch still fails
    ok = ivc.parse_verdict('{"has_text": false, "has_food": true, "has_face": false, "matches_category": true}')
    assert ok.passes(food_allowed=True) and not ok.passes(food_allowed=False)
    assert ivc.parse_verdict("garbage") is None and ivc.parse_verdict('{"x": 1}') is None


def test_messages_carry_image_and_category():
    msgs = ivc.build_messages("https://img/x.jpg", "a self-service laundromat")
    parts = msgs[1]["content"]
    assert parts[0]["image_url"]["url"] == "https://img/x.jpg" and "laundromat" in parts[1]["text"]


@pytest.mark.asyncio
async def test_check_image_passes_when_model_unavailable():
    v = await ivc.check_image("https://img/x.jpg", "laundry", call_model=AsyncMock(return_value=None))
    assert v.checked is False and v.passes(food_allowed=False)
    v = await ivc.check_image("https://img/x.jpg", "laundry", call_model=AsyncMock(side_effect=RuntimeError("down")))
    assert v.checked is False
    face = await ivc.check_image("https://img/x.jpg", "laundry", call_model=AsyncMock(return_value='{"has_text": false, "has_food": false, "has_face": true, "matches_category": true}'))
    assert face.failures(food_allowed=False) == ["a person's face in the image"]


# ---------------------------------------------------------------------------
# Clothing: three drafts of a boutique lost 11 of 15 photographs to the text
# check. The model lettered the shop's name and the Malay item names across
# the pictures, and sewed a maker's label into every collar.
# ---------------------------------------------------------------------------

def test_the_shop_name_is_never_part_of_an_image_prompt():
    ctx = isub.without_business_name("Butik Benang Demo ialah butik pakaian yang menjual baju kurung dan tudung", "Butik Benang Demo")
    assert ctx == "butik pakaian yang menjual baju kurung dan tudung"
    assert isub.without_business_name("Kedai A, jual baju", "kedai a") == "jual baju"
    assert isub.without_business_name("Kedai A", "Kedai A") == ""
    assert isub.without_business_name("jual baju", "") == "jual baju" and isub.without_business_name("", "Kedai A") == ""


def test_a_garment_is_described_in_words_the_image_model_can_draw():
    assert isub.garment_words("Kebaya Labuh") == "long fitted long-sleeved blouse with a front opening and a long skirt"
    assert isub.garment_words("Tudung Bawal") == "plain square hijab headscarf of thin silky fabric"
    assert isub.garment_words("Kemeja Linen Putih") == "button-up shirt Linen white"
    # Whole words only, and what it does not know is left alone.
    assert isub.garment_words("Blue denim jacket") == "Blue denim jacket"
    assert isub.garment_words("Bajuku Studio") == "Bajuku Studio"
    clothing = isub.subject_for("clothing", "Butik", "baju kurung dan kebaya")
    item = isub.lock_prompt("item", clothing, item="Baju Kurung Moden", context="butik yang menjual kebaya")
    assert "Baju Kurung" not in item and "kebaya" not in item.lower()
    # A garment the glossary knows carries no business line: it lists the
    # shop's other garments, and "Tudung Bawal" came back as a tunic.
    assert "for the business" not in item
    scarf = isub.lock_prompt("item", clothing, item="Tudung Bawal", context="butik yang menjual baju kurung dan jubah")
    assert "tunic" not in scarf and "robe" not in scarf and "hijab headscarf" in scarf
    # A title the glossary does not know keeps it (and it is still in picture words).
    generic = isub.lock_prompt("item", clothing, item="Koleksi Terbaru", context="butik yang menjual kebaya")
    assert "for the business: butik yang menjual fitted long-sleeved blouse" in generic
    # A baju kurung is a pullover: "tunic" alone came back as an open-front cardigan.
    assert item.startswith("flat-lay or mannequin shot of closed-front pullover long-sleeved knee-length tunic")
    assert "no buttons or front opening" in item and "matching long skirt" in item
    # Other categories keep the item's own name.
    salon = isub.subject_for("salon", "Salon Seri", "gunting rambut")
    assert "Kebaya" in isub.lock_prompt("item", salon, item="Pakej Kebaya")


def test_the_last_hero_attempt_names_no_item_and_no_business():
    clothing = isub.subject_for("clothing", "", "")
    plain = isub.plain_hero_prompt(clothing)
    assert plain.startswith(clothing.hero_clause) and "for the business" not in plain and "showing" not in plain
    assert plain.endswith(isub.NEGATIVE_PROMPT)


def test_an_unreadable_garment_label_is_not_text_for_the_vision_check():
    clothing = isub.subject_for("clothing", "", "")
    assert "does NOT count as text" in clothing.vision_note and "DOES count as text" in clothing.vision_note
    with_note = ivc.build_messages("https://img/x.jpg", clothing.vision_label, clothing.vision_note)[1]["content"][1]["text"]
    assert clothing.vision_note in with_note
    # Only the categories that ask for it: the rubric is unchanged elsewhere.
    plain = ivc.build_messages("https://img/x.jpg", "laundry")[1]["content"][1]["text"]
    assert "For this category" not in plain
    # The fresh-market categories say one thing more: the goods are raw.
    with_notes = ("clothing", "photography", "fishmonger", "butcher", "greengrocer")
    assert all(not s.vision_note for s in isub.SUBJECTS if s.key not in with_notes)


@pytest.mark.asyncio
async def test_check_image_passes_the_category_note_to_the_model():
    seen = []

    async def call_model(messages):
        seen.append(messages[1]["content"][1]["text"])
        return '{"has_text": false, "has_food": false, "has_face": false, "matches_category": true}'

    await ivc.check_image("https://img/x.jpg", "clothing", call_model=call_model, note="A neck label is not text.")
    assert "For this category: A neck label is not text." in seen[0]


# --- A photographer's page keeps its photographs (Weezee, live: all five
# images rejected twice, the page published with none) ---------------------

WEEZEE = (
    "Professional photographer specializing in weddings and events. Based in Selangor. "
    "View my portfolio and book your session today."
)


def test_the_photography_check_asks_for_the_picture_its_prompts_draw():
    subject = isub.subject_for("general", "Weezee", WEEZEE)
    assert subject.key == "photography"
    hero = isub.lock_prompt("hero", subject, context=WEEZEE)
    # The first attempt draws no people at all: "wedding photography" drew a
    # couple's faces every time, the check refused all five, and each was
    # generated twice (job ea5fff8d: 320 s of images, none on the page).
    assert "decorated wedding venue" in hero and "no people" in hero
    assert "couple" not in hero.lower() and "bride" not in hero.lower()
    # The label accepts what the prompts draw. It used to ask for "a
    # photography or creative studio (camera, lights, backdrop)" only.
    label = subject.vision_label.lower()
    assert "work" in label and "wedding" in label and "venue" in label
    assert "from behind" in label and "camera" in label and "album" in label
    # A person whose face cannot be made out is not a face; one whose
    # features can be made out still is.
    assert "does NOT count as a face" in subject.vision_note and "DOES count as a face" in subject.vision_note
    text = ivc.build_messages("https://img/x.jpg", subject.vision_label, subject.vision_note)[1]["content"][1]["text"]
    assert subject.vision_note in text


def test_a_photographers_second_attempt_is_a_scene_of_its_own_per_slot():
    subject = isub.subject_for("general", "Weezee", WEEZEE)
    first = isub.lock_prompt("item", subject, item="Pakej Premium", context=WEEZEE)
    slots = ["hero", "gallery1", "gallery2", "gallery3", "gallery4"]
    retries = [isub.stricter_prompt(first, subject, isub.slot_variant(k)) for k in slots]
    for r in retries:
        assert "no people" in r and r.endswith(isub.NEGATIVE_PROMPT)
        # No item name and no business text: both come back as captions.
        assert "Pakej Premium" not in r and "for the business" not in r
        assert any(r.startswith(c) for c in subject.retry_clauses)
    # The hero and the first three gallery slots each get a different scene.
    assert len(set(retries[:4])) == 4
    assert isub.slot_variant("hero") == 0 and isub.slot_variant("gallery3") == 3 and isub.slot_variant("menuphoto12") == 12
    # Categories without scenes of their own keep the emptied first prompt.
    laundry = isub.subject_for("services", "Dobi Layan Diri", DOBI)
    assert not laundry.retry_clauses
    p = isub.lock_prompt("hero", laundry)
    assert isub.stricter_prompt(p, laundry, 2) == isub.stricter_prompt(p)


@pytest.mark.asyncio
async def test_a_rejected_photography_image_is_retried_with_its_people_free_scene(monkeypatch):
    from app.services import ai_service as ai_mod

    service = ai_mod.AIService.__new__(ai_mod.AIService)
    service._last_image_rejections = []
    service._image_verdicts = {}
    monkeypatch.setattr(service, "_image_check_available", lambda: True)
    subject = isub.subject_for("general", "Weezee", WEEZEE)
    first = isub.lock_prompt("item", subject, item="Wedding Photography", context=WEEZEE)

    seen_labels, seen_notes = [], []

    async def fake_check(url, label, *, call_model, note=""):
        seen_labels.append(label)
        seen_notes.append(note)
        if url == "https://img/couple.png":
            return ivc.VisionVerdict(has_text=False, has_food=False, has_face=True, matches_category=True, reason="faces in profile")
        return ivc.VisionVerdict(has_text=False, has_food=False, has_face=False, matches_category=True, reason="a decorated hall")

    generated = []

    async def fake_generate(prompt, **_kw):
        generated.append(prompt)
        return "https://img/venue.png"

    monkeypatch.setattr(ai_mod.image_vision_check, "check_image", fake_check)
    monkeypatch.setattr(service, "_generate_image", fake_generate)
    monkeypatch.setattr(service, "_call_image_check_model", AsyncMock())

    url = await service._vision_gate_image("https://img/couple.png", first, "gallery2", subject=subject, is_food=False)
    assert url == "https://img/venue.png"
    assert generated == [isub.stricter_prompt(first, subject, 2)]
    # Each attempt is checked against the scene ITS OWN prompt asked for.
    assert seen_labels == [isub.expected_subject(subject, first), isub.expected_subject(subject, generated[0])]
    assert all(label.startswith(subject.vision_label) for label in seen_labels)
    assert seen_notes == [subject.vision_note] * 2
    assert [r["outcome"] for r in service._last_image_rejections] == ["retried"]



def test_every_category_has_a_plain_scene_that_names_nothing():
    """The picture that stands in for a refused one carries no item name
    and no business text, whatever the business is, and differs per slot."""
    for subject in isub.SUBJECTS:
        scenes = [isub.plain_scene_prompt(subject, n) for n in range(1, 5)]
        assert len(set(scenes)) == 4, subject.key
        for scene in scenes:
            assert "{item}" not in scene and "for the business" not in scene, subject.key
            assert "nothing written or printed anywhere" in scene and scene.endswith(isub.NEGATIVE_PROMPT), subject.key
        if not subject.retry_clauses:
            assert all(subject.hero_clause in scene for scene in scenes), subject.key


def test_a_slot_with_no_item_card_is_retried_as_the_plain_scene():
    """With no item list a picture is made under a service name read out of
    the story. The model lettered "Pakej Premium" into it, and the second
    attempt carried the same name. Any category, not only photographers."""
    workshop = isub.subject_for("services", "Sejuk Aircond", "Servis aircond rumah dan pejabat.")
    first = isub.lock_prompt("item", workshop, item="Pakej Premium", context="Servis aircond rumah dan pejabat")
    retry = isub.stricter_prompt(first, workshop, 2, named=False)
    assert retry == isub.plain_scene_prompt(workshop, 2)
    assert "Pakej Premium" not in retry and "aircond rumah" not in retry
    # A picture that has an item card to match keeps its item.
    assert "Pakej Premium" in isub.stricter_prompt(first, workshop, 2)
    # Food has no subject: its retry is unchanged either way.
    assert isub.stricter_prompt("nasi lemak", None, 1, named=False) == isub.stricter_prompt("nasi lemak", None, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("named", [True, False])
async def test_the_image_gate_passes_on_whether_the_slot_has_an_item(monkeypatch, named):
    from app.services import ai_service as ai_mod

    service = ai_mod.AIService.__new__(ai_mod.AIService)
    service._last_image_rejections = []
    service._image_verdicts = {}
    monkeypatch.setattr(service, "_image_check_available", lambda: True)
    subject = isub.subject_for("services", "Sejuk Aircond", "Servis aircond rumah dan pejabat.")
    first = isub.lock_prompt("item", subject, item="Pakej Premium", context="Servis aircond rumah dan pejabat")

    async def fake_check(url, label, *, call_model, note=""):
        lettered = url.endswith("first.png")
        return ivc.VisionVerdict(has_text=lettered, has_food=False, has_face=False, matches_category=True, reason="")

    generated = []

    async def fake_generate(prompt, **_kw):
        generated.append(prompt)
        return "https://img/second.png"

    monkeypatch.setattr(ai_mod.image_vision_check, "check_image", fake_check)
    monkeypatch.setattr(service, "_generate_image", fake_generate)
    monkeypatch.setattr(service, "_call_image_check_model", AsyncMock())
    url = await service._vision_gate_image("https://img/first.png", first, "gallery3", subject=subject, is_food=False, named=named)
    assert url == "https://img/second.png"
    assert generated == [isub.stricter_prompt(first, subject, 3, named=named)]
    assert ("Pakej Premium" in generated[0]) is named


def test_a_professional_office_is_drawn_as_the_room_not_its_paperwork():
    """An accountant's tools are calculators and filled-in forms, which the
    text check refuses. Live sweep: hero and item each refused twice."""
    for words in ("Perunding cukai dan akaun di Kuala Lumpur", "Firma guaman dan peguam syarie", "Ejen takaful dan insurans",
                  "Accounting and bookkeeping for small businesses", "Ejen hartanah berdaftar"):
        assert isub.subject_for("services", words).key == "office", words
    office = isub.subject_for("services", "Perunding cukai dan akaun")
    for prompt in (isub.lock_prompt("hero", office), isub.lock_prompt("item", office, item="Penyata Cukai")):
        body = prompt[: -len(isub.NEGATIVE_PROMPT)].lower()
        assert not re.search(r"calculator|screen|laptop|document|form\b|keypad|paperwork", body), body
        assert "no people" in body
    # Words that only look alike stay where they were.
    assert isub.subject_for("services", "Servis aircond rumah dan pejabat").key == "aircond"
    assert isub.subject_for("services", "Kereta sewa dan teksi").key != "office"


def test_a_car_wash_is_drawn_without_a_badge_or_a_plate():
    carwash = isub.subject_for("services", "Cuci kereta dan detailing di Melaka")
    assert carwash.key == "carwash"
    for prompt in (isub.lock_prompt("hero", carwash), isub.lock_prompt("item", carwash, item="Cuci & Polish")):
        assert "plain unbranded car" in prompt and "no badge" in prompt and "no number plate" in prompt


def test_a_pet_groomer_is_drawn_with_the_pet():
    pets = isub.subject_for("services", "Kedai grooming kucing dan anjing di Puchong")
    assert pets.key == "pets" and "a pet" in pets.vision_label
    for prompt in (isub.lock_prompt("hero", pets), isub.lock_prompt("item", pets, item="Grooming Kucing")):
        assert re.search(r"\b(dog|cat)\b", prompt) and "grooming table" in prompt and "no people" in prompt


def test_a_boutiques_accessories_are_fashion_too():
    clothing = isub.subject_for("clothing", "Butik pakaian wanita: baju kurung, tudung dan beg tangan")
    assert clothing.key == "clothing" and "accessory" in clothing.vision_label and "bag" in clothing.vision_label
    assert isub.garment_words("Beg Tote Kanvas") == "plain tote bag canvas"
    assert isub.garment_words("Beg Tangan Kulit") == "plain handbag leather"
    assert isub.garment_words("Begonia") == "Begonia"
    prompt = isub.lock_prompt("item", clothing, item="Beg Tote Kanvas", context="Butik pakaian wanita")
    assert "tote bag" in prompt and "Beg Tote" not in prompt and "for the business" not in prompt


# ---------------------------------------------------------------------------
# Found by the ten-business final test
# ---------------------------------------------------------------------------

HOMESTAY = (
    "Homestay 3 bilik di Pantai Cenang, Langkawi. Sesuai untuk keluarga, ada dapur, "
    "WiFi dan tempat letak kereta. Tempah melalui WhatsApp."
)
BENGKEL = (
    "Bengkel kereta di Ipoh. Servis minyak hitam, brek, tayar dan aircond kereta. "
    "Datang terus atau WhatsApp untuk temujanji."
)


def test_a_homestay_with_a_kitchen_is_not_a_food_business():
    """'ada dapur' is a food word; the page got a photo of Malay dishes."""
    from app.services.business_types import detect_business_type

    assert detect_business_type(HOMESTAY) == "services"
    assert isub.subject_for(detect_business_type(HOMESTAY), "Homestay Damai Langkawi", HOMESTAY).key == "lodging"
    # A real kitchen stays food, and so does a restaurant that names a homestay once.
    assert detect_business_type("Dapur Mak Jah. Nasi lemak, lauk kampung dan kuih. Makan di kedai atau bungkus.") == "food"
    assert detect_business_type("Restoran nasi kandar dan roti canai, sebelah Homestay Damai. Menu makan tengah hari.") == "food"


def test_a_car_workshop_that_also_does_car_aircond_is_a_workshop():
    """One mention of car air-cond tied with 'bengkel' and 'tayar', the tie
    went to the air-cond service, and the page got split air-conditioners."""
    assert isub.subject_for("services", "Bengkel Kereta Ah Seng", BENGKEL).key == "workshop"
    # An air-cond service is still an air-cond service.
    aircond = "Servis aircond rumah dan pejabat di Klang. Juruteknik datang ke rumah."
    assert isub.subject_for("services", "Sejuk Aircond Servis", aircond).key == "aircond"
    assert isub.subject_for("services", "Bengkel aircond dan paip").key == "aircond"
