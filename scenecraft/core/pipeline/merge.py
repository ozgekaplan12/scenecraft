"""Merge finished videos / clips into one MP4 (Studio -> Merge).

Every input is first normalised to 1920x1080 @ 30 fps H.264 + stereo AAC (silent audio is added to clips without
sound). Joins with a transition are cross-faded (the two clips overlap by the transition length); joins without one
are plain cuts. The result is saved as a new project whose mode is 'clips' (edit from clips), so it shows up in
Projects with preview, download and delivery package like any other video. It carries the inputs' own subtitles.
"""
from __future__ import annotations

import asyncio
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scenecraft.core import languages, tools
from scenecraft.core.pipeline import assemble, effects, subtitles
from scenecraft.core.pipeline import production as prodmod
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.pipeline.render import FPS, HEIGHT, WIDTH
from scenecraft.core.projects import DURATIONS, Brief, Project

MIN_CLIP = 1.0          # a clip shorter than this cannot be merged
MAX_INPUTS = 30
JOIN_SECONDS = 0.5      # cross-fade length of a transition join (shortened for very short clips)


class MergeError(ValueError):
    """The merge cannot be done (message is user-facing)."""


@dataclass
class Source:
    path: Path
    name: str
    srt: Path | None = None          # the clip's own subtitles, if known
    transcript: Path | None = None


def join_length(transition: str, prev: float, cur: float) -> float:
    """Overlap of a join: 0 for a plain cut, else JOIN_SECONDS limited to half of the shorter clip."""
    if transition in (None, "", "none"):
        return 0.0
    return round(max(0.1, min(JOIN_SECONDS, prev / 2, cur / 2)), 3)


def plan_timeline(durations: list[float], transitions: list[str]) -> dict[str, Any]:
    """Start time of each clip in the merged video and the total length.

    `transitions[i]` is the join between clip i and clip i+1 (len = len(durations) - 1).
    """
    if len(transitions) != max(0, len(durations) - 1):
        raise MergeError("Each join needs a transition setting.")
    starts, joins, t = [0.0], [], 0.0
    for i, d in enumerate(durations):
        if i:
            j = join_length(transitions[i - 1], durations[i - 1], d)
            joins.append(j)
            t = starts[i - 1] + durations[i - 1] - j
            starts.append(round(t, 3))
    total = starts[-1] + durations[-1]
    return {"starts": starts, "joins": joins, "total": round(total, 3)}


def _norm_vf() -> str:
    return (f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
            f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p,fps={FPS}")


async def normalize(src: Path, out: Path, has_audio: bool, duration: float) -> None:
    """src -> out: 1920x1080 @ 30 fps H.264 + 48 kHz stereo AAC of exactly `duration` seconds."""
    out.parent.mkdir(parents=True, exist_ok=True)
    args = ["-i", str(src)]
    if has_audio:
        af = f"[0:a:0]aresample=48000,aformat=channel_layouts=stereo,apad=whole_dur={duration:.3f}[a]"
        args += ["-filter_complex", f"[0:v:0]{_norm_vf()}[v];{af}", "-map", "[v]", "-map", "[a]"]
    else:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-filter_complex", f"[0:v:0]{_norm_vf()}[v]",
                 "-map", "[v]", "-map", "1:a"]
    args += ["-t", f"{duration:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
             "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    await tools.run_ffmpeg(args)


async def crossfade_group(files: list[Path], durations: list[float], transitions: list[str], out: Path) -> None:
    """Chain clips with cross-fades into `out` (video xfade + audio acrossfade). len(files) >= 2."""
    inputs: list[str] = []
    for f in files:
        inputs += ["-i", str(f)]
    parts, acc, v_prev, a_prev = [], durations[0], "[0:v]", "[0:a]"
    for k in range(1, len(files)):
        d = join_length(transitions[k - 1], durations[k - 1], durations[k])
        v_out, a_out = f"[v{k}]", f"[a{k}]"
        parts.append(f"{v_prev}[{k}:v]xfade=transition={effects.XFADE.get(transitions[k - 1], 'fade')}:"
                     f"duration={d}:offset={max(0.0, acc - d):.3f}{v_out}")
        parts.append(f"{a_prev}[{k}:a]acrossfade=d={d}{a_out}")
        acc += durations[k] - d
        v_prev, a_prev = v_out, a_out
    out.parent.mkdir(parents=True, exist_ok=True)
    await tools.run_ffmpeg([*inputs, "-filter_complex", ";".join(parts), "-map", v_prev, "-map", a_prev,
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS),
                            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])


def _groups(n: int, transitions: list[str]) -> list[list[int]]:
    """Indices of clips joined by cross-fades; a plain cut starts a new group."""
    groups: list[list[int]] = [[0]]
    for i in range(1, n):
        if transitions[i - 1] in (None, "", "none"):
            groups.append([i])
        else:
            groups[-1].append(i)
    return groups


def _closest_duration(total: float) -> int:
    fits = [d for d in DURATIONS if d >= total]
    return min(fits) if fits else max(DURATIONS)


