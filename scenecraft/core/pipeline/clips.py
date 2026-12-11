"""Uploaded clip analysis for 'Edit from clips': durations plus key frames the agent can look at."""
from __future__ import annotations

import json
from pathlib import Path

from scenecraft.core import tools
from scenecraft.core.projects import Project

FRAMES_PER_CLIP = 10
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


def is_video(name: str) -> bool:
    return Path(name).suffix.lower() in VIDEO_EXT


def analysis_dir(project: Project) -> Path:
    return project.dir / "analysis"


async def analyze(project: Project) -> dict[str, dict]:
    """Probe every uploaded video and extract evenly spaced key frames (cached in analysis/clips.json)."""
    out_dir = analysis_dir(project)
    cache = out_dir / "clips.json"
    names = [n for n in project.brief().files if is_video(n)]
    if cache.exists():
        data = json.loads(cache.read_text(encoding="utf-8"))
        if set(data) == set(names) and all((project.dir / "uploads" / n).stat().st_mtime_ns == v["mtime"] for n, v in data.items()):
            return data
    out_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, dict] = {}
    for name in names:
        src = project.dir / "uploads" / name
        info = tools.probe_media(src)
        dur = info["duration"]
        frames_dir = out_dir / Path(name).stem
        frames_dir.mkdir(exist_ok=True)
        n = min(FRAMES_PER_CLIP, max(1, int(dur // 2)))
        frames = []
        for i in range(n):
            t = dur * (i + 0.5) / n
            f = frames_dir / f"t{t:07.2f}.jpg"
            await tools.run_ffmpeg(["-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", str(f)])
            frames.append({"t": round(t, 2), "file": str(f.relative_to(project.dir)).replace("\\", "/")})
        result[name] = {"duration": round(dur, 2), "width": info.get("width"), "height": info.get("height"),
                        "has_audio": info.get("has_audio", False), "frames": frames,
                        "mtime": src.stat().st_mtime_ns}
    cache.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def durations(data: dict[str, dict]) -> dict[str, float]:
    return {n: v["duration"] for n, v in data.items()}


def manifest_text(data: dict[str, dict]) -> str:
    lines = []
    for name, v in data.items():
        lines.append(f"- {name}: {v['duration']} s, {v.get('width')}x{v.get('height')}, audio: {'yes' if v.get('has_audio') else 'no'}")
        lines.append("  Sample frames (look with the Read tool): " + ", ".join(f"{f['file']} (t={f['t']} s)" for f in v["frames"]))
    return "\n".join(lines)
