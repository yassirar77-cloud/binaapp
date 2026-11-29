---
name: video-cut
description: Job 1 of a BinaApp video edit. Transcribe raw footage word-by-word with Whisper and cut out pauses over 0.5 s, fillers and retakes (keeping the last clean take) with ffmpeg into a new file; also swaps a single re-recorded line. Use for "cut the video", "remove the mistakes/pauses", "replace this line".
---

# Job 1: the cut

You cannot hear. Every decision comes from the word-level transcript.

1. `python scripts/video/transcribe.py <proj>/raw.mp4 --out <proj>/words.json --model small`
   (Manglish/mixed: leave `--lang` off; pure Malay: `--lang ms`; poor accuracy: `--model medium`.)
2. `python scripts/video/plan_cut.py <proj>/words.json --out <proj>/cutplan.json` → read `cutplan.txt`.
3. Review it yourself before showing it: a DROP marked "retake" must really be the same sentence said again,
   and the kept take must be complete. Flip `keep` in `cutplan.json` where the heuristic is wrong. Lines marked
   CHECK go to Yassir by ear. Look at `transcript.txt` for a mid-sentence restart the heuristic missed.
4. `python scripts/video/apply_cut.py <proj>/cutplan.json --out <proj>/cut.mp4 --av-offset <RULES.md value>`
   → also writes `cut_words.json` (renumbered words on the new timeline).
5. Speaker check of the joins: `python scripts/video/frames.py <proj>/cut.mp4 cuts --plan <proj>/cutplan.json --out <proj>/check/cuts.png`,
   then look at the image. Report blinks or a head jump at a join.
6. Show: raw vs new duration, the KEEP/DROP list, anything flagged. **Stop for approval.**

Fixing one line: Yassir re-records only that line → `python scripts/video/swap_line.py <proj>/cut.mp4 --words wA-wB
--new <proj>/retakes/line.mp4 --out <proj>/cut_v2.mp4`, then re-run transcribe on the result and continue from it.

A/V drift (lips late): measure once with a clap, then put the offset in RULES.md so every cut uses it.
