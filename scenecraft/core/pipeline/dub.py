"""Dubbing: a finished video in another language, without touching its visuals.

Per scene: translate the narration (agent) -> voice it -> fit the existing picture to the new voice -> clip.
Then join, and write subtitles + transcript in the new language. The scene videos (``scenes/<id>/video.mp4``) are
read, never regenerated, so nothing in the HTML / recording / render steps runs again.

Output: ``output/<lang>/final.mp4``, ``subs.srt``, ``transcript.txt`` (the original stays in ``output/``).
Work files live in ``dubs/<lang>/``. Every step stores a hash of its inputs in ``dubs/<lang>/state.json`` and is
skipped when the same inputs already produced its output, exactly like production.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

from scenecraft.core import agent, languages, secrets, tools
from scenecraft.core.pipeline import assemble, effects, subtitles, tts, video_ops
from scenecraft.core.pipeline import production as prodmod
from scenecraft.core.projects import Project
from scenecraft.core.registry import Registry

TRANSLATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"scenes": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "string"}, "narration": {"type": "string"}},
        "required": ["id", "narration"]}}},
    "required": ["scenes"],
}
TRANSLATOR_SYSTEM = ("You are a professional translator and voice-over adapter. You translate narration for a video "
                     "so that it sounds natural when spoken aloud. Return only the requested JSON.")
GROW_TOLERANCE = 0.05  # a new voice longer than the picture by less than this does not extend the scene


class DubError(RuntimeError):
    """The dub cannot be made (message is user-facing)."""


def lang_dir(project: Project, lang: str) -> Path:
    return project.dir / "dubs" / lang


def out_dir(project: Project, lang: str) -> Path:
    return project.dir / "output" / lang


def variants(project: Project) -> list[str]:
    """Language codes that have a finished dub, in the order of the language list."""
    return [c for c in languages.LANGUAGES if (out_dir(project, c) / "final.mp4").exists()]


def _source_signature(project: Project, board: dict[str, Any]) -> str:
    """What a dub is derived from: the narration text and the scene videos. If it changes, the dub is stale."""
    st = prodmod.load_state(project)
    vids = [st["scenes"].get(s["id"], {}).get("video", {}).get("hash", "") for s in board["scenes"]]
    return prodmod._hash([s["narration"] for s in board["scenes"]], vids, [s["id"] for s in board["scenes"]])


def is_stale(project: Project, lang: str) -> bool:
    """True when the source video or script changed after this dub was made."""
    state = project.read_json(f"dubs/{lang}/state.json") if (lang_dir(project, lang) / "state.json").exists() else None
    board = project.read_storyboard()
    if not state or not board:
        return False
    return state.get("source") != _source_signature(project, board)


def _preflight() -> list[str]:
    """What a dub needs (no browser: the pictures already exist)."""
    problems = []
    if not tools.find_tool("ffmpeg"):
        problems.append("ffmpeg is not installed (see Setup).")
    if os.environ.get("SCENECRAFT_TTS") != "fake":
        try:
            if not secrets.has_secret(tts.KEY_REF):
                problems.append("No ElevenLabs API key entered (Skills & connections).")
        except secrets.SecretError as exc:
            problems.append(str(exc))
    return problems


class Dub:
    def __init__(self, reg: Registry, project: Project, lang: str, *, runner=agent.run_session,
                 tts_factory=tts.get_provider, whisper=subtitles.transcribe_words):
        self.reg, self.project, self.lang = reg, project, lang
        self.runner, self.tts_factory, self.whisper = runner, tts_factory, whisper
        self.dir = lang_dir(project, lang)
        self.state = project.read_json(f"dubs/{lang}/state.json") if (self.dir / "state.json").exists() else None
        if not self.state:
            self.state = {"status": "idle", "error": "", "step": "", "progress": 0.0, "source": "", "scenes": {},
                          "translate": {}, "final": {}, "subtitles": {},
                          "totals": {"agent_cost_usd": 0.0, "tts_chars": 0, "voice_seconds": 0.0}}
        self.ran: list[str] = []   # the steps that actually did work in this run (tests, log)

    # -- state
    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.project.write_json(f"dubs/{self.lang}/state.json", self.state)

    def _slot(self, *path: str) -> dict[str, Any]:
        d = self.state
        for p in path:
            d = d.setdefault(p, {})
        return d

    async def _step(self, name: str, slot: dict[str, Any], h: str, outputs: list[Path], fn) -> bool:
        if slot.get("hash") == h and all(o.exists() for o in outputs):
            return False
        self.state["step"] = name
        self._save()
        self.project.log("dub_step_started", lang=self.lang, step=name)
        await fn()
        slot["hash"] = h
        self.ran.append(name)
        self._save()
        return True

    def _on_event(self, event: str, fields: dict[str, Any]) -> None:
        if event == "usage":
            t = self.state["totals"]
            t["agent_cost_usd"] = round(t["agent_cost_usd"] + (fields.get("cost_usd") or 0), 5)
        else:
            self.project.log(event, lang=self.lang, **fields)

    # -- the run
    async def run(self) -> Path:
        project, lang = self.project, self.lang
        brief = project.brief()
        try:
            languages.validate(lang)
        except languages.LanguageError as exc:
            raise DubError(str(exc)) from None
        if lang == brief.language:
            raise DubError(f"The video is already in {languages.name(lang)}.")
        board = project.read_storyboard()
        if board is None or not (project.dir / "output" / "final.mp4").exists():
            raise DubError("Produce the video first; a dub reuses its finished scenes.")
        prod = prodmod.load_state(project)
        for s in board["scenes"]:
            if not (project.dir / "scenes" / s["id"] / "video.mp4").exists():
                raise DubError(f"Scene {s['id']} has no rendered picture to reuse; run production first.")
        problems = _preflight()
        if problems:
            raise DubError(" ".join(problems))

        self.state.update(status="running", error="", step="translate", progress=0.0)
        self._save()
        project.log("dub_started", lang=lang)
        try:
            provider = await asyncio.to_thread(self.tts_factory, self.reg, brief.voice, lang)
            narrations = await self._translate(board, brief)
            clips, total_scenes = [], len(board["scenes"])
            for i, s in enumerate(board["scenes"]):
                self.state["progress"] = i / (total_scenes + 2)
                clips.append(await self._scene(i, s, board, narrations[s["id"]], provider, prod))
            await self._final(board, clips, narrations, provider, prod)
        except BaseException as exc:
            self.state.update(status="failed", error=str(exc)[:400])
            self._save()
            project.log("dub_failed", lang=lang, error=str(exc)[:400])
            raise
        self.state.update(status="done", step="", progress=1.0, source=_source_signature(project, board))
        self._save()
        project.log("dub_done", lang=lang, steps=self.ran)
        return out_dir(project, lang) / "final.mp4"

    async def _translate(self, board, brief) -> dict[str, str]:
        src = {s["id"]: s["narration"] for s in board["scenes"]}
        path = self.dir / "narration.json"
        slot = self._slot("translate")
        h = prodmod._hash(src, brief.language, self.lang)
        result: dict[str, str] = {}

        async def fn():
            result.update(await translate_narrations(self.reg, self.project, src, brief.language, self.lang,
                                                     self.runner, self._on_event))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

        await self._step("translate", slot, h, [path], fn)
        return result or json.loads(path.read_text(encoding="utf-8"))

    async def _scene(self, i: int, s: dict[str, Any], board, narration: str, provider, prod) -> Path:
        sid = s["id"]
        sdir = self.dir / sid
        voice, clip = sdir / "voice.mp3", sdir / "clip.mp4"
        src_video = self.project.dir / "scenes" / sid / "video.mp4"
        vkey = f"{provider.name}:{getattr(provider, 'voice_id', '')}:{getattr(provider, 'model_id', '')}"
        sc = self._slot("scenes", sid)

        voice_h = prodmod._hash(narration, vkey)

        async def voice_fn():
            chars = await asyncio.to_thread(provider.synthesize, narration, voice)
            secs = await asyncio.to_thread(tools.probe_duration, voice)
            sc["voice_seconds"] = round(secs, 2)
            t = self.state["totals"]
            t["tts_chars"] += chars
            t["voice_seconds"] = round(t["voice_seconds"] + secs, 2)

        await self._step(f"{sid}/voice", sc.setdefault("voice", {}), voice_h, [voice], voice_fn)
        if "voice_seconds" not in sc:
            sc["voice_seconds"] = round(await asyncio.to_thread(tools.probe_duration, voice), 2)

        # the picture keeps its length; it only grows (last frame held) when the new voice needs more time
        original = prod["scenes"].get(sid, {}).get("duration") or await asyncio.to_thread(tools.probe_duration, src_video)
        wanted = assemble.synced_duration(sc["voice_seconds"])
        duration = round(max(float(original), wanted), 2)
        sc["duration"] = duration
        video = src_video
        if duration > float(original) + GROW_TOLERANCE:
            video = sdir / "video.mp4"
            grow_h = prodmod._hash(prodmod._file_hash(src_video), duration)
            await self._step(f"{sid}/stretch", sc.setdefault("stretch", {}), grow_h, [video],
                             lambda: video_ops.retime(src_video, video, 1.0, duration))
        else:
            sc.setdefault("stretch", {}).clear()

        trans, still = None, None
        if i > 0:
            trans = effects.effective_transition(s, board)
            prev_video = self.project.dir / "scenes" / board["scenes"][i - 1]["id"] / "video.mp4"
            if trans == "none" or not prev_video.exists():
                trans = None
            else:
                still = self.project.dir / "scenes" / sid / "transition.png"
                if not still.exists() or still.stat().st_mtime < prev_video.stat().st_mtime:
                    still = sdir / "transition.png"
                    if not still.exists() or still.stat().st_mtime < prev_video.stat().st_mtime:
                        await assemble.last_frame(prev_video, still)
        clip_h = prodmod._hash(prodmod._file_hash(video), voice_h, duration, trans, prodmod._file_hash(still) if still else "")

        async def clip_fn():
            await assemble.make_clip(video, voice, clip, duration, transition=trans, from_frame=still)

        await self._step(f"{sid}/clip", sc.setdefault("clip", {}), clip_h, [clip], clip_fn)
        return clip

    async def _final(self, board, clips: list[Path], narrations: dict[str, str], provider, prod) -> None:
        out = out_dir(self.project, self.lang)
        final = out / "final.mp4"
        scenes = self.state["scenes"]
        clip_h = prodmod._hash([scenes[s["id"]]["clip"]["hash"] for s in board["scenes"]])

        async def final_fn():
            await assemble.concat_clips(clips, final)
            expected = sum(scenes[s["id"]]["duration"] for s in board["scenes"])
            actual = await asyncio.to_thread(tools.probe_duration, final)
            if abs(actual - expected) > 0.25:
                raise DubError(f"Duration drift after joining: expected {expected:.1f} s, got {actual:.1f} s.")

        await self._step("final", self._slot("final"), clip_h, [final], final_fn)

        sub_h = prodmod._hash(clip_h, narrations, provider.name)

        async def subs_fn():
            items = [(narrations[s["id"]], scenes[s["id"]]["duration"], scenes[s["id"]]["voice_seconds"],
                      self.dir / s["id"] / "voice.mp3") for s in board["scenes"]]
            captions, paragraphs = await asyncio.to_thread(
                subtitles.captions_for_scenes, items, self.whisper, self.lang, provider.name != "fake")
            bad = subtitles.validate_srt_rules(captions)
            if bad:
                raise DubError("Subtitle rules were violated: " + "; ".join(bad[:3]))
            subtitles.write_outputs(captions, paragraphs, out)
            (out / "meta.json").write_text(json.dumps({
                "language": self.lang, "source_language": self.project.brief().language,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=2), encoding="utf-8")

        await self._step("subtitles", self._slot("subtitles"), sub_h, [out / "subs.srt", out / "transcript.txt"], subs_fn)


async def translate_narrations(reg: Registry, project: Project, source: dict[str, str], src_lang: str, lang: str,
                               runner=agent.run_session, on_event=None) -> dict[str, str]:
    """{scene id: narration in `lang`} for every scene in `source`. One retry with the validation error."""
    listing = "\n".join(f"[{sid}] {text}" for sid, text in source.items())
    prompt = (f"Translate the narration of each scene from {languages.name(src_lang)} to {languages.name(lang)}.\n"
              "It will be spoken by a voice actor over the same pictures, so: keep the meaning, keep the length close to the "
              "original (the scene timing is fixed), write natural spoken language, keep product and brand names, numbers "
              "and proper nouns unchanged, and do not add or drop sentences. Return every scene id exactly once.\n\n" + listing)
    last = ""
    for _ in range(2):
        p = prompt if not last else f"{prompt}\n\nYour previous answer was rejected: {last}\nFix it."
        res = await runner(p, TRANSLATOR_SYSTEM, cwd=project.dir, output_schema=TRANSLATE_SCHEMA, max_turns=4,
                           on_event=on_event)
        raw = res.structured if isinstance(res.structured, dict) else {}
        got = {str(x.get("id")): str(x.get("narration") or "").strip() for x in raw.get("scenes") or [] if isinstance(x, dict)}
        missing = [sid for sid in source if not got.get(sid)]
        if not missing:
            return {sid: got[sid] for sid in source}
        last = "missing or empty narration for: " + ", ".join(missing)
    raise DubError(f"The translation was incomplete ({last}).")
