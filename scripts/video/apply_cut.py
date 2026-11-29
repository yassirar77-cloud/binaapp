#!/usr/bin/env python3
"""Job 1 helper: render the kept segments of a cut plan into a new file. The raw file is never touched.

  python scripts/video/apply_cut.py project/cutplan.json --out project/cut.mp4 [--av-offset 0.08]

--av-offset S : the camera video lags the audio by S seconds (common with phones/webcams +
                an external mic). Video is read S seconds later than the audio so lips line up.
                Measure once per camera setup and record it in RULES.md.
Also writes cut_words.json: the transcript re-timed to the cut, used by the beat map and captions.
"""
import argparse
from pathlib import Path

from vlib import load, need, probe, run, save

FADE = 0.012  # tiny audio fades stop clicks at every cut


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("--out", required=True)
    ap.add_argument("--av-offset", type=float, default=0.0)
    ap.add_argument("--crf", default="18")
    a = ap.parse_args()
    need("ffmpeg")

    plan = load(a.plan)
    src = plan["source"]
    info = probe(src)
    keep = [s for s in plan["segments"] if s["keep"]]
    if not keep:
        raise SystemExit("nothing to keep")

    parts, labels = [], []
    off = a.av_offset
    for n, s in enumerate(keep):
        d = s["end"] - s["start"]
        vs, ve = min(s["start"] + off, info["duration"]), min(s["end"] + off, info["duration"])
        parts.append(f"[0:v]trim=start={vs:.3f}:end={ve:.3f},setpts=PTS-STARTPTS[v{n}]")
        parts.append(f"[0:a]atrim=start={s['start']:.3f}:end={s['end']:.3f},asetpts=PTS-STARTPTS,"
                     f"afade=t=in:d={FADE},afade=t=out:st={max(d - FADE, 0):.3f}:d={FADE}[a{n}]")
        labels.append(f"[v{n}][a{n}]")
    parts.append("".join(labels) + f"concat=n={len(keep)}:v=1:a=1[v][a]")
    fc = Path(a.out).with_suffix(".filter.txt")
    fc.parent.mkdir(parents=True, exist_ok=True)
    fc.write_text(";\n".join(parts))
    run(["ffmpeg", "-y", "-i", src, "-filter_complex_script", str(fc), "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", "medium", "-crf", a.crf, "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", a.out])

    # re-time the transcript onto the cut timeline
    words_path = Path(a.plan).with_name("words.json")
    if words_path.exists():
        words = load(words_path)["words"]
        out, t = [], 0.0
        for s in keep:
            for w in words:
                if w["start"] >= s["start"] and w["end"] <= s["end"] + 0.001:
                    out.append({**w, "i": len(out), "src_i": w["i"], "start": round(w["start"] - s["start"] + t, 3),
                                "end": round(w["end"] - s["start"] + t, 3)})
            t += s["end"] - s["start"]
        save(Path(a.out).with_name("cut_words.json"), {"source": a.out, "words": out})
    new = probe(a.out)["duration"]
    print(f"wrote {a.out}: {new:.1f}s (raw {info['duration']:.1f}s, {len(keep)} segments, av-offset {off}s)")


if __name__ == "__main__":
    main()
