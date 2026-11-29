---
name: video-motion
description: Job 4 of a BinaApp video edit. Storyboard every graphic as a still over the real footage, then build animated graphics (HTML rendered to transparent video), one first for approval and the rest in parallel with sub-agents. Use after the beat map and look are approved, or to build/animate video graphics.
---

# Job 4: the motion

1. **Storyboard first.** `python scripts/video/storyboard.py <proj>/edl.json --out <proj>/check/storyboard.png`.
   Look at it: graphic over the face? text in the red safe zones (top 150 / right 140 / bottom 420 px) or clipped?
   numbers matching the `say` line? Fix the data or `pos` and re-run. Show it. **Stop for approval.**
2. **Motion references.** If Yassir shares reference clips (or they are in `design-system/references/`), pull frames
   (`frames.py <clip> sheet --every 0.1`) and describe the timing you see: easing, distance, duration, stagger.
   Map it onto the motion tokens. Default is subtle: rise + fade 380 ms, exit 240 ms.
3. **One graphic first.** Pick the most complex beat. Adapt a `graphics-library/` template (copy it into
   `<proj>/graphics/` if it needs changes) and render:
   `node scripts/video/render_graphic.js --html <html> --data '<json incl. dur>' --dur <beat length> --out <proj>/graphics/<id>.mov`
   Check it with `frames.py <file> sheet --every 0.1` (enter/exit, nothing popping). Show it. **Stop for approval.**
4. **The rest in parallel.** Spawn one sub-agent per remaining graphic beat (several in one message). Give each:
   the beat JSON, the approved first graphic's HTML as the reference, RULES.md §3–4, the render command and output path.
   Each one renders and reports back with a frame sheet of its graphic.
5. Put each `"graphic": "graphics/<id>.mov"` into `edl.json`, then `python scripts/video/compose.py <proj>/edl.json`.
   Render `.mov` (ProRes 4444) by default; `.webm` is smaller and also keeps the alpha.

HeyGen's **Hyperframes** (HTML-to-video) can be used instead of `render_graphic.js` if Yassir prefers it; the same
HTML templates work as the starting point. Check its current docs before use; don't assume its CLI flags.
