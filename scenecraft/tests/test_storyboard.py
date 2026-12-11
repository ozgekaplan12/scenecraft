import asyncio
import json

import pytest

from scenecraft.core import agent
from scenecraft.core.pipeline import scenario
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import Brief, BriefError, Project


def make_brief(**kw):
    base = dict(mode="animated", duration=60, product_name="Sample Product", topics="Intro, features, closing")
    base.update(kw)
    return Brief(**base)


def raw_scenes(durations=(20, 20, 20), typ="animated"):
    return {"scenes": [
        {"id": f"s{i+1}", "type": typ, "duration": d, "visual": f"Screen {i+1}", "narration": f"Narration {i+1}",
         "flagged_terms": ["API"] if i == 0 else []}
        for i, d in enumerate(durations)]}


@pytest.fixture
def project(tmp_path):
    return Project.create(make_brief(), root=tmp_path / "p")


# ---- brief / project
def test_brief_validation():
    for kw, msg in [({"product_name": " "}, "Product name"), ({"topics": ""}, "Describe what"),
                    ({"mode": "x"}, "mode"), ({"duration": 7}, "duration"),
                    ({"url": "ftp://a"}, "http"), ({"mode": "live_demo"}, "address"),
                    ({"mode": "clips"}, "clip"), ({"voice": "robot"}, "voice")]:
        with pytest.raises(BriefError, match=msg):
            make_brief(**kw).validate()
    make_brief(mode="live_demo", url="https://x.test").validate()


def test_project_create_copies_uploads_and_writes_brief(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"data")
    p = Project.create(make_brief(mode="clips"), uploads={"clip.mp4": clip}, root=tmp_path / "p")
    assert (p.dir / "uploads" / "clip.mp4").read_bytes() == b"data"
    assert p.brief().files == ["clip.mp4"] and p.brief().product_name == "Sample Product"
    assert p.id in Project.list_ids(tmp_path / "p")


def test_invalid_brief_creates_nothing(tmp_path):
    with pytest.raises(BriefError):
        Project.create(make_brief(product_name=""), root=tmp_path / "p")
    assert not (tmp_path / "p").exists() or not list((tmp_path / "p").iterdir())


def test_project_id_rejects_path_traversal():
    with pytest.raises(BriefError):
        Project("../../etc")


# ---- storyboard validation
def test_build_storyboard_ok():
    b = sb.build_storyboard(raw_scenes(), make_brief())
    assert b["status"] == "draft" and len(b["scenes"]) == 3
    assert all(s["approval"] == "pending" for s in b["scenes"])


@pytest.mark.parametrize("raw,msg", [
    ({"scenes": []}, "no scenes"),
    (raw_scenes(typ="clip"), "not allowed"),
    (raw_scenes((100, 100, 100)), "120|Total"),
    (raw_scenes((5, 5, 5)), "Total duration"),
    ({"scenes": [{"id": "x", "type": "animated", "duration": 60, "visual": "a", "narration": "b"}]}, "Scene id"),
    ({"scenes": [{"id": "s1", "type": "animated", "duration": 60, "visual": "a"}]}, "missing"),
])
def test_build_storyboard_rejects(raw, msg):
    with pytest.raises(sb.StoryboardError, match=msg):
        sb.build_storyboard(raw, make_brief())


def test_duplicate_ids_rejected():
    raw = raw_scenes()
    raw["scenes"][1]["id"] = "s1"
    with pytest.raises(sb.StoryboardError, match="unique"):
        sb.build_storyboard(raw, make_brief())


# ---- approval gate / editing
def test_approval_gate():
    b = sb.build_storyboard(raw_scenes(), make_brief())
    with pytest.raises(sb.StoryboardError, match="s1, s2, s3"):
        sb.require_approved(b)
    sb.approve_scene(b, "s1")
    sb.approve_scene(b, "s2")
    assert b["status"] == "draft"
    with pytest.raises(sb.StoryboardError, match="s3"):
        sb.require_approved(b)
    sb.approve_all(b)
    sb.require_approved(b)
    assert b["status"] == "approved"
    with pytest.raises(sb.StoryboardError):
        sb.require_approved(None)


