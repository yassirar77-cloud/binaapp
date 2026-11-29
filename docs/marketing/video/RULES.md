# BinaApp video rules — the living rulebook

Every video skill reads this file first. **When Yassir gives feedback on an edit, the rule goes here
the same turn** (with the date and video), so the same note never has to be given twice.
Mechanical jobs follow these rules. Taste (look, motion feel) is taught by the references in
`design-system/references/` and the approved graphics in `graphics-library/`, not by more rules.

## Format (from docs/marketing/PLAYBOOK.md)
- Vertical 1080×1920, 30 fps. 20–35 s for TikTok/Reels/Facebook Reels; longer only for YouTube/landing page.
- Most people watch muted: captions on every spoken line, except over full-screen graphics that carry their own text.
- First 2 seconds decide everything: open on the finished website or the food, plus the hook as big text.
- Every video ends on the end card: **"Nak website kedai anda? Link di bio."** (`graphics-library/endcard.html`).
- Screen recordings are of a phone, not a laptop. Owners use phones.
- Never name or show a real kedai without the owner's permission. Otherwise build for a made-up kedai and say so.
- Bio/description links use the tracked UTM links in the playbook, `utm_campaign` = the project slug.

## 1. The cut
- Remove pauses longer than 0.5 s, keeping 0.12 s of air each side of speech.
- Drop fillers (um, uh, erm, emm, ah).
- Retakes: keep the LAST clean take, drop earlier ones. Flagged phrases (low confidence, repeated words) get a human listen.
- Never overwrite the raw file; every cut is a new file.
- A/V offset for the current camera setup: **0.00 s** (measure with a clap and update this line).
- One bad line → `swap_line.py` with a re-recorded take, not a re-shoot.

## 2. The beat map
- Every beat is one of: `face` (talking head only), `overlay` (small graphic, face stays visible), `fullscreen` (graphic or B-roll covers the face).
- A graphic only appears when the line has a **number, a list, or something visual** (the website, the food, the phone). Default to `face`.
- Any number on screen must match the number said, word for word (RM 5 said = "RM 5" shown).
- At most one graphic per ~4 s of a 30 s video. Fewer graphics read calmer and more premium.
- The beat map is approved by Yassir before any graphic is built.

## 3. The look
- Tokens: `design-system/tokens.json`. Indigo `#4F3DFF` surfaces, volt `#C7FF3D` as the single accent, ink `#0B0B15`, Geist 800/600 + Geist Mono for RM amounts and URLs.
- One accent highlight per frame.
- New styles are tried on 3 sample stills before real graphics are built.

## 4. The motion
- Storyboard stills over the real footage are approved before any motion is rendered.
- Nothing inside the safe zones: top 150 px, right 140 px, bottom 420 px (TikTok UI). Overlays never cover the face.
- Motion is subtle: rise + fade in 380 ms, fade out 240 ms, 90 ms stagger, no bounce, no spin.
- Build ONE graphic first and get it approved; then build the rest in parallel.

## 5. B-roll, effects & sound
- B-roll priority: (1) phone screen recordings of BinaApp, (2) free stock (Pexels/Pixabay; note the licence), (3) AI clips only after showing the prompt and the cost, one test clip first.
- Website recordings get a zoom on the thing being talked about plus a `callout` label.
- Voice: Auphonic if available, otherwise the ffmpeg cleanup in `audio_mix.py`. Final loudness -14 LUFS, true peak ≤ -1 dBTP.
- Music sits around -24 dB and ducks under the voice. SFX subtle (-14 dB or quieter), only on graphic entrances.

## 6. The check
- Never say a video looks good without looking at frames from the actual rendered file.
- Two passes: motion (graphics, clipping, safe zones, face cover) and speaker (cut joins, blinks, mouths mid-word, A/V sync).
- Fix only the offending moments (`compose.py --only <beat>`), then re-check those moments.
- Yassir still listens once on headphones before posting; Claude cannot hear.

## Feedback log
<!-- newest first: YYYY-MM-DD · project · what was wrong → the rule added/changed above -->
