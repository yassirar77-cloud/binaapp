"""AI menu photos are spread across categories (Kopi Senja, Dec 2026).

The auto-fill used to give every photo to the first category: a café with
Kopi / Bukan Kopi / Makanan / Pencuci Mulut got four coffee photos and its
food stayed text-only. It now spends the whole cap (hero + up to 7 items):
"Set" items first, then one item per category per round, categories in menu
order, each category's best item first. Items past the four gallery slots go
to menu-only photo slots (menuphoto{n}) that the menu block reads.
"""

import pytest

import app.services.ai_service as ai_service_module
from app.models.schemas import Language, MenuItemInput, WebsiteGenerationRequest
from app.services import menu_fidelity as mf
from app.services.ai_service import AIService

KOPI_SENJA = [
    ("Kopi Senja Signature", "9.90", "Kopi"),
    ("Spanish Latte", "11.90", "Kopi"),
    ("Americano", "7.90", "Kopi"),
    ("Kopi O Kampung", "4.50", "Kopi"),
    ("Matcha Latte", "12.90", "Bukan Kopi"),
    ("Teh Tarik Gula Melaka", "6.90", "Bukan Kopi"),
    ("Coklat Ais", "8.90", "Bukan Kopi"),
    ("Roti Bakar Kaya Butter", "5.90", "Makanan"),
    ("Nasi Lemak Ayam Berempah", "13.90", "Makanan"),
    ("Croissant Ayam Mayo", "10.90", "Makanan"),
    ("Kek Batik Lava", "8.90", "Pencuci Mulut"),
    ("Burnt Cheesecake", "12.90", "Pencuci Mulut"),
]


def _items(rows):
    return mf.normalize_items([{"name": n, "price": p, "category": c} for n, p, c in rows])


def _names(plan):
    return [it.name for it in plan]


class TestPhotoPlan:
    def test_cafe_gets_one_per_category_before_a_second_coffee(self):
        assert _names(mf.photo_plan(_items(KOPI_SENJA), 7)) == [
            "Kopi Senja Signature", "Matcha Latte", "Nasi Lemak Ayam Berempah", "Burnt Cheesecake",
            "Spanish Latte", "Teh Tarik Gula Melaka", "Croissant Ayam Mayo",
        ]

    def test_first_round_covers_every_category(self):
        first4 = mf.photo_plan(_items(KOPI_SENJA), 4)
        assert {it.category for it in first4} == {"Kopi", "Bukan Kopi", "Makanan", "Pencuci Mulut"}

    def test_sets_still_come_first(self):
        rows = [(f"Set {i} Ayam Gepuk", "15.00", "Set Ayam") for i in range(1, 8)] + [
            ("Ayam Gepuk Biasa", "9.00", "Ala Carte"),
        ]
        assert _names(mf.photo_plan(_items(rows), 7)) == [f"Set {i} Ayam Gepuk" for i in range(1, 8)]
        # Room left after the sets goes to the other categories.
        assert _names(mf.photo_plan(_items(rows), 8))[-1] == "Ayam Gepuk Biasa"

    def test_drinks_heading_kids_and_addons_stay_text_only(self):
        rows = [
            ("Nasi Kandar Ayam", "12.00", "Nasi Kandar"), ("Roti Canai", "1.50", "Roti"),
            ("Teh Tarik", "2.50", "Minuman"), ("Nasi Kanak-kanak", "5.00", "Menu Kanak-kanak"),
            ("Telur Mata", "1.50", "Tambahan"),
        ]
        assert _names(mf.photo_plan(_items(rows), 7)) == ["Nasi Kandar Ayam", "Roti Canai"]

    def test_signature_and_price_lead_inside_a_category(self):
        rows = [
            ("Mee Goreng", "8.00", "Mee"), ("Mee Udang", "18.00", "Mee"),
            ("Mee Bandung Signature", "10.00", "Mee"), ("Roti Canai", "1.50", "Roti"),
        ]
        assert _names(mf.photo_plan(_items(rows), 3)) == ["Mee Bandung Signature", "Roti Canai", "Mee Udang"]

    def test_small_menus_and_zero_budget(self):
        assert mf.photo_plan(_items(KOPI_SENJA), 0) == []
        assert len(mf.photo_plan(_items(KOPI_SENJA[:2]), 7)) == 2