def test_editing_resets_approval():
    b = sb.build_storyboard(raw_scenes(), make_brief())
    sb.approve_all(b)
    sb.edit_scene(b, "s2", narration="New narration")
    assert sb.find(b, "s2")["approval"] == "pending" and sb.find(b, "s1")["approval"] == "approved"
    assert b["status"] == "draft" and sb.find(b, "s2")["narration"] == "New narration"
    sb.approve_all(b)
    sb.edit_scene(b, "s2", narration="New narration")  # unchanged -> still approved
    assert sb.find(b, "s2")["approval"] == "approved"
    with pytest.raises(sb.StoryboardError):
        sb.edit_scene(b, "s1", narration="  ")


# ---- agent flow with a fake runner
def fake_runner(responses, calls):
    async def run(prompt, system, **kw):
        calls.append((prompt, system, kw))
        r = responses.pop(0)
        return agent.AgentResult(text=r if isinstance(r, str) else "", structured=None if isinstance(r, str) else r,
                                 session_id="x", cost_usd=0.01, usage={"input_tokens": 1}, turns=1)
    return run


def test_generate_storyboard_saves_and_uses_registry_instruction(reg, project):
    reg.set_global_instruction("GLOBAL-XYZ")
    reg.set_skill_enabled("brand-kit", False)
    calls = []
    board = asyncio.run(scenario.generate_storyboard(reg, project, fake_runner([raw_scenes()], calls)))
    assert project.read_storyboard() == board
    system = calls[0][1]
    assert "GLOBAL-XYZ" in system and "# Skill: Brand kit" not in system
    assert "Sample Product" in calls[0][0]
    events = [e["event"] for e in project.read_log()]
    assert "storyboard_ready" in events


def test_generate_retries_once_with_reason_then_succeeds(reg, project):
    calls = []
    runner = fake_runner([raw_scenes((5, 5, 5)), raw_scenes()], calls)
    board = asyncio.run(scenario.generate_storyboard(reg, project, runner))
    assert len(calls) == 2 and "rejected" in calls[1][0] and "Total duration" in calls[1][0]
    assert len(board["scenes"]) == 3


def test_generate_fails_after_two_bad_answers_and_saves_nothing(reg, project):
    runner = fake_runner(["this is not json", {"scenes": []}], [])
    with pytest.raises(sb.StoryboardError):
        asyncio.run(scenario.generate_storyboard(reg, project, runner))
    assert project.read_storyboard() is None


def test_json_in_text_fallback(reg, project):
    runner = fake_runner(["here: " + json.dumps(raw_scenes())], [])
    assert len(asyncio.run(scenario.generate_storyboard(reg, project, runner))["scenes"]) == 3


def test_rewrite_only_changes_target_scene(reg, project):
    asyncio.run(scenario.generate_storyboard(reg, project, fake_runner([raw_scenes()], [])))
    board = project.read_storyboard()
    sb.approve_all(board)
    project.write_storyboard(board)
    new = {"id": "s2", "type": "animated", "duration": 15, "visual": "New screen", "narration": "Short narration"}
    calls = []
    out = asyncio.run(scenario.rewrite_scene(reg, project, "s2", "shorten", fake_runner([new], calls)))
    assert "shorten" in calls[0][0]
    assert sb.find(out, "s2")["narration"] == "Short narration" and sb.find(out, "s2")["version"] == 2
    assert sb.find(out, "s2")["approval"] == "pending"
    assert sb.find(out, "s1")["approval"] == "approved" and sb.find(out, "s1")["narration"] == "Narration 1"
    assert out["status"] == "draft"


# ---- agent helpers
def test_mcp_servers_only_connected_user_added(reg):
    reg.add_connection("my-mcp", "Mine", "stdio", "python server.py --x", needs_key=False)
    reg.add_connection("down-mcp", "Offline", "stdio", "no-such-command-123")
    reg.test_connection("my-mcp")
    reg.test_connection("down-mcp")
    reg.set_skill_connections("script-writer", ["my-mcp", "down-mcp"])
    servers = agent.mcp_servers_for(reg.active_connections("animated"))
    assert servers == {"my-mcp": {"type": "stdio", "command": "python", "args": ["server.py", "--x"]}}


def test_claude_env_from_keyring(fake_keyring):
    assert agent.claude_env() == {}
    from scenecraft.core import secrets
    secrets.set_secret(agent.CLAUDE_KEY_REF, "sk-ant-test")
    assert agent.claude_env() == {"ANTHROPIC_API_KEY": "sk-ant-test"}
