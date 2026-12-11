"""Locating and running external tools (ffmpeg, ffprobe)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


class ToolError(RuntimeError):
    """An external tool is missing or failed."""


def _windows_path() -> str:
    """PATH as stored in the registry: a freshly installed tool is visible even if this process started earlier."""
    parts: list[str] = []
    try:
        import winreg

        for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
            except OSError:
                pass
    except ImportError:
        pass
    return os.pathsep.join(parts)


def _bundled_ffmpeg() -> str | None:
    """The ffmpeg binary that ships inside the imageio-ffmpeg wheel (no system install needed)."""
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        return exe if exe and Path(exe).exists() else None
    except Exception:
        return None


def find_tool(name: str) -> str | None:
    """env override -> PATH -> registry PATH (Windows) -> bundled ffmpeg."""
    override = os.environ.get(f"SCENECRAFT_{name.upper()}")
    if override and Path(override).exists():
        return override
    path = shutil.which(name)
    if path:
        return path
    if sys.platform == "win32":
        path = shutil.which(name, path=_windows_path())
        if path:
            return path
    return _bundled_ffmpeg() if name == "ffmpeg" else None


def require_tool(name: str) -> str:
    path = find_tool(name)
    if not path:
        raise ToolError(f"{name} not found. See the install command on the Environment screen.")
    return path


_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO = re.compile(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})")


def _ffmpeg_info(path: Path) -> str:
    """`ffmpeg -i` prints the container/stream summary on stderr (it exits non-zero without an output file)."""
    return subprocess.run([require_tool("ffmpeg"), "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                          timeout=60).stderr


def probe_media(path: Path) -> dict:
    """{'duration', 'width', 'height', 'has_audio'} - ffprobe when present, otherwise parsed from ffmpeg."""
    path = Path(path)
    ffprobe = shutil.which("ffprobe") or (shutil.which("ffprobe", path=_windows_path()) if sys.platform == "win32" else None)
    if ffprobe:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json",
             str(path)], capture_output=True, text=True, timeout=60)
        try:
            data = json.loads(out.stdout)
            streams = data.get("streams", [])
            video = next((s for s in streams if s.get("codec_type") == "video"), {})
            return {"duration": float(data["format"]["duration"]), "width": video.get("width"),
                    "height": video.get("height"), "has_audio": any(s.get("codec_type") == "audio" for s in streams)}
        except (ValueError, KeyError, TypeError):
            raise ToolError(f"Could not read media info: {path.name}") from None
    text = _ffmpeg_info(path)
    m = _DURATION.search(text)
    if not m:
        raise ToolError(f"Could not read media info: {path.name}")
    v = _VIDEO.search(text)
    return {"duration": int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]),
            "width": int(v[1]) if v else None, "height": int(v[2]) if v else None, "has_audio": "Audio:" in text}


def probe_duration(path: Path) -> float:
    """Media duration in seconds."""
    return probe_media(path)["duration"]


def probe_stream_durations(path: Path) -> dict[str, float]:
    """{'video': secs, 'audio': secs}: how much of each stream is really there (stream copy to null, no re-encode)."""
    path, res = Path(path), {}
    for kind, sel in (("video", "0:v:0"), ("audio", "0:a:0")):
        out = subprocess.run([require_tool("ffmpeg"), "-v", "error", "-nostats", "-i", str(path), "-map", sel, "-c", "copy",
                              "-f", "null", "-", "-progress", "pipe:1"], capture_output=True, text=True, timeout=120)
        times = re.findall(r"out_time_us=(\d+)", out.stdout)
        if out.returncode == 0 and times:
            res[kind] = int(times[-1]) / 1_000_000
    return res


async def run_ffmpeg(args: list[str], timeout: float = 600) -> None:
    proc = await asyncio.create_subprocess_exec(
        require_tool("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", *args,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise ToolError("ffmpeg timed out.") from None
    if proc.returncode != 0:
        tail = err.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise ToolError("ffmpeg failed: " + " | ".join(tail))
