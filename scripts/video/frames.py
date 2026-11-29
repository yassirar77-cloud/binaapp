#!/usr/bin/env python3
"""Jobs 4 + 6 helper: pull REAL frames out of a video so Claude can look at them (never judge blind).

  python scripts/video/frames.py final.mp4 sheet  --every 1.0          --out check/sheet.png
  python scripts/video/frames.py final.mp4 beats  --edl edl.json       --out check/motion.png   # motion pass
  python scripts/video/frames.py final.mp4 cuts   --plan cutplan.json  --out check/cuts.png     # speaker pass
  python scripts/video/frames.py final.mp4 at     --times 3.2,3.3,7.9  --out check/at.png

Each mode writes a labelled contact sheet (timestamp under every frame) plus the single frames.
beats : 3 frames per graphic/B-roll beat (entry +0.10s, middle, exit -0.10s) to catch clipping,
        pops, text off-screen, a graphic covering the face.
cuts  : the frame before and after every join in the cut, to catch blinks, jump-cut head pops and
        mouths frozen mid-word.
Overlays a TikTok/Reels safe-zone guide (--no-guides to hide it).
"""
import argparse
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from vlib import load, probe, ts


def grab(video, t, dst, width):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1",
                    "-vf", f"scale={width}:-2", str(dst)], check=True)
    return Image.open(dst).convert("RGB")


def guides(img, W, H):
    """Vertical-video UI zones: top bar, right action rail, bottom caption/CTA area."""
    d = ImageDraw.Draw(img, "RGBA")
    sx, sy = img.width / W, img.height / H
    if H > W:
        d.rectangle([0, 0, img.width, 150 * sy], fill=(255, 0, 80, 40))
        d.rectangle([img.width - 140 * sx, 0, img.width, img.height], fill=(255, 0, 80, 40))
        d.rectangle([0, img.height - 420 * sy, img.width, img.height], fill=(255, 0, 80, 40))
    m = 0.05
    d.rectangle([img.width * m, img.height * m, img.width * (1 - m), img.height * (1 - m)], outline=(255, 255, 0, 120))


def sheet(video, times, labels, out, cols, width, show_guides):
    info = probe(video)
    out = Path(out)
    fdir = out.with_suffix("")
    fdir.mkdir(parents=True, exist_ok=True)
    tiles = []
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
    for k, (t, lab) in enumerate(zip(times, labels)):
        t = min(max(t, 0), info["duration"] - 0.04)
        im = grab(video, t, fdir / f"{k:03d}_{t:07.3f}.png", width)
        if show_guides:
            guides(im, info["width"], info["height"])
        tile = Image.new("RGB", (im.width, im.height + 28), (11, 11, 21))
        tile.paste(im, (0, 0))
        ImageDraw.Draw(tile).text((6, im.height + 4), f"{ts(t)} {lab}"[:40], fill=(199, 255, 61), font=font)
        tiles.append(tile)
    cols = min(cols, len(tiles))
    rows = -(-len(tiles) // cols)
    tw, th = tiles[0].size
    canvas = Image.new("RGB", (cols * tw + (cols + 1) * 6, rows * th + (rows + 1) * 6), (40, 40, 52))
    for k, tile in enumerate(tiles):
        canvas.paste(tile, (6 + (k % cols) * (tw + 6), 6 + (k // cols) * (th + 6)))
    canvas.save(out)
    print(f"{len(tiles)} frames -> {out} (singles in {fdir}/)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("mode", choices=["sheet", "beats", "cuts", "at"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--every", type=float, default=1.0)
    ap.add_argument("--edl")
    ap.add_argument("--plan")
    ap.add_argument("--times")
    ap.add_argument("--cols", type=int, default=6)
    ap.add_argument("--width", type=int, default=270)
    ap.add_argument("--no-guides", action="store_true")
    a = ap.parse_args()
    dur = probe(a.video)["duration"]
    times, labels = [], []
    if a.mode == "sheet":
        t = 0.0
        while t < dur:
            times.append(t); labels.append("")
            t += a.every
    elif a.mode == "beats":
        for b in load(a.edl)["beats"]:
            if b["type"] == "face":
                continue
            for t, tag in ((b["start"] + 0.10, "in"), ((b["start"] + b["end"]) / 2, "mid"), (b["end"] - 0.10, "out")):
                times.append(t); labels.append(f"{b['id']} {b['type']} {tag}")
    elif a.mode == "cuts":
        acc = 0.0
        keep = [s for s in load(a.plan)["segments"] if s["keep"]]
        for k, s in enumerate(keep[:-1]):
            acc += s["end"] - s["start"]
            times += [acc - 0.04, acc + 0.04]; labels += [f"cut{k + 1} before", f"cut{k + 1} after"]
        a.cols = max(a.cols - a.cols % 2, 2)
    else:
        times = [float(x) for x in a.times.split(",")]
        labels = [""] * len(times)
    if not times:
        raise SystemExit("no frames to grab for this mode")
    sheet(a.video, times, labels, a.out, a.cols, a.width, not a.no_guides)


if __name__ == "__main__":
    main()
