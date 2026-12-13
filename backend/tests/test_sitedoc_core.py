"""Site documents: schema, intake, the document builder, renderer, checks,
the provider layer and the three-concept pipeline.

No test here makes a network call or needs a browser: model answers come
from ``MockProvider`` (or an ``httpx.MockTransport``), and the browser
checks live in test_sitedoc_preview.py.
"""

import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.services.sitedoc import schema, tokens
from app.services.sitedoc.ai import AIError, MockProvider, OpenAICompatibleProvider, ProviderConfig, config_for, parse_json_object
from app.services.sitedoc.brief import brief_from_model, fallback_brief
from app.services.sitedoc.checks import check_document, visible_text
from app.services.sitedoc.compose import build_document, popularity_claim
from app.services.sitedoc.content import IntakeError, SiteIntake, address_from_text, build_content, menu_from_text, verified_menu_items
from app.services.sitedoc.generate import STAGES, concept_prompt, generate_concepts, sections_allowed
from app.services.sitedoc.render import is_sitedoc_html, render_document
from app.services.sitedoc.worlds import DEFAULT_WORLD, direction, directions

FIXTURE = Path(__file__).parent / "golden" / "fixtures" / "mamak.json"

MANGLISH = (
    "Kedai mamak kami Restoran Haji Ali Maju kat Seksyen 7 Shah Alam, bukak 24 jam. Roti canai garing kami tebar sendiri tiap pagi, "
    "kuah dhal pekat. Roti canai kosong RM1.50, roti telur RM2.80, nasi kandar ayam goreng RM9.50, mee goreng mamak RM7, "
    "teh tarik RM2.50, milo ais RM3.50. Ada tempat parking luas, boleh tengok bola malam2. Order WhatsApp 019-274 5521. "
    "Alamat: 12, Jalan Plumbum 7/101, Seksyen 7, 40000 Shah Alam, Selangor."
)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(scope="module")
def mamak():
    request = json.loads(FIXTURE.read_text())["request"]
    intake = SiteIntake(**{k: v for k, v in request.items() if k in SiteIntake.model_fields})
    return build_content(intake)


@pytest.fixture(scope="module")
def manglish():
    return build_content(SiteIntake(description=MANGLISH))


def doc_for(parts, key="papan_tanda", plan=None):
    content, assets, integrations = parts
    return build_document(content, assets, integrations, direction(DEFAULT_WORLD, key), plan)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

