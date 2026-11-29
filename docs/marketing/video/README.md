# BinaApp video editing with Claude

A video edit is six separate jobs, each one reviewed before the next. Doing it in one prompt makes Claude
guess at everything at once and gives generic results. Start with: **"/binaapp-video — edit `<file>` for TikTok"**.

| # | Job | Skill | Scripts | You approve |
|---|---|---|---|---|
| 1 | The cut | `video-cut` | `transcribe.py`, `plan_cut.py`, `apply_cut.py`, `swap_line.py` | KEEP/DROP list |
| 2 | The beat map | `video-beatmap` | (writes `edl.json`) | beat table |
| 3 | Your look | `video-look` | `render_graphic.js --still` | 3 sample stills |
| 4 | The motion | `video-motion` | `storyboard.py`, `render_graphic.js`, `compose.py` | storyboard → first graphic → all |
| 5 | B-roll, effects, sound | `video-broll-sound` | `compose.py`, `audio_mix.py` | B-roll list + any AI cost |
| 6 | The check | `video-check` | `qc.py`, `frames.py` | final + headphone listen |

`binaapp-video` runs them in order and stops between each one.

- **Rules** (mechanical, grows with every piece of feedback): [`RULES.md`](RULES.md)
- **Look** (taste, from references): [`design-system/`](design-system/README.md): BinaApp indigo + volt, Geist
- **Reusable graphics**: [`graphics-library/`](graphics-library/README.md): hook, stat, list, lower third, callout, end card
- **Projects** (footage + renders, git-ignored): `video-projects/<slug>/`, made by `scripts/video/new_project.sh`

Setup once: `ffmpeg`, Node with Playwright (Chromium), `pip install -r scripts/video/requirements.txt`.
The first transcription downloads the Whisper model.

What stays with you: listening on headphones (Claude can't hear), the owner's permission to show a kedai,
and the final call on taste.
