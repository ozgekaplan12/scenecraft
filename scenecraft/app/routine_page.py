"""Routines: recurring or one-off video productions that run while the app is open."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from nicegui import ui

from scenecraft.app import theme
from scenecraft.app.layout import shell
from scenecraft.core import concepts, languages, routines
from scenecraft.core.projects import DURATIONS, VOICES
from scenecraft.core.registry import MODES, get_registry
from scenecraft.core.routines import RoutineError, RoutineStore

PROPS = "outlined dense"
STATUS_KIND = {routines.AWAITING: "warn", routines.RUNNING_: "info", routines.DONE_: "ok",
               routines.FAILED_: "err", routines.SKIPPED_: "muted"}
POLICY_LABELS = {"run_once": "Run once when the app opens", "skip": "Skip missed runs"}
KIND_LABELS = {"daily": "Every day", "weekly": "Every week", "monthly": "Every month", "once": "Once"}

_scheduler: routines.Scheduler | None = None


def _prod_hook(prod, started: bool) -> None:
    """Show a routine's production on the Studio screen like any other production."""
    from scenecraft.app.studio_page import RUNS
    if started:
        RUNS[prod.project.id] = prod
    else:
        RUNS.pop(prod.project.id, None)


def get_scheduler() -> routines.Scheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = routines.Scheduler(get_registry(), prod_hook=_prod_hook)
    return _scheduler


async def start_scheduler() -> None:
    """Runs on app start: due routines (including missed ones) are handled right away, then every 30 s."""
    asyncio.get_running_loop().create_task(get_scheduler().loop())


def _next_run_text(r: routines.Routine) -> str:
    if not r.enabled:
        return "Paused"
    nxt = routines.next_after(r.schedule, max(r.last_handled, datetime.now() - timedelta(seconds=1)))
    return nxt.strftime("%a %Y-%m-%d %H:%M") if nxt else "Finished"


def _run_link(run: routines.Run) -> None:
    if not run.project_id:
        return
    target = f"/script/{run.project_id}" if run.status == routines.AWAITING else f"/preview/{run.project_id}"
    ui.link("Open project →", target).classes("text-sm")


