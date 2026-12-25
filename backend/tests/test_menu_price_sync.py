"""
One price, two places: the page and the order cart.

Found by the owner on 26 Dec 2026 (nasi-lemak-mak-jah): he changed two
prices in the site editor. The page showed RM4.50 and RM15.00, but the
"Pesan Delivery" page still charged RM3.50 and RM12.50 and had no photos.
An editor save wrote the page; the cart reads the ``menu_items`` rows,
which nothing updated. A customer would have been charged a price the
shop no longer advertises.
"""
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.menu_price_sync import (
    page_menu_cards,
    page_with_item_price,
    price_value,
    row_changes,
    sync_rows_from_page,
)


def card(name, price, img="https://img.test/a.jpg"):
    media = f'<div class="bmf-media"><img src="{img}" alt="{name}" loading="lazy"></div>' if img else ""
    foot = f'<span class="bmf-price">{price}</span>' if price else ""
    return (
        f'<li class="bmf-card">{media}<div class="bmf-body"><h4 class="bmf-name">{name}</h4>'
        f'<div class="bmf-foot">{foot}<a class="bmf-order" href="#">Pesan</a></div></div></li>'
    )


def page(*cards):
    return (
        '<html><body><div class="binaapp-menu-block" data-binaapp-menu-items="3">'
        '<ul class="bmf-grid">\n' + "\n".join(cards) + "\n</ul></div></body></html>"
    )


#: The page after the owner's edit, and the rows as they were left.
EDITED = page(
    card("Nasi Lemak Biasa", "RM4.50", "https://img.test/biasa.jpg"),
    card("Nasi lemak daging", "RM15.00", "https://img.test/daging.jpg"),
    card("Nasi lemak kambing", "RM14.00", "https://img.test/kambing.jpg"),
)
ROWS = [
    {"id": "a", "name": "Nasi Lemak Biasa", "price": "3.50", "image_url": None},
    {"id": "b", "name": "Nasi lemak daging", "price": "12.50", "image_url": None},
    {"id": "c", "name": "Nasi lemak kambing", "price": "14.00", "image_url": None},
]


class TestReadingThePage:
    def test_cards(self):
        cards = page_menu_cards(EDITED)
        assert [(c["name"], c["price"]) for c in cards] == [
            ("Nasi Lemak Biasa", Decimal("4.50")),
            ("Nasi lemak daging", Decimal("15.00")),
            ("Nasi lemak kambing", Decimal("14.00")),
        ]
        assert cards[0]["image_url"] == "https://img.test/biasa.jpg"

    @pytest.mark.parametrize("text,value", [
        ("RM4.50", "4.50"), ("RM 12,50", "12.50"), ("14", "14.00"), (3.5, "3.50"), ("rm9", "9.00"),
    ])
    def test_price_value(self, text, value):
        assert price_value(text) == Decimal(value)

    @pytest.mark.parametrize("text", ["", None, "Percuma", "RM5 - RM8", "RM0", "harga pasaran"])
    def test_not_one_price(self, text):
        assert price_value(text) is None

    def test_a_page_without_menu_cards(self):
        assert page_menu_cards("<html><body><p>RM4.50</p></body></html>") == []
        assert page_menu_cards("") == []


class TestRowsFollowThePage:
    def test_the_owners_edit(self):
        changes = {c["id"]: c["set"] for c in row_changes(ROWS, page_menu_cards(EDITED))}
        assert changes["a"]["price"] == 4.5
        assert changes["b"]["price"] == 15.0
        assert "price" not in changes["c"]  # unchanged price

    def test_a_row_without_a_photo_takes_the_cards(self):
        changes = {c["id"]: c["set"] for c in row_changes(ROWS, page_menu_cards(EDITED))}
        assert changes["c"] == {"image_url": "https://img.test/kambing.jpg"}

    def test_a_row_keeps_its_own_photo(self):
        rows = [{"id": "a", "name": "Nasi Lemak Biasa", "price": "4.50", "image_url": "https://own/p.jpg"}]
        assert row_changes(rows, page_menu_cards(EDITED)) == []

    def test_names_match_whatever_the_case_and_spacing(self):
        rows = [{"id": "a", "name": "  nasi  LEMAK biasa ", "price": 3.5, "image_url": "x"}]
        assert row_changes(rows, page_menu_cards(EDITED))[0]["set"] == {"price": 4.5}

    def test_a_name_used_twice_is_left_alone(self):
        twice = page(card("Teh", "RM2.00"), card("Teh", "RM3.00"))
        rows = [{"id": "a", "name": "Teh", "price": "1.00", "image_url": "x"}]
        assert row_changes(rows, page_menu_cards(twice)) == []
        rows2 = [
            {"id": "a", "name": "Teh", "price": "1.00", "image_url": "x"},
            {"id": "b", "name": "teh", "price": "1.50", "image_url": "x"},
        ]
        assert row_changes(rows2, page_menu_cards(page(card("Teh", "RM2.00")))) == []

    def test_a_card_with_no_readable_price_changes_no_price(self):
        rows = [{"id": "a", "name": "Ikan", "price": "9.00", "image_url": "x"}]
        assert row_changes(rows, page_menu_cards(page(card("Ikan", "harga pasaran")))) == []
        assert row_changes(rows, page_menu_cards(page(card("Ikan", "")))) == []

    def test_an_item_only_on_the_page_or_only_in_the_rows_is_ignored(self):
        rows = [{"id": "z", "name": "Roti Canai", "price": "1.50", "image_url": "x"}]
        assert row_changes(rows, page_menu_cards(EDITED)) == []


