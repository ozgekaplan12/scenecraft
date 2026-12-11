"""Slide deck mode, built-in effects, transitions and video layers inside scenes."""
import asyncio
import json
import subprocess

import pytest

from scenecraft.core import agent, env_check, tools
from scenecraft.core.pipeline import effects, production, scenario, slides
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import Brief, Project

needs_render = pytest.mark.skipif(
    not (tools.find_tool("ffmpeg") and tools.find_tool("ffprobe") and env_check.check_playwright().ok),
    reason="ffmpeg / Playwright Chromium not installed",
)


def brief(mode="slides", files=None):
    b = Brief(mode=mode, duration=30, product_name="Acme", topics="t")
    b.files = files if files is not None else []
    return b


def raw_scene(i=1, **kw):
    base = {"id": f"s{i}", "type": "animated", "duration": 15, "visual": "slide", "narration": "short narration text",
            "layout": "bullets", "title": "Heading", "points": ["one", "two"]}
    base.update(kw)
    return base


def board_of(*scenes, **kw):
    return sb.build_storyboard({"scenes": list(scenes), **kw}, brief(), tolerance=5)


# ---------------------------------------------------------------- storyboard validation
def test_old_storyboards_stay_valid_without_effect_fields():
    raw = {"scenes": [{"id": "s1", "type": "animated", "duration": 30, "visual": "v", "narration": "n"}]}
    board = sb.build_storyboard(raw, brief("animated"))
    s = board["scenes"][0]
    assert not {"effect", "transition", "media", "layout"} & set(s) and "default_transition" not in board
    assert effects.effective_transition(s, board) == "none"


def test_effect_and_transition_are_validated_enums():
    ok = board_of(raw_scene(1, effect="pop", transition="wipe"), raw_scene(2), default_transition="fade")
    assert ok["scenes"][0]["effect"] == "pop" and ok["scenes"][0]["transition"] == "wipe"
    assert ok["default_transition"] == "fade"
    assert effects.effective_transition(ok["scenes"][1], ok) == "fade"
    assert effects.effective_transition(ok["scenes"][0], ok) == "wipe"
    for bad in ({"effect": "explode"}, {"transition": "spin"}):
        with pytest.raises(sb.StoryboardError):
            board_of(raw_scene(1, **bad))
    with pytest.raises(sb.StoryboardError):
        board_of(raw_scene(1), default_transition="spin")


def test_slide_layouts_need_their_fields():
    for bad in (
        {"layout": "bullets", "points": []},
        {"layout": "two_column", "points": ["a"]},
        {"layout": "big_number"},
        {"layout": "image_caption"},
        {"layout": "mosaic"},
        {"title": ""},
        {"points": [str(i) for i in range(9)]},
    ):
        with pytest.raises(sb.StoryboardError):
            board_of(raw_scene(1, **bad))
    good = board_of(raw_scene(1, layout="big_number", number="%42", caption="faster", points=[]),
                    raw_scene(2, layout="two_column", points=["a"], points_b=["b"]),
                    raw_scene(3, layout="title", points=[]))
    assert [s["layout"] for s in good["scenes"]] == ["big_number", "two_column", "title"]


def test_slide_image_must_be_an_uploaded_image():
    s = raw_scene(1, layout="image_caption", image="logo.png", caption="x")
    with pytest.raises(sb.StoryboardError):
        sb.build_storyboard({"scenes": [s]}, brief(files=["other.png"]), tolerance=5)
    with pytest.raises(sb.StoryboardError):
        sb.build_storyboard({"scenes": [raw_scene(1, layout="image_caption", image="notes.txt", caption="x")]},
                            brief(files=["notes.txt"]), tolerance=5)
    ok = sb.build_storyboard({"scenes": [s]}, brief(files=["logo.png"]), tolerance=5)
    assert ok["scenes"][0]["image"] == "logo.png"


