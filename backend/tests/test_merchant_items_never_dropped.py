"""What the merchant typed is on the page. Always.

WHY THIS FILE EXISTS
--------------------
Job ea1eddee (24 Dec): an air-conditioning business typed three services —
"Normal Service" RM80, "Chemical Wash" RM150, "Gas Top-up" RM100. The page
listed two. `/api/generate/start` ran every typed row through a word
blocklist written for text scraped out of generated HTML (``service``,
``servis``, ``package``, ``item``, ``lain``, ``session``...), so "Normal
Service" was dropped before the job started. Image prompts, menu fidelity,
the validator and the visual gate were all handed the two rows that were
left, agreed with each other, and the job was reported as passing.

Three rules, each tested below at the boundary where it broke:

1. A typed row is never judged by its name (endpoint, item normaliser).
2. The same name at a different price is another item, not a duplicate.
3. THE HARD CHECK: every typed name and price is in the menu/services
   section of the finished page — a mention in the meta description or the
   story does not count. A missing row is put back and the page re-checked;
   a page that still lacks one is flagged and never reported as passing.
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from app.services import menu_fidelity as mf
from tests.test_menu_items_roundtrip import _post

#: Names that read as "generic" to a blocklist and are what merchants sell.
TRICKY = [
    ("Normal Service", "80"),
    ("Basic", "30"),
    ("Set A", "12"),
    ("Servis Biasa", "60"),
    ("Lain-lain", "5"),
    ("Item 1", "9"),
    ("Pakej 1", "199"),
    ("Special", "25"),
]
#: The same service at two prices (two unit sizes): two rows, two cards.
SAME_NAME = [("Chemical Wash", "150"), ("Chemical Wash", "180")]
ALL_ROWS = [{"name": n, "price": p} for n, p in TRICKY + SAME_NAME]
ALL_PRICES = ["RM80.00", "RM30.00", "RM12.00", "RM60.00", "RM5.00", "RM9.00", "RM199.00", "RM25.00", "RM150.00", "RM180.00"]

AIRCOND_DESC = (
    "Sejuk Aircond Servis di Shah Alam. Servis aircond rumah dan pejabat, "
    "cuci kimia dan top-up gas. Hubungi kami melalui WhatsApp."
)
THE_JOB = [
    {"name": "Normal Service", "price": "80"},
    {"name": "Chemical Wash", "price": "150"},
    {"name": "Gas Top-up", "price": "100"},
]


# ---------------------------------------------------------------------------
# 1. The endpoint: typed rows reach the task, whatever they are called
# ---------------------------------------------------------------------------

class TestTypedRowsReachTheTask:

    def test_the_reported_job_keeps_all_three_services(self, client):
        resp, captured = _post(client, {
            "description": AIRCOND_DESC, "business_type": "services", "menu_items": THE_JOB, "user_id": "u-1",
        })
        assert resp.status_code == 200, resp.text
        assert [(i["name"], i["price"]) for i in captured["menu_items"]] == [
            ("Normal Service", "RM80.00"), ("Chemical Wash", "RM150.00"), ("Gas Top-up", "RM100.00"),
        ]

    def test_generic_sounding_names_and_same_name_rows_all_survive(self, client):
        resp, captured = _post(client, {
            "description": AIRCOND_DESC, "menu_items": ALL_ROWS, "user_id": "u-1",
        })
        assert resp.status_code == 200, resp.text
        got = captured["menu_items"]
        assert [i["name"] for i in got] == [n for n, _ in TRICKY + SAME_NAME]
        assert [i["price"] for i in got] == ALL_PRICES

    @pytest.mark.parametrize("name", [n for n, _ in TRICKY] + [
        "Wedding Package", "Photo Session", "Model Portrait", "Produk Lain", "Order Besar", "Booking Studio",
    ])
    def test_no_name_is_refused(self, client, name):
        resp, captured = _post(client, {
            "description": AIRCOND_DESC, "menu_items": [{"name": name, "price": "10"}], "user_id": "u-1",
        })
        assert [i["name"] for i in captured["menu_items"]] == [name]

    def test_legacy_photo_rows_keep_typed_names_and_skip_only_the_hero_slot(self, client):
        resp, captured = _post(client, {
            "description": AIRCOND_DESC,
            "images": [
                {"url": "https://res.cloudinary.com/x/hero.jpg", "name": "Hero Image"},
                {"url": "https://res.cloudinary.com/x/a.jpg", "name": "Normal Service", "price": "80"},
                {"url": "https://res.cloudinary.com/x/b.jpg", "name": "", "price": "5"},
            ],
            "user_id": "u-1",
        })
        assert [i["name"] for i in captured["menu_items"]] == ["Normal Service"]

    def test_the_blocklist_is_not_imported_by_the_endpoint(self):
        """The filter may only ever be applied to text an AI extracted."""
        import app.main as main
        assert not hasattr(main, "is_valid_menu_item_name")


# ---------------------------------------------------------------------------
# 2. The item list: nothing dropped, renamed, merged or repriced
# ---------------------------------------------------------------------------

class TestItemList:

    def test_every_row_becomes_a_spec_with_its_own_name_and_price(self):
        specs = mf.normalize_items(ALL_ROWS)
        assert [s.name for s in specs] == [n for n, _ in TRICKY + SAME_NAME]
        assert [s.price for s in specs] == ALL_PRICES

    def test_same_name_different_price_is_two_items(self):
        specs = mf.normalize_items([{"name": "Nasi Lemak", "price": "5"}, {"name": "nasi lemak", "price": "8"}])
        assert [s.price for s in specs] == ["RM5.00", "RM8.00"]

    def test_only_an_exact_repeat_is_a_double_entry(self):
        specs = mf.normalize_items([{"name": "Teh Tarik", "price": "2.50"}, {"name": "Teh Tarik", "price": "RM2.50"}])
        assert len(specs) == 1

    def test_the_block_prints_every_row_once(self):
        block = mf.render_menu_block(mf.normalize_items(ALL_ROWS), wa_digits="60123456789")
        for name, _ in TRICKY:
            assert block.count(f">{name}</h4>") == 1, name
        assert block.count(">Chemical Wash</h4>") == 2
        for price in ALL_PRICES:
            assert block.count(f">{price}</span>") == 1, price


# ---------------------------------------------------------------------------
# 3. The hard check on the finished page
# ---------------------------------------------------------------------------

def _page(cards: str, *, head: str = "", story: str = "") -> str:
    return (
        f"<html><head><title>Sejuk</title>{head}</head><body>"
        f"<section id=\"about\"><h2>Kisah Kami</h2><p>{story}</p></section>"
        f"<section id=\"services\"><h2>Servis</h2><div class=\"grid\">{cards}</div></section>"
        "<footer><p>Sejuk Aircond</p></footer></body></html>"
    )


def _card(name: str, price: str) -> str:
    return f'<div class="card"><h3>{name}</h3><p class="price">{price}</p></div>'


TWO_OF_THREE = _card("Chemical Wash", "RM150.00") + _card("Gas Top-up", "RM100.00")


class TestHardCheck:

    def test_the_reported_page_fails_the_check(self):
        report = mf.verify_items_in_menu(_page(TWO_OF_THREE), THE_JOB)
        assert not report.ok
        assert report.missing == ["Normal Service @ RM80.00"]

    def test_a_mention_in_the_meta_description_or_the_story_does_not_count(self):
        html = _page(
            TWO_OF_THREE,
            head='<meta name="description" content="Normal Service RM80.00, Chemical Wash, Gas Top-up">'
                 '<script type="application/ld+json">{"name":"Normal Service","price":"RM80.00"}</script>',
            story="Kami buat Normal Service dari RM80.00 sejak 2015.",
        )
        report = mf.verify_items_in_menu(html, THE_JOB)
        assert report.missing == ["Normal Service @ RM80.00"]

    def test_a_card_without_its_price_fails_when_prices_are_shown(self):
        html = _page(TWO_OF_THREE + '<div class="card"><h3>Normal Service</h3><p>Atas permintaan</p></div>')
        report = mf.verify_items_in_menu(html, THE_JOB)
        assert report.missing_price == ["Normal Service @ RM80.00"]
        assert mf.verify_items_in_menu(html, THE_JOB, show_prices=False).ok

    def test_a_card_with_another_items_price_fails(self):
        html = _page(TWO_OF_THREE + _card("Normal Service", "RM150.00"))
        assert mf.verify_items_in_menu(html, THE_JOB).missing_price == ["Normal Service @ RM80.00"]

    def test_a_price_split_across_elements_still_counts(self):
        html = _page(TWO_OF_THREE + '<div class="card"><h3>Normal Service</h3><p>RM<span>80.00</span></p></div>')
        assert mf.verify_items_in_menu(html, THE_JOB).ok

    def test_same_name_rows_each_need_their_own_card(self):
        rows = [{"name": n, "price": p} for n, p in SAME_NAME]
        one = _page(_card("Chemical Wash", "RM150.00"))
        assert mf.verify_items_in_menu(one, rows).missing == ["Chemical Wash @ RM180.00"] or \
            mf.verify_items_in_menu(one, rows).missing_price == ["Chemical Wash @ RM180.00"]
        both = _page(_card("Chemical Wash", "RM150.00") + _card("Chemical Wash", "RM180.00"))
        assert mf.verify_items_in_menu(both, rows).ok

    def test_a_missing_row_is_put_back_and_the_page_rechecked(self):
        html, report = mf.ensure_items_in_menu(_page(TWO_OF_THREE), THE_JOB, wa_digits="60123456789")
        assert report.ok
        assert report.reinserted == ["Normal Service @ RM80.00"]
        assert mf.verify_items_in_menu(html, THE_JOB).ok
        # Put back inside the services section, not after it.
        start, end = mf.find_menu_section(html, mf.normalize_items(THE_JOB))
        assert "Normal Service" in html[start:end] and "RM80.00" in html[start:end]
        # The rows that were already there are untouched: one card each.
        assert html.count(">Chemical Wash</h3>") == 1 and html.count(">Gas Top-up</h3>") == 1

    def test_every_tricky_row_is_put_back_on_a_page_that_has_none(self):
        html, report = mf.ensure_items_in_menu(_page(""), ALL_ROWS, wa_digits="60123456789")
        assert report.ok, report.as_dict()
        assert len(report.reinserted) == len(ALL_ROWS)

    def test_a_page_with_no_menu_section_gets_one(self):
        bare = "<html><body><section id=\"hero\"><h1>Sejuk</h1></section><footer>x</footer></body></html>"
        html, report = mf.ensure_items_in_menu(bare, THE_JOB)
        assert report.ok and html.index("Normal Service") < html.index("<footer")

    def test_a_reworded_name_and_a_wrong_price_are_restored_in_place(self):
        cards = _card("Normal Service (Promo)", "RM80.00") + _card("Chemical Wash", "RM120.00") + _card("Gas Top-up", "RM100.00")
        html, report = mf.ensure_items_in_menu(_page(cards), THE_JOB)
        assert report.ok
        assert ">Normal Service</h3>" in html and "RM150.00" in html and "RM120.00" not in html

    def test_a_page_that_is_already_right_is_returned_byte_for_byte(self):
        page = _page(TWO_OF_THREE + _card("Normal Service", "RM 80"))
        html, report = mf.ensure_items_in_menu(page, THE_JOB)
        assert report.ok and not report.reinserted and html == page


# ---------------------------------------------------------------------------
# 4. The job: a failed check is recorded and is never a "pass"
# ---------------------------------------------------------------------------

def _job_db(validation=None):
    """A stand-in for the generation_jobs table that keeps what is written."""
    state = {"validation": validation or {"ok": True, "errors": []}, "updates": []}
    table = MagicMock()
    table.select.return_value.eq.return_value.execute.return_value.data = [{"validation": state["validation"]}]

    def _update(patch_):
        state["updates"].append(patch_)
        chain = MagicMock()
        chain.eq.return_value.execute.return_value.data = [{}]
        return chain

    table.update.side_effect = _update
    db = MagicMock()
    db.table.return_value = table
    return db, state


class TestJobFlag:

    def test_a_repaired_page_is_recorded_and_ships_with_the_row(self):
        import app.main as main
        db, state = _job_db()
        with patch.object(main, "supabase", db):
            html = main._check_merchant_items("job-12345678", _page(TWO_OF_THREE), THE_JOB, stage="before_gate")
        assert mf.verify_items_in_menu(html, THE_JOB).ok
        written = state["updates"][-1]
        assert written["validation"]["merchant_items"]["reinserted"] == ["Normal Service @ RM80.00"]
        assert written["validation"]["merchant_items"]["ok"] is True
        assert "needs_manual_review" not in written

    def test_a_row_that_cannot_be_put_back_flags_the_job(self):
        import app.main as main
        db, state = _job_db()
        failed = mf.ItemPresenceReport(total=3, section_found=True, missing=["Normal Service @ RM80.00"])
        with patch.object(main, "supabase", db), \
                patch("app.services.menu_fidelity.ensure_items_in_menu", return_value=(_page(TWO_OF_THREE), failed)):
            main._check_merchant_items("job-12345678", _page(TWO_OF_THREE), THE_JOB, stage="final")
        written = state["updates"][-1]
        assert written["needs_manual_review"] is True
        assert written["validation"]["ok"] is False
        assert "merchant_item_missing: Normal Service @ RM80.00" in written["validation"]["errors"]

    def test_a_job_with_a_failed_item_check_never_reports_pass(self, client):
        job = {
            "job_id": "job-1", "status": "completed", "progress": 100, "html": _page(TWO_OF_THREE), "user_id": "u-1",
            "validation": {
                "ok": False,
                "visual_gate": {"passed": True, "summary": "pass", "attempt": 1, "fixes": [], "checks": []},
                "merchant_items": {"ok": False, "missing": ["Normal Service @ RM80.00"], "missing_price": []},
            },
        }

        async def _get(_job_id):
            return job

        with patch("app.main.get_job_from_supabase", _get):
            body = client.get("/api/generate/status/job-1").json()
        assert body["visual_gate"]["passed"] is False
        assert "merchant_items" in body["visual_gate"]["failed_checks"]
        assert body["visual_gate"]["summary"].startswith("FAIL")
        assert body["merchant_items"]["missing"] == ["Normal Service @ RM80.00"]


# ---------------------------------------------------------------------------
# 5. End to end: the real builder, the page a customer gets
# ---------------------------------------------------------------------------

def _build(rows):
    """generate_website on the production (composed) path with no model keys
    and no images — the exact layout code, with the fallback copy."""
    from app.models.schemas import WebsiteGenerationRequest
    from app.services import ai_service as svc

    service = svc.AIService()
    service.deepseek_api_key = service.zai_api_key = service.qwen_api_key = ""
    req = WebsiteGenerationRequest(
        business_name="Sejuk Aircond Servis", business_type="services", subdomain="sejuk", language="ms",
        whatsapp_number="0123456789", include_whatsapp=True, description=AIRCOND_DESC, menu_items=rows,
    )
    return asyncio.run(service.generate_website(req, image_choice="none"))


class TestTheBuilder:

    @pytest.fixture(autouse=True)
    def _composed(self, monkeypatch):
        monkeypatch.setenv("BINAAPP_PAGE_MODE", "deterministic")
        monkeypatch.setenv("VISUAL_GATE_MODE", "off")

    def test_the_reported_brief_builds_a_page_with_all_three_services(self):
        resp = _build(THE_JOB)
        report = mf.verify_items_in_menu(resp.html_content, THE_JOB)
        assert report.ok, report.as_dict()
        assert resp.validation_ok, resp.validation_errors

    def test_every_tricky_row_is_on_the_built_page_with_its_price(self):
        resp = _build(ALL_ROWS)
        report = mf.verify_items_in_menu(resp.html_content, ALL_ROWS)
        assert report.ok and report.total == len(ALL_ROWS), report.as_dict()
        # The merchant listing one name at two prices is not a defect.
        assert resp.validation_ok, resp.validation_errors
