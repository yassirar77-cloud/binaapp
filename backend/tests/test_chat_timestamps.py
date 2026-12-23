"""Chat times go straight to browsers, which read a time without an offset as local."""
from datetime import datetime, timedelta
from pathlib import Path

from app.api.v1.endpoints import chat


def test_chat_time_carries_utc_offset():
    parsed = datetime.fromisoformat(chat.utc_now_iso())
    assert parsed.utcoffset() == timedelta(0)


def test_chat_endpoints_never_build_a_time_without_offset():
    assert "utcnow()" not in Path(chat.__file__).read_text(encoding="utf-8")