class TestSchema:
    def test_document_round_trips_through_camel_case_json(self, mamak):
        doc, _ = doc_for(mamak)
        data = doc.to_json()
        assert data["schemaVersion"] == schema.SCHEMA_VERSION
        assert "restaurantId" in data and "pages" in data and "integrations" in data and "publish" in data
        again = schema.parse_document(json.loads(json.dumps(data)))
        assert again.to_json() == data

    def test_unknown_section_type_is_refused(self, mamak):
        data = doc_for(mamak)[0].to_json()
        data["pages"][0]["sections"].append({"id": "x-1", "type": "iframe_embed", "variant": "full", "props": {}})
        with pytest.raises(ValidationError):
            schema.parse_document(data)

    def test_unapproved_variant_is_refused(self, mamak):
        data = doc_for(mamak)[0].to_json()
        hero = next(s for s in data["pages"][0]["sections"] if s["type"] == "hero")
        hero["variant"] = "parallax_video"
        with pytest.raises(ValidationError):
            schema.parse_document(data)

    def test_unknown_field_is_refused_everywhere(self, mamak):
        data = doc_for(mamak)[0].to_json()
        hero = next(s for s in data["pages"][0]["sections"] if s["type"] == "hero")
        hero["props"]["html"] = "<script>alert(1)</script>"
        with pytest.raises(ValidationError):
            schema.parse_document(data)
        data = doc_for(mamak)[0].to_json()
        data["theme"]["customCss"] = "body{display:none}"
        with pytest.raises(ValidationError):
            schema.parse_document(data)

    def test_section_style_is_an_enumerated_tone_not_css(self, mamak):
        data = doc_for(mamak)[0].to_json()
        data["pages"][0]["sections"][1]["style"] = {"tone": "url(javascript:alert(1))"}
        with pytest.raises(ValidationError):
            schema.parse_document(data)

    def test_colours_must_be_hex(self, mamak):
        data = doc_for(mamak)[0].to_json()
        data["theme"]["palette"]["primary"] = "red; background:url(//evil)"
        with pytest.raises(ValidationError):
            schema.parse_document(data)

    def test_fonts_come_from_the_approved_library(self, mamak):
        data = doc_for(mamak)[0].to_json()
        data["theme"]["typography"]["display"] = "Comic Sans MS"
        with pytest.raises(ValidationError):
            schema.parse_document(data)

    def test_references_must_resolve(self, mamak):
        data = doc_for(mamak)[0].to_json()
        hero = next(s for s in data["pages"][0]["sections"] if s["type"] == "hero")
        hero["props"]["itemIds"] = ["i-not-on-the-menu"]
        with pytest.raises(ValidationError):
            schema.parse_document(data)

    def test_asset_urls_are_http_only(self):
        with pytest.raises(ValidationError):
            schema.Asset(id="a-1", kind="hero", url="javascript:alert(1)")
        with pytest.raises(ValidationError):
            schema.Asset(id="a-1", kind="hero", url="data:text/html,<script>1</script>")

    def test_generated_assets_are_always_marked_illustrative(self):
        asset = schema.Asset(id="a-1", kind="dish", url="https://example.com/a.jpg", source="generated", illustrative=False)
        assert asset.illustrative is True

    def test_section_ids_are_unique_and_singletons_enforced(self, mamak):
        data = doc_for(mamak)[0].to_json()
        sections = data["pages"][0]["sections"]
        sections.append({**sections[1], "id": "hero-2"})
        with pytest.raises(ValidationError):
            schema.parse_document(data)


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------

class TestTokens:
    @pytest.mark.parametrize("key", [d.key for d in directions(DEFAULT_WORLD)])
    def test_every_direction_resolves_to_readable_colours(self, key):
        from app.services.theme_patcher import contrast_ratio
        theme = schema.Theme.model_validate(direction(DEFAULT_WORLD, key).theme)
        v = tokens.resolve(theme).css_vars
        assert contrast_ratio(v["--sd-ink"], v["--sd-bg"]) >= 4.5
        assert contrast_ratio(v["--sd-on-primary"], v["--sd-primary"]) >= 4.5
        assert contrast_ratio(v["--sd-on-band"], v["--sd-band"]) >= 4.5
        assert contrast_ratio(v["--sd-on-accent"], v["--sd-accent"]) >= 4.5
        assert contrast_ratio(v["--sd-muted"], v["--sd-bg"]) >= 4.5

    def test_a_low_contrast_brand_colour_is_repaired_not_trusted(self):
        from app.services.theme_patcher import contrast_ratio
        data = json.loads(json.dumps(direction(DEFAULT_WORLD, "meja_marmar").theme))
        data["palette"]["primary"] = "#F5F1E8"     # nearly the page colour
        resolved = tokens.resolve(schema.Theme.model_validate(data))
        assert contrast_ratio(resolved.css_vars["--sd-on-primary"], resolved.css_vars["--sd-primary"]) >= 4.5
        assert contrast_ratio(resolved.css_vars["--sd-primary-ink"], resolved.css_vars["--sd-bg"]) >= 4.5

    def test_three_directions_differ_in_type_and_kit_not_only_colour(self):
        ds = directions(DEFAULT_WORLD)
        assert len(ds) == 3
        assert len({d.theme["typography"]["display"] for d in ds}) == 3
        for kind in ("header", "hero", "menu"):
            assert len({dict(d.kit)[kind] for d in ds}) == 3


