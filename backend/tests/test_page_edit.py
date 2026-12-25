"""An AI quick edit must never replace a page with a piece of it.

2026-12-25, kedaifarzana: a 114,562-char page came back from the model as
6,123 chars cut off inside <style>, was reported as a success, saved, and the
live shop went blank. See app/services/page_edit.py.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import page_edit
from app.services.page_edit import EditError, apply_answer, hide_blocks, page_problem, show_blocks

PAGE = (
    '<!DOCTYPE html>\n<html lang="ms"><head><style>\n'
    ":root{--primary-color:#0E7490;--on-primary:#FFFFFF}\n.a{color:#0E7490}\n"
    "</style><script>var x = '<div>';</script></head>\n<body>\n"
    '<h1>Kedai Ikan</h1>\n<p class="p">Siakap</p>\n<p class="p">Udang</p>\n'
    '<img src="data:image/png;base64,AAAABBBB"/>\n' + "<p>Ikan segar.</p>\n" * 200 + "</body></html>"
)
CUT_OFF = PAGE[: PAGE.index(".a{color")]


def block(find, replace, mode="FIND"):
    return f"<<<<<<< {mode}\n{find}\n=======\n{replace}\n>>>>>>> END"


class TestPageProblem:
    def test_whole_page_is_fine(self):
        assert page_problem(PAGE) is None

    def test_cut_off_and_empty_pages_are_not(self):
        assert page_problem(CUT_OFF) == "cut_off"
        assert page_problem("") == "cut_off"
        assert page_problem(CUT_OFF + "</style></head><body></body></html>") == "empty_body"


class TestApplyAnswer:
    def test_one_change_leaves_the_rest_alone(self):
        out = apply_answer(PAGE, block("--primary-color:#0E7490", "--primary-color:#B91C1C"))
        assert out == PAGE.replace("--primary-color:#0E7490", "--primary-color:#B91C1C")

    def test_find_all_delete_and_several_blocks(self):
        out = apply_answer(
            PAGE,
            block("#0E7490", "#B91C1C", "FIND_ALL") + "\n\n" + block('<p class="p">Udang</p>', ""),
        )
        assert "#0E7490" not in out and "Udang" not in out and "Siakap" in out

    def test_whitespace_may_differ(self):
        out = apply_answer(PAGE, block('<h1>Kedai Ikan</h1> <p class="p">Siakap</p>', "<h1>Baru</h1>"))
        assert "<h1>Baru</h1>" in out

    def test_backslashes_are_literal(self):
        assert r"\1 \g<0>" in apply_answer(PAGE, block("Siakap", r"\1 \g<0>"))

    @pytest.mark.parametrize(
        "answer",
        [
            block("tiada di sini", "x"),
            block('<p class="p">', "<p>"),
            block("Siakap", "Kerapu") + "\n" + block("tiada di sini", "x"),
            block("Siakap", "Kerapu") + "\n<<<<<<< FIND\nUdang",
            block("<h1>Kedai Ikan</h1>", "<section><h1>Kedai Ikan</h1>"),
            block("Siakap", "Siakap"),
            CUT_OFF,
            "```html\n" + CUT_OFF + "\n```",
            "<!DOCTYPE html><html><body><p>Pendek</p></body></html>",
            "",
        ],
    )
    def test_anything_doubtful_is_refused(self, answer):
        with pytest.raises(EditError):
            apply_answer(PAGE, answer)

    def test_scripts_and_images_round_trip(self):
        hidden, kept = hide_blocks(PAGE)
        assert "var x" not in hidden and "base64" not in hidden
        assert show_blocks(hidden, kept) == PAGE
        with pytest.raises(EditError):
            apply_answer(hidden, block("[[BINAAPP_KEEP_0]]", ""))


def _answer(text, finish="stop"):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"choices": [{"message": {"content": text}, "finish_reason": finish}]}
    return resp


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    mock = MagicMock()
    mock.__aenter__ = AsyncMock(return_value=mock)
    mock.__aexit__ = AsyncMock(return_value=False)
    with patch("app.main.httpx.AsyncClient", return_value=mock):
        yield mock


class TestEndpoint:
    def _post(self, client, headers, html=PAGE):
        return client.post(
            "/api/edit-html", headers=headers, json={"html": html, "instruction": "Tukar warna jadi merah"}
        ).json()

    def test_colour_change_keeps_the_whole_page(self, client, auth_headers, model):
        model.post = AsyncMock(return_value=_answer(block("#0E7490", "#B91C1C", "FIND_ALL")))
        data = self._post(client, auth_headers)
        assert data["success"] is True
        assert "--primary-color:#B91C1C" in data["html"]
        assert data["html"].count("Ikan segar.") == 200
        assert "var x = '<div>';" in data["html"]

    def test_the_incident_is_not_a_success(self, client, auth_headers, model):
        model.post = AsyncMock(return_value=_answer(CUT_OFF, "length"))
        data = self._post(client, auth_headers)
        assert data == {"error": "Edit not applied", "success": False}
        assert model.post.await_count == 2

    def test_second_attempt_is_told_what_was_wrong(self, client, auth_headers, model):
        model.post = AsyncMock(side_effect=[_answer(block("salah", "x")), _answer(block("Siakap", "Kerapu"))])
        data = self._post(client, auth_headers)
        assert data["success"] is True and "Kerapu" in data["html"]
        assert '"salah"' in model.post.await_args.kwargs["json"]["messages"][0]["content"]

    def test_a_cut_off_page_is_not_sent_to_the_model(self, client, auth_headers, model):
        model.post = AsyncMock()
        assert self._post(client, auth_headers, CUT_OFF)["error"] == "Page incomplete"
        model.post.assert_not_awaited()


def test_save_refuses_a_cut_off_page(client, auth_headers):
    update = AsyncMock(return_value=True)
    with patch("app.api.v1.endpoints.websites.supabase_service.update_website", new=update):
        resp = client.put("/api/v1/websites/ws-1", headers=auth_headers, json={"html_content": CUT_OFF})
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "page_incomplete"
    update.assert_not_awaited()


def test_long_page_limit_is_above_real_pages():
    assert page_edit.MAX_PROMPT_HTML > 114_562
