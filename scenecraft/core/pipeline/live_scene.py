"""Live demo scenes: the agent drives the app, Scenecraft turns the actions into replay.py, records it,
checks the footage against the storyboard and re-records (at most twice) when it does not match."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

from scenecraft.core import agent, tools
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.pipeline import video_ops
from scenecraft.core.pipeline.live import tools as live_tools
from scenecraft.core.pipeline.live.replay_gen import build_replay
from scenecraft.core.pipeline.live.session import BrowserSession, SessionError
from scenecraft.core.projects import Project
from scenecraft.core.registry import Registry

MAX_RERECORDS = 2
EXPLORE_TURNS = 70

VERIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"match": {"type": "boolean"}, "reason": {"type": "string"}},
    "required": ["match", "reason"],
}

CONTRACT = """Rules:
- Do every step like a human, in an order the viewer can follow. Use at most 14 actions; no needless browsing.
- First get to know the page with snapshot; pick targets by role/name or label/placeholder (avoid brittle CSS selectors).
- After an important result, `wait` 1-2 s; `zoom` on the element to highlight, then `zoom_reset`.
- Only perform this scene's flow; no deletions or irreversible actions. Do not leave the app.
- Never type the password or user name yourself; use `fill_secret`.
- When done, make sure the result is visible on screen and call `finish`."""


class LiveError(RuntimeError):
    """A live scene could not be produced (message is user-facing)."""


def replay_path(project: Project, scene_id: str) -> Path:
    return project.dir / "scenes" / scene_id / "replay.py"


def _load_module(path: Path):
    spec = importlib.util.spec_from_file_location(f"scenecraft_replay_{path.parent.name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _explore(reg: Registry, project: Project, prompt: str, login_actions: list[dict], creds: dict | None,
                   runner, on_event, headless: bool = True) -> list[dict]:
    brief = project.brief()
    session = BrowserSession(brief.url, login_actions, creds, headless=headless)
    finished = live_tools.Finished()
    try:
        await session.start()
    except SessionError as exc:
        raise LiveError(str(exc)) from None
    try:
        system, _ = agent.session_for(reg, brief.mode, brief.concept_id)
        server = live_tools.build_server(session, finished)
        await runner(prompt, system, cwd=project.dir, mcp_servers={live_tools.SERVER_NAME: server},
                     allowed_tools=live_tools.TOOL_NAMES, max_turns=EXPLORE_TURNS, on_event=on_event)
    finally:
        await session.close()
    if not finished.done:
        raise LiveError("The agent did not finish the scene (finish was not called).")
    return list(session.actions)


async def learn_login(reg: Registry, project: Project, runner=agent.run_session, on_event=None,
                      headless: bool = True) -> list[dict]:
    """Have the agent log in once; the recorded actions become the hidden prelude of every live scene."""
    creds = project.demo_creds()
    if not creds:
        return []
    prompt = ("Log in to the demo app. Enter the user name and password with `fill_secret`, click the login button, "
              "check that the login succeeded (a logged-in screen) and call `finish`.\n\n" + CONTRACT)
    actions = await _explore(reg, project, prompt, [], creds, runner, on_event, headless)
    # the login is a hidden prelude: keep only what is needed to get in, drop show-off steps (waits, zooms...)
    actions = [a for a in actions if a["op"] not in ("wait", "zoom", "zoom_reset", "hover", "scroll")]
    if not any(a["op"] == "fill_secret" for a in actions):
        raise LiveError("Could not record the login flow (fill_secret was not used).")
    project.write_json("login.json", actions)
    return actions


def load_login(project: Project) -> list[dict]:
    return project.read_json("login.json") or []


async def explore_scene(reg: Registry, project: Project, board: dict, scene: dict, login_actions: list[dict],
                        feedback: str = "", runner=agent.run_session, on_event=None, headless: bool = True) -> list[dict]:
    brief = project.brief()
    prompt = (
        f"Perform scene '{scene['id']}' in the app; this flow will be recorded into the video.\n\n"
        f"What appears / happens on screen:\n{scene['visual']}\n\n"
        f"This scene's narration (the viewer will hear it; the flow must match it):\n{scene['narration']}\n\n"
        f"Product: {brief.product_name}. App URL: {brief.url}. The browser starts logged in, on the home page.\n\n"
        + CONTRACT)
    if feedback:
        prompt += f"\n\nThe previous recording was rejected: {feedback}\nFix that this time."
    return await _explore(reg, project, prompt, login_actions, project.demo_creds(), runner, on_event, headless)


async def record_replay(project: Project, scene_id: str, headless: bool = True) -> Path:
    """Run the scene's replay.py (exactly the file the user gets) and return the raw recording."""
    rp = replay_path(project, scene_id)
    out = rp.parent / "rec"
    creds = project.demo_creds() or {}
    saved = {k: os.environ.get(k) for k in ("DEMO_USER", "DEMO_PASS")}
    os.environ["DEMO_USER"], os.environ["DEMO_PASS"] = creds.get("username", ""), creds.get("password", "")
    try:
        mod = _load_module(rp)
        return await mod.run(out, headless=headless)
    except Exception as exc:
        raise LiveError(f"Recording failed: {str(exc).splitlines()[0][:200]}") from None
    finally:
        for k, v in saved.items():  # never leave the password in the process environment
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


