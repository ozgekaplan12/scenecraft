"""Phase 5: 'Edit from clips' - uploaded clips are analysed, cut by the storyboard and joined with voice + subtitles."""
import asyncio
import subprocess

import pytest

from scenecraft.core import agent, env_check, tools
from scenecraft.core.pipeline import clips as clipmod
from scenecraft.core.pipeline import production, scenario
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import Brief, Project

pytestmark = pytest.mark.skipif(
    not (tools.find_tool("ffmpeg") and tools.find_tool("ffprobe") and env_check.check_playwright().ok),
    reason="ffmpeg / Playwright Chromium not installed")


def make_clip(path, seconds, color, size="1280x720", audio=True):
    cmd = [tools.require_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
           f"color=c={color}:s={size}:r=25"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]
    cmd += ["-t", str(seconds), "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True)
    return path


@pytest.fixture
def clips(reg, tmp_path, monkeypatch):
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")
    a = make_clip(tmp_path / "intro.mp4", 12, "red")
    b = make_clip(tmp_path / "feature.mp4", 9, "blue", size="1920x1080", audio=False)
    brief = Brief(mode="clips", duration=60, product_name="Clip Product", topics="Intro and feature tour")
    project = Project.create(brief, uploads={"intro.mp4": a, "feature.mp4": b}, root=tmp_path / "p")
    return reg, project


RAW = {"scenes": [
    {"id": "s1", "type": "clip", "duration": 5, "clip": "intro.mp4", "start": 2, "end": 7,
     "visual": "Opening screen", "narration": "First let's look at the app's home screen."},
    {"id": "s2", "type": "clip", "duration": 4, "clip": "feature.mp4", "start": 1, "end": 5,
     "visual": "Feature demo", "narration": "Now we use the new feature."},
]}


def runner_returning(payload, calls=None):
    async def run(prompt, system, **kw):
        if calls is not None:
            calls.append((prompt, kw))
        return agent.AgentResult("", payload, "x", 0.01, {}, 1)
    return run


def test_analysis_gives_durations_and_frames(clips):
    reg, project = clips
    data = asyncio.run(clipmod.analyze(project))
    assert data["intro.mp4"]["duration"] == pytest.approx(12, abs=0.2) and data["intro.mp4"]["has_audio"]
    assert data["feature.mp4"]["has_audio"] is False and data["feature.mp4"]["width"] == 1920
    frames = data["intro.mp4"]["frames"]
    assert len(frames) >= 5 and all((project.dir / f["file"]).stat().st_size > 500 for f in frames)
    again = asyncio.run(clipmod.analyze(project))       # cached
    assert again == data
    assert "intro.mp4" in clipmod.manifest_text(data) and frames[0]["file"] in clipmod.manifest_text(data)


@pytest.mark.parametrize("patch,msg", [
    ({"clip": "missing.mp4"}, "is not among the uploaded files"),
    ({"end": 40}, "clip length"),
    ({"start": 8, "end": 6}, "invalid cut range"),
    ({"clip": ""}, "file name"),
])
def test_clip_scene_validation(patch, msg):
    brief = Brief(mode="clips", duration=60, product_name="X", topics="t", files=["intro.mp4"])
    raw = {"scenes": [{**RAW["scenes"][0], "clip": "intro.mp4", **patch}]}
    with pytest.raises(sb.StoryboardError, match=msg):
        sb.build_storyboard(raw, brief, tolerance=9, clips={"intro.mp4": 12.0})


def test_clip_duration_follows_cut_and_edit_resets_approval():
    brief = Brief(mode="clips", duration=60, product_name="X", topics="t", files=["intro.mp4", "feature.mp4"])
    board = sb.build_storyboard(RAW, brief, tolerance=9, clips={"intro.mp4": 12.0, "feature.mp4": 9.0})
    assert [s["duration"] for s in board["scenes"]] == [5.0, 4.0]
    sb.approve_all(board)
    sb.edit_scene(board, "s1", start=3, end=9, clips={"intro.mp4": 12.0, "feature.mp4": 9.0})
    s1 = sb.find(board, "s1")
    assert (s1["start"], s1["end"], s1["duration"], s1["approval"]) == (3.0, 9.0, 6.0, "pending")
    with pytest.raises(sb.StoryboardError, match="exceeds"):
        sb.edit_scene(board, "s1", end=13, clips={"intro.mp4": 12.0})
    other = sb.build_storyboard({"scenes": [{**RAW["scenes"][0], "type": "animated"}]},
                                Brief(mode="animated", duration=5, product_name="X", topics="t"), tolerance=9)
    assert "clip" not in other["scenes"][0]


def test_storyboard_generation_shows_frames_to_agent(clips):
    reg, project = clips
    calls = []
    board = asyncio.run(scenario.generate_storyboard(reg, project, runner_returning(RAW, calls)))
    prompt, kw = calls[0]
    assert kw["builtin_tools"] == ["Read"]
    assert "intro.mp4" in prompt and "analysis/intro/t" in prompt.replace("\\", "/")
    assert [s["clip"] for s in board["scenes"]] == ["intro.mp4", "feature.mp4"]
    # an invented clip name is rejected and retried with the reason
    bad = {"scenes": [{**RAW["scenes"][0], "clip": "made-up.mp4"}]}
    calls2 = []
    asyncio.run(scenario.generate_storyboard(reg, project, runner_returning_seq([bad, RAW], calls2)))
    assert len(calls2) == 2 and "is not among the uploaded files" in calls2[1][0]


def runner_returning_seq(payloads, calls):
    async def run(prompt, system, **kw):
        calls.append((prompt, kw))
        return agent.AgentResult("", payloads.pop(0), "x", 0, {}, 1)
    return run


def test_clips_end_to_end(clips):
    reg, project = clips
    asyncio.run(scenario.generate_storyboard(reg, project, runner_returning(RAW)))
    board = project.read_storyboard()
    sb.approve_all(board)
    project.write_storyboard(board)

    prod = production.Production(reg, project, runner=runner_returning({}))
    asyncio.run(prod.run())
    assert prod.state["status"] == "done", prod.state["error"]
    for sid, expected in (("s1", 5.0), ("s2", 4.0)):
        d = project.dir / "scenes" / sid
        assert tools.probe_duration(d / "source.mp4") == pytest.approx(expected, abs=0.15)
        info = tools.probe_media(d / "source.mp4")
        assert (info["width"], info["height"]) == (1920, 1080)          # 1280x720 source is letter-boxed, not stretched
        assert not info["has_audio"]                                       # original clip audio is dropped
        sc = prod.state["scenes"][sid]
        sd = tools.probe_stream_durations(d / "clip.mp4")
        assert abs(sd["video"] - sc["duration"]) < 0.15 and abs(sd["audio"] - sc["duration"]) < 0.15
        assert 0.8 <= sc["speed"] <= 1.5
    final = project.dir / "output" / "final.mp4"
    total = sum(prod.state["scenes"][s]["duration"] for s in ("s1", "s2"))
    assert tools.probe_duration(final) == pytest.approx(total, abs=0.3)
    srt = (project.dir / "output" / "subs.srt").read_text(encoding="utf-8")
    assert "home screen" in srt and "new feature" in srt

    # changing one cut re-runs only that scene
    before = (project.dir / "scenes" / "s1" / "source.mp4").stat().st_mtime_ns
    b = project.read_storyboard()
    sb.edit_scene(b, "s2", start=2, end=6, clips={"intro.mp4": 12.0, "feature.mp4": 9.0})
    sb.approve_all(b)
    project.write_storyboard(b)
    prod2 = production.Production(reg, project, runner=runner_returning({}))
    asyncio.run(prod2.run())
    assert prod2.state["status"] == "done"
    assert (project.dir / "scenes" / "s1" / "source.mp4").stat().st_mtime_ns == before


def test_preflight_reports_missing_clip(clips):
    reg, project = clips
    (project.dir / "uploads" / "intro.mp4").unlink()
    assert any("intro.mp4" in p for p in production.preflight(reg, "clips", project))
