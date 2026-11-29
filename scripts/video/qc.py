#!/usr/bin/env python3
"""Job 6 helper: the measurable half of the check. Frames (frames.py) are the visual half.

  python scripts/video/qc.py project/final.mp4 [--edl project/edl.json] [--min 20 --max 35]

Reports: duration vs the playbook window, loudness (LUFS / true peak), clipping, dead air > 0.5 s,
resolution/fps, and EDL sanity (gaps/overlaps between beats, graphics shorter than their beat,
and — if opencv is installed — graphics covering the speaker's face). Exit code 1 if anything FAILS.
"""
import argparse
import json
import re
from pathlib import Path

from vlib import load, probe, run

fails, warns = [], []


def chk(ok, msg, warn=False):
    (warns if warn else fails).append(msg) if not ok else None
    print(("PASS " if ok else ("WARN " if warn else "FAIL ")) + msg)


def faces_covered(video, edl, root):
    try:
        import cv2
    except ImportError:
        print("SKIP face-overlap check (pip install opencv-python-headless to enable)")
        return
    import subprocess, tempfile
    det = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    for b in edl["beats"]:
        if b["type"] != "overlay":
            continue
        t = (b["start"] + b["end"]) / 2
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "b.png"
            subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(root / edl["base"]), "-frames:v", "1",
                            str(base)], check=True)
            g = Path(d) / "g.png"
            dec = ["-c:v", "libvpx-vp9"] if str(b["graphic"]).endswith(".webm") else []
            subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t - b["start"]), *dec, "-i", str(root / b["graphic"]),
                            "-frames:v", "1", "-pix_fmt", "rgba", str(g)], check=True)
            img, gr = cv2.imread(str(base)), cv2.imread(str(g), cv2.IMREAD_UNCHANGED)
            if img is None or gr is None or gr.shape[2] < 4:
                continue
            for (x, y, w, h) in det.detectMultiScale(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), 1.1, 5, minSize=(80, 80)):
                cover = (gr[y:y + h, x:x + w, 3] > 128).mean()
                chk(cover < 0.15, f"{b['id']}: graphic covers {cover:.0%} of the face at {t:.1f}s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--edl")
    ap.add_argument("--min", type=float, default=20)
    ap.add_argument("--max", type=float, default=35)
    ap.add_argument("--lufs", type=float, default=-14)
    a = ap.parse_args()
    info = probe(a.video)
    d = info["duration"]
    chk(a.min <= d <= a.max, f"duration {d:.1f}s (playbook window {a.min:.0f}-{a.max:.0f}s)", warn=True)
    chk((info.get("width"), info.get("height")) in [(1080, 1920), (1920, 1080), (1080, 1080), (1080, 1350)],
        f"resolution {info.get('width')}x{info.get('height')} @ {info.get('fps')}fps", warn=True)
    if info["has_audio"]:
        r = run(["ffmpeg", "-i", a.video, "-af", f"loudnorm=I={a.lufs}:TP=-1.5:print_format=json", "-f", "null", "-"])
        m = json.loads(r.stderr[r.stderr.rindex("{"):r.stderr.rindex("}") + 1])
        lufs, tp = float(m["input_i"]), float(m["input_tp"])
        chk(abs(lufs - a.lufs) <= 1.5, f"loudness {lufs:.1f} LUFS (target {a.lufs})")
        chk(tp <= -1.0, f"true peak {tp:.1f} dBTP (max -1.0)")
        r = run(["ffmpeg", "-i", a.video, "-af", "silencedetect=n=-40dB:d=0.5", "-f", "null", "-"])
        gaps = re.findall(r"silence_end: ([\d.]+) \| silence_duration: ([\d.]+)", r.stderr)
        chk(not gaps, "dead air > 0.5s: " + (", ".join(f"{float(e) - float(g):.1f}s ({float(g):.1f}s)"
                                                       for e, g in gaps) or "none"), warn=True)
    else:
        chk(False, "no audio track")
    if a.edl:
        root = Path(a.edl).resolve().parent
        edl = load(a.edl)
        beats = sorted(edl["beats"], key=lambda b: b["start"])
        for x, y in zip(beats, beats[1:]):
            chk(abs(y["start"] - x["end"]) < 0.05, f"beats {x['id']}->{y['id']} join at {x['end']:.2f}/{y['start']:.2f}s",
                warn=True)
        chk(beats[-1]["end"] >= d - 0.2, f"beats cover the video ({beats[-1]['end']:.1f}s of {d:.1f}s)", warn=True)
        for b in beats:
            media = b.get("graphic") or b.get("clip")
            if media and (root / media).exists() and b["type"] != "broll":
                gd = probe(root / media)["duration"]
                chk(gd >= b["end"] - b["start"] - 0.05, f"{b['id']}: graphic {gd:.1f}s vs beat {b['end'] - b['start']:.1f}s",
                    warn=True)
        faces_covered(a.video, edl, root)
    print(f"\n{len(fails)} FAIL, {len(warns)} WARN")
    raise SystemExit(1 if fails else 0)


if __name__ == "__main__":
    main()
