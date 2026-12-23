"""POST /api/voice/transcribe — the create page's "Cakap je" button."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.services import voice_transcribe as V

WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 64
MP4 = b"\x00\x00\x00\x1cftypM4A " + b"\x00" * 64


@pytest.fixture
def client(monkeypatch):
    from app.api import voice
    from app.core.security import get_current_user
    from app.main import app

    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")
    app.dependency_overrides[get_current_user] = lambda: {"sub": "merchant-1", "email": "kedai@example.com"}
    voice.voice_limit.reset()
    voice.voice_daily_limit.reset()
    yield TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)


def _reply(text):
    async def _transcribe(audio, fmt, **_):
        _reply.seen = (len(audio), fmt)
        return text
    return _transcribe


def test_sniffs_the_container_from_the_bytes():
    assert V.sniff_format(WEBM) == "webm"
    assert V.sniff_format(MP4) == "mp4"
    assert V.sniff_format(b"OggS" + b"\x00" * 20) == "ogg"
    assert V.sniff_format(b"RIFF\x00\x00\x00\x00WAVEfmt ") == "wav"
    assert V.sniff_format(b"ID3\x04" + b"\x00" * 20) == "mp3"
    assert V.sniff_format(b"\xff\xfb\x90\x00") == "mp3"
    assert V.sniff_format(b"<html>not audio</html>") is None
    assert V.sniff_format(b"") is None


def test_request_body_carries_format_and_both_languages():
    body = V.build_body(WEBM, "webm")
    assert body["model"] == V.DEFAULT_MODEL
    assert body["parameters"] == {"format": "webm", "language_hints": ["ms", "en"]}
    audio = body["input"]["messages"][0]["content"][0]["input_audio"]["data"]
    assert audio.startswith("data:audio/webm;base64,")


def test_model_can_be_changed_without_a_deploy(monkeypatch):
    monkeypatch.setenv("VOICE_ASR_MODEL", " qwen-audio-3.0-asr-flash ")
    assert V.build_body(WEBM, "webm")["model"] == "qwen-audio-3.0-asr-flash"


def test_parse_text_reads_either_reply_shape_and_tidies_it():
    assert V.parse_text({"output": {"text": "  Kedai  saya\n di Shah Alam. "}}) == "Kedai saya di Shah Alam."
    assert V.parse_text({"output": {"sentence": {"text": "Nasi lemak RM8."}}}) == "Nasi lemak RM8."
    assert V.parse_text({"output": {"text": "", "sentence": {"text": "Teh tarik."}}}) == "Teh tarik."
    assert V.parse_text({"output": {}}) == ""
    assert V.parse_text({"code": "InvalidParameter"}) == ""
    assert V.parse_text(None) == ""
    assert len(V.parse_text({"output": {"text": "a" * 9000}})) == V.MAX_TEXT_CHARS


def test_transcribe_sends_the_key_and_returns_the_text(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", " secret-key\n")
    monkeypatch.delenv("DASHSCOPE_API_URL", raising=False)
    seen = {}

    async def post(url, headers, body):
        seen.update(url=url, auth=headers["Authorization"], fmt=body["parameters"]["format"])
        return {"output": {"text": "Warung Kak Ani."}}

    assert asyncio.run(V.transcribe(MP4, "mp4", post=post)) == "Warung Kak Ani."
    assert seen == {
        "url": "https://dashscope-intl.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
        "auth": "Bearer secret-key",
        "fmt": "mp4",
    }


def test_transcribe_without_a_key_is_unavailable(monkeypatch):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("QWEN_API_KEY", raising=False)
    with pytest.raises(V.VoiceUnavailable):
        asyncio.run(V.transcribe(WEBM, "webm"))


def test_transcribe_turns_any_failure_into_voice_error(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "k")

    async def post(url, headers, body):
        raise TimeoutError("slow")

    with pytest.raises(V.VoiceError):
        asyncio.run(V.transcribe(WEBM, "webm", post=post))


def test_endpoint_returns_the_transcript(client, monkeypatch):
    monkeypatch.setattr(V, "transcribe", _reply("Kedai saya Warung Kak Ani."))
    r = client.post("/api/voice/transcribe", files={"audio": ("cerita.webm", WEBM, "audio/webm")})
    assert r.status_code == 200
    assert r.json() == {"success": True, "available": True, "text": "Kedai saya Warung Kak Ani."}
    assert _reply.seen == (len(WEBM), "webm")


def test_endpoint_trusts_the_bytes_not_the_declared_type(client, monkeypatch):
    monkeypatch.setattr(V, "transcribe", _reply("ok"))
    r = client.post("/api/voice/transcribe", files={"audio": ("cerita.webm", MP4, "audio/webm")})
    assert r.status_code == 200 and _reply.seen[1] == "mp4"
    r = client.post("/api/voice/transcribe", files={"audio": ("cerita.webm", b"<script>alert(1)</script>", "audio/webm")})
    assert r.status_code == 400 and r.json()["error"] == "not_audio"


def test_endpoint_refuses_an_oversized_recording(client, monkeypatch):
    monkeypatch.setattr(V, "MAX_AUDIO_BYTES", 32)
    monkeypatch.setattr(V, "transcribe", _reply("never"))
    r = client.post("/api/voice/transcribe", files={"audio": ("cerita.webm", WEBM, "audio/webm")})
    assert r.status_code == 413 and r.json()["error"] == "recording_too_large"


def test_endpoint_says_unavailable_without_a_model(client, monkeypatch):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("QWEN_API_KEY", raising=False)
    r = client.post("/api/voice/transcribe", files={"audio": ("cerita.webm", WEBM, "audio/webm")})
    assert r.status_code == 200 and r.json() == {"success": True, "available": False, "text": ""}


def test_endpoint_reports_a_model_failure_without_details(client, monkeypatch):
    async def boom(audio, fmt, **_):
        raise V.VoiceError("speech model answered 500: secret upstream text")

    monkeypatch.setattr(V, "transcribe", boom)
    r = client.post("/api/voice/transcribe", files={"audio": ("cerita.webm", WEBM, "audio/webm")})
    assert r.status_code == 502 and r.json() == {"success": False, "error": "transcribe_failed"}


def test_endpoint_is_paced_per_account(client, monkeypatch):
    from app.api import voice

    monkeypatch.setattr(V, "transcribe", _reply("ok"))
    monkeypatch.setattr(voice.voice_limit, "cap", 2)
    codes = [client.post("/api/voice/transcribe", files={"audio": ("c.webm", WEBM, "audio/webm")}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_endpoint_needs_a_signed_in_merchant():
    from app.core.security import get_current_user
    from app.main import app

    app.dependency_overrides.pop(get_current_user, None)
    r = TestClient(app).post("/api/voice/transcribe", files={"audio": ("c.webm", WEBM, "audio/webm")})
    assert r.status_code in (401, 403)
