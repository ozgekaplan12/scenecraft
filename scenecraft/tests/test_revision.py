"""Phase 6: revisions and version history."""
import asyncio

import pytest

from scenecraft.core import agent, env_check, tools
from scenecraft.core.pipeline import production, revision, versions
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import Brief, Project
from scenecraft.tests.test_production import SCENE_HTML, make_board

pytestmark = pytest.mark.skipif(
    not (tools.find_tool("ffmpeg") and env_check.check_playwright().ok), reason="ffmpeg / Chromium not installed")


class Agent:
    """Dispatches by requested schema: HTML scene, rewritten scene, or revision routing."""
    def __init__(self, rewrite=None, route_to="s2", fail_rewrite=False):
        self.html_calls, self.rewrite_calls, self.route_calls = 0, [], 0
        self.rewrite, self.route_to, self.fail_rewrite = rewrite, route_to, fail_rewrite

    async def __call__(self, prompt, system, **kw):
        schema = kw.get("output_schema") or {}
        props = set(schema.get("properties", {}))
        if "html" in props:
            self.html_calls += 1
            return agent.AgentResult("", {"html": SCENE_HTML.format(bg="#4338ca", title=f"S{self.html_calls}")}, "x", 0, {}, 1)
        if props == {"scene_id", "instruction"}:
            self.route_calls += 1
            return agent.AgentResult("", {"scene_id": self.route_to, "instruction": "x"}, "x", 0, {}, 1)
        self.rewrite_calls.append(prompt)
        if self.fail_rewrite:
            raise agent.AgentError("boom")
        return agent.AgentResult("", self.rewrite, "x", 0, {}, 1)


@pytest.fixture(autouse=True)
def fake_voice(monkeypatch):
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")


@pytest.fixture
def produced(reg, tmp_path):
    project = Project.create(Brief(mode="animated", duration=60, product_name="Rev", topics="t"), root=tmp_path / "p")
    make_board(project, ["Hello, this is the first scene. Short intro.", "In the second scene we explain the features at length today.",
                         "Last scene: thank you!"])
    prod = production.Production(reg, project, runner=Agent())
    asyncio.run(prod.run())
    assert prod.state["status"] == "done"
    return reg, project


def test_snapshot_archives_everything_and_never_overwrites(produced):
    reg, project = produced
    assert versions.current_number(project) == 1 and versions.history(project) == []
    n = versions.snapshot(project, "first revision", "s2")
    assert n == 1 and versions.current_number(project) == 2
    v1 = project.dir / "versions" / "v1"
    assert (v1 / "output" / "final.mp4").read_bytes() == (project.dir / "output" / "final.mp4").read_bytes()
    assert (v1 / "storyboard.json").exists() and (v1 / "scenes" / "s2" / "scene.html").exists()
    assert not (v1 / "scenes" / "s1").exists()               # only the revised scene is archived
    assert versions.history(project)[0]["request"] == "first revision"
    n2 = versions.snapshot(project, "second", "s3")
    assert n2 == 2 and (project.dir / "versions" / "v1").exists()
    versions.discard_last(project, 2)
    assert versions.current_number(project) == 2 and not (project.dir / "versions" / "v2").exists()
    assert (project.dir / "versions" / "v1" / "output" / "final.mp4").exists()


def test_no_snapshot_before_first_output(reg, tmp_path):
    p = Project.create(Brief(mode="animated", duration=60, product_name="X", topics="t"), root=tmp_path / "p")
    assert versions.snapshot(p, "x") is None and versions.current_number(p) == 1


