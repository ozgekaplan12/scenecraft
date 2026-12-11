"""End-to-end production with a fake agent and silent fake voice. Needs real ffmpeg + Chromium."""
import asyncio
import json
import shutil

import pytest

from scenecraft.core import agent, env_check, tools
from scenecraft.core.pipeline import assemble, html_scene, production
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.pipeline import tts
from scenecraft.core.projects import Brief, Project

pytestmark = pytest.mark.skipif(
    not (tools.find_tool("ffmpeg") and tools.find_tool("ffprobe") and env_check.check_playwright().ok),
    reason="ffmpeg / Playwright Chromium not installed",
)

SCENE_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{{width:1920px;height:1080px;margin:0;overflow:hidden;background:{bg};font-family:system-ui,sans-serif}}
h1{{position:absolute;left:200px;top:400px;font-size:120px;color:#fff;margin:0;
animation:in calc(var(--d)*.3) calc(var(--d)*.1) both}}
@keyframes in{{from{{opacity:0;transform:translateY(60px)}}to{{opacity:1;transform:none}}}}
</style></head><body><h1>{title}</h1></body></html>"""


@pytest.fixture(autouse=True)
def fake_voice(monkeypatch):
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")


def make_board(project, narrations):
    brief = project.brief()
    raw = {"scenes": [{"id": f"s{i+1}", "type": "animated", "duration": 6, "visual": f"Screen {i+1}", "narration": n}
                      for i, n in enumerate(narrations)]}
    board = sb.build_storyboard(raw, brief, tolerance=5)
    sb.approve_all(board)
    project.write_storyboard(board)
    return board


class FakeAgent:
    def __init__(self):
        self.calls = 0

    async def __call__(self, prompt, system, **kw):
        self.calls += 1
        n = self.calls
        html = SCENE_HTML.format(bg=["#4338ca", "#047857", "#b45309"][n % 3], title=f"Scene {n} ✓ Crème brûlée, mañana, Straße")
        usage = {"input_tokens": 10, "output_tokens": 5}
        if kw.get("on_event"):
            kw["on_event"]("usage", {"cost_usd": 0.01, "usage": usage, "turns": 1})
        return agent.AgentResult("", {"html": html}, "x", 0.01, usage, 1)


@pytest.fixture
def setup(reg, tmp_path):
    project = Project.create(Brief(mode="animated", duration=60, product_name="Test", topics="t"), root=tmp_path / "p")
    board = make_board(project, ["Hello, this is the first scene. A short intro.", "In the second scene we show the features today.",
                                 "Last scene: thank you!"])
    return reg, project, board


def run(prod, **kw):
    return asyncio.run(prod.run(**kw))


def test_end_to_end_outputs_and_sync(setup):
    reg, project, board = setup
    fa = FakeAgent()
    prod = production.Production(reg, project, runner=fa)
    run(prod)
    assert prod.state["status"] == "done", prod.state["error"]
    assert fa.calls == 3

    final = project.dir / "output" / "final.mp4"
    srt = (project.dir / "output" / "subs.srt").read_text(encoding="utf-8")
    assert final.exists() and (project.dir / "output" / "transcript.txt").exists()

    # 1920x1080 @ 30fps H.264
    import subprocess
    info = subprocess.run([tools.require_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                           "stream=width,height,r_frame_rate,codec_name", "-of", "csv=p=0", str(final)],
                          capture_output=True, text=True).stdout.strip()
    assert info == "h264,1920,1080,30/1"

    # no drift: every clip has equal audio/video length and the final equals the sum
    total = 0.0
    for s in board["scenes"]:
        d = prod.state["scenes"][s["id"]]["duration"]
        sd = tools.probe_stream_durations(project.dir / "scenes" / s["id"] / "clip.mp4")
        assert abs(sd["video"] - d) < 0.1 and abs(sd["audio"] - d) < 0.1, (s["id"], sd, d)
        # scene length follows the voice, not the storyboard target
        assert abs(d - assemble.synced_duration(prod.state["scenes"][s["id"]]["voice_seconds"])) < 0.01
        total += d
    assert abs(tools.probe_duration(final) - total) < 0.25

    # subtitles: inside the video, rules respected, ordered
    blocks = [b for b in srt.strip().split("\n\n")]
    assert blocks and all(len(l) <= 42 for b in blocks for l in b.split("\n")[2:])
    assert all(len(b.split("\n")) - 2 <= 2 for b in blocks)
    assert "Hello" in srt and "thank you" in srt

    # log + totals
    events = [e["event"] for e in project.read_log()]
    assert "production_done" in events and events.count("step_done") >= 3 * 5
    assert prod.state["totals"]["agent_cost_usd"] == pytest.approx(0.03)
    assert prod.state["totals"]["tts_chars"] > 0


def test_resume_skips_finished_steps_and_reruns_only_changed_scene(setup):
    reg, project, board = setup
    fa = FakeAgent()
    run(production.Production(reg, project, runner=fa))
    mtimes = {s["id"]: (project.dir / "scenes" / s["id"] / "video.mp4").stat().st_mtime_ns for s in board["scenes"]}

    fa2 = FakeAgent()
    prod2 = production.Production(reg, project, runner=fa2)
    run(prod2)
    assert fa2.calls == 0, "nothing should be regenerated"
    assert {s["id"]: (project.dir / "scenes" / s["id"] / "video.mp4").stat().st_mtime_ns for s in board["scenes"]} == mtimes

    # edit narration of s2 -> only s2 voice/sync/video/clip + final/subtitles rerun; no agent call (visual unchanged)
    b = project.read_storyboard()
    sb.edit_scene(b, "s2", narration="A completely different and noticeably longer narration text that keeps going for quite a while here.")
    sb.approve_all(b)
    project.write_storyboard(b)
    fa3 = FakeAgent()
    run(production.Production(reg, project, runner=fa3))
    assert fa3.calls == 0
    now = {s["id"]: (project.dir / "scenes" / s["id"] / "video.mp4").stat().st_mtime_ns for s in board["scenes"]}
    assert now["s1"] == mtimes["s1"] and now["s3"] == mtimes["s3"] and now["s2"] != mtimes["s2"]
    assert "completely different" in (project.dir / "output" / "subs.srt").read_text(encoding="utf-8")

    # edit visual of s3 -> agent regenerates only s3
    b = project.read_storyboard()
    sb.edit_scene(b, "s3", visual="A brand-new screen description")
    sb.approve_all(b)
    project.write_storyboard(b)
    fa4 = FakeAgent()
    run(production.Production(reg, project, runner=fa4))
    assert fa4.calls == 1


def test_interrupted_run_resumes(setup):
    reg, project, board = setup
    fa = FakeAgent()
    prod = production.Production(reg, project, runner=fa)

    calls = {"n": 0}
    real = prod.renderer

    async def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return await real(*a, **kw)

    prod.renderer = flaky
    with pytest.raises(RuntimeError):
        run(prod)
    st = project.read_json("production.json")
    assert st["status"] == "error" and st["scenes"]["s1"]["clip"]["status"] == "done"
    assert st["scenes"]["s2"]["video"]["status"] == "error"

    fa2 = FakeAgent()
    prod2 = production.Production(reg, project, runner=fa2)
    run(prod2)
    assert prod2.state["status"] == "done" and fa2.calls == 0
    assert (project.dir / "output" / "final.mp4").exists()


def test_cancel_marks_state_and_resume_works(setup):
    reg, project, _ = setup
    prod = production.Production(reg, project, runner=FakeAgent())
    real = prod.renderer

    async def cancelling(*a, **kw):
        prod.cancel()
        return await real(*a, **kw)

    prod.renderer = cancelling
    run(prod)
    assert prod.state["status"] == "stopped"
    prod2 = production.Production(reg, project, runner=FakeAgent())
    run(prod2)
    assert prod2.state["status"] == "done"


def test_requires_approval(setup):
    reg, project, _ = setup
    b = project.read_storyboard()
    sb.approve_scene(b, "s1", False)
    project.write_storyboard(b)
    with pytest.raises(sb.StoryboardError, match="s1"):
        run(production.Production(reg, project, runner=FakeAgent()))


def test_bad_html_is_rejected_and_retried(setup):
    reg, project, board = setup

    class Bad:
        calls = 0

        async def __call__(self, prompt, system, **kw):
            Bad.calls += 1
            html = "<html><body><img src='https://evil.test/x.png'>x</body></html>" if Bad.calls == 1 else SCENE_HTML.format(bg="#000", title="ok")
            return agent.AgentResult("", {"html": html}, "x", 0, {}, 1)

    one = {"scenes": [board["scenes"][0]]}
    p = asyncio.run(html_scene.generate_scene_html(reg, project, board, board["scenes"][0], None, Bad()))
    assert Bad.calls == 2 and p.exists()
    assert html_scene.check_html("<html>a</html>") is not None  # no var(--d)


def test_preflight_reports_missing_key(reg, monkeypatch):
    monkeypatch.delenv("SCENECRAFT_TTS")
    assert any("ElevenLabs" in p for p in production.preflight(reg))
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")
    assert production.preflight(reg) == []


def test_static_scene_is_flagged_not_fatal(setup, tmp_path):
    from scenecraft.core.pipeline import render
    html = tmp_path / "s.html"
    html.write_text("<!doctype html><html><body style='width:1920px;height:1080px'><h1>Static</h1></body></html>", encoding="utf-8")
    info = asyncio.run(render.render_scene(html, 1.0, tmp_path / "o.mp4"))
    assert info["animated"] is False and info["frames"] == 30
    empty = tmp_path / "e.html"
    empty.write_text("<!doctype html><html><body></body></html>", encoding="utf-8")
    with pytest.raises(render.RenderError, match="empty"):
        asyncio.run(render.render_scene(empty, 1.0, tmp_path / "e.mp4"))


def test_invalidate_regenerates_only_that_scene(setup):
    reg, project, board = setup
    run(production.Production(reg, project, runner=FakeAgent()))
    m = {s["id"]: (project.dir / "scenes" / s["id"] / "video.mp4").stat().st_mtime_ns for s in board["scenes"]}
    fa = FakeAgent()
    prod = production.Production(reg, project, runner=fa)
    prod.invalidate("s2")
    run(prod, only=["s2"])
    assert fa.calls == 1 and prod.state["status"] == "done"
    now = {s["id"]: (project.dir / "scenes" / s["id"] / "video.mp4").stat().st_mtime_ns for s in board["scenes"]}
    assert now["s2"] != m["s2"] and now["s1"] == m["s1"] and now["s3"] == m["s3"]


def test_dead_run_is_reported_as_interrupted(setup):
    reg, project, _ = setup
    st = production._new_state()
    st["status"] = "running"
    st["scenes"]["s1"] = {n: production._slot() for n in production.SCENE_STEPS}
    st["scenes"]["s1"]["video"]["status"] = "running"
    project.write_json("production.json", st)
    loaded = production.load_state(project)
    assert loaded["status"] == "interrupted" and loaded["scenes"]["s1"]["video"]["status"] == "pending"
