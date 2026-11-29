#!/usr/bin/env python3
"""Job 5 helper: final sound — cleaned voice, ducked music, subtle SFX, platform loudness.

  python scripts/video/audio_mix.py project/composed.mp4 --out project/final.mp4 \
      --music assets/music/lofi.mp3 --music-db -24 --sfx project/sfx.json
  python scripts/video/audio_mix.py ... --voice project/voice_auphonic.wav   # use an Auphonic-cleaned voice

Voice: if --voice is given (e.g. the file Auphonic returns) it is used as-is; otherwise a free ffmpeg
cleanup runs: 80 Hz high-pass, FFT denoise, gentle compression.
Music: looped to length, sits at --music-db, and ducks under the voice (sidechain), fades out at the end.
sfx.json: [{"file": "assets/sfx/whoosh.wav", "at": 2.4, "db": -14}, ...]  (paths relative to the json)
Loudness: -14 LUFS integrated, -1.5 dBTP (TikTok / Reels / YouTube).
"""
import argparse
from pathlib import Path

from vlib import load, need, probe, run


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", required=True)
    ap.add_argument("--voice", help="cleaned voice track (Auphonic output); default = video's own audio")
    ap.add_argument("--no-clean", action="store_true", help="skip the ffmpeg voice cleanup")
    ap.add_argument("--music")
    ap.add_argument("--music-db", type=float, default=-24)
    ap.add_argument("--sfx")
    ap.add_argument("--lufs", type=float, default=-14)
    a = ap.parse_args()
    need("ffmpeg")
    dur = probe(a.video)["duration"]

    inputs = ["-i", a.video]
    vidx = 0
    if a.voice:
        inputs += ["-i", a.voice]
        vidx = 1
    clean = "" if (a.voice or a.no_clean) else ("highpass=f=80,afftdn=nf=-25,"
                                                "acompressor=threshold=-20dB:ratio=3:attack=5:release=80:makeup=2,")
    fc = [f"[{vidx}:a]aresample=48000,{clean}apad,atrim=0:{dur:.3f}[voice]"]
    mix = ["[vmain]"]
    if a.music:
        inputs += ["-stream_loop", "-1", "-i", a.music]
        m = sum(1 for x in inputs if x == "-i") - 1
        fc[0] = fc[0].replace("[voice]", "[voice];[voice]asplit=2[vmain][vsc]")
        fc.append(f"[{m}:a]aresample=48000,atrim=0:{dur:.3f},volume={a.music_db}dB,"
                  f"afade=t=in:d=0.8,afade=t=out:st={max(dur - 1.5, 0):.3f}:d=1.5[mus]")
        fc.append("[mus][vsc]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=350[duck]")
        mix.append("[duck]")
    else:
        fc[0] = fc[0].replace("[voice]", "[vmain]")
    if a.sfx:
        base = Path(a.sfx).resolve().parent
        for k, s in enumerate(load(a.sfx)):
            inputs += ["-i", str(base / s["file"])]
            idx = sum(1 for x in inputs if x == "-i") - 1
            ms = int(s["at"] * 1000)
            fc.append(f"[{idx}:a]aresample=48000,volume={s.get('db', -14)}dB,adelay={ms}|{ms}[sfx{k}]")
            mix.append(f"[sfx{k}]")
    fc.append("".join(mix) + f"amix=inputs={len(mix)}:normalize=0:duration=first,"
              f"loudnorm=I={a.lufs}:TP=-1.5:LRA=11,aresample=48000[aout]")
    run(["ffmpeg", "-y", *inputs, "-filter_complex", ";".join(fc), "-map", "0:v", "-map", "[aout]",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{dur:.3f}", "-movflags", "+faststart", a.out])
    print(f"wrote {a.out} ({len(mix) - 1} extra layers, target {a.lufs} LUFS)")


if __name__ == "__main__":
    main()