# ---------------------------------------------------------------------------
# Intake: facts come from the merchant
# ---------------------------------------------------------------------------

class TestIntake:
    def test_form_fields_become_content(self, mamak):
        content, _assets, integrations = mamak
        assert content.restaurant.name == "Restoran Bismillah Maju"
        assert content.restaurant.wa_digits == "60172318866"
        assert content.restaurant.is_24h is True
        assert len(content.menu) == 18
        assert {i.name: i.price for i in content.menu}["Roti Canai Kosong"] == "1.50"
        assert integrations.whatsapp_ordering is True

    def test_free_text_description_alone_is_enough(self, manglish):
        content, _assets, _integrations = manglish
        r = content.restaurant
        assert r.name == "Restoran Haji Ali Maju"
        assert r.language == "ms"
        assert r.wa_digits == "60192745521"
        assert r.address == "12, Jalan Plumbum 7/101, Seksyen 7, 40000 Shah Alam, Selangor"
        assert r.is_24h is True
        prices = {i.name.lower(): i.price for i in content.menu}
        assert prices == {"roti canai kosong": "1.50", "roti telur": "2.80", "nasi kandar ayam goreng": "9.50",
                          "mee goreng mamak": "7.00", "teh tarik": "2.50", "milo ais": "3.50"}
        assert content.categories() == ["Roti", "Nasi", "Mee", "Minuman"]

    def test_menu_parser_ignores_charges_and_offers(self):
        items = menu_from_text("Nasi lemak RM4.50, teh o RM1.80. Delivery dalam 5km caj RM3. Promo: set sarapan RM5 sebelum 10 pagi.")
        assert [(i["name"].lower(), i["price"]) for i in items] == [("nasi lemak", "4.50"), ("teh o", "1.80")]

    def test_model_suggested_items_must_be_in_the_text_with_that_price(self):
        text = "Kami jual nasi lemak RM4.50 dan teh tarik RM2.50 setiap hari."
        kept = verified_menu_items([
            {"name": "Nasi lemak", "price": "4.50"},
            {"name": "Teh tarik", "price": "9.90"},          # wrong price
            {"name": "Ayam goreng berempah", "price": "8.00"},  # invented dish
        ], text)
        # the invented dish is gone; the wrong price is dropped, never shown
        assert [(i["name"], i.get("price")) for i in kept] == [("Nasi lemak", "4.50"), ("Teh tarik", None)]

    def test_an_address_is_not_guessed(self):
        assert address_from_text("Kedai kami sedap, roti canai RM1.50, datang lah ramai-ramai.") == ""

    def test_a_placeholder_phone_number_is_not_used(self):
        content, _a, integrations = build_content(SiteIntake(description="Restoran Seri Maju, nasi lemak RM4.50. WhatsApp 012-345 6789."))
        assert content.restaurant.wa_digits == ""
        assert integrations.whatsapp_ordering is False

    def test_description_without_a_name_is_refused(self):
        with pytest.raises(IntakeError) as err:
            build_content(SiteIntake(description="sedap dan murah, datang la makan sini selalu ok"))
        assert err.value.code == "business_name_required"

    def test_description_length_is_bounded(self):
        with pytest.raises(ValidationError):
            SiteIntake(description="x" * 5001)
        with pytest.raises(ValidationError):
            SiteIntake(description="pendek")


# ---------------------------------------------------------------------------
# The document builder: a plan is untrusted
# ---------------------------------------------------------------------------

