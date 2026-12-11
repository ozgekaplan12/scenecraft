"""Script review screen: generate, edit narration, approve scenes, rewrite a scene."""
from __future__ import annotations

from nicegui import background_tasks, ui

from scenecraft.app import labels, theme
from scenecraft.app.layout import shell
import json

from scenecraft.core.pipeline import clips as clipmod
from scenecraft.core.pipeline import slides
from scenecraft.core.pipeline import scenario
from scenecraft.core.pipeline import storyboard as sb
from scenecraft.core.projects import BriefError, Project
from scenecraft.core.registry import MODES, get_registry

# project id -> {"running": bool, "error": str}; lets the page poll a background generation
GEN: dict[str, dict] = {}

TYPE_ICON = {"animated": "movie_filter", "live": "smart_toy", "clip": "content_cut"}  # noqa: E501
PROPS = "outlined dense"


async def _generate(project: Project) -> None:
    st = GEN.setdefault(project.id, {})
    st.update(running=True, error="")
    try:
        await scenario.generate_storyboard(get_registry(), project)
    except Exception as exc:  # shown to the user, details are in log.jsonl
        st["error"] = str(exc)
        project.log("storyboard_failed", error=str(exc))
    finally:
        st["running"] = False


def _start(project: Project) -> None:
    if not GEN.get(project.id, {}).get("running"):
        GEN[project.id] = {"running": True, "error": ""}
        background_tasks.create(_generate(project))


def register() -> None:
    @ui.page("/script")
    def list_page():
        with shell("/script"):
            theme.page_header("Script review", "Review, edit and approve the script the agent wrote.")
            ids = Project.list_ids()
            if not ids:
                theme.empty_state("fact_check", "No projects yet", "Create a brief first with 'New video'.")
            for pid in ids:
                p = Project(pid)
                b = p.brief()
                board = p.read_storyboard()
                status = board["status"] if board else "no script"
                shown = labels.BOARD_STATUS.get(status, status)
                with ui.link(target=f"/script/{pid}").classes("no-underline w-full"):
                    with theme.card(link=True):
                        with ui.row().classes("w-full items-center justify-between"):
                            with ui.column().classes("gap-0"):
                                ui.label(b.product_name).classes("s-card-title")
                                ui.label(f"{MODES[b.mode]} · {pid}").classes("s-muted")
                            theme.badge(shown, "ok" if status == "approved" else "warn" if board else "muted")

    @ui.page("/script/{project_id}")
    def detail_page(project_id: str):
        with shell("/script"):
            try:
                project = Project(project_id)
            except BriefError:
                theme.notice("Invalid project.", "err")
                return
            if not project.exists():
                theme.notice("Project not found.", "err")
                return
            body = ui.column().classes("w-full gap-4")

            def render() -> None:
                body.clear()
                board = project.read_storyboard()
                with body:
                    if board is None:
                        _render_waiting(project, GEN.get(project_id, {}))
                    else:
                        _render_board(project, board, render)

            last = {"sig": None}
            ui.timer(2.0, lambda: _tick(project_id, project, render, last))
            render()
            if project.read_storyboard() is None:
                _start(project)
                render()


def _signature(project: Project, project_id: str):
    p = project.storyboard_path()
    st = GEN.get(project_id, {})
    return (p.stat().st_mtime_ns if p.exists() else None, st.get("running"), st.get("error"), len(project.read_log()))


def _tick(project_id: str, project: Project, render, last: dict) -> None:
    """Re-render only while generating or when the file changed (never clobbers text being edited)."""
    sig = _signature(project, project_id)
    if last["sig"] is None:
        last["sig"] = sig
        return
    if (sig != last["sig"] and project.read_storyboard() is None) or sig[0] != last["sig"][0]:
        render()
    last["sig"] = sig


def _render_waiting(project: Project, st: dict) -> None:
    b = project.brief()
    theme.page_header(b.product_name, "Writing the script")
    if st.get("error"):
        theme.notice("Could not generate the script: " + st["error"], "err")
        ui.button("Try again", icon="refresh", on_click=lambda: (_start(project), ui.navigate.reload()))
        return
    with theme.card():
        with ui.row().classes("items-center gap-3"):
            ui.spinner(size="lg")
            with ui.column().classes("gap-0"):
                ui.label("The agent is writing the script...").classes("s-card-title")
                ui.label("This usually takes about half a minute.").classes("s-muted")
        for line in project.read_log()[-5:]:
            ui.label(f"{line['ts'][11:]}  {line['event']}").classes("text-xs s-mono text-gray-500")


def _clip_durations(project: Project) -> dict[str, float]:
    p = clipmod.analysis_dir(project) / "clips.json"
    return clipmod.durations(json.loads(p.read_text(encoding="utf-8"))) if p.exists() else {}


def _quiet_save(project: Project, board: dict, fn) -> None:
    """Apply a cosmetic change and store it without redrawing, so text typed elsewhere on the page is not lost."""
    try:
        fn()
    except sb.StoryboardError as exc:
        ui.notify(str(exc), type="negative")
        return
    project.write_storyboard(board)