def _svc(monkeypatch):
    monkeypatch.setenv("IMAGE_CHECK_ENABLED", "false")
    monkeypatch.setenv("FREE_AI_IMAGES_PER_SITE", "8")
    monkeypatch.setattr(ai_service_module, "FREE_AI_IMAGES_PER_SITE", 8, raising=False)
    svc = AIService()
    svc.zai_api_key = "z"
    prompts = []

    async def _gen(prompt, **kw):
        prompts.append(prompt)
        return f"https://res.cloudinary.com/demo/image/upload/v1/{len(prompts)}.jpg"

    svc._generate_image = _gen
    svc._last_image_rejections = []
    return svc, prompts


def _req(rows):
    return WebsiteGenerationRequest(
        description="Kafe santai di Seksyen 7, Shah Alam. Kopi tempatan premium dan makanan ringan.",
        language=Language.MALAY, business_name="Kopi Senja Cafe", business_type="food",
        subdomain="kopisenja", whatsapp_number="60176119872",
        menu_items=[MenuItemInput(name=n, price=p, category=c) for n, p, c in rows],
    )


@pytest.mark.asyncio
async def test_kopi_senja_autofill_fills_hero_four_gallery_and_three_menu_photos(monkeypatch):
    svc, prompts = _svc(monkeypatch)
    urls = {}
    made = await svc._autofill_missing_images(_req(KOPI_SENJA), urls)
    assert made == 8 and len(prompts) == 8 and urls.get("hero")
    assert [urls[f"gallery{i}_name"] for i in range(1, 5)] == [
        "Kopi Senja Signature", "Matcha Latte", "Nasi Lemak Ayam Berempah", "Burnt Cheesecake",
    ]
    assert [urls[f"menuphoto{i}_name"] for i in range(1, 4)] == [
        "Spanish Latte", "Teh Tarik Gula Melaka", "Croissant Ayam Mayo",
    ]
    # Every planned photo reaches its menu item.
    items, attached = mf.attach_item_images(_items(KOPI_SENJA), svc._menu_item_image_pairs(_req(KOPI_SENJA), urls))
    assert attached == 7
    assert {it.name for it in items if it.image_url} == {
        "Kopi Senja Signature", "Matcha Latte", "Nasi Lemak Ayam Berempah", "Burnt Cheesecake",
        "Spanish Latte", "Teh Tarik Gula Melaka", "Croissant Ayam Mayo",
    }


@pytest.mark.asyncio
async def test_lower_cap_keeps_the_spread(monkeypatch):
    svc, prompts = _svc(monkeypatch)
    urls = {}
    await svc._autofill_missing_images(_req(KOPI_SENJA), urls, max_ai_images=5)
    assert len(prompts) == 5  # hero + one per category
    assert [urls[f"gallery{i}_name"] for i in range(1, 5)] == [
        "Kopi Senja Signature", "Matcha Latte", "Nasi Lemak Ayam Berempah", "Burnt Cheesecake",
    ]
    assert not any(k.startswith("menuphoto") for k in urls)


@pytest.mark.asyncio
async def test_uploaded_item_photos_are_not_regenerated(monkeypatch):
    svc, prompts = _svc(monkeypatch)
    urls = {"gallery1": "https://res.cloudinary.com/demo/own.jpg", "gallery1_name": "Nasi Lemak Ayam Berempah"}
    await svc._autofill_missing_images(_req(KOPI_SENJA), urls)
    planned = [urls.get(f"gallery{i}_name") for i in range(2, 5)] + [
        urls.get(f"menuphoto{i}_name") for i in range(1, 10) if urls.get(f"menuphoto{i}_name")
    ]
    assert "Nasi Lemak Ayam Berempah" not in planned
    assert urls["gallery1"] == "https://res.cloudinary.com/demo/own.jpg"  # the merchant's photo stays
    assert "Croissant Ayam Mayo" in planned  # the next Makanan item takes the slot


