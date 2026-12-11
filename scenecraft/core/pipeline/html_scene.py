"""Step 4a: the agent writes one self-contained HTML/CSS scene per storyboard scene."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from scenecraft.core import agent, languages
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import Project
from scenecraft.core.registry import Registry

HTML_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"html": {"type": "string", "description": "Complete HTML document"}},
    "required": ["html"],
}
MAX_HTML = 200_000
_EXTERNAL = re.compile(r"""(?:src|href)\s*=\s*["']\s*(?:https?:)?//""", re.I)
_CSS_URL = re.compile(r"url\(\s*[\"']?\s*(?:https?:)?//", re.I)

CONTRACT = """Scenecraft contract (strict rules):
- Return a single, self-contained HTML document (<!doctype html>, <meta charset="utf-8">).
- Fixed size 1920×1080: html, body { width:1920px; height:1080px; margin:0; overflow:hidden }.
- Motion only through CSS animations (or the Web Animations API). The scene's total duration is given as `var(--d)`
  (e.g. 12s). Write every delay/duration relative to it: animation-delay: calc(var(--d) * 0.10);
  animation-duration: calc(var(--d) * 0.25). That way the timing scales by itself when the scene duration changes.
- Use animation-fill-mode: both on every animation; the final state stays on screen until the scene ends (hold the last 15%).
- No infinite loops (infinite).
- External resources are FORBIDDEN: no http(s) URLs, CDNs or Google Fonts. Font: system-ui, 'Segoe UI', Arial, sans-serif. Use inline SVG/CSS for pictures.
- On-screen text in {language}, UTF-8; legible (body text at least 36px, headings above 64px, high contrast).
- The narration is voiced separately; do not put subtitles or the narration text on screen. Show only the picture and short labels.
- The scene looks calm, professional and consistent; keep at least 96px of margin from the edges."""


def contract(language: str) -> str:
    """The scene contract with the on-screen text language filled in."""
    return CONTRACT.replace("{language}", languages.name(language))


def scene_html_path(project: Project, scene_id: str) -> Path:
    return project.dir / "scenes" / scene_id / "scene.html"


def check_html(html: str) -> str | None:
    """Reason the HTML is unusable, or None."""
    if len(html) > MAX_HTML:
        return "The HTML is too large."
    if not re.search(r"<html|<body|<!doctype", html, re.I):
        return "Not a valid HTML document."
    if _EXTERNAL.search(html) or _CSS_URL.search(html):
        return "An external resource (http/https) was used; the scene must be self-contained."
    if "var(--d)" not in html:
        return "The timing is not written in terms of var(--d)."
    return None


async def generate_scene_html(
    reg: Registry, project: Project, board: dict[str, Any], scene: dict[str, Any],
    style_reference: str | None = None, runner=agent.run_session, on_event=None,
) -> Path:
    brief = project.brief()
    system, mcp = agent.session_for(reg, brief.mode, brief.concept_id)
    idx = board["scenes"].index(scene) + 1
    parts = [
        f"Produce an HTML/CSS animation for scene '{scene['id']}' ({idx}/{len(board['scenes'])}).",
        contract(brief.language),
        f"Product: {brief.product_name}\nTarget audience: {brief.audience or '-'}",
        f"Scene type: {scene['type']}\nApproximate duration: {scene['duration']} s (the real duration is set by the voiceover)",
        f"What appears on screen:\n{scene['visual']}",
        f"This scene's narration (context only, do not put it on screen):\n{scene['narration']}",
        "Full script (context):\n" + "\n".join(f"- {s['id']}: {s['visual']}" for s in board["scenes"]),
    ]
    if style_reference:
        parts.append("The previous scene's HTML, for visual consistency (use the same color palette, type scale and layout language):\n"
                     + style_reference[:8000])
    prompt = "\n\n".join(parts)
    last_problem = ""
    for attempt in (1, 2):
        p = prompt if not last_problem else f"{prompt}\n\nYour previous attempt was rejected: {last_problem}\nFix it."
        res = await runner(p, system, cwd=project.dir, output_schema=HTML_SCHEMA, mcp_servers=mcp, on_event=on_event)
        html = res.structured.get("html") if isinstance(res.structured, dict) else None
        if not isinstance(html, str):
            last_problem = "The reply has no 'html' field."
            continue
        problem = check_html(html)
        if problem:
            last_problem = problem
            project.log("scene_html_rejected", scene=scene["id"], attempt=attempt, reason=problem)
            continue
        path = scene_html_path(project, scene["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        return path
    raise sb.StoryboardError(f"Could not produce valid HTML for {scene['id']}: {last_problem}")
