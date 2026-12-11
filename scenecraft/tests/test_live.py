"""Phase 4: live demo. Real Chromium + ffmpeg against a tiny local web app; the agent is replaced by scripted actions."""
import asyncio
import json
import os
import subprocess
import sys

import pytest

from scenecraft.core import agent, env_check, tools
from scenecraft.core.pipeline import live_scene, production, video_ops
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.pipeline.live import runtime
from scenecraft.core.pipeline.live.replay_gen import build_replay
from scenecraft.core.pipeline.live.session import BrowserSession, SessionError
from scenecraft.core.projects import Brief, Project
from scenecraft.tests.demo_server import DemoApp

needs_tools = pytest.mark.skipif(
    not (tools.find_tool("ffmpeg") and tools.find_tool("ffprobe") and env_check.check_playwright().ok),
    reason="ffmpeg / Playwright Chromium not installed")

CREDS = {"username": "demo", "password": "demo123"}
LOGIN = [
    {"op": "fill_secret", "target": {"by": "label", "value": "User name"}, "which": "username"},
    {"op": "fill_secret", "target": {"by": "label", "value": "Password"}, "which": "password"},
    {"op": "click", "target": {"by": "role", "value": "button", "name": "Log in"}},
]
SCENE = [
    {"op": "fill", "target": {"by": "placeholder", "value": "Type a new task"}, "text": "Prepare the report"},
    {"op": "click", "target": {"by": "role", "value": "button", "name": "Add"}},
    {"op": "wait", "seconds": 1},
    {"op": "zoom", "target": {"by": "text", "value": "Prepare the report"}, "scale": 1.5},
    {"op": "click", "target": {"by": "label", "value": "Prepare the report done"}},
    {"op": "zoom_reset"},
    {"op": "click", "target": {"by": "role", "value": "button", "name": "Completed"}},
]


@pytest.fixture
def demo():
    app = DemoApp().start()
    yield app
    app.stop()


# ---- pure planning (no browser) -------------------------------------------------
def test_plan_cuts_removes_prelude_and_long_idle_only():
    cuts = video_ops.plan_cuts([[0, 3.0], [5.0, 5.5], [8.0, 10.0]], total=14.0)
    assert cuts == [(0.0, 3.0), (8.25, 10.0)]  # 0.5 s idle is kept; 2 s idle keeps 0.25 s
    assert video_ops.kept_duration(14.0, cuts) == pytest.approx(14 - 3.0 - 1.75)


def test_plan_retime_limits_speed_and_extends_or_holds():
    assert video_ops.plan_retime(10, 10) == (1.0, 10)
    assert video_ops.plan_retime(15, 10) == (1.5, 10)          # 1.5x fits exactly
    speed, final = video_ops.plan_retime(30, 10)               # too long even at 1.5x -> scene extended
    assert speed == 1.5 and final == 20
    speed, final = video_ops.plan_retime(4, 10)                # too short -> 0.8x then hold last frame
    assert speed == 0.8 and final == 10


