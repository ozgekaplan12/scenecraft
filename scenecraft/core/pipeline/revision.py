"""Revision requests ("shorten scene 3"): archive the current version, rewrite only the affected scene,
approve it (the user asked for the change) and let production re-run just that scene."""
from __future__ import annotations

import re
from typing import Any

from scenecraft.core import agent
from scenecraft.core.pipeline import scenario, versions
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import Project
from scenecraft.core.registry import Registry

ROUTE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"scene_id": {"type": "string"}, "instruction": {"type": "string"}},
    "required": ["scene_id", "instruction"],
}
_SCENE_REF = re.compile(r"\b(?:scene)\s*#?\s*(\d{1,3})\b", re.I)


class RevisionError(RuntimeError):
    """The revision cannot be applied (message is user-facing)."""


def _direct_scene(board: dict[str, Any], text: str) -> str | None:
    """'shorten scene 3' -> 's3' when that scene exists."""
    m = _SCENE_REF.search(text)
    if m and any(s["id"] == f"s{int(m.group(1))}" for s in board["scenes"]):
        return f"s{int(m.group(1))}"
    return None


async def route(reg: Registry, project: Project, board: dict[str, Any], text: str, runner=agent.run_session) -> str:
    """Which scene does a free-text request refer to? Explicit 'scene N' wins; otherwise the agent decides."""
    direct = _direct_scene(board, text)
    if direct:
        return direct
    brief = project.brief()
    system, _ = agent.session_for(reg, brief.mode, brief.concept_id)
    listing = "\n".join(f"- {s['id']}: {s['visual'][:90]} | {s['narration'][:90]}" for s in board["scenes"])
    res = await runner(
        "The user wants a change to a finished demo video. Which scene does it affect? "
        f"Request: {text}\n\nScenes:\n{listing}\n\nReturn scene_id and a short instruction (what will change).",
        system, cwd=project.dir, output_schema=ROUTE_SCHEMA, max_turns=4)
    sid = (res.structured or {}).get("scene_id") if isinstance(res.structured, dict) else None
    if not sid or not any(s["id"] == sid for s in board["scenes"]):
        raise RevisionError("Could not tell which scene the request is about. Mention the scene number (e.g. 'shorten scene 3').")
    return sid


async def prepare(reg: Registry, project: Project, text: str, scene_id: str | None = None,
                  runner=agent.run_session) -> dict[str, Any]:
    """Archive the current version, rewrite the scene, approve it. The caller then runs production for that scene only."""
    text = text.strip()
    if not text:
        raise RevisionError("Describe what should change.")
    board = project.read_storyboard()
    if board is None:
        raise RevisionError("This project has no script.")
    if scene_id is None:
        scene_id = await route(reg, project, board, text, runner)
    sb.find(board, scene_id)  # raises StoryboardError if unknown
    archived = versions.snapshot(project, text, scene_id)
    try:
        await scenario.rewrite_scene(reg, project, scene_id, text, runner)
    except BaseException:
        if archived is not None:
            versions.discard_last(project, archived)
        raise
    board = project.read_storyboard()
    sb.approve_scene(board, scene_id)  # the user asked for this change: no second approval needed
    project.write_storyboard(board)
    project.log("revision_requested", scene=scene_id, request=text, archived=archived)
    return {"scene_id": scene_id, "archived_version": archived, "new_version": versions.current_number(project)}
