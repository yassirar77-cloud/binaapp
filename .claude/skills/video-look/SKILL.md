---
name: video-look
description: Job 3 of a BinaApp video edit. Turn 2-4 reference screenshots into the reusable video design system (accent colour, two fonts, spacing) and test it on three sample stills before any real graphic is built. Use when the video look needs defining or changing, or new style references are shared.
---

# Job 3: your look (design system)

Current system: `docs/marketing/video/design-system/` (tokens.json, tokens.css, README). It is derived from the
BinaApp product (`frontend/tailwind.config.js`), so the default is to keep it.

1. Look at the references Yassir shares, or the files in `design-system/references/`. Say in a few lines what
   they have in common: colour use, type weight and size contrast, density, corner radius, shadow.
2. Propose the change as a token diff: one accent, two fonts (Google Fonts or vendored in `fonts/`), spacing, radius.
   Keep BinaApp indigo/volt unless Yassir asks to move away from the product brand.
3. Test before building: render 3 sample stills over a real frame of the cut —
   a hook-title, a stat-card and a list-card — with
   `node scripts/video/render_graphic.js --html <template> --data '<json>' --still 1.2 --out <proj>/stills/look_N.png`
   and composite them on a frame (`frames.py ... at`), or run `storyboard.py` on a 3-beat test edl.
4. Look at the stills yourself first (contrast, clipping, does it match the references). Then show them. **Stop for approval.**
5. On approval, update `tokens.json` AND `tokens.css` together, and the README summary. Templates pick it up automatically.
