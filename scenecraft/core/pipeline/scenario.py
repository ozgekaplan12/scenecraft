"""Step 2: brief -> storyboard.json (and per-scene rewrites)."""
from __future__ import annotations

import json
import re
from typing import Any

from scenecraft.core import agent, languages
from scenecraft.core.pipeline import clips as clipmod
from scenecraft.core.pipeline import script_import
from scenecraft.core.pipeline import slides
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import DURATIONS, Project
from scenecraft.core.registry import MODES, Registry

MAX_ATTEMPTS = 2


def _extract_json(res: agent.AgentResult) -> dict[str, Any]:
    if isinstance(res.structured, dict):
        return res.structured
    m = re.search(r"\{.*\}", res.text, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    raise sb.StoryboardError("The agent did not return valid JSON.")


def _brief_text(project: Project) -> str:
    b = project.brief()
    lines = [
        f"Mode: {MODES[b.mode]} ({b.mode})",
        f"Target duration: {b.duration} seconds ({DURATIONS[b.duration]})",
        f"Demo account user name: {b.demo_user or '-'} (the password is never given to the agent)" if b.mode == "live_demo" else "",
        f"Product: {b.product_name}",
        f"URL: {b.url or '-'}",
        f"Target audience: {b.audience or '-'}",
        f"Voice: {b.voice}",
        f"Language (narration, on-screen text, subtitles): {languages.name(b.language)}",
        f"Uploaded files: {', '.join(b.files) or '-'}",
        f"What to cover:\n{b.topics}",
    ]
    return "\n".join(lines)


def _mode_extras(project: Project, clips: dict[str, dict] | None) -> tuple[str, dict[str, Any]]:
    """Extra prompt text and run_session kwargs that depend on the mode (clip frames, readable code repo)."""
    b = project.brief()
    text, kw = "", {}
    if b.mode == "clips" and clips is not None:
        text = ("\n\nUploaded clips (durations in seconds). Look at the frames with the Read tool, pick the cuts that fit the concept and order them. "
                "Every scene must be type='clip' and contain clip (file name), start, end (s); "
                "never use the same part of a clip twice. Optionally choose a transition between scenes: "
                "transition (fade, slide, zoom, wipe) or default_transition at the top level.\n" + clipmod.manifest_text(clips))
        kw = {"builtin_tools": ["Read"], "max_turns": 25}
    elif b.mode in ("animated", "slides"):
        text = _look_text(b, clips)
        if b.mode == "slides":
            text = ("\n\nEvery scene must be type='animated' and contain the slide fields: layout, title and whatever the layout needs: "
                    "points / points_b / number / caption / image. Do not write HTML." + text)
    elif b.mode == "live_demo":
        text = ("\n\nScenes must be type='live' (optionally 'animated' for the opening/closing). "
                "Every live scene describes a short, concrete flow that can really be done in the app; the screen description contains steps that can actually be performed. "
                "Every scene starts independently: on the app's home page, logged in.")
        if b.repo_path:
            text += ("\nThe app's code repository is available read-only (Read/Glob/Grep). "
                     "Learn the real routes, screens and flows from it: " + b.repo_path)
            kw = {"builtin_tools": ["Read", "Glob", "Grep"], "add_dirs": [b.repo_path], "max_turns": 25}
    return text, kw


def _look_text(b, clips: dict[str, dict] | None) -> str:
    """Optional look fields the agent may use in animation / slide scenes (effects, transitions, video layers)."""
    text = ("\n\nOptional look fields (use them only when they really help): effect (fade-up, pop, typewriter, kenburns), "
            "transition (fade, slide, zoom, wipe) and default_transition at the top level.")
    images = [f for f in b.files if slides.is_image(f)]
    if images:
        text += "\nUploaded images (usable in the image field): " + ", ".join(images)
    if clips:
        text += ("\nUploaded videos; usable in a scene as a background/inset window with media: {clip, start, mode: background|inset}:\n"
                 + "\n".join(f"- {n}: {v['duration']} s" for n, v in clips.items()))
    return text


def _wants_clips(brief) -> bool:
    return brief.mode == "clips" or any(clipmod.is_video(f) for f in brief.files)


def _log_cb(project: Project):
    return lambda event, fields: project.log(event, **fields)


async def generate_storyboard(reg: Registry, project: Project, runner=agent.run_session) -> dict[str, Any]:
    """Ask the agent for a storyboard, validate it, retry once with the validation error, then save."""
    brief = project.brief()
    system, mcp = agent.session_for(reg, brief.mode, brief.concept_id)
    clips = await clipmod.analyze(project) if _wants_clips(brief) else None
    extra_text, extra_kw = _mode_extras(project, clips)
    parts = script_import.parse_script(brief.script) if brief.script.strip() else None
    lang = languages.name(brief.language)
    if parts is None:
        prompt = (
            "Produce a storyboard for the brief below. Scene ids are s1, s2, ... "
            "The scene durations should add up to roughly the target duration. "
            f"Write the narration in {lang}. "
            "Put terms the voiceover might mispronounce into flagged_terms. "
            "Return only JSON that matches the schema.\n\n" + _brief_text(project) + extra_text
        )
    else:
        prompt = (
            "The user supplied the narration; it is final and will be voiced word for word. Do NOT rewrite, shorten or "
            f"translate it. Return exactly {len(parts)} scenes, one per part below and in the same order (ids s1, s2, ...). "
            "Copy each part into 'narration' unchanged; your job is only the picture: visual, and the mode's other fields "
            "(layout/title/points, clip/start/end, effect, transition...). duration may be an estimate. "
            f"Narration language: {lang}. Return only JSON that matches the schema.\n\n"
            + _brief_text(project) + extra_text + "\n\nNarration parts:\n"
            + "\n".join(f"[{i}] " + (f"(section: {p['hint']}) " if p["hint"] else "") + p["narration"]
                        for i, p in enumerate(parts, 1))
        )
    project.log("storyboard_started")
    last_error = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        p = prompt if not last_error else f"{prompt}\n\nYour previous attempt was rejected: {last_error}\nFix it and produce it again."
        res = await runner(p, system, cwd=project.dir, output_schema=sb.STORYBOARD_SCHEMA,
                           mcp_servers=mcp, on_event=_log_cb(project), **extra_kw)
        try:
            raw = _extract_json(res)
            if parts is not None:
                try:
                    raw = script_import.apply_script(raw, parts)
                except ValueError as exc:
                    raise sb.StoryboardError(str(exc)) from None
            board = sb.build_storyboard(raw, brief, tolerance=1000 if parts is not None else 0.3,
                                        clips=clipmod.durations(clips) if clips is not None else None)
        except sb.StoryboardError as exc:
            last_error = str(exc)
            project.log("storyboard_rejected", attempt=attempt, reason=last_error)
            continue
        project.write_storyboard(board)
        project.log("storyboard_ready", scenes=len(board["scenes"]))
        return board
    raise sb.StoryboardError(f"No valid script after {MAX_ATTEMPTS} attempts: {last_error}")


async def rewrite_scene(reg: Registry, project: Project, scene_id: str, instruction: str,
                        runner=agent.run_session) -> dict[str, Any]:
    """Rewrite a single scene by the user's instruction; other scenes are untouched."""
    board = project.read_storyboard()
    if board is None:
        raise sb.StoryboardError("No script has been created yet.")
    brief = project.brief()
    scene = sb.find(board, scene_id)
    system, mcp = agent.session_for(reg, brief.mode, brief.concept_id)
    clips = await clipmod.analyze(project) if _wants_clips(brief) else None
    extra_text, extra_kw = _mode_extras(project, clips)
    prompt = (
        f"In the storyboard below, rewrite only scene '{scene_id}' according to the user's request. "
        f"Keep the same id; the narration stays in {languages.name(brief.language)}; return only this one scene as JSON.\n\n"
        f"User request: {instruction.strip()}\n\nBrief:\n{_brief_text(project)}\n\n"
        f"Full storyboard:\n{json.dumps(board['scenes'], ensure_ascii=False)}" + extra_text
    )
    project.log("scene_rewrite_started", scene=scene_id)
    res = await runner(prompt, system, cwd=project.dir, output_schema=sb.SCENE_SCHEMA,
                       mcp_servers=mcp, on_event=_log_cb(project), **extra_kw)
    raw = _extract_json(res)
    sb.replace_scene(board, scene_id, raw, brief.mode, clips=clipmod.durations(clips) if clips is not None else None)
    project.write_storyboard(board)
    project.log("scene_rewritten", scene=scene_id, version=scene["version"] + 1)
    return board
