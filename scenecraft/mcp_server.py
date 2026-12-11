"""Scenecraft as an MCP server (stdio):  python -m scenecraft.mcp_server

Lets another agent or MCP client list Scenecraft projects, create a project from a brief and follow its progress.
It never starts a production, publishes a video or sends anything outside this computer: scripts are generated,
approved and produced inside the Scenecraft app, where the person using it sees and approves them.

stdout belongs to the protocol, so nothing in here may print; diagnostics go to stderr.
"""
from __future__ import annotations

from typing import Any

try:                                   # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:                    # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
    from mcp.server.fastmcp.exceptions import ToolError

from scenecraft.core import languages
from scenecraft.core.pipeline import production as prodmod
from scenecraft.core.pipeline import versions
from scenecraft.core.projects import DURATIONS, VOICES, Brief, BriefError, Project
from scenecraft.core.registry import MODES

mcp = _Server("scenecraft")

_STATUS_TEXT = {"idle": "not started", "running": "producing", "done": "done", "error": "failed",
                "interrupted": "interrupted", "stopped": "stopped"}


def _summary(project: Project) -> dict[str, Any]:
    brief = project.brief()
    board = project.read_storyboard()
    state = prodmod.load_state(project)
    if versions.has_output(project):
        stage = "finished"
    elif board is None:
        stage = "brief only (no script yet)"
    elif state["status"] == "idle":
        stage = "script approved, waiting to produce" if board.get("status") == "approved" else "script waiting for approval"
    else:
        stage = _STATUS_TEXT.get(state["status"], state["status"])
    return {"id": project.id, "product_name": brief.product_name, "mode": brief.mode, "language": brief.language,
            "stage": stage}


@mcp.tool()
def list_options() -> dict[str, Any]:
    """List what a brief can contain: video modes, allowed durations (seconds), voices and narration languages."""
    return {"modes": dict(MODES), "durations": sorted(DURATIONS), "voices": dict(VOICES),
            "languages": dict(languages.LANGUAGES)}


@mcp.tool()
def list_projects() -> list[dict[str, Any]]:
    """List Scenecraft projects on this computer, newest first, with the stage each one is in."""
    out = []
    for pid in Project.list_ids():
        try:
            out.append(_summary(Project(pid)))
        except Exception:               # a damaged project folder must not break the whole list
            out.append({"id": pid, "stage": "unreadable"})
    return out


@mcp.tool()
def get_status(project_id: str) -> dict[str, Any]:
    """Show where one project stands: stage, production progress (0-1), version and finished language variants.

    Args:
        project_id: The project id from list_projects or create_project.
    """
    try:
        project = Project(project_id)
    except BriefError as exc:
        raise ToolError(str(exc)) from None
    if not project.exists():
        raise ToolError("No such project.")
    info = _summary(project)
    board = project.read_storyboard()
    state = prodmod.load_state(project)
    info["scenes"] = len(board["scenes"]) if board else 0
    info["progress"] = round(prodmod.progress_fraction(state, board), 2) if board else 0.0
    info["error"] = state.get("error", "")
    if versions.has_output(project):
        from scenecraft.core.pipeline import dub as dubmod
        info["version"] = versions.current_number(project)
        info["dubbed_languages"] = dubmod.variants(project)
    return info


@mcp.tool()
def create_project(product_name: str, topics: str, mode: str = "animated", duration: int = 60,
                   language: str = "en", audience: str = "", url: str = "", voice: str = "female",
                   script: str = "") -> dict[str, Any]:
    """Create a Scenecraft project from a brief. It only saves the brief: open Scenecraft to generate and approve the script.

    Live app demos and clip editing need a demo password or uploaded clips, so they are created in the Scenecraft app.

    Args:
        product_name: Name of the product the video is about.
        topics: What the video should cover. May be empty only when a script is given.
        mode: "animated" (animated promo) or "slides" (slide deck). See list_options.
        duration: Target length in seconds; one of the durations from list_options.
        language: Narration language code from list_options, e.g. "en".
        audience: Who the video is for (optional).
        url: Product address (optional, https://...).
        voice: "female" (female) or "male" (male).
        script: Your own narration script; if given it is used word for word (optional).
    """
    if mode not in ("animated", "slides"):
        raise ToolError("Only 'animated' and 'slides' projects can be created here; use the Scenecraft app for the other modes.")
    brief = Brief(mode=mode, duration=duration, product_name=product_name, topics=topics, url=url.strip(),
                  audience=audience, voice=voice, language=language, script=script)
    try:
        project = Project.create(brief)
    except BriefError as exc:
        raise ToolError(str(exc)) from None
    return {**_summary(project), "next": "Open Scenecraft and use 'Script review' to generate and approve the script."}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
