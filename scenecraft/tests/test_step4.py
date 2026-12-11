"""Step 4: narration language, voiceover from a script, dubbing, trim and merge. Real ffmpeg, fake agent + voice."""
import asyncio
import json
import re
import subprocess

import pytest

from scenecraft.core import agent, languages, tools
from scenecraft.core.pipeline import dub, merge, production, scenario, script_import, subtitles, trim, tts, versions
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import Brief, BriefError, Project

needs_ffmpeg = pytest.mark.skipif(not tools.find_tool("ffmpeg"), reason="ffmpeg not installed")


@pytest.fixture(autouse=True)
def fake_voice(monkeypatch):
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")


def make_video(path, seconds, audio=True, color="blue"):
    """A small real 1920x1080 @ 30 fps test video."""
    args = [tools.require_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
            f"color=c={color}:s=1920x1080:r=30:d={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}", "-c:a", "aac", "-shortest"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(args, check=True, capture_output=True)
    return path


# ---------------------------------------------------------------- languages / brief

def test_language_validation_and_brief_defaults(tmp_path):
    assert languages.validate("de") == "de" and languages.name("de") == "German"
    with pytest.raises(languages.LanguageError, match="Unsupported"):
        languages.validate("xx")
    with pytest.raises(BriefError, match="Unsupported"):
        Brief(mode="animated", duration=60, product_name="X", topics="t", language="xx").validate()
    # a new project defaults to English, an old brief.json without the field gets the default
    p = Project.create(Brief(mode="animated", duration=60, product_name="X", topics="t"), root=tmp_path)
    assert p.brief().language == "en"
    data = json.loads((p.dir / "brief.json").read_text(encoding="utf-8"))
    del data["language"], data["script"]
    (p.dir / "brief.json").write_text(json.dumps(data), encoding="utf-8")
    assert p.brief().language == "en" and p.brief().script == ""
    # a script replaces the topics
    Brief(mode="animated", duration=60, product_name="X", topics="", script="Hello there.").validate()
    with pytest.raises(BriefError, match="cover"):
        Brief(mode="animated", duration=60, product_name="X", topics="").validate()


def test_voice_choice_follows_language():
    voices = [{"id": "a", "name": "A", "gender": "female", "languages": ["en"]},
              {"id": "b", "name": "B", "gender": "male", "languages": ["de", "en"]},
              {"id": "c", "name": "C", "gender": "female", "languages": ["de"]}]
    assert tts.pick_voice(voices, "female", "de")["id"] == "c"      # language + gender
    assert tts.pick_voice(voices, "male", "de")["id"] == "b"
    assert tts.pick_voice(voices, "male", "fr")["id"] == "b"      # nobody speaks French: gender
    assert tts.pick_voice(voices, "female", None)["id"] == "a"


def test_whisper_stand_ins_with_and_without_a_language_parameter(tmp_path):
    seen = []

    def with_language(audio, language="tr"):
        seen.append(language)
        return [("a", 0.0, 0.1)]

    def without(audio):
        seen.append("none")
        return []

    assert subtitles.transcribe_with(with_language, tmp_path / "x.mp3", "de") == [("a", 0.0, 0.1)]
    assert subtitles.transcribe_with(without, tmp_path / "x.mp3", "de") == []
    assert seen == ["de", "none"]


def test_voice_setting_per_language_wins(reg, monkeypatch):
    monkeypatch.setattr(tts, "list_voices", lambda key: pytest.fail("should not be needed"))
    reg.set_setting("voice_id:female", "general")
    reg.set_setting("voice_id:female:de", "german-woman")
    assert tts.resolve_voice_id(reg, "female", "k", "de") == "german-woman"
    assert tts.resolve_voice_id(reg, "female", "k", "fr") == "general"


# ---------------------------------------------------------------- script import

def test_script_paragraphs_and_markdown_hints():
    text = ("# Intro\n\nWelcome to Acme, the fastest way to plan your week and keep your whole team in sync every day.\n\n"
            "## Features\n\n- **Plans** are shared with everyone on the team and update in real time for all of them.\n"
            "- Tasks can be assigned, commented and closed from your phone or from the web app.\n\n"
            "Thanks for watching and see you next time with plenty more tips for planning.")
    parts = script_import.parse_script(text)
    assert [p["hint"] for p in parts] == ["Intro", "Features", ""]
    assert parts[1]["narration"].startswith("Plans are shared")      # markdown marks removed
    assert "**" not in parts[1]["narration"] and "- " not in parts[1]["narration"]


def test_script_long_paragraph_is_split_at_sentences_and_short_ones_merge():
    sentence = "This sentence has exactly eight words in it. "
    long_para = sentence * 20                                          # 160 words
    parts = script_import.parse_script(long_para + "\n\nShort one.\n\nAnother short one.")
    assert all(len(p["narration"].split()) <= script_import.MAX_WORDS for p in parts)
    assert all(p["narration"].endswith(".") for p in parts)            # never cut mid-sentence
    assert parts[-1]["narration"] == "Short one. Another short one."  # the two one-liners were merged
    assert "".join(p["narration"] for p in parts).replace(" ", "") == (long_para + "Short one.Another short one.").replace(" ", "")


def test_script_srt_is_grouped_and_cleaned():
    srt = "1\n00:00:00,000 --> 00:00:02,000\n<i>Hello and welcome.</i>\n\n2\n00:00:02,500 --> 00:00:05,000\nThis is the second cue.\n\n"
    srt += "".join(f"{i}\n00:00:{i:02d},000 --> 00:00:{i + 1:02d},000\nCue number {i} says something useful and clear.\n\n"
                    for i in range(3, 12))
    parts = script_import.parse_script(srt)
    text = " ".join(p["narration"] for p in parts)
    assert "-->" not in text and "<i>" not in text and text.startswith("Hello and welcome.")
    assert 1 < len(parts) < 11 and all(len(p["narration"].split()) <= script_import.MAX_WORDS for p in parts)


def test_script_errors():
    with pytest.raises(script_import.ScriptError, match="empty"):
        script_import.parse_script("  \n ")
    with pytest.raises(script_import.ScriptError, match="no readable"):
        script_import.parse_script("# Only a heading")
    with pytest.raises(script_import.ScriptError, match="limit"):
        script_import.parse_script("\n\n".join(f"Paragraph number {i} has enough words to stand alone as a scene here." for i in range(70)))


def runner(payload, calls=None):
    async def run(prompt, system, **kw):
        if calls is not None:
            calls.append((prompt, kw))
        data = payload.pop(0) if isinstance(payload, list) else payload
        return agent.AgentResult(json.dumps(data), data, "x", 0.0, {}, 1)
    return run


SCRIPT = ("Welcome to Acme, the planner that keeps every team in sync all week long, whatever happens.\n\n"
          "Plans update live for everybody, on the web and on the phone, with no refresh needed at all.")


def test_script_narration_is_used_verbatim_and_language_reaches_the_agent(reg, tmp_path):
    project = Project.create(Brief(mode="animated", duration=30, product_name="Acme", topics="", script=SCRIPT,
                                   language="de"), root=tmp_path)
    calls = []
    rewritten = {"scenes": [{"id": "x1", "type": "animated", "duration": 3, "visual": "Logo", "narration": "REWRITTEN"},
                            {"id": "x2", "type": "animated", "duration": 3, "visual": "Plans", "narration": "ALSO REWRITTEN"}]}
    board = asyncio.run(scenario.generate_storyboard(reg, project, runner(rewritten, calls)))
    assert [s["narration"] for s in board["scenes"]] == [p["narration"] for p in script_import.parse_script(SCRIPT)]
    assert [s["id"] for s in board["scenes"]] == ["s1", "s2"]
    prompt = calls[0][0]
    assert "German" in prompt and "word for word" in prompt and "exactly 2 scenes" in prompt
    assert "Welcome to Acme" in prompt


def test_script_scene_count_mismatch_is_retried(reg, tmp_path):
    project = Project.create(Brief(mode="animated", duration=30, product_name="Acme", topics="", script=SCRIPT), root=tmp_path)
    one = {"scenes": [{"id": "s1", "type": "animated", "duration": 3, "visual": "Logo", "narration": "x"}]}
    two = {"scenes": [{"id": "s1", "type": "animated", "duration": 3, "visual": "Logo", "narration": "x"},
                      {"id": "s2", "type": "animated", "duration": 3, "visual": "Plans", "narration": "y"}]}
    calls = []
    board = asyncio.run(scenario.generate_storyboard(reg, project, runner([one, two], calls)))
    assert len(calls) == 2 and "exactly 2 scenes" in calls[1][0] and len(board["scenes"]) == 2


def test_narration_language_is_asked_for_without_a_script(reg, tmp_path):
    project = Project.create(Brief(mode="animated", duration=30, product_name="Acme", topics="t", language="fr"), root=tmp_path)
    calls = []
    data = {"scenes": [{"id": "s1", "type": "animated", "duration": 30, "visual": "v", "narration": "Bonjour tout le monde."}]}
    asyncio.run(scenario.generate_storyboard(reg, project, runner(data, calls)))
    assert "Write the narration in French" in calls[0][0]


# ---------------------------------------------------------------- trim

def test_plan_trim_math():
    assert trim.plan_trim(10, 1, 4) == (1.0, 4.0)
    assert trim.plan_trim(10, 0, 5) == (0.0, 5.0)
    assert trim.plan_trim(10, 2, 10.03) == (2.0, 10.0)            # an end within 50 ms past the video snaps to it
    for bad, msg in (((10, -1, 4), "before 0"), ((10, 1, 11), "past the end"), ((10, 3, 3.2), "at least"),
                     ((10, 0, 10), "whole video"), ((10, 5, 2), "at least"), ((10, "a", 2), "numbers")):
        with pytest.raises(trim.TrimError, match=msg):
            trim.plan_trim(*bad)


SRT = ("1\n00:00:00,500 --> 00:00:02,500\nFirst\n\n2\n00:00:03,000 --> 00:00:05,000\nSecond\n\n"
       "3\n00:00:05,500 --> 00:00:08,000\nThird\n\n4\n00:00:08,500 --> 00:00:09,500\nFourth\n")


def test_shift_srt_cuts_and_moves_captions():
    out = subtitles.parse_srt(trim.shift_srt(SRT, 2.0, 6.0))
    assert [c.lines[0] for c in out] == ["First", "Second", "Third"]
    first, second, third = out
    assert (first.start, first.end) == (0.0, 0.5)                   # cut at the new start
    assert (second.start, second.end) == (1.0, 3.0)                 # moved by 2 s
    assert (third.start, third.end) == (3.5, 4.0)                   # cut at the new end
    assert trim.shift_srt(SRT, 9.6, 10.0) == ""                     # nothing left in the window


@needs_ffmpeg
def test_trim_project_is_non_destructive(tmp_path):
    p = Project.create(Brief(mode="animated", duration=30, product_name="T", topics="t"), root=tmp_path)
    out = p.dir / "output"
    out.mkdir()
    make_video(out / "final.mp4", 10)
    (out / "subs.srt").write_text(SRT, encoding="utf-8")
    original = (out / "final.mp4").read_bytes()

    info = asyncio.run(trim.trim_project(p, 2, 6))
    assert info["archived_version"] == 1
    assert abs(tools.probe_duration(out / "final.mp4") - 4.0) < 0.2
    assert (p.dir / "versions" / "v1" / "output" / "final.mp4").read_bytes() == original      # the old cut is kept
    assert [c.lines[0] for c in subtitles.parse_srt((out / "subs.srt").read_text(encoding="utf-8"))] == ["First", "Second", "Third"]
    assert trim.trim_info(p)["start"] == 2.0 and versions.current_number(p) == 2

    with pytest.raises(trim.TrimError, match="past the end"):                                  # now the video is 4 s long
        asyncio.run(trim.trim_project(p, 1, 6))
    assert versions.current_number(p) == 2                                                     # a refused trim leaves no version
    (out / "final.mp4").write_bytes(original)                                                  # rebuilt video -> trim note gone
    assert trim.trim_info(p) is None


# ---------------------------------------------------------------- merge

def test_merge_timeline_plan():
    plan = merge.plan_timeline([4.0, 6.0, 3.0], ["fade", "none"])
    assert plan["joins"] == [0.5, 0.0] and plan["starts"] == [0.0, 3.5, 9.5] and plan["total"] == 12.5
    assert merge.join_length("fade", 0.6, 8.0) == 0.3               # limited to half of the shorter clip
    assert merge.plan_timeline([5.0], [])["total"] == 5.0
    with pytest.raises(merge.MergeError):
        merge.plan_timeline([1.0, 2.0], [])


@needs_ffmpeg
def test_merge_videos_with_transitions_and_subtitles(tmp_path):
    a, b, c = make_video(tmp_path / "a.mp4", 3), make_video(tmp_path / "b.mp4", 4, audio=False, color="red"), \
        make_video(tmp_path / "c.mp4", 2.5, color="green")
    (tmp_path / "a.srt").write_text("1\n00:00:00,500 --> 00:00:02,000\nFrom A\n", encoding="utf-8")
    (tmp_path / "c.srt").write_text("1\n00:00:00,500 --> 00:00:02,000\nFrom C\n", encoding="utf-8")
    sources = [merge.Source(a, "A", tmp_path / "a.srt"), merge.Source(b, "B"), merge.Source(c, "C", tmp_path / "c.srt")]
    project = asyncio.run(merge.merge_videos(sources, ["fade", "none"], "My merge", "en", root=tmp_path / "p"))

    final = project.dir / "output" / "final.mp4"
    expected = merge.plan_timeline([3.0, 4.0, 2.5], ["fade", "none"])["total"]     # 3 + 4 - 0.5 + 2.5 = 9.0
    assert abs(tools.probe_duration(final) - expected) < 0.35
    media = tools.probe_media(final)
    assert (media["width"], media["height"], media["has_audio"]) == (1920, 1080, True)   # silent clip got silent audio

    caps = subtitles.parse_srt((project.dir / "output" / "subs.srt").read_text(encoding="utf-8"))
    assert [c.lines[0] for c in caps] == ["From A", "From C"]
    assert caps[0].start == pytest.approx(0.5) and caps[1].start == pytest.approx(6.5 + 0.5, abs=0.1)   # C starts at 6.5 s

    # it is a normal project: storyboard, finished state, listed with a video, cannot be "produced" again
    board = project.read_storyboard()
    assert board["merged"] and [s["clip"][3:] for s in board["scenes"]] == ["A.mp4", "B.mp4", "C.mp4"]
    assert board["scenes"][1]["transition"] == "fade" and "transition" not in board["scenes"][2]
    assert versions.has_output(project) and production.load_state(project)["status"] == production.DONE
    with pytest.raises(production.ProductionError, match="merging"):
        asyncio.run(production.Production(None, project).run())


@needs_ffmpeg
def test_merge_validation_leaves_nothing_behind(tmp_path):
    a = make_video(tmp_path / "a.mp4", 3)
    (tmp_path / "bad.mp4").write_bytes(b"not a video")
    root = tmp_path / "p"
    for sources, transitions, name, lang, msg in [
        ([merge.Source(a, "A")], [], "x", "en", "at least two"),
        ([merge.Source(a, "A"), merge.Source(a, "A2")], [], "x", "en", "Each join"),
        ([merge.Source(a, "A"), merge.Source(a, "A2")], ["spin"], "x", "en", "Unknown transition"),
        ([merge.Source(a, "A"), merge.Source(a, "A2")], ["fade"], " ", "en", "name"),
        ([merge.Source(a, "A"), merge.Source(a, "A2")], ["fade"], "x", "xx", "Unsupported"),
        ([merge.Source(a, "A"), merge.Source(tmp_path / "bad.mp4", "bad")], ["fade"], "x", "en", "not a readable"),
        ([merge.Source(a, "A"), merge.Source(tmp_path / "missing.mp4", "gone")], ["fade"], "x", "en", "not found"),
    ]:
        with pytest.raises(merge.MergeError, match=msg):
            asyncio.run(merge.merge_videos(sources, transitions, name, lang, root=root))
    assert not root.exists() or Project.list_ids(root) == []


# ---------------------------------------------------------------- dubbing

NARRATION = ["Bienvenue chez Acme, le planificateur de chaque équipe.", "Les plans se mettent à jour en direct.", "Merci de votre écoute !"]


def finished_project(tmp_path, reg=None, language="tr"):
    """A project that looks 'produced': scene pictures, production state and a final video - no browser needed."""
    p = Project.create(Brief(mode="animated", duration=30, product_name="Acme", topics="t", language=language), root=tmp_path)
    raw = {"scenes": [{"id": f"s{i + 1}", "type": "animated", "duration": 5, "visual": f"v{i}", "narration": n}
                      for i, n in enumerate(NARRATION)]}
    board = sb.build_storyboard(raw, p.brief(), tolerance=5)
    sb.approve_all(board)
    board["default_transition"] = "fade"
    p.write_storyboard(board)
    state = production._new_state()
    state["status"] = production.DONE
    for i, s in enumerate(board["scenes"]):
        subprocess.run([tools.require_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"color=c={['blue', 'red', 'green'][i]}:s=1920x1080:r=30:d=6", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-an", str(p.dir / "x.mp4")], check=True)
        sdir = p.dir / "scenes" / s["id"]
        sdir.mkdir(parents=True, exist_ok=True)
        (p.dir / "x.mp4").replace(sdir / "video.mp4")
        state["scenes"][s["id"]] = {**{n: production._slot() for n in production.SCENE_STEPS}, "duration": 6.0, "voice_seconds": 1.0}
        state["scenes"][s["id"]]["video"]["hash"] = f"hash{i}"
    p.write_json("production.json", state)
    (p.dir / "output").mkdir(exist_ok=True)
    make_video(p.dir / "output" / "final.mp4", 12)
    return p


class Translator:
    """Fake agent: 'translates' by prefixing the text; long scenes get a very long translation."""
    def __init__(self, long_scene=None):
        self.calls, self.long_scene = 0, long_scene

    async def __call__(self, prompt, system, **kw):
        self.calls += 1
        scenes = []
        for sid, text in re.findall(r"^\[(s\d+)\] (.+)$", prompt, re.M):
            body = "This translated narration is deliberately long. " * 6 if sid == self.long_scene else f"EN {text}"
            scenes.append({"id": sid, "narration": body})
        data = {"scenes": scenes}
        return agent.AgentResult(json.dumps(data), data, "x", 0.02, {}, 1)


def forbid_visual_work(monkeypatch):
    """Dubbing must never render, record or ask the agent for HTML."""
    from scenecraft.core.pipeline import html_scene, live_scene, render

    async def boom(*a, **k):
        raise AssertionError("a visual step ran during dubbing")

    monkeypatch.setattr(render, "render_scene", boom)
    monkeypatch.setattr(html_scene, "generate_scene_html", boom)
    monkeypatch.setattr(live_scene.LiveScenes, "produce", boom)


@needs_ffmpeg
def test_dub_reuses_visuals_and_is_resumable(reg, tmp_path, monkeypatch):
    forbid_visual_work(monkeypatch)
    p = finished_project(tmp_path)
    before = {s: (p.dir / "scenes" / s / "video.mp4").stat().st_mtime_ns for s in ("s1", "s2", "s3")}
    prod_json = (p.dir / "production.json").read_bytes()
    original_final = (p.dir / "output" / "final.mp4").read_bytes()

    tr = Translator(long_scene="s2")
    d = dub.Dub(reg, p, "en", runner=tr)
    final = asyncio.run(d.run())
    assert final == p.dir / "output" / "en" / "final.mp4" and final.exists()
    assert tr.calls == 1 and d.state["status"] == "done"
    assert "translate" in d.ran and "s1/voice" in d.ran and "final" in d.ran and "subtitles" in d.ran
    assert "s2/stretch" in d.ran and "s1/stretch" not in d.ran      # only the scene whose new voice is longer is extended

    # picture sources, production state and the original video are untouched
    assert {s: (p.dir / "scenes" / s / "video.mp4").stat().st_mtime_ns for s in before} == before
    assert (p.dir / "production.json").read_bytes() == prod_json
    assert (p.dir / "output" / "final.mp4").read_bytes() == original_final

    # timing: s1/s3 keep the picture length (6 s), s2 grew to fit its voice; the dub is as long as the scenes add up
    scenes = d.state["scenes"]
    assert scenes["s1"]["duration"] == 6.0 and scenes["s2"]["duration"] > 6.0
    expected = sum(scenes[s]["duration"] for s in ("s1", "s2", "s3"))
    assert abs(tools.probe_duration(final) - expected) < 0.3

    # subtitles + transcript are in the new language, next to the dub
    srt = (p.dir / "output" / "en" / "subs.srt").read_text(encoding="utf-8")
    assert "EN Bienvenue" in srt
    assert (p.dir / "output" / "en" / "transcript.txt").exists()
    assert dub.variants(p) == ["en"] and not dub.is_stale(p, "en")

    # a second run does no work at all
    tr2 = Translator(long_scene="s2")
    d2 = dub.Dub(reg, p, "en", runner=tr2)
    asyncio.run(d2.run())
    assert d2.ran == [] and tr2.calls == 0

    # changing one scene's narration re-translates, but only that scene is voiced and clipped again
    board = p.read_storyboard()
    board["scenes"][2]["narration"] = "Ein ganz anderer Schluss."
    p.write_storyboard(board)
    assert dub.is_stale(p, "en")
    d3 = dub.Dub(reg, p, "en", runner=Translator(long_scene="s2"))
    asyncio.run(d3.run())
    assert "translate" in d3.ran and "s3/voice" in d3.ran and "s3/clip" in d3.ran
    assert "s1/voice" not in d3.ran and "s2/voice" not in d3.ran and "s1/clip" not in d3.ran
    assert not dub.is_stale(p, "en")


@needs_ffmpeg
def test_dub_second_language_is_independent(reg, tmp_path):
    p = finished_project(tmp_path)
    asyncio.run(dub.Dub(reg, p, "en", runner=Translator()).run())
    asyncio.run(dub.Dub(reg, p, "de", runner=Translator()).run())
    assert set(dub.variants(p)) == {"en", "de"}
    assert (p.dir / "output" / "de" / "final.mp4").exists() and (p.dir / "output" / "en" / "final.mp4").exists()


@needs_ffmpeg
def test_dub_refusals(reg, tmp_path):
    p = finished_project(tmp_path)
    with pytest.raises(dub.DubError, match="Unsupported"):
        asyncio.run(dub.Dub(reg, p, "xx", runner=Translator()).run())
    with pytest.raises(dub.DubError, match="already in Turkish"):
        asyncio.run(dub.Dub(reg, p, "tr", runner=Translator()).run())
    (p.dir / "scenes" / "s2" / "video.mp4").unlink()
    with pytest.raises(dub.DubError, match="no rendered picture"):
        asyncio.run(dub.Dub(reg, p, "en", runner=Translator()).run())
    empty = Project.create(Brief(mode="animated", duration=30, product_name="E", topics="t"), root=tmp_path / "e")
    with pytest.raises(dub.DubError, match="Produce the video first"):
        asyncio.run(dub.Dub(reg, empty, "de", runner=Translator()).run())


@needs_ffmpeg
def test_incomplete_translation_is_retried_then_fails(reg, tmp_path):
    p = finished_project(tmp_path)

    class Lazy:
        calls = 0

        async def __call__(self, prompt, system, **kw):
            Lazy.calls += 1
            data = {"scenes": [{"id": "s1", "narration": "only one"}]}
            return agent.AgentResult("", data, "x", 0, {}, 1)

    d = dub.Dub(reg, p, "en", runner=Lazy())
    with pytest.raises(dub.DubError, match="incomplete"):
        asyncio.run(d.run())
    assert Lazy.calls == 2 and d.state["status"] == "failed"
    assert dub.variants(p) == []