@needs_tools
def test_ffmpeg_trim_retime_and_cut(tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run([tools.require_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=size=1280x720:rate=25", "-t", "8", "-pix_fmt", "yuv420p", str(src)], check=True)
    out = tmp_path / "trim.mp4"
    asyncio.run(video_ops.trim_to_mp4(src, [(0.0, 2.0), (5.0, 6.0)], out))
    assert tools.probe_duration(out) == pytest.approx(5.0, abs=0.15)
    info = tools.probe_media(out)
    assert (info["width"], info["height"]) == (1920, 1080)

    fitted = tmp_path / "fit.mp4"
    asyncio.run(video_ops.retime(out, fitted, 1.0, 7.0))       # shorter source: last frame is held
    assert tools.probe_duration(fitted) == pytest.approx(7.0, abs=0.1)
    fast = tmp_path / "fast.mp4"
    asyncio.run(video_ops.retime(out, fast, 1.5, 3.4))
    assert tools.probe_duration(fast) == pytest.approx(3.4, abs=0.1)

    seg = tmp_path / "seg.mp4"
    asyncio.run(video_ops.cut_segment(src, 1.0, 4.0, seg))
    assert tools.probe_duration(seg) == pytest.approx(3.0, abs=0.15)


# ---- browser session ---------------------------------------------------------------
@needs_tools
def test_session_guards_and_records_only_successful_actions(demo):
    async def go():
        s = BrowserSession(demo.url, LOGIN, CREDS)
        await s.start()
        try:
            assert "My tasks" in await s.snapshot()
            with pytest.raises(SessionError, match="own URLs"):
                await s.act({"op": "goto", "url": "https://example.com/"})
            with pytest.raises(SessionError, match="not found"):
                await s.act({"op": "click", "target": {"by": "text", "value": "Missing button"}})
            with pytest.raises(SessionError, match="matched"):
                await s.act({"op": "click", "target": {"by": "role", "value": "button"}})
            with pytest.raises(SessionError, match="Invalid target"):
                await s.act({"op": "click", "target": {"by": "xpath", "value": "//a"}})
            with pytest.raises(SessionError, match="which"):
                await s.act({"op": "fill_secret", "target": {"by": "label", "value": "x"}, "which": "token"})
            assert s.actions == []                       # failures leave no trace
            await s.act(SCENE[0])
            await s.act(SCENE[1])
            assert [a["op"] for a in s.actions] == ["fill", "click"]
            assert (await s.screenshot())[:2] == b"\xff\xd8"  # JPEG
        finally:
            await s.close()

    asyncio.run(go())
    assert demo.types().count("login") == 1 and "add" in demo.types()


@needs_tools
def test_replay_repeats_the_flow_and_hides_login(demo, tmp_path):
    # explore: the same actions the agent would have chosen
    async def explore():
        s = BrowserSession(demo.url, LOGIN, CREDS)
        await s.start()
        try:
            for a in SCENE:
                await s.act(a)
            return list(s.actions)
        finally:
            await s.close()

    actions = asyncio.run(explore())
    assert len(actions) == len(SCENE)
    explored = demo.types()
    demo.events.clear()

    replay = tmp_path / "replay.py"
    code = build_replay("s1", demo.url, actions, LOGIN)
    replay.write_text(code, encoding="utf-8")
    assert "fill_secret" in code and "DEMO_PASS" in code and "demo123" not in code

    # run replay.py completely on its own (separate process, credentials only through env)
    env = {**os.environ, "DEMO_USER": "demo", "DEMO_PASS": "demo123"}
    proc = subprocess.run([sys.executable, str(replay), "--out", str(tmp_path / "rec")], env=env, capture_output=True,
                          text=True, timeout=180)
    assert proc.returncode == 0, proc.stderr[-800:]
    rec = tmp_path / "rec"
    assert (rec / "raw.webm").stat().st_size > 10_000
    trim = json.loads((rec / "trim.json").read_text())
    assert trim["prelude_end"] > 0.5 and trim["dead"][0][0] == 0.0

    replayed = demo.types()
    assert replayed.count("login") == 1
    assert [t for t in replayed if t in ("add", "toggle")] == [t for t in explored if t in ("add", "toggle")]  # same flow

    # normalise: the hidden prelude (open app + login) is cut out of the video
    total = tools.probe_duration(rec / "raw.webm")
    cuts = video_ops.plan_cuts(trim["dead"], total)
    out = tmp_path / "source.mp4"
    asyncio.run(video_ops.trim_to_mp4(rec / "raw.webm", cuts, out))
    natural = tools.probe_duration(out)
    assert natural < total - trim["prelude_end"] + 0.4 and natural > 3
    info = tools.probe_media(out)
    assert (info["width"], info["height"]) == (1920, 1080)


def test_replay_source_is_valid_python_and_self_contained():
    code = build_replay("s9", "http://x.test/", [{"op": "wait", "seconds": 1}], [])
    compile(code, "replay.py", "exec")
    assert "from scenecraft" not in code and "import scenecraft" not in code     # no dependency on this app
    assert code.count("from __future__") == 0


# ---- production with live scenes -----------------------------------------------------
@pytest.fixture
def live_setup(reg, tmp_path, demo, monkeypatch):
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")
    brief = Brief(mode="live_demo", duration=30, product_name="Task Board", topics="Sign-in and adding a task",
                  url=demo.url, demo_user="demo")
    project = Project.create(brief, root=tmp_path / "p", demo_password="demo123")
    raw = {"scenes": [
        {"id": "s1", "type": "animated", "duration": 6, "visual": "Opening", "narration": "Welcome to the task board."},
        {"id": "s2", "type": "live", "duration": 12, "visual": "Add a new task and complete it",
         "narration": "Type a new task, add it and mark it as done."},
    ]}
    board = sb.build_storyboard(raw, brief, tolerance=5)
    sb.approve_all(board)
    project.write_storyboard(board)
    return reg, project, demo


def make_live(reg, project, *, verify=(True, ""), calls=None):
    calls = calls if calls is not None else {"explore": 0, "verify": 0, "feedback": []}

    async def login_fn(project, on_event):
        project.write_json("login.json", LOGIN)
        return LOGIN

    async def explorer(project, board, scene, login_actions, feedback, on_event):
        calls["explore"] += 1
        calls["feedback"].append(feedback)
        assert login_actions == LOGIN
        return SCENE

    async def verifier(project, scene, source, on_event):
        calls["verify"] += 1
        assert source.exists()
        return verify

    return live_scene.LiveScenes(reg, explorer=explorer, verifier=verifier, login_fn=login_fn), calls


class HtmlAgent:
    """Stands in for the agent on the animated opening scene."""
    async def __call__(self, prompt, system, **kw):
        html = ("<!doctype html><html><head><meta charset='utf-8'><style>html,body{width:1920px;height:1080px;margin:0;background:#4f46e5}"
                "h1{color:#fff;font-size:120px;margin:300px 200px;animation:i calc(var(--d)*.3) both}@keyframes i{from{opacity:0}to{opacity:1}}"
                "</style></head><body><h1>Task Board</h1></body></html>")
        return agent.AgentResult("", {"html": html}, "x", 0, {}, 1)


@needs_tools
def test_live_mode_end_to_end(live_setup):
    reg, project, demo = live_setup
    live, calls = make_live(reg, project)
    prod = production.Production(reg, project, runner=HtmlAgent(), live=live)
    asyncio.run(prod.run())
    assert prod.state["status"] == "done", prod.state["error"]
    assert calls["explore"] == 1 and calls["verify"] == 1
    assert prod.state["login"]["status"] == "done"
    assert prod.state["warnings"] == {}

    s2 = project.dir / "scenes" / "s2"
    assert (s2 / "replay.py").exists() and (s2 / "source.mp4").exists() and (s2 / "video.mp4").exists()
    assert "demo123" not in (s2 / "replay.py").read_text(encoding="utf-8")
    assert not any("demo123" in str(e) for e in project.read_log())
    # the password only exists in the keyring
    assert "demo123" not in (project.dir / "brief.json").read_text(encoding="utf-8")

    # footage was fitted to the voice: scene duration == clip duration, no drift
    sc = prod.state["scenes"]["s2"]
    sd = tools.probe_stream_durations(s2 / "clip.mp4")
    assert abs(sd["video"] - sc["duration"]) < 0.15 and abs(sd["audio"] - sc["duration"]) < 0.15
    assert 0.8 <= sc["speed"] <= 1.5
    final = project.dir / "output" / "final.mp4"
    total = sum(prod.state["scenes"][s]["duration"] for s in ("s1", "s2"))
    assert tools.probe_duration(final) == pytest.approx(total, abs=0.3)

    # resume: nothing is explored or recorded again
    live2, calls2 = make_live(reg, project)
    prod2 = production.Production(reg, project, runner=HtmlAgent(), live=live2)
    asyncio.run(prod2.run())
    assert calls2["explore"] == 0 and calls2["verify"] == 0


@needs_tools
def test_mismatch_rerecords_twice_then_warns_user(live_setup):
    reg, project, demo = live_setup
    live, calls = make_live(reg, project, verify=(False, "No task list on screen"))
    prod = production.Production(reg, project, runner=HtmlAgent(), live=live)
    asyncio.run(prod.run())
    assert calls["explore"] == 3 and calls["verify"] == 3             # 1 recording + at most 2 re-records
    assert calls["feedback"] == ["", "No task list on screen", "No task list on screen"]
    assert prod.state["status"] == "done"                               # production still completes
    assert "s2" in prod.state["warnings"] and "task list" in prod.state["warnings"]["s2"]
    assert (project.dir / "output" / "final.mp4").exists()


def test_preflight_live_checks(reg, tmp_path, fake_keyring, monkeypatch):
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")
    brief = Brief(mode="live_demo", duration=30, product_name="X", topics="t", url="http://127.0.0.1:9/", demo_user="demo")
    project = Project.create(brief, root=tmp_path / "p", demo_password="pw")
    probs = production.preflight(reg, "live_demo", project)
    assert any("Cannot reach" in p for p in probs)
    fake_keyring.store.clear()
    assert any("password" in p for p in production.preflight(reg, "live_demo", project))


def test_demo_password_required_and_kept_out_of_brief(tmp_path, fake_keyring):
    from scenecraft.core.projects import BriefError
    b = Brief(mode="live_demo", duration=30, product_name="X", topics="t", url="https://x.test", demo_user="u")
    with pytest.raises(BriefError, match="password"):
        Project.create(b, root=tmp_path / "p")
    p = Project.create(b, root=tmp_path / "p", demo_password="s3cret")
    assert "s3cret" not in (p.dir / "brief.json").read_text(encoding="utf-8")
    assert p.demo_creds() == {"username": "u", "password": "s3cret"}
    assert not any("s3cret" in line for line in (p.dir / "log.jsonl").read_text(encoding="utf-8").splitlines())
