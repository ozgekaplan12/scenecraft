"""Animated-mode production: HTML scenes -> voice -> sync -> render -> clips -> final.mp4 + subtitles.

Every step stores a hash of its inputs in production.json. A step whose hash and output file are
unchanged is skipped, so an interrupted run resumes where it stopped and a single changed scene
re-runs only its own steps.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from scenecraft.core import agent, env_check, secrets, tools
from scenecraft.core.pipeline import assemble, effects, html_scene, live_scene, render, slides, subtitles, tts, video_ops
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import Project
from scenecraft.core.registry import Registry

SCENE_STEPS = ("html", "voice", "sync", "video", "clip")
STEP_LABELS = {"html": "Scene", "voice": "Voice", "sync": "Timing", "video": "Video", "clip": "Clip"}
STEP_LABELS_BY_TYPE = {
    "animated": STEP_LABELS,
    "live": {"html": "Record", "voice": "Voice", "sync": "Timing", "video": "Speed", "clip": "Clip"},
    "clip": {"html": "Cut", "voice": "Voice", "sync": "Timing", "video": "Speed", "clip": "Clip"},
}
PENDING, RUNNING, DONE, FAILED = "pending", "running", "done", "error"
HTML_CONCURRENCY = 3


class ProductionError(RuntimeError):
    """Production cannot continue (message is user-facing)."""


def _hash(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _file_hash(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()[:16] if path.exists() else ""


def preflight(reg: Registry, mode: str = "animated", project: Project | None = None) -> list[str]:
    """Problems that would stop production before it starts (empty = ready)."""
    import os

    problems = []
    if not tools.find_tool("ffmpeg"):
        problems.append("ffmpeg is not installed (see Environment).")
    if not env_check.check_playwright().ok:
        problems.append("Playwright browsers are not installed (see Environment).")
    from scenecraft.core import agent_cli

    if agent_cli.get_provider() == "codex" and os.environ.get("SCENECRAFT_AGENT") != "fake":
        if mode == "live_demo":
            problems.append("Live demo recording only works with Claude. Switch the agent in Setup.")
        st = agent_cli.codex_status()
        if not st.installed:
            problems.append("Codex is not installed (see Setup).")
        elif not st.logged_in:
            problems.append("Codex is not signed in (see Setup).")
    if mode == "live_demo" and project is not None:
        b = project.brief()
        if b.demo_user and not (project.demo_creds() or {}).get("password"):
            problems.append("The demo account password was not found in the keychain.")
        try:
            import httpx
            httpx.get(b.url, timeout=5, follow_redirects=True)
        except Exception:
            problems.append(f"Cannot reach the app: {b.url}")
    if mode == "clips" and project is not None:
        missing = [f for f in project.brief().files if not (project.dir / "uploads" / f).exists()]
        if missing:
            problems.append("Uploaded clip not found: " + ", ".join(missing))
    if os.environ.get("SCENECRAFT_TTS") != "fake":
        try:
            if not secrets.has_secret(tts.KEY_REF):
                problems.append("No ElevenLabs API key entered (Skills & connections).")
        except secrets.SecretError as exc:
            problems.append(str(exc))
    return problems


def _new_state() -> dict[str, Any]:
    return {"status": "idle", "error": "", "updated": "", "scenes": {}, "final": _slot(), "subtitles": _slot(),
            "login": _slot(), "warnings": {},
            "totals": {"agent_cost_usd": 0.0, "agent_input_tokens": 0, "agent_output_tokens": 0,
                       "tts_chars": 0, "voice_seconds": 0.0}}


def _slot() -> dict[str, Any]:
    return {"status": PENDING, "hash": "", "detail": "", "progress": 0.0}


def load_state(project: Project) -> dict[str, Any]:
    st = project.read_json("production.json") or _new_state()
    if st["status"] == RUNNING:  # the process died mid-run
        st["status"], st["error"] = "interrupted", "Production was interrupted; you can resume it."
        for sc in st["scenes"].values():
            for name in SCENE_STEPS:
                if sc.get(name, {}).get("status") == RUNNING:
                    sc[name]["status"] = PENDING
        for k in ("final", "subtitles", "login"):
            if st.get(k, {}).get("status") == RUNNING:
                st[k]["status"] = PENDING
    st.setdefault("login", _slot())
    st.setdefault("warnings", {})
    return st


def progress_fraction(state: dict[str, Any], board: dict[str, Any]) -> float:
    total = len(board["scenes"]) * len(SCENE_STEPS) + 2
    done = 0.0
    for s in board["scenes"]:
        for name in SCENE_STEPS:
            slot = state["scenes"].get(s["id"], {}).get(name)
            if slot:
                done += 1 if slot["status"] == DONE else (slot.get("progress", 0.0) if slot["status"] == RUNNING else 0)
    done += sum(1 for k in ("final", "subtitles") if state[k]["status"] == DONE)
    return min(1.0, done / total)


class Production:
    def __init__(self, reg: Registry, project: Project, *, runner=agent.run_session,
                 tts_factory=tts.get_provider, renderer=render.render_scene, whisper=subtitles.transcribe_words,
                 live=None):
        self.reg, self.project = reg, project
        self.live = live or live_scene.LiveScenes(reg, runner=runner)
        self.runner, self.tts_factory, self.renderer, self.whisper = runner, tts_factory, renderer, whisper
        self.state = load_state(project)
        self._cancel = False
        self._last_save = 0.0

    # -- state helpers
    def cancel(self) -> None:
        self._cancel = True

    def _cancelled(self) -> bool:
        return self._cancel

    def invalidate(self, scene_id: str, steps: tuple[str, ...] = ("html", "video", "clip")) -> None:
        """Force the given steps of one scene (and the joined outputs) to run again on the next run()."""
        sc = self._scene(scene_id)
        for name in steps:
            sc[name].update(hash="", status=PENDING, progress=0.0)
        for k in ("final", "subtitles"):
            self.state[k].update(hash="", status=PENDING)
        self._save()

    def _save(self) -> None:
        self.state["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.project.write_json("production.json", self.state)

    def _scene(self, sid: str) -> dict[str, Any]:
        sc = self.state["scenes"].setdefault(sid, {})
        for name in SCENE_STEPS:
            sc.setdefault(name, _slot())
        return sc

    def _slot_ref(self, key: tuple[str, str] | str) -> dict[str, Any]:
        return self.state[key] if isinstance(key, str) else self._scene(key[0])[key[1]]

    async def _step(self, key, h: str, outputs: list[Path], fn) -> Any:
        """Run fn unless the same inputs already produced the outputs. Returns fn's result or None if skipped."""
        slot = self._slot_ref(key)
        label = key if isinstance(key, str) else f"{key[0]}/{key[1]}"
        if slot["status"] == DONE and slot["hash"] == h and all(o.exists() for o in outputs):
            return None
        slot.update(status=RUNNING, progress=0.0, detail="")
        self._save()
        self.project.log("step_started", step=label)
        try:
            result = await fn(slot)
        except render.Cancelled:
            slot.update(status=PENDING, progress=0.0)
            self._save()
            raise
        except BaseException as exc:
            slot.update(status=FAILED, detail=str(exc)[:300])
            self._save()
            self.project.log("step_failed", step=label, error=str(exc)[:300])
            raise
        slot.update(status=DONE, hash=h, progress=1.0)
        self._save()
        self.project.log("step_done", step=label, detail=slot.get("detail", ""))
        return result if result is not None else True

    def _progress_cb(self, slot: dict[str, Any]):
        def cb(p: float) -> None:
            slot["progress"] = p
            if time.monotonic() - self._last_save > 1.0:
                self._last_save = time.monotonic()
                self._save()
        return cb

    def _agent_cb(self, sid: str):
        totals = self.state["totals"]

        def cb(event: str, fields: dict[str, Any]) -> None:
            if event == "usage":
                totals["agent_cost_usd"] = round(totals["agent_cost_usd"] + (fields.get("cost_usd") or 0), 5)
                u = fields.get("usage") or {}
                totals["agent_input_tokens"] += int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
                totals["agent_output_tokens"] += int(u.get("output_tokens") or 0)
                self.project.log("agent_usage", scene=sid, cost_usd=fields.get("cost_usd"), turns=fields.get("turns"))
            else:
                self.project.log(event, scene=sid, **fields)
        return cb

    # -- paths
    def _p(self, sid: str, name: str) -> Path:
        return self.project.dir / "scenes" / sid / name

    # -- the run
    async def run(self, only: list[str] | None = None) -> None:
        board = self.project.read_storyboard()
        sb.require_approved(board)
        if board.get("merged"):
            raise ProductionError("This project was made by merging finished videos; there is nothing to produce.")
        problems = preflight(self.reg, board["mode"], self.project)
        if problems:
            raise ProductionError(" ".join(problems))
        brief = self.project.brief()
        scenes = [s for s in board["scenes"] if only is None or s["id"] in only]
        self._cancel = False
        self.state.update(status=RUNNING, error="")
        self._save()
        self.project.log("production_started", scenes=len(scenes))
        try:
            await self._source_phase(board, scenes, brief)
            provider = await asyncio.to_thread(self.tts_factory, self.reg, brief.voice, brief.language)
            for s in scenes:
                await self._scene_phase(s, provider, board)
            await self._final_phase(board, provider)
        except render.Cancelled:
            self.state.update(status="stopped", error="Production stopped; you can resume it.")
            self._save()
            self.project.log("production_cancelled")
            return
        except BaseException as exc:
            self.state.update(status=FAILED, error=str(exc)[:400])
            self._save()
            self.project.log("production_failed", error=str(exc)[:400])
            if isinstance(exc, (ProductionError, tts.TTSError, tools.ToolError, render.RenderError, sb.StoryboardError,
                                agent.AgentError)):
                return  # expected, already reported in state
            raise
        self.state["status"] = DONE
        self._save()
        self.project.log("production_done", **self.state["totals"])

    async def _source_phase(self, board, scenes, brief) -> None:
        """Step 4a: produce each scene's picture source (HTML scene, live recording or clip cut)."""
        for s in board["scenes"]:
            self._scene(s["id"])
        anim = [s for s in scenes if s["type"] == "animated"]
        live = [s for s in scenes if s["type"] == "live"]
        clip_scenes = [s for s in scenes if s["type"] == "clip"]
        if anim and board["mode"] == "slides":
            await self._slide_phase(anim, brief)
        elif anim:
            await self._html_phase(board, anim, brief)
        if live:
            await self._login_step(brief)
            for s in live:
                await self._live_step(s, board, brief)
        for s in clip_scenes:
            await self._cut_step(s)

    async def _login_step(self, brief) -> None:
        creds = self.project.demo_creds()
        if not creds:
            return
        out = self.project.dir / "login.json"

        async def fn(slot):
            actions = await self.live.login(self.project, on_event=self._agent_cb("login"))
            slot["detail"] = f"{len(actions)} steps"

        await self._step("login", _hash(brief.url, brief.demo_user), [out], fn)

    async def _live_step(self, s, board, brief) -> None:
        sid = s["id"]
        sc = self._scene(sid)
        outs = [live_scene.replay_path(self.project, sid), self._p(sid, "source.mp4")]
        h = _hash(s["visual"], s["type"], s["version"], brief.url, brief.demo_user, _file_hash(self.project.dir / "login.json"))

        async def fn(slot):
            res = await self.live.produce(self.project, board, s, on_event=self._agent_cb(sid), cancelled=self._cancelled)
            sc["natural"] = res["natural"]
            slot["detail"] = f"{res['actions']} steps · {res['natural']:.1f} s" + (f" · {res['attempts']} takes" if res["attempts"] > 1 else "")
            if res["warning"]:
                self.state["warnings"][sid] = res["warning"]
                slot["detail"] += " · could not verify"
                self.project.log("scene_unverified", scene=sid, reason=res["warning"])
            else:
                self.state["warnings"].pop(sid, None)

        await self._step((sid, "html"), h, outs, fn)

    async def _cut_step(self, s) -> None:
        sid = s["id"]
        sc = self._scene(sid)
        src = self.project.dir / "uploads" / s["clip"]
        if not src.exists():
            raise ProductionError(f"{sid}: uploaded clip not found ({s['clip']}).")
        st = src.stat()
        out = self._p(sid, "source.mp4")

        async def fn(slot):
            await video_ops.cut_segment(src, s["start"], s["end"], out)
            sc["natural"] = round(await asyncio.to_thread(tools.probe_duration, out), 2)
            slot["detail"] = f"{s['clip']} {s['start']:.1f}–{s['end']:.1f} s"

        await self._step((sid, "html"), _hash(s["clip"], s["start"], s["end"], st.st_size, st.st_mtime_ns), [out], fn)

    async def _slide_phase(self, scenes, brief) -> None:
        """Slide deck: the picture is drawn from a fixed template (no agent call), so it is instant and consistent."""
        for s in scenes:
            inset = (s.get("media") or {}).get("mode") == "inset"
            img = self.project.dir / "uploads" / s["image"] if s.get("image") else None
            img_sig = (img.stat().st_size, img.stat().st_mtime_ns) if img is not None and img.exists() else None
            key = _hash(slides.slide_signature(s), brief.product_name, inset, img_sig, "slide-v1")

            async def fn(slot, s=s, inset=inset):
                slides.write_slide(self.project.dir, s, brief.product_name, has_inset=inset)
                slot["detail"] = f"{s['layout']} slide"

            await self._step((s["id"], "html"), key, [html_scene.scene_html_path(self.project, s["id"])], fn)

    async def _html_phase(self, board, scenes, brief) -> None:
        def key(s):
            # Narration is deliberately not part of the key: a narration edit changes the voice and the
            # scene length (re-rendered through --d), not the artwork.
            return _hash(s["visual"], s["type"], s["version"], brief.product_name, brief.audience, brief.language)

        async def one(s, ref):
            async def fn(slot):
                await html_scene.generate_scene_html(self.reg, self.project, board, s, ref, self.runner, self._agent_cb(s["id"]))
            return await self._step((s["id"], "html"), key(s), [html_scene.scene_html_path(self.project, s["id"])], fn)

        first = next(s for s in board["scenes"] if s["type"] == "animated")
        todo = [s for s in scenes]
        if todo and todo[0]["id"] == first["id"]:
            await one(todo[0], None)  # the first scene sets the visual language for the rest
            todo = todo[1:]
        ref_path = html_scene.scene_html_path(self.project, first["id"])
        ref = ref_path.read_text(encoding="utf-8") if ref_path.exists() else None
        sem = asyncio.Semaphore(HTML_CONCURRENCY)

        async def limited(s):
            async with sem:
                return await one(s, ref)

        results = await asyncio.gather(*(limited(s) for s in todo), return_exceptions=True)
        for r in results:
            if isinstance(r, BaseException):
                raise r

    async def _scene_phase(self, s: dict[str, Any], provider, board: dict[str, Any] | None = None) -> None:
        sid = s["id"]
        sc = self._scene(sid)
        voice_path, video_path, clip_path = self._p(sid, "voice.mp3"), self._p(sid, "video.mp4"), self._p(sid, "clip.mp4")
        vkey = f"{provider.name}:{getattr(provider, 'voice_id', '')}:{getattr(provider, 'model_id', '')}"

        async def voice_fn(slot):
            chars = await asyncio.to_thread(provider.synthesize, s["narration"], voice_path)
            secs = await asyncio.to_thread(tools.probe_duration, voice_path)
            sc["voice_seconds"] = round(secs, 2)
            self.state["totals"]["tts_chars"] += chars
            self.state["totals"]["voice_seconds"] = round(self.state["totals"]["voice_seconds"] + secs, 2)
            slot["detail"] = f"{secs:.1f} s"

        voice_h = _hash(s["narration"], vkey)
        await self._step((sid, "voice"), voice_h, [voice_path], voice_fn)
        if "voice_seconds" not in sc:  # resumed from an older state file
            sc["voice_seconds"] = round(await asyncio.to_thread(tools.probe_duration, voice_path), 2)

        footage = s["type"] != "animated"  # live recording or uploaded clip: retime the footage to the voice

        async def sync_fn(slot):
            target = assemble.synced_duration(sc["voice_seconds"])
            if footage:
                sc["speed"], sc["duration"] = video_ops.plan_retime(sc["natural"], target)
                slot["detail"] = f"{sc['natural']:.1f} s footage → {sc['duration']:.1f} s" + (
                    f" · speed {sc['speed']:.2f}x" if abs(sc["speed"] - 1) > 0.01 else "")
            else:
                sc["duration"] = target
                slot["detail"] = f"{s['duration']:.0f} s → {sc['duration']:.1f} s"

        await self._step((sid, "sync"), _hash(sc["voice_seconds"], sc.get("natural") if footage else None), [], sync_fn)
        duration = sc["duration"]

        if footage:
            source = self._p(sid, "source.mp4")
            video_h = _hash(_file_hash(source), sc["speed"], duration)

            async def video_fn(slot):
                await video_ops.retime(source, video_path, sc["speed"], duration)
                slot["detail"] = f"{duration:.1f} s · 1920×1080 · 30 fps"
        else:
            html_path = html_scene.scene_html_path(self.project, sid)
            effect = s.get("effect") if s.get("effect") != "none" else None
            media = s.get("media")
            media_src = self.project.dir / "uploads" / media["clip"] if media else None
            if media and not media_src.exists():
                raise ProductionError(f"{sid}: uploaded video not found ({media['clip']}).")
            if effect or media:
                st = media_src.stat() if media else None
                video_h = _hash(_file_hash(html_path), duration, effect, media,
                                (st.st_size, st.st_mtime_ns) if st else None)
            else:
                video_h = _hash(_file_hash(html_path), duration)

            async def video_fn(slot):
                extra: dict[str, Any] = {}
                if effect:
                    extra["effect"] = effect
                if media:
                    extra["media"] = {"path": media_src, "start": media.get("start", 0), "mode": media.get("mode", "background")}
                info = await self.renderer(html_path, duration, video_path, on_progress=self._progress_cb(slot),
                                           cancelled=self._cancelled, **extra)
                slot["detail"] = f"{info['frames']} frames" + ("" if info.get("animated", True) else " · static scene")

        await self._step((sid, "video"), video_h, [video_path], video_fn)

        trans, prev_video = None, None
        if board is not None:
            ids = [x["id"] for x in board["scenes"]]
            i = ids.index(sid)
            if i > 0:
                prev_video = self._p(ids[i - 1], "video.mp4")
                trans = effects.effective_transition(s, board)
                if trans == "none" or not prev_video.exists():
                    trans = None
        clip_h = _hash(video_h, voice_h) if not trans else _hash(video_h, voice_h, trans, _file_hash(prev_video))

        async def clip_fn(slot):
            still = await assemble.last_frame(prev_video, self._p(sid, "transition.png")) if trans else None
            await assemble.make_clip(video_path, voice_path, clip_path, duration, transition=trans, from_frame=still)
            if trans:
                slot["detail"] = f"{trans} transition"

        await self._step((sid, "clip"), clip_h, [clip_path], clip_fn)

    async def _final_phase(self, board, provider) -> None:
        sc = self.state["scenes"]
        clips = [self._p(s["id"], "clip.mp4") for s in board["scenes"]]
        missing = [s["id"] for s, c in zip(board["scenes"], clips) if not c.exists()]
        if missing:
            raise ProductionError("Some scenes have no clip: " + ", ".join(missing))
        final = self.project.dir / "output" / "final.mp4"
        clip_h = _hash([sc[s["id"]]["clip"]["hash"] for s in board["scenes"]])

        async def final_fn(slot):
            await assemble.concat_clips(clips, final)
            expected = sum(sc[s["id"]]["duration"] for s in board["scenes"])
            actual = await asyncio.to_thread(tools.probe_duration, final)
            if abs(actual - expected) > 0.25:
                raise ProductionError(f"Duration drift after joining: expected {expected:.1f} s, got {actual:.1f} s.")
            slot["detail"] = f"{actual:.1f} s · 1920×1080 · 30 fps"

        await self._step("final", clip_h, [final], final_fn)

        sub_h = _hash(clip_h, [s["narration"] for s in board["scenes"]], provider.name)
        out = self.project.dir / "output"

        async def subs_fn(slot):
            items = [(s["narration"], sc[s["id"]]["duration"], sc[s["id"]]["voice_seconds"], self._p(s["id"], "voice.mp3"))
                     for s in board["scenes"]]
            captions, paragraphs = await asyncio.to_thread(
                subtitles.captions_for_scenes, items, self.whisper, self.project.brief().language, provider.name != "fake")
            bad = subtitles.validate_srt_rules(captions)
            if bad:
                raise ProductionError("Subtitle rules were violated: " + "; ".join(bad[:3]))
            subtitles.write_outputs(captions, paragraphs, out)
            slot["detail"] = f"{len(captions)} captions · " + ("whisper alignment" if provider.name != "fake" and self.whisper else "timed by duration")

        await self._step("subtitles", sub_h, [out / "subs.srt", out / "transcript.txt"], subs_fn)
