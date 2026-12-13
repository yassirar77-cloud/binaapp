"""Site documents in a real browser: every direction, phone / tablet /
desktop. Skipped where Chromium is not available."""

import asyncio
import json
from pathlib import Path

import pytest

from app.services.sitedoc import preview
from app.services.sitedoc.compose import build_document
from app.services.sitedoc.content import SiteIntake, build_content
from app.services.sitedoc.render import render_document
from app.services.sitedoc.worlds import DEFAULT_WORLD, directions

FIXTURE = Path(__file__).parent / "golden" / "fixtures" / "mamak.json"


def _browser_ok() -> bool:
    ok, _why = preview.available()
    if not ok:
        return False
    probe = asyncio.run(preview.capture("<!doctype html><title>x</title><h1>x</h1>", ("mobile",), full_page=False, timeout=20))
    return not probe.error


pytestmark = pytest.mark.skipif(not _browser_ok(), reason="Chromium is not available")


@pytest.fixture(scope="module")
def parts():
    request = json.loads(FIXTURE.read_text())["request"]
    return build_content(SiteIntake(**{k: v for k, v in request.items() if k in SiteIntake.model_fields}))


@pytest.mark.parametrize("key", [d.key for d in directions(DEFAULT_WORLD)])
def test_direction_renders_cleanly_at_every_width(parts, key):
    direction = next(d for d in directions(DEFAULT_WORLD) if d.key == key)
    doc, _ = build_document(*parts, direction)
    result = asyncio.run(preview.capture(render_document(doc), ("mobile", "tablet", "desktop"), full_page=False))
    assert not result.error
    assert [s.viewport for s in result.shots] == ["mobile", "tablet", "desktop"]
    for shot in result.shots:
        m = shot.measured
        assert m["scrollWidth"] <= m["width"] + 1, f"{key} {shot.viewport} scrolls sideways: {m['offenders']}"
        assert m["brokenImages"] == []
        assert shot.console_errors == []
        assert m["h1InFirstScreen"]
        assert m["sections"] == len(doc.home.sections)
        assert shot.png and shot.png[:4] == b"\x89PNG"
    report = preview.measured_checks(result)
    assert report.passed, [i.message for i in report.errors]
    assert result.shot("mobile").measured["orderOnFirstScreen"]


def test_overflow_is_reported_as_an_error():
    html = '<!doctype html><html><body><h1>x</h1><div style="width:900px;height:20px;background:red">wide</div></body></html>'
    result = asyncio.run(preview.capture(html, ("mobile",), full_page=False))
    report = preview.measured_checks(result, expect_order=False)
    assert "horizontal_overflow" in {i.code for i in report.errors}


def test_missing_browser_is_a_warning_not_a_failure():
    report = preview.measured_checks(preview.PreviewResult(error="not enough memory"))
    assert report.passed and [i.code for i in report.warnings] == ["preview_unavailable"]
