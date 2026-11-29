#!/usr/bin/env python3
"""Jobs 4-5 helper: assemble the edit from an edit decision list (edl.json) — graphics, B-roll, captions.

  python scripts/video/compose.py project/edl.json            # -> project/composed.mp4
  python scripts/video/compose.py project/edl.json --only b07 # re-render just around one beat (fix pass)

edl.json (paths relative to the edl file):
{
  "base": "cut.mp4", "out": "composed.mp4",
  "captions": {"words": "cut_words.json", "enabled": true},
  "beats": [
    {"id": "b01", "start": 0.0, "end": 2.4, "type": "face", "say": "Kedai ni takde website..."},
    {"id": "b02", "start": 2.4, "end": 5.1, "type": "overlay",    "graphic": "graphics/b02.mov"},
    {"id": "b03", "start": 5.1, "end": 8.0, "type": "fullscreen", "graphic": "graphics/b03.mov", "captions": false},
    {"id": "b04", "start": 8.0, "end": 11.0, "type": "broll", "clip": "broll/scroll.mp4", "clip_in": 0.5}
  ]
}
Graphics are rendered full-frame and transparent by render_graphic.js, so they position themselves.
Audio is passed through untouched; audio_mix.py builds the final sound afterwards.
"""
import argparse
from pathlib import Path

from vlib import load, need, probe, run

# BinaApp tokens (docs/marketing/video/design-system/tokens.json) in ASS &HAABBGGRR form
WHITE, INK, VOLT = "&H00FFFFFF", "&H00150B0B", "&H003DFFC7"
TAG_WHITE, TAG_VOLT = "&HFFFFFF&", "&H3DFFC7&"  # inline override form


def ass_time(t):
    h, r = divmod(max(t, 0), 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def write_captions(words, beats, cfg, W, H, path):
    """Muted-viewer captions: 1-3 words at a time, the spoken word in volt green."""
    font, size = cfg.get("font", "Geist ExtraBold"), cfg.get("size", int(W * 0.085))
    y = int(H * cfg.get("y", 0.66))
    maxw, maxdur = cfg.get("max_words", 3), cfg.get("max_chunk", 1.3)
    off = [(b["start"], b["end"]) for b in beats if b.get("captions") is False]
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= maxw or w["end"] - cur[0]["start"] > maxdur or w["start"] - cur[-1]["end"] > 0.35
                    or cur[-1]["w"].endswith((".", "?", "!", ","))):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    ev = []
    for c in chunks:
        for k, w in enumerate(c):
            st = w["start"]
            en = c[k + 1]["start"] if k + 1 < len(c) else c[-1]["end"] + 0.05
            if any(a <= st < b for a, b in off):
                continue
            txt = " ".join((f"{{\\c{TAG_VOLT}}}{x['w'].upper()}{{\\c{TAG_WHITE}}}" if j == k else x["w"].upper()) for j, x in enumerate(c))
            ev.append(f"Dialogue: 0,{ass_time(st)},{ass_time(en)},Cap,,0,0,0,,{{\\pos({W // 2},{y})}}{txt}")
    path.write_text(
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: Cap,{font},{size},{WHITE},{WHITE},{INK},&H64000000,0,0,0,0,100,100,0,0,1,{max(size // 14, 4)},"
        f"0,5,60,60,0,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        + "\n".join(ev) + "\n")
    return len(ev)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("edl")
    ap.add_argument("--only", help="beat id: render a short preview around that beat only")
    ap.add_argument("--fonts", default=str(Path(__file__).resolve().parents[2] / "docs/marketing/video/design-system/fonts"))
    a = ap.parse_args()
    need("ffmpeg")
    root = Path(a.edl).resolve().parent
    edl = load(a.edl)
    base = root / edl["base"]
    info = probe(base)
    W, H = info["width"], info["height"]
    beats = edl["beats"]

    inputs, chain, last, n = ["-i", str(base)], [], "[0:v]", 1
    for b in beats:
        media = b.get("graphic") or b.get("clip")
        if b["type"] == "face" or not media:
            continue
        p = root / media
        if not p.exists():
            raise SystemExit(f"beat {b['id']}: missing {p}")
        s, e = b["start"], b["end"]
        if b["type"] == "broll":
            cin = b.get("clip_in", 0)
            inputs += ["-i", str(p)]
            chain.append(f"[{n}:v]trim={cin}:{cin + (e - s):.3f},setpts=PTS-STARTPTS+{s}/TB,"
                         f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={info['fps']}[m{n}]")
        else:
            # libvpx must decode .webm, ffmpeg's native vp9 decoder silently drops the alpha channel
            inputs += (["-c:v", "libvpx-vp9"] if p.suffix == ".webm" else []) + ["-i", str(p)]
            chain.append(f"[{n}:v]setpts=PTS-STARTPTS+{s}/TB,format=yuva420p[m{n}]")
        chain.append(f"{last}[m{n}]overlay=0:0:eof_action=pass:enable='between(t,{s},{e})'[o{n}]")
        last, n = f"[o{n}]", n + 1

    cap = edl.get("captions", {})
    if cap.get("enabled", True) and (root / cap.get("words", "cut_words.json")).exists():
        words = load(root / cap.get("words", "cut_words.json"))["words"]
        ass = root / "captions.ass"
        count = write_captions(words, beats, cap, W, H, ass)
        esc = str(ass).replace(":", r"\:")
        fdir = a.fonts.replace(":", r"\:")
        chain.append(f"{last}ass='{esc}':fontsdir='{fdir}'[cap]")
        last = "[cap]"
        print(f"captions: {count} events")
    if not chain:
        chain.append("[0:v]null[o0]")
        last = "[o0]"

    out = root / edl.get("out", "composed.mp4")
    trim = []
    if a.only:
        b = next(x for x in beats if x["id"] == a.only)
        out = root / f"preview_{a.only}.mp4"
        trim = ["-ss", str(max(b["start"] - 1, 0)), "-to", str(b["end"] + 1)]
    fc = root / "compose.filter.txt"
    fc.write_text(";\n".join(chain))
    run(["ffmpeg", "-y", *inputs, "-filter_complex_script", str(fc), "-map", last, "-map", "0:a?", *trim,
         "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy",
         "-movflags", "+faststart", str(out)])
    print(f"wrote {out} ({n - 1} graphics/B-roll layers)")


if __name__ == "__main__":
    main()