class TestBuilder:
    @pytest.mark.parametrize("key", [d.key for d in directions(DEFAULT_WORLD)])
    def test_no_plan_gives_a_complete_valid_document(self, mamak, key):
        doc, report = doc_for(mamak, key)
        types = [s.type for s in doc.home.sections]
        assert types[0] == "header" and types[1] == "hero" and "menu" in types and "footer" in types
        assert types[-1] == "whatsapp_fab"
        assert report.source == "fallback"
        assert check_document(doc).passed
        assert doc.concept.key == key

    def test_sections_with_nothing_to_show_are_left_out(self, manglish):
        doc, report = doc_for(manglish)
        types = {s.type for s in doc.home.sections}
        assert "reviews" not in types and "gallery" not in types and "promo" not in types
        assert any(d.startswith("reviews") for d in report.dropped_sections)

    def test_unknown_sections_and_variants_are_dropped_or_coerced(self, mamak):
        plan = {"sections": [
            {"type": "header", "variant": "masthead"},              # another direction's nav
            {"type": "hero", "variant": "fullscreen_video", "props": {"headline": "Roti canai rangup, kuah dhal pekat"}},
            {"type": "custom_html", "props": {"html": "<script>steal()</script>"}},
            {"type": "menu", "variant": "cards"},
            {"type": "reviews", "variant": "carousel_3d"},
            {"type": "footer", "variant": "minimal"},
        ]}
        doc, report = doc_for(mamak, "papan_tanda", plan)
        by_type = {s.type: s for s in doc.home.sections}
        assert "custom_html" not in by_type
        assert by_type["header"].variant == "marquee" and by_type["hero"].variant == "signboard" and by_type["menu"].variant == "board"
        assert by_type["reviews"].variant in schema.variants_of("reviews")
        assert by_type["footer"].variant == "minimal"            # an approved, unlocked choice is kept
        assert by_type["hero"].props.headline == "Roti canai rangup, kuah dhal pekat"
        assert any("custom_html" in d for d in report.dropped_sections)
        assert "steal()" not in render_document(doc)

    @pytest.mark.parametrize("headline,why", [
        ("Roti canai RM0.99 sahaja hari ini", "price"),
        ("Hubungi 011-2233 4455 sekarang", "phone"),
        ("Roti canai paling laku di Petaling Jaya", "popularity"),
        ("Restoran No. 1 pilihan ramai", "popularity"),
        ("Lorem ipsum dolor sit amet", "placeholder"),
    ])
    def test_invented_facts_and_claims_in_copy_are_rejected(self, mamak, headline, why):
        plan = {"sections": [{"type": "hero", "props": {"headline": headline, "subheadline": "Makan sini, bungkus pun boleh."}}]}
        doc, report = doc_for(mamak, "kaunter", plan)
        hero = doc.home.first("hero").props
        assert hero.headline != headline, why
        assert hero.headline                       # the deterministic headline stands in
        assert any("hero.headline" in r for r in report.rejected_copy)
        assert headline not in render_document(doc)

    def test_a_claim_the_merchant_made_is_allowed(self, mamak):
        # The fixture's own description says "sejak dulu".
        assert popularity_claim("Restoran mamak sejak dulu", mamak[0].restaurant.description) is None
        assert popularity_claim("Resipi turun-temurun sejak dulu", "Kedai mamak biasa.") is not None

    def test_plan_cannot_reference_unknown_items_or_assets(self, mamak):
        plan = {"sections": [{"type": "hero", "props": {"itemIds": ["i-fake", "i-roti-canai-kosong"], "assetId": "a-stolen"}}]}
        doc, _ = doc_for(mamak, "kaunter", plan)
        hero = doc.home.first("hero").props
        assert hero.item_ids == ["i-roti-canai-kosong"]
        assert hero.asset_id is None

    def test_plan_may_tune_brand_colours_only(self, mamak):
        base = direction(DEFAULT_WORLD, "papan_tanda").theme
        plan = {"theme": {"palette": {"primary": "#B3261E", "bg": "#000000", "accent": "not-a-colour"},
                          "typography": {"display": "Comic Sans MS"}, "customCss": "*{display:none}"}}
        doc, report = doc_for(mamak, "papan_tanda", plan)
        assert doc.theme.palette.primary == "#B3261E"
        assert doc.theme.palette.bg == base["palette"]["bg"].upper()
        assert doc.theme.palette.accent == base["palette"]["accent"].upper()
        assert doc.theme.typography.display == base["typography"]["display"]
        assert any("palette.bg" in r for r in report.repaired)

    def test_garbage_plans_never_raise(self, mamak):
        for plan in ({"sections": "all of them"}, {"sections": [None, 5, "hero", {"type": None}]}, {"theme": []},
                     {"sections": [{"type": "hero", "props": {"headline": {"nested": 1}, "itemIds": "x", "paragraphs": 3}}]},
                     {"concept": "x"}, {"sections": [{"type": "hero", "props": {"headline": "x" * 5000}}]}):
            doc, _ = doc_for(mamak, "meja_marmar", plan)
            assert check_document(doc).passed

    def test_dishes_in_the_hero_are_not_repeated_in_featured(self, mamak):
        ids = [i.id for i in mamak[0].menu[:4]]
        plan = {"sections": [{"type": "hero", "props": {"itemIds": ids}}, {"type": "featured", "props": {"itemIds": ids}}]}
        doc, _ = doc_for(mamak, "kaunter", plan)
        assert doc.home.first("featured") is None


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------

