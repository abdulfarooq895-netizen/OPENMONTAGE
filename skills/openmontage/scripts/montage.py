#!/usr/bin/env python3
"""openmontage - render a YouTube montage / Short from a JSON edit plan with ffmpeg.

Subcommands:
  render PLAN.json [--dry-run] [--keep-temp]   render the plan to the output file
  auto FOLDER [-o plan.json] [options]         draft a plan from a folder of media
  probe FILE...                                print duration / size / audio of media

A plan is JSON (see skills/openmontage/examples/plan.example.json):

{
  "output": "out.mp4",
  "aspect": "9:16",              # 9:16 (Shorts/Reels), 16:9, 1:1, 4:5
  "height": 1920,                # output height; width follows the aspect
  "fps": 30,
  "fit": "blur",                 # crop | pad | blur  (how off-aspect media is framed)
  "bpm": 120,                    # optional: lets clips use "beats" instead of seconds
  "transition": {"type": "fade", "duration": 0.4},   # any ffmpeg xfade type, or "cut"
  "keep_clip_audio": true,
  "clips": [
    {"src": "a.mp4", "in": 2.0, "out": 5.5},
    {"src": "b.mp4", "in": 10, "beats": 8, "speed": 1.5},
    {"src": "photo.jpg", "duration": 3, "kenburns": "in"},      # in | out | left | right | none
    {"color": "#111111", "duration": 2, "fit": "crop"},          # solid card
    {"src": "c.mp4", "in": 0, "out": 4, "transition": {"type": "slideleft", "duration": 0.3}}
  ],
  "text": [
    {"text": "3 ESPRESSO MISTAKES", "start": 0, "end": 2.5, "position": "center", "size": 96,
     "color": "white", "box": true}
  ],
  "music": {"src": "track.mp3", "start": 0, "volume": 0.5, "fade_out": 2, "duck": true},
  "fade_in": 0.3, "fade_out": 0.5
}

Paths in a plan are relative to the plan file. Requires ffmpeg + ffprobe on PATH.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mts"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}

ASPECTS = {"9:16": (9, 16), "16:9": (16, 9), "1:1": (1, 1), "4:5": (4, 5), "4:3": (4, 3)}
FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


# ------------------------------------------------------------------------ helpers
def die(msg: str):
    sys.exit(f"openmontage: {msg}")


def need(tool: str):
    if not shutil.which(tool):
        die(f"{tool} not found on PATH. Install ffmpeg (https://ffmpeg.org/download.html).")


def run(cmd: list[str], dry: bool = False):
    if dry:
        print(" ".join(_q(c) for c in cmd))
        return
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        tail = "\n".join(r.stderr.strip().splitlines()[-15:])
        die(f"ffmpeg failed:\n  {' '.join(_q(c) for c in cmd)}\n{tail}")


def _q(s: str) -> str:
    return s if s and all(c.isalnum() or c in "-_./:=,[]" for c in s) else "'" + s.replace("'", "'\\''") + "'"


def probe(path: str) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        die(f"cannot read {path}: {r.stderr.strip()[:200]}")
    data = json.loads(r.stdout)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    dur = float(data["format"].get("duration") or (v or {}).get("duration") or 0)
    w, h = (int(v["width"]), int(v["height"])) if v else (0, 0)
    rot = 0
    if v:
        rot = int((v.get("tags") or {}).get("rotate", 0) or 0)
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(sd["rotation"])
    if abs(rot) in (90, 270):
        w, h = h, w
    return {"duration": dur, "width": w, "height": h, "has_audio": a is not None, "has_video": v is not None}


def kind_of(path: str) -> str:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    return "video"


def even(x: float) -> int:
    return int(round(x / 2)) * 2


def frame_size(plan: dict) -> tuple[int, int]:
    aw, ah = ASPECTS.get(plan.get("aspect", "9:16"), None) or _parse_aspect(plan["aspect"])
    h = int(plan.get("height") or (1920 if ah > aw else 1080))
    return even(h * aw / ah), even(h)


def _parse_aspect(s: str):
    try:
        a, b = s.split(":")
        return int(a), int(b)
    except Exception:
        die(f"bad aspect '{s}' (use e.g. 9:16)")


def find_font(plan: dict) -> str | None:
    f = plan.get("font")
    if f:
        return f
    return next((c for c in FONT_CANDIDATES if os.path.exists(c)), None)


def esc_path(p: str) -> str:
    """Escape a path for use as an ffmpeg filter option value."""
    return p.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


# ---------------------------------------------------------------------- planning
def clip_duration(c: dict, plan: dict, info: dict | None) -> float:
    speed = float(c.get("speed", 1.0))
    if "beats" in c:
        if not plan.get("bpm"):
            die("clip uses 'beats' but the plan has no 'bpm'")
        return float(c["beats"]) * 60.0 / float(plan["bpm"])
    if "duration" in c:
        return float(c["duration"])
    if "out" in c:
        return (float(c["out"]) - float(c.get("in", 0))) / speed
    if info and info["duration"]:
        return (info["duration"] - float(c.get("in", 0))) / speed
    return 3.0


def framing_filter(fit: str, W: int, H: int, src_label: str, out_label: str) -> str:
    if fit == "pad":
        return (f"[{src_label}]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[{out_label}]")
    if fit == "blur":
        return (f"[{src_label}]split=2[bgsrc][fgsrc];"
                f"[bgsrc]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                f"gblur=sigma=30,eq=brightness=-0.08[bg];"
                f"[fgsrc]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[{out_label}]")
    return (f"[{src_label}]scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H},setsar=1[{out_label}]")


def kenburns_filter(mode: str, W: int, H: int, fps: int, dur: float) -> str:
    frames = max(1, int(round(dur * fps)))
    z_end = 1.18
    step = (z_end - 1) / frames
    zin = f"min(1+{step:.6f}*on,{z_end})"
    zout = f"max({z_end}-{step:.6f}*on,1)"
    center = "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    z, pos = {
        "in": (zin, center),
        "out": (zout, center),
        "left": (f"{z_end}", f"x='(iw-iw/zoom)*(1-on/{frames})':y='ih/2-(ih/zoom/2)'"),
        "right": (f"{z_end}", f"x='(iw-iw/zoom)*on/{frames}':y='ih/2-(ih/zoom/2)'"),
    }[mode]
    # Upscale first so the zoom does not shimmer.
    return (f"scale={W * 2}:{H * 2},zoompan=z='{z}':{pos}:d={frames}:s={W}x{H}:fps={fps}")


def build_segment(c: dict, i: int, plan: dict, base: Path, tmp: Path, W: int, H: int,
                  fps: int, dry: bool) -> tuple[str, float]:
    fit = c.get("fit", plan.get("fit", "crop"))
    out = str(tmp / f"seg_{i:03d}.mp4")
    keep_audio = plan.get("keep_clip_audio", True) and not c.get("mute", False)
    vol = float(c.get("volume", 1.0))
    enc = ["-c:v", "libx264", "-preset", plan.get("preset", "veryfast"), "-crf", str(plan.get("crf", 20)),
           "-pix_fmt", "yuv420p", "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]

    if "color" in c:
        dur = clip_duration(c, plan, None)
        col = c["color"].replace("#", "0x")
        run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={col}:s={W}x{H}:r={fps}:d={dur:.3f}",
             "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{dur:.3f}", *enc, out], dry)
        return out, dur

    if "src" not in c:
        die(f"clip {i + 1} needs 'src' or 'color'")
    src = str((base / c["src"]).resolve()) if not os.path.isabs(c["src"]) else c["src"]
    if not dry and not os.path.exists(src):
        die(f"clip {i + 1}: file not found: {src}")
    k = c.get("kind") or kind_of(src)

    if k == "image":
        dur = clip_duration(c, plan, None)
        kb = c.get("kenburns", plan.get("kenburns", "in"))
        fc = framing_filter(fit, W, H, "0:v", "framed")
        if kb and kb != "none":
            fc += f";[framed]{kenburns_filter(kb, W, H, fps, dur)},format=yuv420p[v]"
        else:
            fc += f";[framed]fps={fps},format=yuv420p[v]"
        run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", src,
             "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
             "-filter_complex", fc, "-map", "[v]", "-map", "1:a", "-t", f"{dur:.3f}", *enc, out], dry)
        return out, dur

    info = probe(src) if not dry else {"duration": 0, "has_audio": True}
    start = float(c.get("in", 0))
    speed = float(c.get("speed", 1.0))
    dur = clip_duration(c, plan, info)
    src_len = dur * speed
    if not dry and info["duration"] and start + src_len > info["duration"] + 0.05:
        die(f"clip {i + 1} ({c['src']}): asks for {start:.2f}s + {src_len:.2f}s but the file is "
            f"{info['duration']:.2f}s long")

    vf = framing_filter(fit, W, H, "0:v", "framed")
    vf += f";[framed]setpts=(PTS-STARTPTS)/{speed},fps={fps},format=yuv420p[v]"
    use_audio = keep_audio and info.get("has_audio")
    if use_audio:
        tempo = _atempo_chain(speed)
        vf += f";[0:a]asetpts=PTS-STARTPTS{(',' + tempo) if tempo else ''},volume={vol},aresample=48000[a]"
        amap = ["-map", "[a]"]
        extra_in = []
    else:
        extra_in = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        amap = ["-map", "1:a"]
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{src_len:.3f}", "-i", src, *extra_in,
         "-filter_complex", vf, "-map", "[v]", *amap, "-t", f"{dur:.3f}", *enc, out], dry)
    return out, dur


def _atempo_chain(speed: float) -> str:
    if abs(speed - 1.0) < 1e-6:
        return ""
    parts, s = [], speed
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:.4f}")
    return ",".join(parts)


def join_segments(segs: list[tuple[str, float]], clips: list[dict], plan: dict, out: str, fps: int,
                  dry: bool) -> float:
    default_t = plan.get("transition", {"type": "cut"})
    inputs = []
    for p, _ in segs:
        inputs += ["-i", p]
    if len(segs) == 1:
        run(["ffmpeg", "-y", "-v", "error", "-i", segs[0][0], "-c", "copy", out], dry)
        return segs[0][1]

    fc = []
    v_prev, a_prev = "0:v", "0:a"
    length = segs[0][1]
    for i in range(1, len(segs)):
        t = clips[i].get("transition", default_t) or {"type": "cut"}
        ttype, tdur = t.get("type", "cut"), float(t.get("duration", 0.4))
        tdur = min(tdur, segs[i - 1][1] / 2, segs[i][1] / 2)
        vo, ao = f"v{i}", f"a{i}"
        if ttype == "cut" or tdur <= 0.01:
            fc.append(f"[{v_prev}][{a_prev}][{i}:v][{i}:a]concat=n=2:v=1:a=1[{vo}][{ao}]")
            length += segs[i][1]
        else:
            off = length - tdur
            fc.append(f"[{v_prev}][{i}:v]xfade=transition={ttype}:duration={tdur:.3f}:offset={off:.3f}[{vo}]")
            fc.append(f"[{a_prev}][{i}:a]acrossfade=d={tdur:.3f}:c1=tri:c2=tri[{ao}]")
            length += segs[i][1] - tdur
        v_prev, a_prev = vo, ao
    run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(fc),
         "-map", f"[{v_prev}]", "-map", f"[{a_prev}]", "-c:v", "libx264", "-preset", plan.get("preset", "veryfast"),
         "-crf", str(plan.get("crf", 20)), "-pix_fmt", "yuv420p", "-r", str(fps),
         "-c:a", "aac", "-b:a", "192k", out], dry)
    return length


def finish(joined: str, total: float, plan: dict, base: Path, tmp: Path, W: int, H: int, out: str, dry: bool):
    inputs = ["-i", joined]
    vchain, achain = [], []
    font = find_font(plan)

    for n, t in enumerate(plan.get("text", [])):
        if not font:
            die("no font found for text overlays; set \"font\" in the plan to a .ttf/.otf path")
        tf = tmp / f"text_{n}.txt"
        tf.write_text(t["text"], encoding="utf-8")
        size = int(t.get("size", round(H * 0.05)))
        pos = t.get("position", "center")
        margin = int(t.get("margin", round(H * 0.08)))
        x = "(w-text_w)/2"
        y = {"top": f"{margin}", "center": "(h-text_h)/2", "bottom": f"h-text_h-{margin}"}.get(pos, pos)
        opts = [f"fontfile='{esc_path(font)}'", f"textfile='{esc_path(str(tf))}'", f"fontsize={size}",
                f"fontcolor={t.get('color', 'white')}", f"x={t.get('x', x)}", f"y={y}",
                f"borderw={int(t.get('border', max(2, size // 16)))}", f"bordercolor={t.get('border_color', 'black')}",
                f"line_spacing={int(size * 0.2)}"]
        if t.get("box"):
            opts += ["box=1", f"boxcolor={t.get('box_color', 'black@0.55')}", f"boxborderw={int(size * 0.35)}"]
        start, end = float(t.get("start", 0)), float(t.get("end", total))
        opts.append(f"enable='between(t,{start:.3f},{end:.3f})'")
        vchain.append("drawtext=" + ":".join(opts))

    fi, fo = float(plan.get("fade_in", 0)), float(plan.get("fade_out", 0))
    if fi > 0:
        vchain.append(f"fade=t=in:st=0:d={fi}")
        achain.append(f"afade=t=in:st=0:d={fi}")
    if fo > 0:
        vchain.append(f"fade=t=out:st={max(0, total - fo):.3f}:d={fo}")
        achain.append(f"afade=t=out:st={max(0, total - fo):.3f}:d={fo}")

    fc = [f"[0:v]{','.join(vchain) if vchain else 'null'}[v]"]
    clip_a = f"[0:a]{','.join(achain) if achain else 'anull'}[ca]"
    fc.append(clip_a)
    a_out = "ca"

    m = plan.get("music")
    if m:
        msrc = str((base / m["src"]).resolve()) if not os.path.isabs(m["src"]) else m["src"]
        if not dry and not os.path.exists(msrc):
            die(f"music not found: {msrc}")
        inputs += ["-ss", str(float(m.get("start", 0))), "-i", msrc]
        mfo = float(m.get("fade_out", 2.0))
        mchain = (f"[1:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,volume={float(m.get('volume', 0.5))},"
                  f"afade=t=in:st=0:d={float(m.get('fade_in', 0.5))},"
                  f"afade=t=out:st={max(0, total - mfo):.3f}:d={mfo},aresample=48000")
        if m.get("duck", True) and plan.get("keep_clip_audio", True):
            fc.append(f"{mchain}[mus]")
            fc.append("[ca]asplit=2[ca1][sc]")
            fc.append("[mus][sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck]")
            fc.append("[ca1][duck]amix=inputs=2:duration=first:normalize=0[mix]")
        else:
            fc.append(f"{mchain}[mus]")
            fc.append("[ca][mus]amix=inputs=2:duration=first:normalize=0[mix]")
        fc.append("[mix]alimiter=limit=0.95[aout]")
        a_out = "aout"

    run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(fc),
         "-map", "[v]", "-map", f"[{a_out}]", "-t", f"{total:.3f}",
         "-c:v", "libx264", "-preset", plan.get("preset", "veryfast"), "-crf", str(plan.get("crf", 20)),
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out], dry)


def render(plan_path: str, dry: bool, keep: bool):
    need("ffmpeg")
    need("ffprobe")
    plan_file = Path(plan_path).resolve()
    plan = json.loads(plan_file.read_text())
    base = plan_file.parent
    clips = plan.get("clips") or die("plan has no clips")
    W, H = frame_size(plan)
    fps = int(plan.get("fps", 30))
    out = str((base / plan.get("output", "montage.mp4")).resolve())

    tmp = Path(tempfile.mkdtemp(prefix="openmontage_"))
    try:
        print(f"openmontage: {len(clips)} clips -> {W}x{H}@{fps} {out}", file=sys.stderr)
        segs = []
        for i, c in enumerate(clips):
            segs.append(build_segment(c, i, plan, base, tmp, W, H, fps, dry))
            print(f"  [{i + 1}/{len(clips)}] {c.get('src', c.get('color'))}  {segs[-1][1]:.2f}s", file=sys.stderr)
        joined = str(tmp / "joined.mp4")
        total = join_segments(segs, clips, plan, joined, fps, dry)
        finish(joined, total, plan, base, tmp, W, H, out, dry)
        if not dry:
            info = probe(out)
            print(json.dumps({"output": out, "duration": round(info["duration"], 2),
                              "width": info["width"], "height": info["height"]}))
            if plan.get("aspect", "9:16") == "9:16" and info["duration"] > 180:
                print("warning: vertical video over 3 minutes will not be treated as a YouTube Short",
                      file=sys.stderr)
    finally:
        if keep:
            print(f"temp files kept in {tmp}", file=sys.stderr)
        else:
            shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- auto
def auto(folder: str, out_plan: str, aspect: str, target: float, per_clip: float, music: str | None,
         title: str | None, transition: str):
    need("ffprobe")
    root = Path(folder).resolve()
    plan_path = Path(out_plan).resolve()
    files = sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXT | VIDEO_EXT)
    if not files:
        die(f"no images or videos in {root}")
    clips, total, i = [], 0.0, 0
    while total < target and i < len(files) * 4:
        f = files[i % len(files)]
        rel = os.path.relpath(f, plan_path.parent)
        if f.suffix.lower() in IMAGE_EXT:
            clips.append({"src": rel, "duration": per_clip,
                          "kenburns": ["in", "out", "left", "right"][len(clips) % 4]})
            total += per_clip
        else:
            info = probe(str(f))
            pass_no = i // len(files)
            d = min(per_clip, info["duration"])
            # Take a window from the middle of the file, shifted on each pass round the folder.
            start = max(0.0, (info["duration"] - d) / 2 + pass_no * d)
            if start + d > info["duration"]:
                start = max(0.0, info["duration"] - d)
            clips.append({"src": rel, "in": round(start, 2), "out": round(start + d, 2)})
            total += d
        i += 1
    plan = {
        "output": "montage.mp4", "aspect": aspect, "fps": 30, "fit": "blur",
        "transition": {"type": transition, "duration": 0.35}, "keep_clip_audio": music is None,
        "clips": clips, "text": [], "fade_in": 0.2, "fade_out": 0.6,
    }
    if title:
        plan["text"].append({"text": title, "start": 0, "end": min(3.0, total), "position": "center",
                             "size": 96 if aspect == "9:16" else 72, "box": True})
    if music:
        plan["music"] = {"src": os.path.relpath(Path(music).resolve(), plan_path.parent), "volume": 0.8,
                         "fade_out": 2, "duck": False}
    plan_path.write_text(json.dumps(plan, indent=2))
    print(f"wrote {plan_path} ({len(clips)} clips, ~{total:.1f}s before transitions)")


# ---------------------------------------------------------------------------- CLI
def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render a plan")
    r.add_argument("plan")
    r.add_argument("--dry-run", action="store_true", help="print the ffmpeg commands instead of running them")
    r.add_argument("--keep-temp", action="store_true")
    a = sub.add_parser("auto", help="draft a plan from a folder of media")
    a.add_argument("folder")
    a.add_argument("-o", "--out", default="plan.json")
    a.add_argument("--aspect", default="9:16")
    a.add_argument("--duration", type=float, default=30, help="target length in seconds")
    a.add_argument("--per-clip", type=float, default=2.5, help="seconds per clip")
    a.add_argument("--music")
    a.add_argument("--title")
    a.add_argument("--transition", default="fade")
    pr = sub.add_parser("probe", help="describe media files")
    pr.add_argument("files", nargs="+")
    args = p.parse_args(argv)

    if args.cmd == "render":
        render(args.plan, args.dry_run, args.keep_temp)
    elif args.cmd == "auto":
        auto(args.folder, args.out, args.aspect, args.duration, args.per_clip, args.music, args.title,
             args.transition)
    else:
        need("ffprobe")
        for f in args.files:
            print(json.dumps({"file": f, **probe(f)}))


if __name__ == "__main__":
    main()