def fake_supabase(rows):
    client = MagicMock()
    updates = []
    table = client.table.return_value
    table.select.return_value.eq.return_value.execute.return_value.data = rows

    def update(values):
        chain = MagicMock()
        chain.eq.return_value.eq.return_value.execute.side_effect = lambda: updates.append(values)
        first = MagicMock()
        first.eq.side_effect = lambda col, val: (updates.append(("id", val)) or chain.eq.return_value)
        return first

    table.update.side_effect = update
    return client, updates


class TestSync:
    def test_writes_the_changed_rows(self):
        client, _ = fake_supabase(ROWS)
        assert sync_rows_from_page(client, "site-1", EDITED) == 3
        sent = [c.args[0] for c in client.table.return_value.update.call_args_list]
        assert {"price": 4.5, "image_url": "https://img.test/biasa.jpg"} in sent
        assert {"price": 15.0, "image_url": "https://img.test/daging.jpg"} in sent

    def test_nothing_to_do(self):
        rows = [dict(r, price=p, image_url="x") for r, p in zip(ROWS, ["4.50", "15.00", "14.00"])]
        client, _ = fake_supabase(rows)
        assert sync_rows_from_page(client, "site-1", EDITED) == 0
        client.table.return_value.update.assert_not_called()

    def test_a_page_with_no_menu_never_reads_the_rows(self):
        client, _ = fake_supabase(ROWS)
        assert sync_rows_from_page(client, "site-1", "<html><body></body></html>") == 0
        client.table.assert_not_called()

    def test_never_raises(self):
        client = MagicMock()
        client.table.side_effect = RuntimeError("database down")
        assert sync_rows_from_page(client, "site-1", EDITED) == 0
        assert sync_rows_from_page(None, "site-1", EDITED) == 0


class TestPageFollowsTheMenuScreen:
    def test_one_cards_price_changes_and_nothing_else(self):
        new = page_with_item_price(EDITED, "nasi lemak daging", 16)
        assert new is not None
        assert [(c["name"], c["price"]) for c in page_menu_cards(new)] == [
            ("Nasi Lemak Biasa", Decimal("4.50")),
            ("Nasi lemak daging", Decimal("16.00")),
            ("Nasi lemak kambing", Decimal("14.00")),
        ]
        assert new.replace("RM16.00", "RM15.00") == EDITED

    def test_no_change_needed(self):
        assert page_with_item_price(EDITED, "Nasi Lemak Biasa", "4.50") is None

    @pytest.mark.parametrize("name,price", [("Roti Canai", 2), ("Nasi Lemak Biasa", None), ("", 5), ("Nasi Lemak Biasa", 0)])
    def test_left_alone(self, name, price):
        assert page_with_item_price(EDITED, name, price) is None

    def test_two_cards_with_the_name_are_left_alone(self):
        twice = page(card("Teh", "RM2.00"), card("Teh", "RM3.00"))
        assert page_with_item_price(twice, "Teh", 4) is None

    def test_a_card_that_shows_no_price_is_left_alone(self):
        assert page_with_item_price(page(card("Ikan", "")), "Ikan", 9) is None


class TestTheTwoSaveRoutes:
    @pytest.mark.asyncio
    async def test_the_menu_screen_puts_the_new_price_on_the_live_page(self):
        from app.api.v1.endpoints import menu_delivery

        site = {"id": "site-1", "status": "published", "subdomain": "kedai", "html_content": EDITED}
        with patch("app.services.supabase_client.supabase_service.get_website", AsyncMock(return_value=site)), patch(
            "app.services.supabase_client.supabase_service.update_website", AsyncMock(return_value=True)
        ) as save, patch(
            "app.services.storage_service.storage_service.publish_website", AsyncMock(return_value="url")
        ) as publish, patch("app.services.website_versions.snapshot", AsyncMock(return_value=None)) as snap:
            ok = await menu_delivery._show_new_price_on_page(
                "site-1", {"name": "Nasi Lemak Biasa", "price": 5}, "user-1"
            )
        assert ok is True
        saved = save.call_args.args[1]["html_content"]
        assert page_menu_cards(saved)[0]["price"] == Decimal("5.00")
        assert publish.call_args.kwargs["html_content"] == saved
        snap.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_draft_is_saved_but_not_published(self):
        from app.api.v1.endpoints import menu_delivery

        site = {"id": "site-1", "status": "pending_payment", "subdomain": None, "html_content": EDITED}
        with patch("app.services.supabase_client.supabase_service.get_website", AsyncMock(return_value=site)), patch(
            "app.services.supabase_client.supabase_service.update_website", AsyncMock(return_value=True)
        ), patch(
            "app.services.storage_service.storage_service.publish_website", AsyncMock()
        ) as publish, patch("app.services.website_versions.snapshot", AsyncMock(return_value=None)):
            assert await menu_delivery._show_new_price_on_page(
                "site-1", {"name": "Nasi Lemak Biasa", "price": 5}, "user-1"
            ) is True
        publish.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_failure_never_breaks_the_menu_save(self):
        from app.api.v1.endpoints import menu_delivery

        with patch(
            "app.services.supabase_client.supabase_service.get_website",
            AsyncMock(side_effect=RuntimeError("down")),
        ):
            assert await menu_delivery._show_new_price_on_page("s", {"name": "x", "price": 1}, "u") is False

    def test_the_editor_save_runs_the_sync(self):
        import inspect

        from app.api.v1.endpoints import websites

        source = inspect.getsource(websites.update_website)
        assert "sync_rows_from_page(" in source
        assert source.index("supabase_service.update_website(") < source.index("sync_rows_from_page(")