class TestRenderer:
    @pytest.mark.parametrize("key", [d.key for d in directions(DEFAULT_WORLD)])
    def test_page_shows_the_merchants_menu_and_prices(self, mamak, key):
        doc, _ = doc_for(mamak, key)
        html = render_document(doc)
        text = visible_text(html)
        assert is_sitedoc_html(html)
        for item in doc.content.menu:
            assert item.name in text
            assert item.price in text
        assert html.count("<h1") == 1
        assert 'lang="ms"' in html

    def test_order_links_only_ever_use_the_restaurants_number(self, mamak):
        html = render_document(doc_for(mamak, "kaunter")[0])
        numbers = set(re.findall(r"https://wa\.me/(\d+)", html))
        assert numbers == {"60172318866"}
        # every dish has its own prefilled order link, built by the app
        assert html.count("https://wa.me/60172318866?text=") >= len(mamak[0].menu)

    def test_merchant_text_is_escaped(self):
        intake = SiteIntake(
            description='Restoran <img src=x onerror=alert(1)> Maju jual nasi lemak "sedap" & murah setiap hari.',
            business_name='Kedai <script>alert("x")</script> Maju', whatsapp_number="019-274 5521",
            menu_items=[{"name": 'Nasi <b onclick="x()">Lemak</b>', "price": "4.50", "description": "<iframe src=//evil></iframe>"}],
        )
        doc, _ = build_document(*build_content(intake), direction(DEFAULT_WORLD, "papan_tanda"))
        html = render_document(doc)
        body = html.split("<body", 1)[1]
        assert "<script>alert" not in body and "<iframe src=//evil" not in body and "onerror=alert" not in body.replace("&lt;img src=x onerror=alert(1)&gt;", "")
        assert "onclick=\"x()\"" not in body
        assert "&lt;" in body

    def test_preview_is_noindex_and_publish_has_a_canonical(self, mamak):
        doc, _ = doc_for(mamak)
        assert 'content="noindex' in render_document(doc, mode="preview")
        published = render_document(doc, mode="publish", site_url="https://bismillah.binaapp.my")
        assert 'rel="canonical" href="https://bismillah.binaapp.my' in published
        assert 'content="noindex' not in published

    def test_sections_are_addressable_for_the_editor(self, mamak):
        doc, _ = doc_for(mamak)
        html = render_document(doc)
        for section in doc.home.sections:
            assert f'data-sd-section="{section.id}"' in html

    def test_no_external_script_and_one_fixed_inline_script(self, mamak):
        html = render_document(doc_for(mamak)[0])
        assert "<script src=" not in html
        scripts = re.findall(r"<script(?![^>]*application/ld\+json)[^>]*>", html)
        assert len(scripts) == 1

    def test_reduced_motion_and_focus_styles_are_present(self, mamak):
        html = render_document(doc_for(mamak)[0])
        assert "prefers-reduced-motion" in html and ":focus-visible" in html

    def test_hidden_sections_are_not_rendered(self, mamak):
        doc, _ = doc_for(mamak)
        data = doc.to_json()
        for s in data["pages"][0]["sections"]:
            if s["type"] == "reviews":
                s["hidden"] = True
        html = render_document(schema.parse_document(data))
        assert 'data-sd-type="reviews"' not in html

    def test_reviews_are_only_the_merchants_own(self, manglish):
        html = render_document(doc_for(manglish, "papan_tanda")[0])
        assert 'data-sd-type="reviews"' not in html
        assert "bintang" not in visible_text(html).lower()


