"""Merge screen: pick finished videos and/or upload clips, order them, choose the transitions, export one MP4."""
from __future__ import annotations

import tempfile
from pathlib import Path

from nicegui import run, ui

from scenecraft.app import theme
from scenecraft.app.layout import shell
from scenecraft.core import languages, tools
from scenecraft.core.pipeline import versions
from scenecraft.core.pipeline import merge as mergemod
from scenecraft.core.projects import Project
from scenecraft.core.registry import MODES

PROPS = "outlined dense"
TRANSITION_LABELS = {"none": "Cut (no transition)", "fade": "Fade", "slide": "Slide", "zoom": "Zoom", "wipe": "Wipe"}


def finished_projects() -> dict[str, str]:
    """{project id: label} of every project that has a final video."""
    out = {}
    for pid in Project.list_ids():
        p = Project(pid)
        if versions.has_output(p):
            b = p.brief()
            out[pid] = f"{b.product_name} · {MODES.get(b.mode, b.mode)} · {pid}"
    return out


def register() -> None:
    @ui.page("/merge")
    def page():
        tmp = Path(tempfile.mkdtemp(prefix="scenecraft_merge_up_"))
        items: list[dict] = []   # {name, path, srt, transcript, duration, transition (into this item from the previous one)}
        view = {"default": "fade"}

        with shell("/merge"):
            theme.page_header("Merge videos", "Join finished videos or clips into one MP4. Reorder them and choose how each one blends into the next.")

            @ui.refreshable
            def timeline():
                if not items:
                    theme.empty_state("merge_type", "Nothing to merge yet", "Add at least two videos from your projects or upload clips.")
                    return
                total = sum(i["duration"] for i in items)
                ui.label(f"{len(items)} clip{'s' if len(items) != 1 else ''} · {total:.0f} s before transitions").classes("s-hint")
                for n, it in enumerate(items):
                    if n:
                        with ui.row().classes("w-full items-center gap-2 pl-4"):
                            ui.icon("subdirectory_arrow_right").classes("text-gray-500")
                            sel = ui.select(TRANSITION_LABELS, value=it["transition"], label="Transition into this clip") \
                                .props(PROPS).classes("w-64")
                            sel.on_value_change(lambda e, it=it: it.__setitem__("transition", e.value))
                    with ui.row().classes("s-scene s-scene-ok w-full items-center justify-between no-wrap"):
                        with ui.row().classes("items-center gap-3 no-wrap"):
                            ui.label(str(n + 1)).classes("s-num")
                            with ui.column().classes("gap-0"):
                                ui.label(it["name"]).classes("font-semibold")
                                ui.label(f"{it['duration']:.1f} s" + (" · has subtitles" if it.get("srt") else "")).classes("s-hint")
                        with ui.row().classes("gap-1 no-wrap"):
                            ui.button(icon="arrow_upward", on_click=lambda n=n: move(n, -1)).props("flat dense round size=sm") \
                                .set_enabled(n > 0)
                            ui.button(icon="arrow_downward", on_click=lambda n=n: move(n, 1)).props("flat dense round size=sm") \
                                .set_enabled(n < len(items) - 1)
                            ui.button(icon="close", on_click=lambda n=n: remove(n)).props("flat dense round size=sm color=negative")

            def move(n: int, delta: int) -> None:
                m = n + delta
                if 0 <= m < len(items):
                    items[n], items[m] = items[m], items[n]
                    timeline.refresh()

            def remove(n: int) -> None:
                items.pop(n)
                timeline.refresh()

            async def add(path: Path, name: str, srt: Path | None = None, transcript: Path | None = None) -> None:
                try:
                    info = await run.io_bound(tools.probe_media, path)
                except tools.ToolError:
                    ui.notify(f"'{name}' is not a readable video.", type="negative")
                    return
                items.append({"name": name, "path": path, "srt": srt, "transcript": transcript,
                              "duration": info["duration"], "transition": view["default"]})
                timeline.refresh()

            theme.section("1 · Add videos")
            with theme.card():
                options = finished_projects()
                with ui.row().classes("w-full items-center gap-3 no-wrap"):
                    pick = ui.select(options, label="From your projects").props(PROPS).classes("grow")

                    async def add_project() -> None:
                        if not pick.value:
                            return
                        p = Project(pick.value)
                        out = p.dir / "output"
                        await add(out / "final.mp4", p.brief().product_name,
                                  out / "subs.srt" if (out / "subs.srt").exists() else None,
                                  out / "transcript.txt" if (out / "transcript.txt").exists() else None)

                    ui.button("Add", icon="add", on_click=add_project).props("outline")
                if not options:
                    ui.label("No finished projects yet; upload clips below.").classes("s-hint")

                async def on_upload(e) -> None:
                    name = Path(e.file.name).name
                    dest = tmp / f"{len(items)}_{name}"
                    await e.file.save(dest)
                    await add(dest, name)

                ui.upload(multiple=True, auto_upload=True, on_upload=on_upload, label="Drop video clips here or browse") \
                    .props("flat bordered accept=video/*").classes("w-full")
                default = ui.select({k: v for k, v in TRANSITION_LABELS.items()}, value=view["default"],
                                    label="Default transition for new clips").props(PROPS).classes("w-64")
                default.on_value_change(lambda e: view.__setitem__("default", e.value))

            theme.section("2 · Order and transitions")
            timeline()

            theme.section("3 · Export")
            with theme.card():
                with ui.row().classes("w-full gap-4 no-wrap").style("flex-wrap:wrap"):
                    name = ui.input("Name of the merged video", value="Merged video").props(PROPS).classes("grow").style("min-width:260px")
                    lang = ui.select(languages.LANGUAGES, value=languages.DEFAULT, label="Language of the result").props(PROPS).classes("w-52")
                ui.label("Subtitles from the clips are kept and moved to their new position. The result appears in Projects.").classes("s-hint")
                err = ui.label().classes("text-red-700 font-medium")
                busy = ui.spinner().props("size=sm")
                busy.visible = False

                async def do_merge() -> None:
                    err.text = ""
                    if len(items) < 2:
                        err.text = "Add at least two videos."
                        return
                    sources = [mergemod.Source(i["path"], i["name"], i.get("srt"), i.get("transcript")) for i in items]
                    transitions = [i["transition"] for i in items[1:]]
                    busy.visible = True
                    merge_btn.props("loading")
                    try:
                        project = await mergemod.merge_videos(sources, transitions, name.value or "", lang.value)
                    except (mergemod.MergeError, tools.ToolError) as exc:
                        err.text = str(exc)
                        return
                    finally:
                        busy.visible = False
                        merge_btn.props(remove="loading")
                    ui.notify("Merged.", type="positive")
                    ui.navigate.to(f"/preview/{project.id}")

                with ui.row().classes("w-full justify-end"):
                    merge_btn = ui.button("Merge videos", icon="merge_type", on_click=do_merge).props("size=lg")