def test_revision_reruns_only_the_requested_scene_and_keeps_old_version(produced):
    reg, project = produced
    old_final = (project.dir / "output" / "final.mp4").read_bytes()
    board = project.read_storyboard()
    s1_mtime = (project.dir / "scenes" / "s1" / "video.mp4").stat().st_mtime_ns
    s3_mtime = (project.dir / "scenes" / "s3" / "video.mp4").stat().st_mtime_ns
    old_narration = sb.find(board, "s2")["narration"]

    new_scene = {"id": "s2", "type": "animated", "duration": 6, "visual": "New, shorter screen",
                 "narration": "Short and clear."}
    ag = Agent(rewrite=new_scene)
    info = asyncio.run(revision.prepare(reg, project, "shorten scene 2", runner=ag))
    assert info == {"scene_id": "s2", "archived_version": 1, "new_version": 2}
    assert ag.route_calls == 0                                  # "scene 2" was understood without the agent
    assert "shorten" in ag.rewrite_calls[0]

    board = project.read_storyboard()
    s2 = sb.find(board, "s2")
    assert s2["narration"] == "Short and clear." and s2["version"] == 2 and s2["approval"] == "approved"
    assert board["status"] == "approved"                       # revised scene was approved automatically
    archived = sb.find(__import__("json").loads((project.dir / "versions" / "v1" / "storyboard.json").read_text("utf-8")), "s2")
    assert archived["narration"] == old_narration and archived["version"] == 1

    ag2 = Agent()
    prod = production.Production(reg, project, runner=ag2)
    asyncio.run(prod.run(only=["s2"]))
    assert prod.state["status"] == "done", prod.state["error"]
    assert ag2.html_calls == 1                                    # visual changed -> only s2's artwork regenerated
    assert (project.dir / "scenes" / "s1" / "video.mp4").stat().st_mtime_ns == s1_mtime
    assert (project.dir / "scenes" / "s3" / "video.mp4").stat().st_mtime_ns == s3_mtime
    assert (project.dir / "output" / "final.mp4").read_bytes() != old_final
    assert (project.dir / "versions" / "v1" / "output" / "final.mp4").read_bytes() == old_final   # old version untouched
    assert "Short and clear" in (project.dir / "output" / "subs.srt").read_text(encoding="utf-8")
    assert tools.probe_duration(project.dir / "output" / "final.mp4") < tools.probe_duration(project.dir / "versions" / "v1" / "output" / "final.mp4")

    # a second revision creates v2 and keeps v1
    ag3 = Agent(rewrite={**new_scene, "narration": "Shorten it once more."})
    info = asyncio.run(revision.prepare(reg, project, "scene 2 a bit more", runner=ag3))
    assert info["archived_version"] == 2 and info["new_version"] == 3
    assert [h["version"] for h in versions.history(project)] == [1, 2]
    assert (project.dir / "versions" / "v1").exists() and (project.dir / "versions" / "v2").exists()


def test_revision_routes_free_text_through_the_agent(produced):
    reg, project = produced
    ag = Agent(rewrite={"id": "s3", "type": "animated", "duration": 5, "visual": "v", "narration": "New closing."}, route_to="s3")
    info = asyncio.run(revision.prepare(reg, project, "make the closing sentence warmer", runner=ag))
    assert ag.route_calls == 1 and info["scene_id"] == "s3"


def test_unroutable_or_empty_request_is_rejected_without_side_effects(produced):
    reg, project = produced
    with pytest.raises(revision.RevisionError, match="Describe"):
        asyncio.run(revision.prepare(reg, project, "   ", runner=Agent()))
    with pytest.raises(revision.RevisionError, match="Could not tell"):
        asyncio.run(revision.prepare(reg, project, "change something", runner=Agent(route_to="s99")))
    assert versions.history(project) == []


def test_failed_rewrite_leaves_no_phantom_version(produced):
    reg, project = produced
    before = project.read_storyboard()
    with pytest.raises(agent.AgentError):
        asyncio.run(revision.prepare(reg, project, "change scene 1", runner=Agent(fail_rewrite=True)))
    assert versions.history(project) == [] and not (project.dir / "versions" / "v1").exists()
    assert project.read_storyboard() == before