def register() -> None:
    @ui.page("/routines")
    def list_page():
        with shell("/routines"):
            reg = get_registry()
            store = RoutineStore(reg)
            actions = theme.page_header("Routines", "Produce videos on a schedule. Routines run while Scenecraft is open; "
                                                    "each run creates a normal project.")
            with actions:
                ui.button("New routine", icon="add", on_click=lambda: ui.navigate.to("/routines/new"))

            @ui.refreshable
            def body() -> None:
                waiting = routines.pending_approvals(reg)
                if waiting:
                    with ui.row().classes("w-full items-center gap-3"):
                        theme.notice(f"{len(waiting)} script{'s' if len(waiting) != 1 else ''} from routines "
                                     f"{'are' if len(waiting) != 1 else 'is'} waiting for your approval.", "warn")
                        ui.link("Review →", f"/script/{waiting[0].project_id}")
                items = store.list()
                if not items:
                    theme.empty_state("schedule", "No routines yet",
                                      "Example: every Monday 09:00, make a 60 s update video for your brand.")
                cstore = concepts.ConceptStore(reg)
                for r in items:
                    cname = (cstore.get(r.concept_id).name if r.concept_id and cstore.get(r.concept_id) else "")
                    with theme.card():
                        with ui.row().classes("w-full items-center justify-between no-wrap"):
                            with ui.column().classes("gap-0"):
                                ui.label(r.name).classes("s-card-title")
                                ui.label(f"{r.describe()} · {MODES[r.brief['mode']]} · {r.brief['duration']} s"
                                         + (f" · {cname}" if cname else "")).classes("s-muted")
                            sw = ui.switch(value=r.enabled)
                            sw.on_value_change(lambda e, rid=r.id: (store.set_enabled(rid, e.value), body.refresh()))
                        with ui.row().classes("items-center gap-2"):
                            theme.badge("Next: " + _next_run_text(r), "info" if r.enabled else "muted", "event")
                            theme.badge("Auto-approves script" if r.auto_approve else "Waits for script approval",
                                        "primary" if r.auto_approve else "muted")
                            theme.badge(POLICY_LABELS[r.missed_policy], "muted")
                        with ui.row().classes("gap-2"):
                            ui.button("Run now", icon="play_arrow", on_click=lambda r=r: run_now(r))
                            ui.button("Edit", icon="edit", on_click=lambda rid=r.id: ui.navigate.to(f"/routines/{rid}")).props("outline")
                            ui.button("Delete", icon="delete_outline", on_click=lambda rid=r.id: delete(rid)).props("flat color=negative")

                theme.section("Run history")
                runs = store.runs(limit=30)
                names = {x.id: x.name for x in items}
                if not runs:
                    theme.empty_state("history", "No runs yet", "Runs appear here with their status and agent cost.")
                for run in runs:
                    with theme.card("s-card-flat"):
                        with ui.row().classes("w-full items-center justify-between no-wrap"):
                            with ui.column().classes("gap-0"):
                                ui.label(names.get(run.routine_id, "(deleted routine)")).classes("font-semibold")
                                ui.label(run.started.replace("T", " ") + (" · manual" if run.trigger == "manual" else "")).classes("s-hint")
                            with ui.row().classes("items-center gap-3"):
                                ui.label(f"${run.cost_usd:.2f}").classes("s-hint")
                                theme.badge(routines.run_label(reg, run), STATUS_KIND.get(run.status, "muted"))
                                _run_link(run)
                        if run.error:
                            ui.label(run.error).classes("text-sm text-red-700")

            def run_now(r: routines.Routine) -> None:
                task = get_scheduler().launch(r, None, trigger="manual")
                ui.notify("Routine started" if task else "This routine is already running.", type="positive" if task else "warning")
                body.refresh()

            def delete(rid: str) -> None:
                store.delete(rid)
                body.refresh()

            body()
            ui.timer(3.0, body.refresh)

    @ui.page("/routines/{routine_id}")
    def edit_page(routine_id: str):
        with shell("/routines"):
            reg = get_registry()
            store = RoutineStore(reg)
            cstore = concepts.ConceptStore(reg)
            r = None if routine_id == "new" else store.get(routine_id)
            if routine_id != "new" and r is None:
                theme.notice("Routine not found.", "err")
                ui.link("Back to routines →", "/routines")
                return
            b = r.brief if r else {}
            s = r.schedule if r else {"kind": "weekly", "time": "09:00", "weekday": 0}
            theme.page_header("Edit routine" if r else "New routine",
                              "Pick a template and a schedule. Use {date} in the title or topics to insert the run date.")

            theme.section("What to make")
            with theme.card():
                name = ui.input("Routine name", value=r.name if r else "", placeholder="e.g. Monday product update").props(PROPS).classes("w-full")
                concept_opts = {"": "No concept", **{c.id: c.name for c in cstore.list()}}
                concept = ui.select(concept_opts, value=r.concept_id if r else "", label="Concept").props(PROPS).classes("w-full")
                with ui.row().classes("w-full gap-4 no-wrap").style("flex-wrap:wrap"):
                    mode = ui.select({m: MODES[m] for m in routines.ROUTINE_MODES}, value=b.get("mode", "animated"),
                                     label="Template").props(PROPS).classes("w-56")
                    duration = ui.select(DURATIONS, value=b.get("duration", 60), label="Duration").props(PROPS).classes("w-44")
                    language = ui.select(languages.LANGUAGES, value=b.get("language", languages.DEFAULT),
                                         label="Narration language").props(PROPS).classes("w-52")
                    voice = ui.select(VOICES, value=b.get("voice", "female"), label="Voice").props(PROPS).classes("w-44")
                title = ui.input("Video title / product name", value=b.get("product_name", ""),
                                 placeholder="e.g. Acme weekly update {date}").props(PROPS).classes("w-full")
                topics = ui.textarea("What to cover", value=b.get("topics", ""),
                                     placeholder="What should every run talk about?").props(PROPS + " autogrow").classes("w-full")
                audience = ui.input("Target audience", value=b.get("audience", "")).props(PROPS).classes("w-full")

                def prefill(e) -> None:
                    c = cstore.get(e.value) if e.value else None
                    if c:
                        d = concepts.brief_defaults(c)
                        if d.get("mode") in routines.ROUTINE_MODES:
                            mode.value = d["mode"]
                        for key, el in (("duration", duration), ("language", language), ("voice", voice)):
                            if key in d:
                                el.value = d[key]

                concept.on_value_change(prefill)

            theme.section("When")
            with theme.card():
                kind = ui.select(KIND_LABELS, value=s["kind"], label="Repeat").props(PROPS).classes("w-56")
                with ui.row().classes("w-full gap-4 no-wrap items-start").style("flex-wrap:wrap"):
                    weekday = ui.select(dict(enumerate(routines.WEEKDAYS)), value=s.get("weekday", 0), label="Weekday").props(PROPS).classes("w-48")
                    day = ui.number("Day of month", value=s.get("day", 1), min=1, max=31, step=1, precision=0).props(PROPS).classes("w-44")
                    at_time = ui.input("Time", value=s.get("time", "09:00")).props(PROPS + " type=time").classes("w-40")
                    at_date = ui.input("Date and time", value=s.get("at", (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:00"))) \
                        .props(PROPS + " type=datetime-local").classes("w-64")

                def sync_kind() -> None:
                    k = kind.value
                    weekday.set_visibility(k == "weekly")
                    day.set_visibility(k == "monthly")
                    at_time.set_visibility(k != "once")
                    at_date.set_visibility(k == "once")

                kind.on_value_change(lambda _e: sync_kind())
                sync_kind()

            theme.section("How it runs")
            with theme.card():
                auto = ui.switch("Approve the script automatically and produce the video (otherwise it waits for you)",
                                 value=r.auto_approve if r else False)
                ui.label("With automatic approval nobody reviews the script before the voiceover is paid for. "
                         "Leave it off until you trust the concept's output.").classes("s-hint")
                policy = ui.select(POLICY_LABELS, value=r.missed_policy if r else "run_once",
                                   label="If a run is missed because the app was closed").props(PROPS).classes("w-96")
                enabled = ui.switch("Enabled", value=r.enabled if r else True)

            def schedule() -> dict:
                k = kind.value
                if k == "once":
                    return {"kind": "once", "at": (at_date.value or "")[:16]}
                out = {"kind": k, "time": at_time.value or ""}
                if k == "weekly":
                    out["weekday"] = int(weekday.value)
                if k == "monthly":
                    out["day"] = int(day.value or 1)
                return out

            def save() -> None:
                brief = {"mode": mode.value, "duration": duration.value, "language": language.value, "voice": voice.value,
                         "product_name": title.value or "", "topics": topics.value or "", "audience": audience.value or ""}
                try:
                    store.save(r.id if r else None, name=name.value or "", brief=brief, schedule=schedule(),
                               concept_id=concept.value or "", auto_approve=auto.value, missed_policy=policy.value,
                               enabled=enabled.value)
                except RoutineError as exc:
                    ui.notify(str(exc), type="negative")
                    return
                ui.notify("Routine saved", type="positive")
                ui.navigate.to("/routines")

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=lambda: ui.navigate.to("/routines")).props("flat color=grey-7")
                ui.button("Save routine", icon="check", on_click=save).props("size=lg")
