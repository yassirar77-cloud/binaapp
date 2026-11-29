---
name: video-beatmap
description: Job 2 of a BinaApp video edit. Map every segment ("beat") of the cut video as face-only, small overlay, or full-screen, and decide where graphics go before any are built. Use after the cut is approved, or when asked to plan graphics for a video.
---

# Job 2: the beat map

Input: `<proj>/cut_words.json` (+ `transcript` of the cut). Output: `<proj>/edl.json` + a table for approval.

1. Split the cut into beats at sentence/idea boundaries, using the word timings. Beats must tile the video:
   each `start` = previous `end`, the last one ends at the video's duration.
2. Give each beat a type, **defaulting to `face`**. Promote it only when the line contains:
   - a **number** (price, minutes, count) → `overlay` with `stat-card`
   - a **list** → `overlay` with `list-card`
   - **something visual** (the website, the menu, the food, WhatsApp order) → `broll` (screen recording) or `fullscreen`
   - the hook (first ~2 s) → `fullscreen` `hook-title`; the last 2–3 s → `fullscreen` `endcard` (always)
3. Check every number: what is shown must match what is said, word for word. Flag any mismatch.
4. Keep it calm: about one graphic per 4 s at most; if two graphic beats touch, make one of them `face`.
5. Write `edl.json` beats as `{"id","start","end","type","say","template","data"}` (B-roll: `"clip"`, `"clip_in"`).
   Set `"captions": false` on fullscreen beats that carry their own text.
6. Show a table: id · time · type · what is said · what appears. **Stop for approval.**