def test_media_layer_validation():
    clips = {"demo.mp4": 10.0}
    good = sb.build_storyboard({"scenes": [raw_scene(1, media={"clip": "demo.mp4", "start": 2, "mode": "inset"})]},
                               brief(), tolerance=5, clips=clips)
    assert good["scenes"][0]["media"] == {"clip": "demo.mp4", "start": 2.0, "mode": "inset"}
    for bad in ({"clip": "nope.mp4"}, {"clip": "demo.mp4", "start": 11}, {"clip": "demo.mp4", "mode": "tile"}, {"clip": ""}):
        with pytest.raises(sb.StoryboardError):
            sb.build_storyboard({"scenes": [raw_scene(1, media=bad)]}, brief(), tolerance=5, clips=clips)
    # a clip scene cannot also carry a video layer
    clip = {"id": "s1", "type": "clip", "duration": 3, "visual": "v", "narration": "n", "clip": "demo.mp4", "start": 0,
            "end": 3, "media": {"clip": "demo.mp4"}}
    with pytest.raises(sb.StoryboardError):
        sb.build_storyboard({"scenes": [clip]}, brief("clips", ["demo.mp4"]), tolerance=5, clips=clips)


def test_options_are_cosmetic_and_survive_a_rewrite():
    board = board_of(raw_scene(1), raw_scene(2))
    sb.approve_all(board)
    assert sb.set_scene_options(board, "s1", effect="typewriter", transition="zoom")
    assert board["status"] == "approved" and board["scenes"][0]["approval"] == sb.APPROVED  # no re-approval needed
    assert not sb.set_scene_options(board, "s1", effect="typewriter")
    sb.set_scene_options(board, "s1", transition="")
    assert "transition" not in board["scenes"][0] and board["scenes"][0]["effect"] == "typewriter"
    sb.set_default_transition(board, "slide")
    assert board["default_transition"] == "slide"
    sb.set_default_transition(board, None)
    assert "default_transition" not in board
    with pytest.raises(sb.StoryboardError):
        sb.set_scene_options(board, "s1", effect="boom")
    sb.replace_scene(board, "s1", raw_scene(1, title="New"), "slides")
    assert board["scenes"][0]["title"] == "New" and board["scenes"][0]["effect"] == "typewriter"


def test_edit_slide_resets_approval_only_on_content_change():
    board = board_of(raw_scene(1))
    sb.approve_all(board)
    sb.edit_slide(board, "s1", title="Heading")  # unchanged
    assert board["status"] == "approved"
    sb.edit_slide(board, "s1", title="Other", points=["x"])
    assert board["scenes"][0]["title"] == "Other" and board["scenes"][0]["points"] == ["x"]
    assert board["status"] == "draft" and board["scenes"][0]["approval"] == sb.PENDING
    with pytest.raises(sb.StoryboardError):
        sb.edit_slide(board, "s1", points=[])


# ---------------------------------------------------------------- slide HTML
def test_slide_html_escapes_text_and_is_self_contained():
    s = {"id": "s1", "layout": "bullets", "title": "<script>alert(1)</script> & co", "points": ["a<b", "c"]}
    html = slides.build_slide_html(s, "Acme")
    assert "<script" not in html and "&lt;script&gt;" in html and "a&lt;b" in html
    assert "http" not in html
    for layout, extra in (("title", {"caption": "alt"}), ("two_column", {"points_b": ["z"]}),
                          ("big_number", {"number": "3x", "caption": "c"}),
                          ("image_caption", {"image": "a b.png", "caption": "c"})):
        h = slides.build_slide_html({"id": "s1", "layout": layout, "title": "T", "points": ["p"], **extra}, "Acme")
        assert "T" in h and h.startswith("<!doctype html>")
    assert "../../uploads/a%20b.png" in slides.build_slide_html(
        {"id": "s1", "layout": "image_caption", "title": "T", "image": "a b.png"}, "Acme")


def test_each_product_gets_a_stable_accent():
    assert slides.accent_for("Acme") == slides.accent_for(" acme ")
    assert slides.accent_for("Acme") != slides.accent_for("Globex")


