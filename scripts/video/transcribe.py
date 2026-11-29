#!/usr/bin/env python3
"""Job 1 helper: word-level transcript with Whisper (faster-whisper).

Claude cannot hear audio, so every editing decision starts from this file.

  python scripts/video/transcribe.py raw.mp4 --out project/words.json [--model small] [--lang ms]

Writes:
  words.json      [{"i":0,"w":"Salam","start":0.42,"end":0.71,"p":0.98}, ...]
  transcript.txt  one line per sentence, with timestamps and word index ranges,
                  which is what you read when deciding cuts.
"""
import argparse
from pathlib import Path

from vlib import save, ts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("media")
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="small", help="tiny|base|small|medium|large-v3 (bigger = better Malay)")
    ap.add_argument("--lang", default=None, help="ms, en, or omit to auto-detect (Manglish: omit)")
    a = ap.parse_args()

    from faster_whisper import WhisperModel  # pip install faster-whisper

    # decode with ffmpeg ourselves: newer PyAV releases break faster-whisper's built-in loader
    import subprocess
    import numpy as np
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", a.media, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    audio = np.frombuffer(pcm, dtype=np.float32)

    model = WhisperModel(a.model, device="auto", compute_type="int8")
    segments, info = model.transcribe(
        audio, language=a.lang, word_timestamps=True, vad_filter=False,
        condition_on_previous_text=False,  # keeps retakes as separate text instead of "cleaning" them
    )
    words, lines = [], []
    for seg in segments:
        first = len(words)
        for w in seg.words or []:
            words.append({"i": len(words), "w": w.word.strip(), "start": round(w.start, 3),
                          "end": round(w.end, 3), "p": round(w.probability, 2)})
        if len(words) > first:
            lines.append(f"[{ts(words[first]['start'])} - {ts(words[-1]['end'])}] "
                         f"(w{first}-w{len(words) - 1}) {seg.text.strip()}")
    save(a.out, {"language": info.language, "source": str(Path(a.media).resolve()), "words": words})
    txt = Path(a.out).with_name("transcript.txt")
    txt.write_text("\n".join(lines) + "\n")
    low = [w for w in words if w["p"] < 0.5]
    print(f"{len(words)} words, language={info.language}. Wrote {a.out} and {txt}")
    if low:
        print(f"{len(low)} low-confidence words (check these by ear): "
              + ", ".join(f"{w['w']}@{ts(w['start'])}" for w in low[:15]))


if __name__ == "__main__":
    main()
