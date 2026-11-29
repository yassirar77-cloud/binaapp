---
name: binaapp-video
description: Edit a BinaApp marketing video from raw footage to a finished vertical video, one job at a time (cut, beat map, look, motion, B-roll & sound, check), pausing for Yassir's approval between jobs. Use when asked to edit, make, or finish a BinaApp video, TikTok, Reel or promo from recorded footage.
---

# BinaApp video: the orchestrator

Never edit a video in one go. Run the six jobs in order. **Stop after each job, show the result, and wait
for approval** before starting the next. Each job has its own skill; follow it.

0. **Setup.** Read `docs/marketing/video/RULES.md` (always, every job) and `docs/marketing/PLAYBOOK.md` §3.
   Make the project: `scripts/video/new_project.sh <slug> <raw file>` → `video-projects/<slug>/`.
   Check tools once: `ffmpeg`, `node -e "require('playwright')"`, `pip install -r scripts/video/requirements.txt`.
   Ask (one message, only what is unknown): platform + length, the one message of the video, which kedai and whether
   the owner agreed to be shown, music/SFX files available, Auphonic file or not.
1. **The cut** → `video-cut` skill. Approval: the cut plan list (KEEP/DROP) and the new duration.
2. **The beat map** → `video-beatmap`. Approval: the beat table.
3. **The look** → `video-look`. Skip if `tokens.json` already fits and Yassir has no new references; say you skipped it.
   Approval: 3 sample stills.
4. **The motion** → `video-motion`. Approval: storyboard sheet, then the first graphic, then all.
5. **B-roll, effects & sound** → `video-broll-sound`. Approval: B-roll list (and any AI clip cost) before fetching/generating.
6. **The check** → `video-check`. Two passes on the real frames, fix only the offending moments.

Track progress in `video-projects/<slug>/project.json` → `status`. At the end, hand over:
`final.mp4`, its duration, the QC summary, the caption for the post, and the tracked link
`https://binaapp.my/?utm_source=tiktok&utm_campaign=<slug>`. Remind Yassir to listen once on headphones.

**Feedback = a rule.** Whenever Yassir corrects something at any step, fix it AND add the rule to
`docs/marketing/video/RULES.md` (section + feedback log line) in the same turn. Graphics he approves go into
`docs/marketing/video/graphics-library/`. Repetitive deterministic work belongs in `scripts/video/`, not in prompts.
