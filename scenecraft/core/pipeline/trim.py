"""Trim a finished video to a time range, non-destructively.

The result before the trim is archived as a version first (see ``versions``), so nothing is lost. Subtitles are
shifted to the new start and cut to the new end. Language variants (dubs) are left as they are.
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from scenecraft.core import tools
from scenecraft.core.pipeline import subtitles, versions, video_ops
from scenecraft.core.projects import Project

MIN_LENGTH = 0.5   # seconds a trimmed video must keep
SNAP = 0.05        # an end within this of the real end counts as "the end"


class TrimError(ValueError):
    """The requested range cannot be applied (message is user-facing)."""


def plan_trim(total: float, start: float, end: float) -> tuple[float, float]:
    """Validate a range against the video length. Returns (start, end) rounded to 10 ms."""
    try:
        start, end = float(start), float(end)
    except (TypeError, ValueError):
        raise TrimError("Start and end must be numbers (seconds).") from None
    if start < 0:
        raise TrimError("The start cannot be before 0.")
    if end > total + SNAP:
        raise TrimError(f"The end ({end:.1f} s) is past the end of the video ({total:.1f} s).")
    end = min(end, total)
    if end - start < MIN_LENGTH:
        raise TrimError(f"The trimmed video must be at least {MIN_LENGTH} s long.")
    if start <= SNAP and end >= total - SNAP:
        raise TrimError("That range is the whole video; nothing to trim.")
    return round(start, 2), round(end, 2)


def shift_srt(srt_text: str, start: float, end: float) -> str:
    """Subtitles for the range [start, end]: later cues move earlier by `start`, cues outside are dropped."""
    caps = subtitles.shift_captions(subtitles.parse_srt(srt_text), 0.0, window=(start, end))
    return subtitles.to_srt(caps) if caps else ""


def trim_info(project: Project) -> dict[str, Any] | None:
    """The trim currently applied to output/final.mp4 (None when untrimmed or when the video was rebuilt since)."""
    info = project.read_json("output/trim.json") if (project.dir / "output" / "trim.json").exists() else None
    final = project.dir / "output" / "final.mp4"
    if info and final.exists() and info.get("final_size") == final.stat().st_size:
        return info
    return None


async def trim_project(project: Project, start: float, end: float) -> dict[str, Any]:
    """Trim output/final.mp4 (+ subtitles) to [start, end]. Returns {'start','end','duration','archived_version'}."""
    out = project.dir / "output"
    final = out / "final.mp4"
    if not final.exists():
        raise TrimError("This project has no finished video to trim.")
    total = await asyncio.to_thread(tools.probe_duration, final)
    start, end = plan_trim(total, start, end)
    archived = versions.snapshot(project, f"Trim {start:.1f}–{end:.1f} s")
    tmp = out / "final.trim.part.mp4"
    try:
        await video_ops.trim_av(final, start, end, tmp)
    except BaseException:
        tmp.unlink(missing_ok=True)
        if archived is not None:
            versions.discard_last(project, archived)
        raise
    os.replace(tmp, final)
    srt = out / "subs.srt"
    if srt.exists():
        srt.write_text(shift_srt(srt.read_text(encoding="utf-8"), start, end), encoding="utf-8")
    duration = await asyncio.to_thread(tools.probe_duration, final)
    project.write_json("output/trim.json", {"start": start, "end": end, "original_duration": round(total, 2),
                                            "duration": round(duration, 2), "final_size": final.stat().st_size,
                                            "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
    project.log("trimmed", start=start, end=end, archived=archived)
    return {"start": start, "end": end, "duration": round(duration, 2), "archived_version": archived}
