"""Mux each scene (video + voice) and concatenate the scenes into output/final.mp4."""
from __future__ import annotations

import tempfile
from pathlib import Path

from scenecraft.core import tools
from scenecraft.core.pipeline import effects
from scenecraft.core.pipeline.render import FPS, HEIGHT, WIDTH

LEAD_IN = 0.3  # seconds of silence before the narration starts
TAIL = 0.6     # seconds the picture holds after the narration ends
MIN_SCENE = 2.0
MAX_SCENE = 120.0


def synced_duration(voice_seconds: float) -> float:
    """Scene length driven by the voice: lead-in + speech + tail."""
    return round(min(MAX_SCENE, max(MIN_SCENE, LEAD_IN + voice_seconds + TAIL)), 2)


async def last_frame(video: Path, out_png: Path) -> Path:
    """The final picture of a scene video (the 'outgoing' image of the next scene's transition)."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    await tools.run_ffmpeg(["-sseof", "-0.2", "-i", str(video), "-frames:v", "1", "-update", "1", str(out_png)])
    return out_png


async def make_clip(video: Path, voice: Path, out: Path, duration: float, *,
                    transition: str | None = None, from_frame: Path | None = None) -> None:
    """Video + delayed voice, audio padded/cut to exactly `duration` so scene boundaries never drift.

    With `transition` and `from_frame` (the previous scene's last picture) the first TRANSITION_SECONDS blend from that
    still into this scene's video. The still stands in for the outgoing scene, so the clip keeps its exact length and
    the timeline (subtitles, voice) stays untouched.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    delay_ms = int(LEAD_IN * 1000)
    tmp = out.with_name(out.stem + ".part.mp4")
    audio = f"[1:a]aresample=48000,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms},apad=whole_dur={duration:.3f}[a]"
    if transition in effects.XFADE and from_frame is not None and duration > effects.TRANSITION_SECONDS * 2:
        t = effects.TRANSITION_SECONDS
        norm = f"scale={WIDTH}:{HEIGHT},setsar=1,format=yuv420p,fps={FPS}"
        graph = (f"[2:v]{norm}[a0];[0:v]{norm}[b0];"
                 f"[a0][b0]xfade=transition={effects.XFADE[transition]}:duration={t}:offset=0[v];{audio}")
        await tools.run_ffmpeg([
            "-i", str(video), "-i", str(voice), "-loop", "1", "-framerate", str(FPS), "-t", f"{t:.3f}", "-i", str(from_frame),
            "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.3f}", "-movflags", "+faststart", str(tmp),
        ])
    else:
        await tools.run_ffmpeg([
            "-i", str(video), "-i", str(voice), "-filter_complex", audio,
            "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.3f}",
            "-movflags", "+faststart", str(tmp),
        ])
    tmp.replace(out)


async def concat_clips(clips: list[Path], out: Path) -> None:
    """Join clips that share codec parameters (all come from the same render settings) without re-encoding."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    with tempfile.TemporaryDirectory() as d:
        lst = Path(d) / "list.txt"
        lst.write_text("".join("file '{}'\n".format(str(c.resolve()).replace("\\", "/").replace("'", "'\\''")) for c in clips),
                       encoding="utf-8")
        await tools.run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(tmp)])
    tmp.replace(out)
