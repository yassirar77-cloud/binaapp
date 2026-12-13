"""Render the site-document design directions for a fixture.

    python scripts/sitedoc_render.py                       # golden mamak fixture, no model
    python scripts/sitedoc_render.py --fixture path.json   # {"request": {...SiteIntake fields...}}
    python scripts/sitedoc_render.py --describe "Restoran ... RM4.50 ..." --live
    python scripts/sitedoc_render.py --shots               # also PNGs at 390 / 768 / 1440

Writes one HTML file per concept (and screenshots with --shots) to
--out (default: ./sitedoc-preview). Without --live no model is called:
the pages are the deterministic output, which is what the tests render.
--live uses the configured AI_TEXT_* provider and costs model calls.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SUPABASE_URL", "https://local.invalid")
os.environ.setdefault("SUPABASE_ANON_KEY", "local")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "local")

DEFAULT_FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "golden" / "fixtures" / "mamak.json"


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--describe", help="a free-text restaurant description instead of a fixture")
    parser.add_argument("--live", action="store_true", help="call the configured text model")
    parser.add_argument("--shots", action="store_true", help="also capture screenshots")
    parser.add_argument("--out", type=Path, default=Path("sitedoc-preview"))
    args = parser.parse_args()

    from app.services.sitedoc import preview
    from app.services.sitedoc.ai import get_provider
    from app.services.sitedoc.content import SiteIntake
    from app.services.sitedoc.generate import generate_concepts
    from app.services.sitedoc.render import render_document

    if args.describe:
        intake = SiteIntake(description=args.describe)
    else:
        request = json.loads(args.fixture.read_text())
        request = request.get("request", request)
        intake = SiteIntake(**{k: v for k, v in request.items() if k in SiteIntake.model_fields})

    result = await generate_concepts(intake, get_provider("text") if args.live else None,
                                     on_stage=lambda stage, detail: print(f"  stage: {stage}"))
    args.out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for concept in result.concepts:
        key = concept.direction.key
        html = render_document(concept.document)
        (args.out / f"{key}.html").write_text(html, encoding="utf-8")
        (args.out / f"{key}.json").write_text(json.dumps(concept.document.to_json(), ensure_ascii=False, indent=2), encoding="utf-8")
        line = f"{key:12} {concept.document.concept.name!r:32} source={concept.source:8} checks={'pass' if concept.checks.passed else 'FAIL'}"
        if args.shots:
            shots = await preview.capture(html, ("mobile", "tablet", "desktop"))
            if shots.error:
                line += f" shots=unavailable ({shots.error})"
            else:
                for shot in shots.shots:
                    (args.out / f"{key}-{shot.viewport}.png").write_bytes(shot.png or b"")
                measured = preview.measured_checks(shots, expect_order=bool(result.content.restaurant.wa_digits))
                line += f" browser={'pass' if measured.passed else 'FAIL'} ({len(measured.warnings)} notes)"
                failed += 0 if measured.passed else 1
        failed += 0 if concept.checks.passed else 1
        print(line)
        for issue in concept.checks.issues:
            print(f"    {issue.severity}: {issue.message}")
    print(f"written to {args.out.resolve()}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