def test_effect_layers_are_injected_before_body_end():
    page = "<html><body><h1>x</h1></body></html>"
    assert effects.inject_layers(page, None, None) == page and effects.inject_layers(page, "none", None) == page
    out = effects.inject_layers(page, "pop", {"mode": "inset", "frames": 9})
    assert out.index("scenecraft-fx") < out.index("</body>") and "sx-inset" in out and "__sxMedia" in out
    with pytest.raises(ValueError):
        effects.clean_effect("spin")


# ---------------------------------------------------------------- registry + scenario (fake agent)
def test_slide_mode_has_its_skill_and_general_skills(reg):
    ids = [s.id for s in reg.skills_for_mode("slides")]
    assert "slide-layouts" in ids and "router" in ids and "script-writer" in ids
    assert "slide-layouts" not in [s.id for s in reg.skills_for_mode("animated")]
    assert "animation-builder" not in ids  # slides are drawn by the app, not by agent-written HTML


def test_slide_storyboard_from_fake_agent(reg, tmp_path):
    img = tmp_path / "logo.png"
    img.write_bytes(b"\x89PNG\r\n")
    project = Project.create(Brief(mode="slides", duration=30, product_name="Acme", topics="features"),
                             uploads={"logo.png": img}, root=tmp_path / "p")
    seen = {}

    async def fake(prompt, system, **kw):
        seen.update(prompt=prompt, system=system, schema=kw["output_schema"])
        data = {"default_transition": "fade", "scenes": [
            {"id": "s1", "type": "animated", "duration": 10, "visual": "opening", "narration": "Hello world.",
             "layout": "title", "title": "Acme", "caption": "Faster"},
            {"id": "s2", "type": "animated", "duration": 10, "visual": "logo", "narration": "This is our logo.",
             "layout": "image_caption", "title": "Brand", "caption": "Logo", "image": "logo.png", "effect": "kenburns"},
            {"id": "s3", "type": "animated", "duration": 10, "visual": "number", "narration": "A forty-two percent increase.",
             "layout": "big_number", "title": "Impact", "number": "%42", "caption": "increase"}]}
        return agent.AgentResult(json.dumps(data), data, "x", 0.0, {}, 1)

    board = asyncio.run(scenario.generate_storyboard(reg, project, runner=fake))
    assert board["mode"] == "slides" and board["default_transition"] == "fade"
    assert board["scenes"][1]["effect"] == "kenburns" and board["scenes"][2]["number"] == "%42"
    assert "Slide layouts" in seen["system"] and "logo.png" in seen["prompt"] and "layout" in seen["prompt"]
    assert "layout" in seen["schema"]["properties"]["scenes"]["items"]["properties"]
    assert project.read_storyboard()["scenes"][0]["title"] == "Acme"


# ---------------------------------------------------------------- real render (ffmpeg + Chromium)
def _ffmpeg(*args):
    subprocess.run([tools.require_tool("ffmpeg"), "-y", "-loglevel", "error", *args], check=True)


def _frame_size(video, t, out):
    _ffmpeg("-ss", str(t), "-i", str(video), "-frames:v", "1", "-update", "1", "-q:v", "3", str(out))
    return out.stat().st_size


