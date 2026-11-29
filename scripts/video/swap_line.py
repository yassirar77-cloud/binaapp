#!/usr/bin/env python3
"""Job 1 helper: swap ONE line in a cut for a re-recorded take, without re-shooting the video.

  python scripts/video/swap_line.py project/cut.mp4 --words w40-w52 --new retake.mp4 --out project/cut_v2.mp4
  python scripts/video/swap_line.py project/cut.mp4 --start 12.30 --end 15.85 --new retake.mp4 --out ...

The new clip's leading/trailing silence is trimmed automatically (silencedetect), it is scaled to the
cut's size and frame rate, and spliced in place. Re-run transcribe.py on the result afterwards.
"""
import argparse
import re
from pathlib import Path

from vlib import load, need, probe, run


def speech_bounds(path, dur, noise="-35dB", gap=0.3):
    r = run(["ffmpeg", "-i", path, "-af", f"silencedetect=n={noise}:d={gap}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    lo, hi = 0.0, dur
    if starts and starts[0] < 0.05 and ends:
        lo = max(ends[0] - 0.12, 0)
    if starts and starts[-1] > lo and (len(ends) < len(starts) or ends[-1] >= dur - 0.05):
        hi = min(starts[-1] + 0.12, dur)
    return lo, hi


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cut")
    ap.add_argument("--new", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--words", help="wA-wB range from cut_words.json")
    ap.add_argument("--start", type=float)
    ap.add_argument("--end", type=float)
    a = ap.parse_args()
    need("ffmpeg")

    if a.words:
        i, j = (int(x) for x in re.findall(r"\d+", a.words))
        ws = {w["i"]: w for w in load(Path(a.cut).with_name("cut_words.json"))["words"]}
        a.start, a.end = ws[i]["start"] - 0.08, ws[j]["end"] + 0.08
    if a.start is None or a.end is None:
        raise SystemExit("give --words or --start/--end")
    base, new = probe(a.cut), probe(a.new)
    lo, hi = speech_bounds(a.new, new["duration"])
    W, H, R = base["width"], base["height"], base["fps"]
    norm = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={R},setsar=1"
    fc = (
        f"[0:v]trim=0:{a.start:.3f},setpts=PTS-STARTPTS,{norm}[v0];"
        f"[0:a]atrim=0:{a.start:.3f},asetpts=PTS-STARTPTS[a0];"
        f"[1:v]trim={lo:.3f}:{hi:.3f},setpts=PTS-STARTPTS,{norm}[v1];"
        f"[1:a]atrim={lo:.3f}:{hi:.3f},asetpts=PTS-STARTPTS,aresample=48000,afade=t=in:d=0.012[a1];"
        f"[0:v]trim=start={a.end:.3f},setpts=PTS-STARTPTS,{norm}[v2];"
        f"[0:a]atrim=start={a.end:.3f},asetpts=PTS-STARTPTS,aresample=48000[a2];"
        "[a0]aresample=48000[a0r];[v0][a0r][v1][a1][v2][a2]concat=n=3:v=1:a=1[v][a]"
    )
    run(["ffmpeg", "-y", "-i", a.cut, "-i", a.new, "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", a.out])
    print(f"swapped {a.start:.2f}-{a.end:.2f}s for {hi - lo:.2f}s of {a.new} -> {a.out}. Re-run transcribe.py on it.")


if __name__ == "__main__":
    main()