async def merge_videos(sources: list[Source], transitions: list[str], name: str, language: str = languages.DEFAULT,
                       root: Path | None = None) -> Project:
    """Merge `sources` in order. Returns the new project (output/final.mp4, subtitles when the inputs had them)."""
    name = (name or "").strip()
    if not name:
        raise MergeError("Give the merged video a name.")
    if len(sources) < 2:
        raise MergeError("Pick at least two videos to merge.")
    if len(sources) > MAX_INPUTS:
        raise MergeError(f"At most {MAX_INPUTS} videos can be merged at once.")
    try:
        languages.validate(language)
    except languages.LanguageError as exc:
        raise MergeError(str(exc)) from None
    if len(transitions) != len(sources) - 1:
        raise MergeError("Each join needs a transition setting.")
    for t in transitions:
        if t not in effects.TRANSITIONS:
            raise MergeError(f"Unknown transition '{t}'.")
    infos = []
    for s in sources:
        if not s.path.exists():
            raise MergeError(f"File not found: {s.name}")
        try:
            info = await asyncio.to_thread(tools.probe_media, s.path)
        except tools.ToolError:
            raise MergeError(f"'{s.name}' is not a readable video.") from None
        if not info.get("width"):
            raise MergeError(f"'{s.name}' has no picture.")
        if info["duration"] < MIN_CLIP:
            raise MergeError(f"'{s.name}' is shorter than {MIN_CLIP:.0f} s.")
        infos.append(info)
    durations = [round(i["duration"], 3) for i in infos]
    plan = plan_timeline(durations, transitions)

    # keep the real extension: clip handling (and the preview) recognise videos by it
    uploads = {f"{i:02d}_{Path(s.name).stem}{s.path.suffix}": s.path for i, s in enumerate(sources, 1)}
    brief = Brief(mode="clips", duration=_closest_duration(plan["total"]), product_name=name,
                  topics="Merged video", language=language)
    project = Project.create(brief, uploads=uploads, root=root)
    names = list(uploads)
    try:
        with tempfile.TemporaryDirectory(prefix="scenecraft_merge_") as tmpdir:
            tmp = Path(tmpdir)
            norm: list[Path] = []
            for i, (s, info) in enumerate(zip(sources, infos)):
                p = tmp / f"n{i}.mp4"
                await normalize(project.dir / "uploads" / names[i], p, bool(info.get("has_audio")), durations[i])
                norm.append(p)
            pieces: list[Path] = []
            for g, idx in enumerate(_groups(len(norm), transitions)):
                if len(idx) == 1:
                    pieces.append(norm[idx[0]])
                    continue
                piece = tmp / f"g{g}.mp4"
                await crossfade_group([norm[i] for i in idx], [durations[i] for i in idx],
                                      [transitions[i - 1] for i in idx[1:]], piece)
                pieces.append(piece)
            final = project.dir / "output" / "final.mp4"
            if len(pieces) == 1:
                final.parent.mkdir(parents=True, exist_ok=True)
                final.write_bytes(pieces[0].read_bytes())
            else:
                await assemble.concat_clips(pieces, final)
        actual = await asyncio.to_thread(tools.probe_duration, final)
        if abs(actual - plan["total"]) > 0.4:
            raise MergeError(f"Duration drift after merging: expected {plan['total']:.1f} s, got {actual:.1f} s.")
        _write_subtitles(project, sources, plan)
        _write_project_files(project, sources, names, durations, transitions, plan, actual)
    except BaseException:
        import shutil

        shutil.rmtree(project.dir, ignore_errors=True)  # no half-made project in the list
        raise
    project.log("merged", clips=len(sources), duration=round(actual, 2))
    return project


def _write_subtitles(project: Project, sources: list[Source], plan: dict[str, Any]) -> None:
    captions, paragraphs = [], []
    for s, start in zip(sources, plan["starts"]):
        if s.srt and s.srt.exists():
            captions += subtitles.shift_captions(subtitles.parse_srt(s.srt.read_text(encoding="utf-8")), start)
        if s.transcript and s.transcript.exists():
            paragraphs.append(s.transcript.read_text(encoding="utf-8").strip())
    if captions:
        captions.sort(key=lambda c: c.start)
        for a, b in zip(captions, captions[1:]):  # clips overlap during a cross-fade: keep cues from overlapping
            a.end = min(a.end, b.start) if b.start > a.start else a.end
        subtitles.write_outputs(captions, paragraphs or [" ".join(" ".join(c.lines) for c in captions)],
                                project.dir / "output")


def _write_project_files(project: Project, sources: list[Source], names: list[str], durations: list[float],
                         transitions: list[str], plan: dict[str, Any], actual: float) -> None:
    """storyboard.json + production.json so Projects/Preview treat the merged video like any finished one."""
    scenes = []
    for i, (n, d) in enumerate(zip(names, durations), 1):
        scene: dict[str, Any] = {"id": f"s{i}", "type": "clip", "duration": round(d, 1), "visual": f"Clip {i}: {sources[i - 1].name}",
                                 "narration": sources[i - 1].name, "flagged_terms": [], "approval": sb.APPROVED, "version": 1,
                                 "clip": n, "start": 0.0, "end": round(d, 2)}
        if i > 1 and transitions[i - 2] != "none":
            scene["transition"] = transitions[i - 2]
        scenes.append(scene)
    project.write_storyboard({"version": 1, "mode": "clips", "target_duration": project.brief().duration, "status": sb.APPROVED,
                              "merged": True, "scenes": scenes})
    state = prodmod._new_state()
    state["status"] = prodmod.DONE
    state["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    for scene, d, start in zip(scenes, durations, plan["starts"]):
        sc = {n: {**prodmod._slot(), "status": prodmod.DONE} for n in prodmod.SCENE_STEPS}
        sc.update(duration=d, voice_seconds=0.0, start=start)
        state["scenes"][scene["id"]] = sc
    state["final"] = {**prodmod._slot(), "status": prodmod.DONE, "detail": f"{actual:.1f} s · 1920×1080 · 30 fps"}
    project.write_json("production.json", state)