# ---------------------------------------------------------------------------
# A shop's items are planned the same way. The auto-fill stopped at the four
# gallery slots for anything that is not F&B: a boutique with six items got
# photos of the first four, and its jubah and tudung stayed text-only.
# ---------------------------------------------------------------------------

BUTIK = [
    ("Baju Kurung Moden", None, "Baju Kurung"),
    ("Baju Kurung Kedah", None, "Baju Kurung"),
    ("Kebaya Labuh", None, "Kebaya"),
    ("Kemeja Linen", None, "Kemeja"),
    ("Jubah Harian", None, "Jubah"),
    ("Tudung Bawal", None, "Tudung"),
]


def _shop_req(rows):
    return WebsiteGenerationRequest(
        description="Butik pakaian yang menjual baju kurung, kebaya, kemeja linen, jubah dan tudung.",
        language=Language.MALAY, business_name="Butik Benang", business_type="clothing", subdomain="butikbenang",
        menu_items=[MenuItemInput(name=n, price=p, category=c) for n, p, c in rows],
    )


@pytest.mark.asyncio
async def test_a_shop_gets_a_photo_for_every_item_the_cap_allows(monkeypatch):
    svc, prompts = _svc(monkeypatch)
    urls = {}
    made = await svc._autofill_missing_images(_shop_req(BUTIK), urls)
    assert made == 7 and len(prompts) == 7 and urls.get("hero")  # hero + all six items
    # One per category first, so every rack is shown before a second kurung.
    assert [urls[f"gallery{i}_name"] for i in range(1, 5)] == [
        "Baju Kurung Moden", "Kebaya Labuh", "Kemeja Linen", "Jubah Harian",
    ]
    assert [urls[f"menuphoto{i}_name"] for i in range(1, 3)] == ["Tudung Bawal", "Baju Kurung Kedah"]
    items, attached = mf.attach_item_images(_items(BUTIK), svc._menu_item_image_pairs(_shop_req(BUTIK), urls), food=False)
    assert attached == 6 and all(it.image_url for it in items)


@pytest.mark.asyncio
async def test_a_shop_with_a_lower_cap_still_shows_every_category(monkeypatch):
    svc, prompts = _svc(monkeypatch)
    urls = {}
    await svc._autofill_missing_images(_shop_req(BUTIK), urls, max_ai_images=6)
    assert len(prompts) == 6
    named = [urls.get(f"gallery{i}_name") for i in range(1, 5)] + [urls.get("menuphoto1_name")]
    assert named == ["Baju Kurung Moden", "Kebaya Labuh", "Kemeja Linen", "Jubah Harian", "Tudung Bawal"]


def test_a_shops_childrens_rack_is_not_a_kids_menu():
    rows = [("Baju Kurung Budak", None, "Kanak-kanak"), ("Kemeja Linen", None, "Dewasa"), ("Stokin", None, "Tambahan")]
    # On a menu these headings are text-only ...
    assert _names(mf.photo_plan(_items(rows), 3)) == ["Kemeja Linen"]
    # ... in a shop every item may carry its photo.
    assert _names(mf.photo_plan(_items(rows), 3, food=False)) == ["Baju Kurung Budak", "Kemeja Linen", "Stokin"]
    pairs = [(n, f"https://img/{i}.jpg") for i, (n, _p, _c) in enumerate(rows)]
    assert mf.attach_item_images(_items(rows), pairs)[1] == 1
    assert mf.attach_item_images(_items(rows), pairs, food=False)[1] == 3


def test_a_shops_items_keep_the_merchants_order():
    """No category, prices 6 / 12 / 4 / 15: a menu would lead with the
    dearest. A laundry's list stays as the merchant wrote it."""
    rows = [("Basuh 10kg", "6", None), ("Basuh 20kg", "12", None), ("Pengering", "4", None), ("Cuci selimut", "15", None)]
    assert _names(mf.photo_plan(_items(rows), 4, food=False)) == ["Basuh 10kg", "Basuh 20kg", "Pengering", "Cuci selimut"]
    assert _names(mf.photo_plan(_items(rows), 4))[0] == "Cuci selimut"