# ---------------------------------------------------------------------------
# Deterministic checks
# ---------------------------------------------------------------------------

class TestChecks:
    def test_a_foreign_whatsapp_number_fails(self, mamak):
        doc, _ = doc_for(mamak)
        html = render_document(doc).replace("wa.me/60172318866", "wa.me/60111111111", 1)
        report = check_document(doc, html)
        assert not report.passed and "foreign_whatsapp" in {i.code for i in report.errors}

    def test_an_unknown_price_fails(self, mamak):
        doc, _ = doc_for(mamak)
        html = render_document(doc).replace("</main>", "<p>Promo RM0.50 sahaja</p></main>")
        assert "unknown_price" in {i.code for i in check_document(doc, html).errors}

    def test_dead_links_and_broken_anchors_fail(self, mamak):
        doc, _ = doc_for(mamak)
        html = render_document(doc).replace("</main>", '<a href="#">x</a><a href="#nowhere">y</a></main>')
        codes = {i.code for i in check_document(doc, html).errors}
        assert {"dead_link", "broken_anchor"} <= codes

    def test_placeholder_text_fails(self, mamak):
        doc, _ = doc_for(mamak)
        html = render_document(doc).replace("</main>", "<p>Lorem ipsum dolor sit amet</p></main>")
        assert "placeholder" in {i.code for i in check_document(doc, html).errors}


# ---------------------------------------------------------------------------
# Provider layer
# ---------------------------------------------------------------------------

def _config(**over):
    base = dict(role="text", provider="openai", base_url="https://ai.example.test/v1", model="m-1", api_key="sk-secret-value",
                timeout_seconds=5, max_attempts=2)
    return ProviderConfig(**{**base, **over})


