---
name: openmontage
description: Cut raw clips, photos and music into a finished YouTube montage, Short, recap, highlight reel or slideshow with ffmpeg - framing for 9:16 or 16:9, trims, beat-timed cuts, transitions, Ken Burns on photos, title and caption text, music with ducking. Use for "make a montage", "turn these clips into a Short", "edit a highlight reel", "make a slideshow from these photos", "cut this to the beat", "make a vertical version", or any request to assemble footage into a video file.
---

# openmontage: footage in, finished video out

The renderer is `scripts/montage.py`, which uses ffmpeg and needs no Python packages.
You write a JSON **edit plan** and it renders that plan. Your job is the editing decisions;
the script handles the ffmpeg work.

## 1. Gather

- Find the media the user means: a folder, or files they named or uploaded. Run
  `python3 skills/openmontage/scripts/montage.py probe <files...>` to get each file's length,
  size, orientation and whether it has audio. Never guess a clip's length.
- Confirm or infer: **platform/aspect** (Shorts, Reels and TikTok are `9:16`; YouTube long-form is `16:9`),
  **target length** (a Short is at most 60s, ideally 15-45s), **music** (file path, or none), **on-screen text**
  (the hook title, captions, CTA), and **mood** (fast and punchy, or calm).
- Check `ffmpeg -version`. If it is missing, tell the user to install ffmpeg and stop.

## 2. Draft the plan

Quick start: `montage.py auto <folder> -o plan.json --aspect 9:16 --duration 30 --music song.mp3 --title "..."`
writes a first-pass plan, taking evenly timed windows from each file. Then improve it by hand. That
is where the edit actually happens:

- **Hook in the first 1-2 seconds.** Open on the most striking shot, with the title text on it. Don't open on a black card
  unless the user asks.
- **Pick the best windows, not the middles.** Use the user's notes or transcripts if you have them. Otherwise
  pull a frame to look at with `ffmpeg -ss T -i clip.mp4 -frames:v 1 f.jpg` and read it.
- **Pacing:** 1.5-3s per shot for energetic edits, 3-6s for calm ones. With music, set `bpm` and
  size the clips in `beats` (e.g. 4 or 8), so the cuts land on the beat.
- **Transitions:** use `cut` or a short `fade` (0.2-0.4s) by default. Save `slideleft`, `wipeup`,
  `circleopen` and the like for accents; any ffmpeg `xfade` name works. A transition is never longer than half of
  either clip next to it.
- **Framing:** `fit: "blur"` puts landscape footage in a vertical frame over a blurred fill, `crop` fills the frame
  (check that subjects stay centred), and `pad` letterboxes.
- **Text:** keep a Short's title to 3-5 words, shown for 2-3s, at `size` about 5-7% of the height. Put captions at the
  `bottom` and add `"box": true` over busy footage. Use `\n` for line breaks.
- **Audio:** with music, set `duck: true` if the clip audio carries speech, or set `keep_clip_audio: false`
  for a music-only edit. Keep the music `volume` at 0.3-0.5 under speech and 0.8-1.0 alone.

Plan fields are documented at the top of `montage.py` and shown in `examples/plan.example.json`.
Paths are relative to the plan file.

## 3. Render and check

```bash
python3 skills/openmontage/scripts/montage.py render plan.json
```

The script prints JSON with the output's path, duration and size. Then verify before you report:

1. Duration: is it within the target? (Vertical videos over 3 minutes are not Shorts; the script warns.)
2. Look at it. Make a contact sheet and read it:
   `ffmpeg -i out.mp4 -vf "fps=1/2,scale=240:-1,tile=6x1" -frames:v 1 sheet.png`
   Check that the text is readable and not cut off, that the subjects are framed, and that there are no black frames.
3. Fix the plan and re-render. Use `--dry-run` to see the ffmpeg commands without running them.

## 4. Deliver

Give the file path, its length and aspect, and a short shot list (what plays when).
Offer one or two concrete next tweaks, such as a tighter hook, a different track, or a 16:9 cut from the same plan
by changing `aspect`. Do not upload or publish anywhere unless the user asks.