@needs_render
def test_two_slide_deck_with_transition_renders_with_exact_length(reg, tmp_path, monkeypatch):
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")
    project = Project.create(Brief(mode="slides", duration=30, product_name="Acme", topics="t"), root=tmp_path / "p")
    board = sb.build_storyboard({"default_transition": "fade", "scenes": [
        raw_scene(1, layout="title", title="Hello Acme", points=[], caption="Subtitle", effect="pop",
                  narration="Hello and welcome today."),
        raw_scene(2, layout="big_number", title="Impact", points=[], number="%42", caption="faster", effect="typewriter",
                  transition="slide", narration="It got forty-two percent faster."),
    ]}, project.brief(), tolerance=5)
    sb.approve_all(board)
    project.write_storyboard(board)

    class NoAgent:
        async def __call__(self, *a, **k):  # slides are drawn from templates: the agent must never be called
            raise AssertionError("agent called for a slide")

    prod = production.Production(reg, project, runner=NoAgent())
    asyncio.run(prod.run())
    assert prod.state["status"] == "done", prod.state["error"]

    final = project.dir / "output" / "final.mp4"
    total = sum(prod.state["scenes"][s["id"]]["duration"] for s in board["scenes"])
    assert abs(tools.probe_duration(final) - total) < 0.25
    for s in board["scenes"]:
        d = prod.state["scenes"][s["id"]]["duration"]
        sd = tools.probe_stream_durations(project.dir / "scenes" / s["id"] / "clip.mp4")
        assert abs(sd["video"] - d) < 0.1 and abs(sd["audio"] - d) < 0.1
    assert "slide transition" in prod.state["scenes"]["s2"]["clip"]["detail"]  # scene override beats the default
    assert "transition" not in prod.state["scenes"]["s1"]["clip"]["detail"]  # first scene has nothing to blend from
    assert not (project.dir / "scenes" / "s1" / effects.FRAMES_DIR).exists()

    # changing only the transition re-makes that scene's clip and nothing else
    sb.set_scene_options(board, "s2", transition="zoom")
    project.write_storyboard(board)
    prod2 = production.Production(reg, project, runner=NoAgent())
    asyncio.run(prod2.run())
    assert prod2.state["scenes"]["s2"]["clip"]["detail"] == "zoom transition"
    assert prod2.state["scenes"]["s2"]["video"]["detail"] == prod.state["scenes"]["s2"]["video"]["detail"]
    assert abs(tools.probe_duration(final) - total) < 0.25


@needs_render
def test_video_layer_and_ken_burns_image_render(reg, tmp_path, monkeypatch):
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")
    clip, img = tmp_path / "demo.mp4", tmp_path / "pic.png"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-t", "2", "-pix_fmt", "yuv420p", str(clip))
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=800x600:rate=1", "-frames:v", "1", str(img))
    project = Project.create(Brief(mode="slides", duration=30, product_name="Acme", topics="t"),
                             uploads={"demo.mp4": clip, "pic.png": img}, root=tmp_path / "p")
    from scenecraft.core.pipeline import clips as clipmod
    durs = clipmod.durations(asyncio.run(clipmod.analyze(project)))
    board = sb.build_storyboard({"scenes": [
        raw_scene(1, layout="bullets", title="Plain", points=["one", "two"], narration="A plain slide here."),
        raw_scene(2, layout="bullets", title="Video", points=["one", "two"], narration="A video plays in the background here.",
                  media={"clip": "demo.mp4", "start": 0, "mode": "background"}),
        raw_scene(3, layout="image_caption", title="Photo", caption="caption", image="pic.png", effect="kenburns",
                  narration="The photo slowly zooms in here.", media={"clip": "demo.mp4", "mode": "inset"}),
    ]}, project.brief(), tolerance=5, clips=durs)
    sb.approve_all(board)
    project.write_storyboard(board)

    prod = production.Production(reg, project, runner=lambda *a, **k: None)
    asyncio.run(prod.run())
    assert prod.state["status"] == "done", prod.state["error"]
    v1, v2 = (project.dir / "scenes" / s / "video.mp4" for s in ("s1", "s2"))
    plain, layered = _frame_size(v1, 1.0, tmp_path / "a.jpg"), _frame_size(v2, 1.0, tmp_path / "b.jpg")
    assert layered > plain * 1.5, (plain, layered)  # the colourful test pattern is visible behind the slide
    # Ken Burns: the picture moves between the start and the end of the scene
    v3 = project.dir / "scenes" / "s3" / "video.mp4"
    d3 = prod.state["scenes"]["s3"]["duration"]
    assert _frame_size(v3, 0.1, tmp_path / "c.jpg") != _frame_size(v3, d3 - 0.2, tmp_path / "d.jpg")
    assert abs(tools.probe_duration(project.dir / "output" / "final.mp4")
               - sum(prod.state["scenes"][s]["duration"] for s in ("s1", "s2", "s3"))) < 0.25
