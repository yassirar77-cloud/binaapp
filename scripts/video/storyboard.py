#!/usr/bin/env python3
"""Job 4 helper: still storyboard — every planned graphic as a still over the REAL footage, before any
motion is rendered. Approve this first; it is where faces get covered and text clips at the edges.

  python scripts/video/storyboard.py project/edl.json --out project/check/storyboard.png

Each graphic/fullscreen beat in edl.json needs "template" (a graphics-library file) and "data";
B-roll beats show the clip's first frame. Safe-zone guides are drawn on top.
"""
import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from frames import grab, guides
from vlib import load, probe, ts

HERE = Path(__file__).resolve().parent
LIB = HERE.parents[1] / "docs/marketing/video/graphics-library"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("edl")
    ap.add_argument("--out", required=True)
    ap.add_argument("--width", type=int, default=300)
    ap.add_argument("--cols", type=int, default=5)
    a = ap.parse_args()
    root = Path(a.edl).resolve().parent
    edl = load(a.edl)
    base = str(root / edl["base"])
    info = probe(base)
    W, H = info["width"], info["height"]
    work = Path(a.out).with_suffix("")
    work.mkdir(parents=True, exist_ok=True)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 16)
    except OSError:
        font = ImageFont.load_default()
    tiles = []
    for b in edl["beats"]:
        mid = (b["start"] + b["end"]) / 2
        frame = grab(base, mid, work / f"{b['id']}_base.png", W).convert("RGBA")
        if b["type"] == "broll" and b.get("clip"):
            frame = grab(str(root / b["clip"]), b.get("clip_in", 0), work / f"{b['id']}_broll.png", W).convert("RGBA")
            frame = frame.resize((W, int(frame.height * W / frame.width))).crop((0, 0, W, H))
        elif b.get("template"):
            tpl = b["template"] if Path(b["template"]).is_absolute() else str(LIB / b["template"])
            data = {**b.get("data", {}), "dur": round(b["end"] - b["start"], 2)}
            still = work / f"{b['id']}_g.png"
            subprocess.run(["node", str(HERE / "render_graphic.js"), "--html", tpl, "--data", json.dumps(data),
                            "--w", str(W), "--h", str(H), "--still", str(min(1.0, (b["end"] - b["start"]) * 0.6)),
                            "--out", str(still)], check=True, capture_output=True)
            g = Image.open(still).convert("RGBA")
            frame.alpha_composite(g)
        im = frame.convert("RGB").resize((a.width, int(H * a.width / W)))
        guides(im, W, H)
        tile = Image.new("RGB", (im.width, im.height + 46), (11, 11, 21))
        tile.paste(im, (0, 0))
        d = ImageDraw.Draw(tile)
        d.text((6, im.height + 4), f"{b['id']} {b['type']} {ts(b['start'])}", fill=(199, 255, 61), font=font)
        d.text((6, im.height + 24), (b.get("say") or "")[:34], fill=(220, 220, 230), font=font)
        tiles.append(tile)
    cols = min(a.cols, len(tiles))
    rows = -(-len(tiles) // cols)
    tw, th = tiles[0].size
    sheet = Image.new("RGB", (cols * tw + (cols + 1) * 6, rows * th + (rows + 1) * 6), (40, 40, 52))
    for k, t in enumerate(tiles):
        sheet.paste(t, (6 + (k % cols) * (tw + 6), 6 + (k // cols) * (th + 6)))
    sheet.save(a.out)
    print(f"{len(tiles)} beats -> {a.out}")


if __name__ == "__main__":
    main()
