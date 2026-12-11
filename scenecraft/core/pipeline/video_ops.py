"""ffmpeg operations for recorded/uploaded footage: trimming idle time, fitting to a duration, cutting clips."""
from __future__ import annotations

from pathlib import Path

from scenecraft.core import tools
from scenecraft.core.pipeline.render import FPS, HEIGHT, WIDTH

MIN_DEAD = 0.8     # idle intervals shorter than this stay in the video
KEEP_DEAD = 0.25   # of a longer idle interval, this much is kept so the cut is not abrupt
MIN_SPEED, MAX_SPEED = 0.8, 1.5

_NORMALIZE = (f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
              f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p")
_ENC = ["-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", str(FPS), "-movflags", "+faststart"]


def plan_cuts(dead: list[list[float]], total: float) -> list[tuple[float, float]]:
    """Idle intervals -> the time ranges to remove. An interval starting at 0 (the hidden login prelude) goes entirely."""
    cuts: list[tuple[float, float]] = []
    for a, b in sorted((float(x), float(y)) for x, y in dead):
        b = min(b, total)
        if b <= a:
            continue
        if a <= 0.01:
            cuts.append((0.0, b))
        elif b - a >= MIN_DEAD:
            cuts.append((a + KEEP_DEAD, b))
    merged: list[list[float]] = []
    for a, b in cuts:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def kept_duration(total: float, cuts: list[tuple[float, float]]) -> float:
    return max(0.0, total - sum(b - a for a, b in cuts))


async def trim_to_mp4(src: Path, cuts: list[tuple[float, float]], out: Path) -> None:
    """Remove `cuts` from a recording, normalise to 1920x1080 @ 30 fps H.264 (no audio)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    vf = f"fps={FPS}"
    if cuts:
        expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in cuts)
        vf += f",select='not({expr})',setpts=N/({FPS}*TB)"
    await tools.run_ffmpeg(["-i", str(src), "-vf", f"{vf},{_NORMALIZE}", *_ENC, str(tmp)])
    tmp.replace(out)


async def cut_segment(src: Path, start: float, end: float, out: Path) -> None:
    """Cut [start, end] from an uploaded clip and normalise it (frame-accurate, re-encoded)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    await tools.run_ffmpeg(["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src),
                            "-vf", f"fps={FPS},{_NORMALIZE}", *_ENC, str(tmp)])
    tmp.replace(out)


async def trim_av(src: Path, start: float, end: float, out: Path) -> None:
    """Cut [start, end] from a finished video, keeping its audio (re-encoded so the cut is frame-accurate)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    await tools.run_ffmpeg(["-ss", f"{start:.3f}", "-i", str(src), "-t", f"{end - start:.3f}",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS),
                            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])


def plan_retime(natural: float, target: float) -> tuple[float, float]:
    """(speed, final scene duration) to fit footage of length `natural` to `target` seconds.

    Speed is limited to 0.8x-1.5x so motion still looks natural. Faster than the limit allows ->
    the scene is extended (the voice gets trailing silence). Slower than the limit allows ->
    the last frame is held.
    """
    speed = min(MAX_SPEED, max(MIN_SPEED, natural / target)) if target > 0 else 1.0
    video_len = natural / speed
    return round(speed, 4), round(max(target, video_len), 2)


async def retime(src: Path, out: Path, speed: float, final_duration: float) -> None:
    """Apply `speed`, hold the last frame if the footage is shorter than final_duration, cut to final_duration."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    vf = f"setpts=PTS/{speed},tpad=stop_mode=clone:stop_duration={final_duration:.3f},fps={FPS}"
    await tools.run_ffmpeg(["-i", str(src), "-vf", vf, "-t", f"{final_duration:.3f}", *_ENC, str(tmp)])
    tmp.replace(out)