async def make_source(project: Project, scene_id: str) -> float:
    """raw.webm -> source.mp4 (idle time and the hidden login cut out). Returns the natural duration."""
    rec = replay_path(project, scene_id).parent / "rec"
    raw, trim = rec / "raw.webm", json.loads((rec / "trim.json").read_text(encoding="utf-8"))
    total = tools.probe_duration(raw)
    cuts = video_ops.plan_cuts(trim["dead"], total)
    out = replay_path(project, scene_id).parent / "source.mp4"
    await video_ops.trim_to_mp4(raw, cuts, out)
    return tools.probe_duration(out)


async def _verify(reg: Registry, project: Project, scene: dict, source: Path, runner, on_event) -> tuple[bool, str]:
    """Show the agent frames of the recording and ask whether they match the storyboard scene."""
    vdir = source.parent / "verify"
    vdir.mkdir(exist_ok=True)
    dur = tools.probe_duration(source)
    files = []
    for i, frac in enumerate((0.15, 0.5, 0.85), 1):
        f = vdir / f"f{i}.jpg"
        await tools.run_ffmpeg(["-ss", f"{dur * frac:.2f}", "-i", str(source), "-frames:v", "1", "-vf", "scale=960:-2", "-q:v", "4", str(f)])
        files.append(str(f.relative_to(project.dir)).replace("\\", "/"))
    prompt = (
        "Here are three frames from a demo video's scene recording. Look at them with the Read tool: " + ", ".join(files) + "\n\n"
        f"The scene's screen description:\n{scene['visual']}\n\nDo the frames show the flow in this description? "
        "If the app shows an error/empty screen/wrong page, match=false. Small differences in detail are acceptable. "
        "Return match and a short reason (in English).")
    system, _ = agent.session_for(reg, project.brief().mode, project.brief().concept_id)
    res = await runner(prompt, system, cwd=project.dir, output_schema=VERIFY_SCHEMA, builtin_tools=["Read"],
                       max_turns=8, on_event=on_event)
    out = res.structured if isinstance(res.structured, dict) else {}
    return bool(out.get("match")), str(out.get("reason", ""))


class LiveScenes:
    """Injectable collaborators (tests replace explorer/verifier; production uses the real ones)."""

    def __init__(self, reg: Registry, runner=agent.run_session, headless: bool = True, explorer=None, verifier=None,
                 login_fn=None):
        self.reg, self.runner, self.headless = reg, runner, headless
        self._login_fn = login_fn
        self.explorer = explorer or self._explore
        self.verifier = verifier or self._verify

    async def _explore(self, project, board, scene, login_actions, feedback, on_event):
        return await explore_scene(self.reg, project, board, scene, login_actions, feedback, self.runner, on_event, self.headless)

    async def _verify(self, project, scene, source, on_event):
        return await _verify(self.reg, project, scene, source, self.runner, on_event)

    async def login(self, project, on_event=None):
        if self._login_fn:
            return await self._login_fn(project, on_event)
        return await learn_login(self.reg, project, self.runner, on_event, self.headless)

    async def produce(self, project: Project, board: dict, scene: dict, on_event=None, cancelled=None) -> dict[str, Any]:
        """Explore -> replay.py -> record -> source.mp4 -> verify; up to MAX_RERECORDS re-records."""
        login_actions = load_login(project)
        brief = project.brief()
        feedback, warning = "", ""
        for attempt in range(1 + MAX_RERECORDS):
            if cancelled and cancelled():
                from scenecraft.core.pipeline.render import Cancelled
                raise Cancelled()
            actions = await self.explorer(project, board, scene, login_actions, feedback, on_event)
            rp = replay_path(project, scene["id"])
            rp.parent.mkdir(parents=True, exist_ok=True)
            rp.write_text(build_replay(scene["id"], brief.url, actions, login_actions), encoding="utf-8")
            await record_replay(project, scene["id"], self.headless)
            natural = await make_source(project, scene["id"])
            ok, reason = await self.verifier(project, scene, replay_path(project, scene["id"]).parent / "source.mp4", on_event)
            project.log("scene_verified", scene=scene["id"], attempt=attempt + 1, match=ok, reason=reason)
            if ok:
                return {"natural": round(natural, 2), "warning": "", "actions": len(actions), "attempts": attempt + 1}
            feedback, warning = reason, reason
        return {"natural": round(natural, 2), "warning": warning, "actions": len(actions), "attempts": 1 + MAX_RERECORDS}
