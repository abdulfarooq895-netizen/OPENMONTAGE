# OPENMONTAGE: YouTube montage and Shorts skill

An agent skill (Claude Code plugin) that turns raw clips, photos and music into a finished
**YouTube Short, montage, highlight reel or slideshow**. The agent makes the editing decisions
(the hook, the shot order, pacing, text and music) and writes them as a JSON edit plan. A single-file
ffmpeg renderer turns that plan into the video.

## Features

- Output aspects: 9:16 (Shorts/Reels/TikTok), 16:9, 1:1 and 4:5 at any height
- Framing per clip: `crop`, `pad` or `blur` (landscape footage on a blurred vertical fill)
- Trims (`in`/`out`), speed changes with pitch-correct audio, and beat-timed clips (`bpm` + `beats`)
- Transitions: a hard cut or any ffmpeg `xfade` type (fade, slideleft, wipeup, circleopen…), set for the whole plan or per clip
- Photos with Ken Burns moves (`in`, `out`, `left`, `right`) and solid colour cards
- Text overlays: hook titles, captions and CTAs, with timing, position, outline and background box
- Music with fades and automatic ducking under speech; overall fade in and out
- `auto` drafts a plan from a folder; `probe` inspects media; `--dry-run` prints the ffmpeg commands

## Install

Inside Claude Code:

```
/plugin marketplace add abdulfarooq895-netizen/OPENMONTAGE
/plugin install openmontage@openmontage
```

Or copy `skills/openmontage/` into `~/.claude/skills/` or `.claude/skills/`.

Requires **ffmpeg** (with ffprobe) on PATH and Python 3.9+. There are no Python packages to install.

## Use

In Claude: *"Turn the clips in ./footage into a 30-second Short with this song, and title it '3 espresso mistakes'."*

Directly:

```bash
python3 skills/openmontage/scripts/montage.py auto ./footage -o plan.json --aspect 9:16 --duration 30 --music song.mp3 --title "3 espresso mistakes"
```

```bash
python3 skills/openmontage/scripts/montage.py render plan.json
```

```bash
python3 skills/openmontage/scripts/montage.py probe ./footage/*.mp4
```

See [`skills/openmontage/examples/plan.example.json`](skills/openmontage/examples/plan.example.json) for every plan option; the
full field reference is at the top of `montage.py`.

## License

MIT