def _completion(content, status=200):
    return httpx.Response(status, json={"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


class TestProvider:
    def test_json_is_parsed_from_fenced_or_wrapped_output(self):
        assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
        assert parse_json_object('Here you go:\n{"a": {"b": 2}}\nThanks') == {"a": {"b": 2}}
        for bad in ("", "not json", "[1, 2]", "{broken"):
            with pytest.raises(AIError):
                parse_json_object(bad)

    def test_key_goes_in_the_header_and_nowhere_else(self):
        seen = {}

        def handler(request):
            seen["auth"] = request.headers.get("authorization")
            seen["body"] = request.content.decode()
            seen["url"] = str(request.url)
            return _completion('{"ok": true}')

        provider = OpenAICompatibleProvider(_config(), transport=httpx.MockTransport(handler))
        result = run(provider.complete_json(system="s", user="u", purpose="brief"))
        assert result.data == {"ok": True}
        assert seen["auth"] == "Bearer sk-secret-value"
        assert "sk-secret-value" not in seen["body"] and "sk-secret-value" not in seen["url"]
        assert "sk-secret-value" not in repr(_config()) and "api_key" not in _config().public()
        assert result.usage.as_dict()["completion_tokens"] == 5

    def test_malformed_output_is_retried_then_reported(self):
        calls = []

        def handler(request):
            calls.append(1)
            return _completion("I cannot answer in JSON, sorry.")

        provider = OpenAICompatibleProvider(_config(), transport=httpx.MockTransport(handler))
        with pytest.raises(AIError) as err:
            run(provider.complete_json(system="s", user="u", purpose="concept"))
        assert err.value.code == "invalid_json"
        assert len(calls) == 2                      # bounded: max_attempts

    def test_provider_errors_never_leak_the_key_or_the_body(self):
        def handler(request):
            return httpx.Response(401, text="invalid api key sk-secret-value for account 123")

        provider = OpenAICompatibleProvider(_config(), transport=httpx.MockTransport(handler))
        with pytest.raises(AIError) as err:
            run(provider.complete_json(system="s", user="u", purpose="brief"))
        assert err.value.code == "provider_error"
        assert "sk-secret-value" not in err.value.message and "account" not in err.value.message

    def test_timeouts_are_bounded_and_named(self):
        def handler(request):
            raise httpx.ReadTimeout("slow", request=request)

        provider = OpenAICompatibleProvider(_config(max_attempts=1), transport=httpx.MockTransport(handler))
        with pytest.raises(AIError) as err:
            run(provider.complete_json(system="s", user="u", purpose="brief"))
        assert err.value.code == "timeout"

    def test_configuration_comes_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("AI_TEXT_PROVIDER", "openai")
        monkeypatch.setenv("AI_TEXT_API_KEY", "k-text")
        monkeypatch.setenv("AI_TEXT_BASE_URL", "https://text.example.test/v1/")
        monkeypatch.setenv("AI_TEXT_MODEL", "writer-1")
        for name in ("AI_REVIEW_PROVIDER", "AI_REVIEW_API_KEY", "AI_REVIEW_BASE_URL", "AI_REVIEW_MODEL"):
            monkeypatch.delenv(name, raising=False)
        text = config_for("text")
        assert (text.provider, text.base_url, text.model, text.api_key) == ("openai", "https://text.example.test/v1", "writer-1", "k-text")
        assert config_for("review").model == "writer-1"         # review falls back to text
        monkeypatch.setenv("AI_REVIEW_MODEL", "critic-1")
        monkeypatch.setenv("AI_REVIEW_API_KEY", "k-review")
        monkeypatch.setenv("AI_REVIEW_BASE_URL", "https://review.example.test/v1")
        assert config_for("review").model == "critic-1"

    def test_mock_provider_can_be_selected_by_env(self, monkeypatch):
        from app.services.sitedoc.ai import get_provider
        monkeypatch.setenv("AI_TEXT_PROVIDER", "mock")
        assert isinstance(get_provider("text"), MockProvider)


# ---------------------------------------------------------------------------
# The pipeline
# ---------------------------------------------------------------------------

GOOD_PLAN = {
    "concept": {"name": "Papan Harga Malam", "rationale": "Harga jelas dan terus terang, sesuai kedai mamak 24 jam."},
    "sections": [
        {"type": "header"}, {"type": "hero", "props": {"eyebrow": "Kedai mamak Seksyen 7", "headline": "Roti canai garing, kuah dhal pekat",
                                                      "subheadline": "Tebar sendiri tiap pagi. Lepak, makan, tengok bola."}},
        {"type": "menu", "props": {"heading": "Papan harga"}}, {"type": "story"}, {"type": "hours"}, {"type": "location"},
        {"type": "cta"}, {"type": "footer"}, {"type": "whatsapp_fab"},
    ],
}


class TestPipeline:
    def test_no_provider_still_gives_three_distinct_checked_concepts(self):
        stages = []
        result = run(generate_concepts(SiteIntake(description=MANGLISH), None, on_stage=lambda s, d: stages.append(s)))
        assert stages == list(STAGES)
        assert [c.direction.key for c in result.concepts] == ["papan_tanda", "meja_marmar", "kaunter"]
        assert all(c.source == "fallback" and c.checks.passed for c in result.concepts)
        assert len({c.document.theme.typography.display for c in result.concepts}) == 3
        assert len({c.document.home.first("hero").variant for c in result.concepts}) == 3
        assert result.usage == []

    def test_model_plans_are_used_and_calls_run_per_concept(self):
        def handler(purpose, system, user):
            if purpose == "brief":
                return {"positioning": "Kedai mamak 24 jam di Seksyen 7 Shah Alam.", "voice": ["santai", "mesra"],
                        "selling_points": ["Roti canai ditebar sendiri tiap pagi", "Pemenang anugerah mamak terbaik 2019"],
                        "signature_item_ids": ["i-teh-tarik", "i-does-not-exist"]}
            return GOOD_PLAN

        provider = MockProvider(handler)
        result = run(generate_concepts(SiteIntake(description=MANGLISH), provider))
        purposes = [c["purpose"] for c in provider.calls]
        assert purposes[0] == "brief" and sorted(purposes[1:]) == ["concept:kaunter", "concept:meja_marmar", "concept:papan_tanda"]
        assert result.brief.source == "model"
        assert result.brief.selling_points == ["Roti canai ditebar sendiri tiap pagi"]     # the award was invented
        assert result.brief.signature_item_ids == ["i-teh-tarik"]
        for concept in result.concepts:
            assert concept.source == "model" and concept.checks.passed
            assert concept.document.home.first("hero").props.headline == "Roti canai garing, kuah dhal pekat"
            assert concept.document.concept.name == "Papan Harga Malam"
        # the same facts in every concept: only the design differs
        assert len({json.dumps([i.model_dump() for i in c.document.content.menu]) for c in result.concepts}) == 1

    @pytest.mark.parametrize("answer", [
        "Maaf, saya tidak boleh.", "{not json", "[]", '{"sections": "<html><script>alert(1)</script></html>"}',
        AIError("timeout", "slow", retryable=True), '{"sections": [{"type": "hero", "props": {"headline": "Hanya RM0.10, hubungi 011-2222 3333"}}]}',
    ])
    def test_malformed_or_hostile_model_output_degrades_to_honest_concepts(self, answer):
        provider = MockProvider(lambda purpose, system, user: answer)
        result = run(generate_concepts(SiteIntake(description=MANGLISH), provider))
        assert len(result.concepts) == 3
        for concept in result.concepts:
            assert concept.checks.passed
            html = render_document(concept.document)
            assert "<script>alert" not in html and "RM0.10" not in html and "011-2222 3333" not in html

    def test_one_failing_concept_does_not_sink_the_others(self):
        def handler(purpose, system, user):
            if purpose == "concept:meja_marmar":
                return AIError("provider_error", "The AI provider answered 500.")
            return GOOD_PLAN if purpose.startswith("concept") else {}

        result = run(generate_concepts(SiteIntake(description=MANGLISH), MockProvider(handler)))
        by_key = {c.direction.key: c for c in result.concepts}
        assert by_key["meja_marmar"].source == "fallback" and by_key["meja_marmar"].error == "provider_error"
        assert by_key["papan_tanda"].source == "model" and by_key["kaunter"].source == "model"

    def test_the_prompt_carries_no_secrets_and_only_allowed_components(self, manglish):
        content, assets, _ = manglish
        prompt = concept_prompt(content, assets, fallback_brief(content), direction(DEFAULT_WORLD, "kaunter"))
        data = json.loads(prompt)
        allowed = {s["type"]: s for s in data["sections_allowed"]}
        assert set(allowed) == set(schema.SECTION_TYPES)
        assert allowed["hero"]["variants"] == ["counter"] and allowed["menu"]["variants"] == ["cards"]
        assert "price" not in json.dumps(data["restaurant"]["menu"])        # the model is not given prices to restate
        assert "60192745521" not in prompt.replace(content.restaurant.description, "")
        assert sections_allowed(direction(DEFAULT_WORLD, "kaunter"))[0]["type"] == "header"

    def test_brief_falls_back_when_the_model_answers_nonsense(self, manglish):
        content = manglish[0]
        assert brief_from_model("nope", content).source == "fallback"
        brief = brief_from_model({"positioning": "Restoran terbaik No. 1 di Malaysia", "voice": [1, None]}, content)
        assert brief.positioning == fallback_brief(content).positioning