def _look_controls(project: Project, board: dict, s: dict, first: bool, clip_durs: dict[str, float]) -> None:
    """Per-scene effect / transition / video layer. Cosmetic: saved immediately, no re-approval."""
    def save(fn) -> None:
        _quiet_save(project, board, fn)

    with ui.row().classes("w-full items-center gap-3").style("flex-wrap:wrap"):
        ui.icon("auto_awesome").classes("text-lg").style("color:var(--muted)")
        if s["type"] == "animated":
            ui.select(labels.EFFECT, value=s.get("effect", "none"), label="Effect",
                      on_change=lambda e, sid=s["id"]: save(lambda: sb.set_scene_options(
                          board, sid, effect=None if e.value == "none" else e.value))).props(PROPS).classes("w-48")
        if not first:
            opts = {"": "Project default"} | labels.TRANSITION
            ui.select(opts, value=s.get("transition", ""), label="Transition in",
                      on_change=lambda e, sid=s["id"]: save(lambda: sb.set_scene_options(
                          board, sid, transition=e.value or None))).props(PROPS).classes("w-48")
        if s["type"] == "animated" and clip_durs:
            media = s.get("media") or {}
            clip = ui.select({"": "No video"} | {n: n for n in clip_durs}, value=media.get("clip", ""),
                             label="Video layer").props(PROPS).classes("w-52")
            mode = ui.select(labels.MEDIA_MODE, value=media.get("mode", "background"), label="Layer style").props(PROPS).classes("w-52")
            start = ui.number("From (s)", value=media.get("start", 0), min=0, step=0.5).props(PROPS).classes("w-28")

            def apply_media(sid=s["id"]) -> None:
                cfg = {"clip": clip.value, "start": start.value or 0, "mode": mode.value} if clip.value else None
                save(lambda: sb.set_scene_options(board, sid, media=cfg, clips=clip_durs))

            for el in (clip, mode, start):
                el.on_value_change(lambda _e: apply_media())


def _slide_controls(project: Project, board: dict, s: dict, render) -> None:
    """Slide content editor (slide deck mode)."""
    files = project.brief().files
    images = [f for f in files if slides.is_image(f)]
    with ui.expansion("Slide content", icon="slideshow").classes("w-full"):
        with ui.row().classes("w-full gap-3 no-wrap").style("flex-wrap:wrap"):
            layout = ui.select(labels.LAYOUT, value=s.get("layout", "bullets"), label="Layout").props(PROPS).classes("w-56")
            title = ui.input("Title", value=s.get("title", "")).props(PROPS).classes("grow").style("min-width:260px")
        with ui.row().classes("w-full gap-3 no-wrap").style("flex-wrap:wrap"):
            points = ui.textarea("Points / left column (one per line)", value="\n".join(s.get("points", []))) \
                .props(PROPS + " autogrow").classes("grow").style("min-width:260px")
            points_b = ui.textarea("Right column (two columns only)", value="\n".join(s.get("points_b", []))) \
                .props(PROPS + " autogrow").classes("grow").style("min-width:260px")
        with ui.row().classes("w-full gap-3 no-wrap").style("flex-wrap:wrap"):
            number = ui.input("Big number", value=s.get("number", "")).props(PROPS).classes("w-44")
            caption = ui.input("Caption", value=s.get("caption", "")).props(PROPS).classes("grow").style("min-width:260px")
            image = ui.select({"": "No image"} | {n: n for n in images}, value=s.get("image", ""), label="Image").props(PROPS).classes("w-56")

        def lines(box) -> list[str]:
            return [ln.strip() for ln in (box.value or "").splitlines() if ln.strip()]

        def save_slide() -> None:
            try:
                sb.edit_slide(board, s["id"], files=files, layout=layout.value, title=title.value or "",
                              points=lines(points), points_b=lines(points_b), number=number.value or "",
                              caption=caption.value or "", image=image.value or "")
            except sb.StoryboardError as exc:
                ui.notify(str(exc), type="negative")
                return
            project.write_storyboard(board)
            render()

        ui.button("Save slide", icon="save", on_click=save_slide).props("flat")


