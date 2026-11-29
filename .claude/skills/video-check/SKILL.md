---
name: video-check
description: Job 6 of a BinaApp video edit. Inspect real frames of the rendered video in two separate passes (motion/graphics, then speaker/lips/takes), run measurable QC, fix only the offending moments, and turn every piece of feedback into a permanent rule. Use when checking, reviewing or QA-ing a rendered video.
---

# Job 6: the check

Never say the video looks good without looking at frames from the **rendered file**.

1. **Numbers:** `python scripts/video/qc.py <proj>/final.mp4 --edl <proj>/edl.json`
   (duration window, -14 LUFS, true peak, dead air, beat joins, graphic lengths, face cover if opencv is installed).
2. **Pass A — motion:** `python scripts/video/frames.py <proj>/final.mp4 beats --edl <proj>/edl.json --out <proj>/check/motion.png`.
   Look at every tile: graphic entered/left cleanly, no text clipped or in the red safe zones, face not covered,
   numbers match what is said, captions not colliding with graphics, end card present.
3. **Pass B — speaker:** `python scripts/video/frames.py <proj>/final.mp4 cuts --plan <proj>/cutplan.json --out <proj>/check/cuts.png`
   plus `frames.py ... sheet --every 1`. Look for: eyes shut at a join, head jumps, mouth frozen mid-word,
   a take that should have been dropped, lips visibly off the words (A/V offset).
4. List problems as `time · beat · what · fix`. Fix **only those moments**: change the beat or graphic, re-render it,
   `compose.py <edl> --only <id>` to preview, then full compose + `audio_mix.py`, then re-check just those times
   with `frames.py ... at --times ...`.
5. Report: passes, what was fixed, what still needs Yassir's ears (audio pops, music level, pronunciation).
6. **Every piece of feedback becomes a rule**: add it to `docs/marketing/video/RULES.md` (the right section +
   a feedback-log line with date and project). Approved new graphics → `graphics-library/` with a README row.
