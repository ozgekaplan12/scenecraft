"""Production screen: start/stop/resume production, per-scene progress, agent log, results."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from nicegui import background_tasks, ui

from scenecraft.app import labels, media, theme
from scenecraft.app.layout import shell
from scenecraft.core.pipeline import production as prodmod
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import BriefError, Project
from scenecraft.core.registry import MODES, get_registry

RUNS: dict[str, prodmod.Production] = {}   # live productions in this process

STEP_ICON = {prodmod.PENDING: "radio_button_unchecked", prodmod.RUNNING: "autorenew",
             prodmod.DONE: "check_circle", prodmod.FAILED: "error"}
STEP_CLASS = {prodmod.PENDING: "", prodmod.RUNNING: " s-step-run", prodmod.DONE: " s-step-done", prodmod.FAILED: " s-step-err"}
STATUS_BADGE = labels.RUN_STATUS


def _state(project: Project) -> dict:
    live = RUNS.get(project.id)
    return live.state if live else prodmod.load_state(project)


def _fmt_money(v: float) -> str:
    return f"${v:.2f}" if v >= 0.01 else (f"${v:.3f}" if v else "$0")


def _open_folder(path: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 - user-initiated, local folder
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError:
        ui.notify("Could not open the folder.", type="negative")


async def _run(prod: prodmod.Production, only: list[str] | None) -> None:
    pid = prod.project.id
    try:
        await prod.run(only=only)
    except Exception as exc:  # unexpected; expected failures are recorded in state by run()
        prod.state.update(status="error", error=f"Unexpected error: {exc}")
        prod._save()
    finally:
        RUNS.pop(pid, None)
    await _auto_memory(prod)


async def _auto_memory(prod: prodmod.Production) -> None:
    """After a finished video: if its concept has automatic memory on, note what it covered (one agent call)."""
    from scenecraft.core import concepts

    try:
        if prod.state.get("status") != "done":
            return
        brief = prod.project.brief()
        store = concepts.ConceptStore(get_registry())
        c = store.get(brief.concept_id) if brief.concept_id else None
        if c and c.auto_memory and not store.has_video_memory(c.id, prod.project.id):
            await concepts.update_memory(get_registry(), prod.project)
    except Exception as exc:  # the video is finished; a failed memory note must never look like a failed video
        prod.project.log("memory_failed", error=str(exc)[:200])


def _start(project: Project, only: list[str] | None = None, invalidate: str | None = None) -> None:
    if project.id in RUNS:
        return
    prod = prodmod.Production(get_registry(), project)
    if invalidate:
        prod.invalidate(invalidate)
    RUNS[project.id] = prod
    background_tasks.create(_run(prod, only))


def register() -> None:
    @ui.page("/studio")
    def list_page():
        with shell("/studio"):
            theme.page_header("Production studio", "Turn approved scripts into videos.")
            ids = Project.list_ids()
            ids = [i for i in ids if Project(i).read_storyboard() is not None]
            if not ids:
                theme.empty_state("movie_creation", "Nothing to produce yet", "Create a brief with 'New video' and approve the script first.")
            for pid in ids:
                p = Project(pid)
                b, st = p.brief(), _state(p)
                board = p.read_storyboard()
                label, kind = STATUS_BADGE.get(st["status"], (st["status"], "muted"))
                with ui.link(target=f"/studio/{pid}").classes("no-underline w-full"):
                    with theme.card(link=True):
                        with ui.row().classes("w-full items-center justify-between"):
                            with ui.column().classes("gap-0"):
                                ui.label(b.product_name).classes("s-card-title")
                                ui.label(f"{MODES[b.mode]} · {len(board['scenes'])} scenes · {labels.BOARD_STATUS.get(board['status'], board['status'])}").classes("s-muted")
                            theme.badge(label, kind)
                        ui.linear_progress(prodmod.progress_fraction(st, board), show_value=False, size="6px").classes("w-full")

    @ui.page("/studio/{project_id}")
    def detail_page(project_id: str):
        with shell("/studio"):
            try:
                project = Project(project_id)
            except BriefError:
                theme.notice("Invalid project.", "err")
                return
            board = project.read_storyboard() if project.exists() else None
            if board is None:
                theme.notice("No script found for this project.", "err")
                return
            brief = project.brief()
            view = {"final_shown": False}

            actions = theme.page_header(brief.product_name, f"{MODES[brief.mode]} · target {brief.duration} s")
            header_actions = actions
            body = ui.column().classes("w-full gap-5")

            def start(only=None, invalidate=None):
                _start(project, only, invalidate)
                refresh()

            def stop():
                if project.id in RUNS:
                    RUNS[project.id].cancel()
                    ui.notify("Stopping; it will stop when the current step ends.", type="info")

            @ui.refreshable
            def action_buttons():
                st = _state(project)
                running = project.id in RUNS
                approved = board["status"] == "approved"
                problems = prodmod.preflight(get_registry(), brief.mode, project)
                if running:
                    ui.button("Stop", icon="stop_circle", on_click=stop).props("outline color=negative")
                else:
                    resume = st["status"] in ("interrupted", "stopped", "error")
                    label = "Resume" if resume else ("Render again" if st["status"] == "done" else "Start production")
                    b = ui.button(label, icon="play_arrow" if st["status"] != "done" else "refresh", on_click=lambda: start())
                    if not approved or problems:
                        b.props("disable")
                    if st["status"] == "done":
                        b.props("outline")

            @ui.refreshable
            def notices():
                st = _state(project)
                if board["status"] != "approved":
                    with ui.row().classes("w-full"):
                        theme.notice("The script is not approved yet; approve all scenes to start production.", "warn")
                    ui.link("Go to script review →", f"/script/{project.id}").classes("text-sm")
                for p in prodmod.preflight(get_registry(), brief.mode, project):
                    theme.notice(p, "warn")
                for sid, reason in st.get("warnings", {}).items():
                    theme.notice(f"{sid}: the recording may not match the script (2 re-takes tried). Agent note: {reason}", "warn")
                if os.environ.get("SCENECRAFT_TTS") == "fake":
                    theme.notice("Test mode: speech synthesis is off (silent audio is produced). Remove the SCENECRAFT_TTS environment variable for real output.", "info")
                if st.get("error") and st["status"] in ("error", "interrupted", "stopped"):
                    theme.notice(st["error"], "err" if st["status"] == "error" else "warn")

            @ui.refreshable
            def stats():
                st = _state(project)
                t = st["totals"]
                frac = prodmod.progress_fraction(st, board)
                label, kind = STATUS_BADGE.get(st["status"], (st["status"], "muted"))
                with ui.row().classes("w-full gap-3"):
                    with theme.stat("Status", label):
                        ui.linear_progress(frac, show_value=False, size="8px").classes("w-full mt-2")
                        ui.label(f"{int(frac * 100)}%").classes("s-hint")
                    theme.stat("Scenes", str(len(board["scenes"])), f"{sum(s['duration'] for s in board['scenes']):.0f} s planned")
                    theme.stat("Voiceover", f"{t['voice_seconds']:.0f} s", f"{t['tts_chars']} characters voiced")
                    theme.stat("Agent cost", _fmt_money(t["agent_cost_usd"]),
                               f"{t['agent_input_tokens'] + t['agent_output_tokens']:,} tokens")

            @ui.refreshable
            def scenes():
                st = _state(project)
                running = project.id in RUNS
                for i, s in enumerate(board["scenes"], 1):
                    sc = st["scenes"].get(s["id"], {})
                    slots = [sc.get(n, {"status": prodmod.PENDING, "detail": "", "progress": 0}) for n in prodmod.SCENE_STEPS]
                    all_done = all(x["status"] == prodmod.DONE for x in slots)
                    any_run = any(x["status"] == prodmod.RUNNING for x in slots)
                    any_err = any(x["status"] == prodmod.FAILED for x in slots)
                    cls = "s-scene-err" if any_err else "s-scene-run" if any_run else "s-scene-ok" if all_done else ""
                    with ui.column().classes(f"s-scene {cls}"):
                        with ui.row().classes("w-full items-center justify-between no-wrap"):
                            with ui.row().classes("items-center gap-3 no-wrap"):
                                ui.label(str(i)).classes("s-num")
                                with ui.column().classes("gap-0"):
                                    ui.label(f"{s['id']} · {labels.scene_type(s['type'])}").classes("font-semibold")
                                    d = sc.get("duration")
                                    ui.label((f"{d:.1f} s" if d else f"~{s['duration']:.0f} s")).classes("s-hint")
                            if all_done and not running:
                                ui.button("Redo visual", icon="auto_fix_high",
                                          on_click=lambda sid=s["id"]: start([sid], sid)).props("flat dense size=sm")
                        ui.label(s["narration"]).classes("s-muted").style("display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden")
                        with ui.row().classes("gap-2"):
                            for name, slot in zip(prodmod.SCENE_STEPS, slots):
                                with ui.element("span").classes("s-step" + STEP_CLASS[slot["status"]]):
                                    ic = ui.icon(STEP_ICON[slot["status"]])
                                    if slot["status"] == prodmod.RUNNING:
                                        ic.classes("animate-spin")
                                    ui.label(prodmod.STEP_LABELS_BY_TYPE.get(s["type"], prodmod.STEP_LABELS)[name])
                        run_slot = next((x for x in slots if x["status"] == prodmod.RUNNING), None)
                        if run_slot and run_slot.get("progress"):
                            ui.linear_progress(run_slot["progress"], show_value=False, size="5px").classes("w-full")
                        errs = [x["detail"] for x in slots if x["status"] == prodmod.FAILED and x.get("detail")]
                        if errs:
                            ui.label(errs[0]).classes("text-sm text-red-700")
                        details = [x["detail"] for x in slots if x["status"] == prodmod.DONE and x.get("detail")]
                        if details and not any_run:
                            ui.label(" · ".join(details)).classes("s-hint")

            @ui.refreshable
            def log_panel():
                lines = project.read_log()[-80:]
                with ui.column().classes("s-log s-mono gap-0"):
                    if not lines:
                        ui.label("No log entries yet.").classes("t")
                    for e in reversed(lines):
                        text, cls = _humanize(e)
                        if text is None:
                            continue
                        with ui.row().classes("no-wrap gap-0"):
                            ui.label(e["ts"][11:]).classes("t")
                            ui.label(text).classes(cls)

            @ui.refreshable
            def result():
                st = _state(project)
                out = project.dir / "output"
                if st["status"] != "done" or not (out / "final.mp4").exists():
                    return
                media.ensure(project)
                with theme.card():
                    with ui.row().classes("items-center gap-2"):
                        ui.icon("check_circle").classes("text-green-600 text-2xl")
                        ui.label("Your video is ready").classes("s-card-title")
                        ui.label(st["final"].get("detail", "")).classes("s-muted")
                    ui.video(f"/media/{project.id}/final.mp4").classes("s-video")
                    with ui.row().classes("gap-2"):
                        ui.button("Download MP4", icon="download", on_click=lambda: ui.download.file(out / "final.mp4", f"{brief.product_name}.mp4"))
                        if (out / "subs.srt").exists():
                            ui.button("SRT", icon="subtitles", on_click=lambda: ui.download.file(out / "subs.srt")).props("outline")
                        if (out / "transcript.txt").exists():
                            ui.button("Transcript", icon="description", on_click=lambda: ui.download.file(out / "transcript.txt")).props("outline")
                        ui.button("Show in folder", icon="folder_open", on_click=lambda: _open_folder(out)).props("flat")

            with actions:
                action_buttons()
            with body:
                notices()
                stats()
                result()
                with ui.row().classes("w-full gap-5 items-start no-wrap").style("flex-wrap:wrap"):
                    with ui.column().classes("gap-3").style("flex:1 1 560px;min-width:0"):
                        theme.section("Scenes")
                        scenes()
                    with ui.column().classes("gap-3").style("flex:1 1 360px;min-width:0"):
                        theme.section("Agent log")
                        log_panel()

            def refresh() -> None:
                for r in (action_buttons, notices, stats, scenes, log_panel):
                    r.refresh()
                st = _state(project)
                if st["status"] == "done" and not view["final_shown"]:
                    view["final_shown"] = True
                    result.refresh()
                elif st["status"] != "done":
                    view["final_shown"] = False

            sig = {"v": None}

            def tick() -> None:
                st = _state(project)
                cur = (st.get("updated"), project.id in RUNS, st["status"], len(project.read_log()))
                if cur != sig["v"] or project.id in RUNS:
                    sig["v"] = cur
                    refresh()

            ui.timer(1.5, tick)


def _humanize(e: dict) -> tuple[str | None, str]:
    ev = e["event"]
    step_names = {"html": "scene", "voice": "voice", "sync": "timing", "video": "video", "clip": "clip",
                  "final": "join", "subtitles": "subtitles"}

    def nice(step: str) -> str:
        if "/" in step:
            sid, n = step.split("/", 1)
            return f"{sid} · {step_names.get(n, n)}"
        return step_names.get(step, step)

    if ev == "production_started":
        return f"Production started ({e.get('scenes')} scenes)", "acc"
    if ev == "production_done":
        return "Production finished", "ok"
    if ev == "production_failed":
        return f"Production stopped: {e.get('error', '')}", "err"
    if ev == "production_cancelled":
        return "Production stopped", ""
    if ev == "step_started":
        return f"▶ {nice(e['step'])}", ""
    if ev == "step_done":
        return f"✓ {nice(e['step'])}" + (f" — {e['detail']}" if e.get("detail") else ""), "ok"
    if ev == "step_failed":
        return f"✗ {nice(e['step'])}: {e.get('error', '')}", "err"
    if ev == "agent_text":
        return f"Agent{' (' + e['scene'] + ')' if e.get('scene') else ''}: {str(e.get('text', ''))[:140]}", "acc"
    where = f" ({e['scene']})" if e.get("scene") else ""
    if ev == "tool_use":
        return f"Agent is producing output{where}", "acc"
    if ev == "agent_usage":
        return f"Agent usage{where}: {_fmt_money(e.get('cost_usd') or 0)}", ""
    if ev == "usage":
        return f"Agent usage: {_fmt_money(e.get('cost_usd') or 0)}", ""
    if ev == "storyboard_ready":
        return f"Script ready ({e.get('scenes')} scenes)", "ok"
    if ev == "scene_html_rejected":
        return f"{e.get('scene')} HTML rejected: {e.get('reason', '')}", "err"
    return None, ""