def _render_board(project: Project, board: dict, render) -> None:
    brief = project.brief()
    clip_durs = _clip_durations(project)

    def save() -> None:
        project.write_storyboard(board)
        render()

    def guard(fn) -> None:
        try:
            fn()
        except sb.StoryboardError as exc:
            ui.notify(str(exc), type="negative")
            return
        save()

    ok = board["status"] == "approved"
    total = sum(s["duration"] for s in board["scenes"])
    approved_n = sum(1 for s in board["scenes"] if s["approval"] == sb.APPROVED)
    actions = theme.page_header(brief.product_name, f"{MODES[board['mode']]} · {len(board['scenes'])} scenes · {total:.0f} s (target {board['target_duration']} s)")
    with actions:
        theme.badge(f"{approved_n}/{len(board['scenes'])} approved", "ok" if ok else "warn", "check_circle" if ok else "pending")
        ui.select(labels.TRANSITION, value=board.get("default_transition", "none"), label="Default transition",
                  on_change=lambda e: _quiet_save(project, board, lambda: sb.set_default_transition(
                      board, None if e.value == "none" else e.value))).props(PROPS).classes("w-52")
        ui.button("Approve all", icon="done_all", on_click=lambda: guard(lambda: sb.approve_all(board))).props("outline")

    for idx, s in enumerate(board["scenes"]):
        approved = s["approval"] == sb.APPROVED
        with ui.column().classes("s-scene " + ("s-scene-ok" if approved else "s-scene-wait")):
            with ui.row().classes("w-full items-center justify-between"):
                with ui.row().classes("items-center gap-3"):
                    ui.label(s["id"].lstrip("s")).classes("s-num")
                    ui.label("Slide" if board["mode"] == "slides" else labels.scene_type(s["type"])).classes("font-semibold")
                    theme.badge(f"v{s['version']}", "muted")
                if approved:
                    theme.badge("Approved", "ok", "check")
            is_clip = s["type"] == "clip"
            with ui.row().classes("w-full gap-3 no-wrap"):
                visual = ui.textarea("What appears on screen", value=s["visual"]).props(PROPS + " autogrow").classes("grow")
                if is_clip:
                    with ui.column().classes("gap-2"):
                        ui.label(s["clip"]).classes("s-hint")
                        with ui.row().classes("gap-2 no-wrap"):
                            start = ui.number("Start (s)", value=s["start"], min=0, step=0.5).props(PROPS).classes("w-32")
                            end = ui.number("End (s)", value=s["end"], min=0.5, step=0.5).props(PROPS).classes("w-32")
                    dur = None
                else:
                    dur = ui.number("Duration (s)", value=s["duration"], min=1, max=120, step=1).props(PROPS).classes("w-28")
                    start = end = None
            narr = ui.textarea("Narration", value=s["narration"]).props(PROPS + " autogrow").classes("w-full")
            hint = ui.label(f"Narration takes about {sb.narration_seconds(narr.value):.0f} s").classes("s-hint -mt-2")
            narr.on_value_change(lambda e, h=hint: setattr(h, "text", f"Narration takes about {sb.narration_seconds(e.value or ''):.0f} s"))
            if s.get("flagged_terms"):
                with ui.row().classes("items-center gap-2"):
                    ui.label("Watch out when voiced:").classes("s-hint")
                    for t in s["flagged_terms"]:
                        theme.badge(t, "warn")
            if board["mode"] == "slides":
                _slide_controls(project, board, s, render)
            _look_controls(project, board, s, idx == 0, clip_durs)
            with ui.row().classes("items-center gap-2"):
                ui.button("Save changes", on_click=lambda s=s, d=dur, v=visual, n=narr, a=start, b=end: guard(
                    lambda: sb.edit_scene(board, s["id"], narration=n.value, visual=v.value,
                                          duration=d.value if d else None, start=a.value if a else None,
                                          end=b.value if b else None, clips=clip_durs or None))).props("flat")
                if approved:
                    ui.button("Undo approval", on_click=lambda s=s: guard(lambda: sb.approve_scene(board, s["id"], False))).props("flat color=grey-7")
                else:
                    ui.button("Approve scene", icon="check", on_click=lambda s=s: guard(lambda: sb.approve_scene(board, s["id"]))).props("color=positive")
            with ui.expansion("Rewrite", icon="auto_fix_high").classes("w-full"):
                inst = ui.input(placeholder="e.g. make it shorter and friendlier").props(PROPS).classes("w-full")
                busy = ui.spinner().props("size=sm")
                busy.visible = False

                async def rewrite(s=s, inst=inst, busy=busy) -> None:
                    if not (inst.value or "").strip():
                        ui.notify("Describe what you want.", type="warning")
                        return
                    busy.visible = True
                    try:
                        await scenario.rewrite_scene(get_registry(), project, s["id"], inst.value)
                    except Exception as exc:
                        ui.notify(f"Could not rewrite: {exc}", type="negative")
                        busy.visible = False
                        return
                    ui.notify(f"{s['id']} was rewritten; it needs your approval.", type="positive")
                    render()

                ui.button("Rewrite", icon="auto_fix_high", on_click=rewrite).props("flat")

    with ui.row().classes("w-full justify-end items-center gap-3"):
        if not ok:
            ui.label("Approve all scenes to continue to production.").classes("s-muted")

        def proceed() -> None:
            try:
                sb.require_approved(project.read_storyboard())
            except sb.StoryboardError as exc:
                ui.notify(str(exc), type="negative")
                return
            ui.navigate.to(f"/studio/{project.id}")

        b = ui.button("Continue to production", icon="arrow_forward", on_click=proceed).props("size=lg")
        if not ok:
            b.props("disable")
