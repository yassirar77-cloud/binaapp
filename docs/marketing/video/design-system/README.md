# BinaApp video design system

Source of truth: `tokens.json` (taken from `frontend/tailwind.config.js` so videos match the product).
`tokens.css` is the same values for the HTML graphics; `graphic.js` feeds DATA into templates.
Fonts (Geist, Geist Mono; OFL) are vendored in `fonts/` so renders and captions work offline.

- **Surfaces:** brand indigo `#4F3DFF` cards, ink `#0B0B15` for full-screen dark moments.
- **Accent:** volt `#C7FF3D` and only volt: numbers, the active caption word, one highlight per frame.
- **Type:** Geist ExtraBold for headlines and captions, Geist SemiBold for body text, Geist Mono for RM amounts and URLs.
- **Space:** 12 px unit, 48 px card padding, 36 px radius, 64 px side margin. Safe zones in `tokens.json`.
- **Motion:** rise + fade 380 ms `cubic-bezier(.2,.8,.2,1)`, exit 240 ms, 90 ms stagger.

To change the look: put references in `references/`, run the `video-look` skill, approve the 3
sample stills, then it updates `tokens.json` + `tokens.css` together.
