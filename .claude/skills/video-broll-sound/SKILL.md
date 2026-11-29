---
name: video-broll-sound
description: Job 5 of a BinaApp video edit. Fill visual gaps with phone screen recordings, free stock or (after a cost check) AI clips; add effects described by feel; clean the voice (Auphonic or ffmpeg), add ducked music and subtle sound effects, and hit -14 LUFS. Use for B-roll, music, sound effects, or audio cleanup on a video.
---

# Job 5: B-roll, effects & sound

**B-roll** — for each `broll` beat (and any long `face` stretch Yassir wants covered), propose a source, cheapest first:
1. A phone screen recording of BinaApp (the real product beats stock every time). For websites: record the phone,
   then add a `callout` graphic on top pointing at the thing being said, and zoom with
   `zoompan`/`crop` in ffmpeg if the detail is small.
2. Free stock (Pexels, Pixabay): give the search terms and the licence; Yassir downloads or approves the download.
3. AI clips (Higgsfield or similar): write the prompt, **state the cost per clip and total first**, generate ONE test
   clip, show it, and only then do the rest. Never for a real kedai's food or premises — that would misrepresent them.
Show the B-roll list. **Stop for approval** before fetching or generating anything. Files go in `<proj>/broll/`;
add them to `edl.json` as `{"type":"broll","clip":"broll/x.mp4","clip_in":s}` and re-run `compose.py`.

**Effects** — describe them by feel ("soft punch-in on the price", "quick whip to the phone"), then implement the
smallest version in ffmpeg/HTML. One effect at a time; check frames.

**Sound** —
- Voice: if Yassir runs it through Auphonic, put the returned file in `<proj>/` and pass `--voice`. Otherwise the
  free ffmpeg cleanup runs by default.
- Music: royalty-free only (YouTube Audio Library, Pixabay Music, or TikTok's in-app sounds added at upload time).
- SFX: `<proj>/sfx.json` with a soft whoosh/pop on graphic entrances only, -14 dB or quieter.
```
python scripts/video/audio_mix.py <proj>/composed.mp4 --out <proj>/final.mp4 \
    --music <proj>/music/track.mp3 --music-db -24 --sfx <proj>/sfx.json [--voice <proj>/voice_auphonic.wav]
```
Tell Yassir what you cannot judge (how it sounds) and that he must listen with headphones.
