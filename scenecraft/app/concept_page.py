"""Concepts: brand / product / series profiles with tone, defaults, rules and a memory the agent keeps growing."""
from __future__ import annotations

import tempfile
from pathlib import Path

from nicegui import app, ui

from scenecraft.app import theme
from scenecraft.app.layout import shell
from scenecraft.core import concepts, languages
from scenecraft.core.concepts import ConceptError, ConceptStore
from scenecraft.core.pipeline import effects
from scenecraft.core.projects import DURATIONS, VOICES
from scenecraft.core.registry import MODES, data_dir, get_registry

PROPS = "outlined dense"
_logos_mounted = False


def logo_url(c: concepts.Concept) -> str | None:
    """URL of the concept's logo (the concepts folder only ever contains logos)."""
    global _logos_mounted
    if not c.logo:
        return None
    if not _logos_mounted:
        root = data_dir() / "concepts"
        root.mkdir(parents=True, exist_ok=True)
        app.add_static_files("/concept-files", root)
        _logos_mounted = True
    return f"/concept-files/{c.id}/{c.logo}?v={c.updated}"


def concept_avatar(c: concepts.Concept, size: int = 44) -> None:
    url = logo_url(c)
    color = c.accent or "#7C3AED"
    with ui.element("div").style(
            f"width:{size}px;height:{size}px;border-radius:12px;flex:none;display:grid;place-items:center;overflow:hidden;"
            f"background:linear-gradient(135deg,{color},#06B6D4);color:#fff;font-weight:800;font-size:{size // 2.4:.0f}px"):
        if url:
            ui.image(url).style("width:100%;height:100%;object-fit:cover;background:#fff")
        else:
            ui.label(c.name[:1].upper())


def register() -> None:
    @ui.page("/concepts")
    def list_page():
        with shell("/concepts"):
            actions = theme.page_header("Concepts", "A concept is a brand, product or series. Videos made for it share one tone, "
                                                    "defaults and a memory that grows with every video.")
            store = ConceptStore(get_registry())

            def create() -> None:
                name = (new_name.value or "").strip()
                try:
                    c = store.save(None, name=name)
                except ConceptError as exc:
                    ui.notify(str(exc), type="negative")
                    return
                ui.navigate.to(f"/concepts/{c.id}")

            with ui.dialog() as dlg, ui.card().classes("w-[26rem] gap-3").style("border-radius:16px"):
                ui.label("New concept").classes("s-card-title")
                new_name = ui.input("Name", placeholder="e.g. Acme Billing").props(PROPS).classes("w-full")
                with ui.row().classes("justify-end w-full"):
                    ui.button("Cancel", on_click=dlg.close).props("flat color=grey-7")
                    ui.button("Create", on_click=create)
            with actions:
                ui.button("New concept", icon="add", on_click=dlg.open)

            items = store.list()
            if not items:
                theme.empty_state("palette", "No concepts yet",
                                  "Create one to keep a brand's voice, defaults and learnings in one place.")
            with ui.element("div").classes("w-full").style(
                    "display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:16px"):
                for c in items:
                    n_mem = len(store.memory(c.id))
                    with ui.link(target=f"/concepts/{c.id}").classes("no-underline"):
                        with theme.card(link=True):
                            with ui.row().classes("items-center gap-3 no-wrap"):
                                concept_avatar(c)
                                with ui.column().classes("gap-0"):
                                    ui.label(c.name).classes("s-card-title")
                                    ui.label(c.tone[:70] or "No tone notes yet").classes("s-muted")
                            with ui.row().classes("gap-2"):
                                if c.mode:
                                    theme.badge(MODES[c.mode], "primary")
                                if c.language:
                                    theme.badge(languages.name(c.language), "info")
                                theme.badge(f"{n_mem} memories", "muted", "psychology")

    @ui.page("/concepts/{concept_id}")
    def detail_page(concept_id: str):
        with shell("/concepts"):
            store = ConceptStore(get_registry())
            c = store.get(concept_id)
            if c is None:
                theme.notice("Concept not found.", "err")
                ui.link("Back to concepts →", "/concepts")
                return
            actions = theme.page_header(c.name, "Notes and defaults for every video made with this concept.")
            tmp = Path(tempfile.mkdtemp(prefix="scenecraft_logo_"))
            with actions:
                ui.button("All concepts", icon="arrow_back", on_click=lambda: ui.navigate.to("/concepts")).props("flat")
                ui.button("Delete", icon="delete_outline", on_click=lambda: _confirm_delete()).props("outline color=negative")

            def _confirm_delete() -> None:
                with ui.dialog() as d, ui.card().style("border-radius:16px"):
                    ui.label(f"Delete '{c.name}' and its memory? Videos already made are not affected.")
                    with ui.row().classes("justify-end w-full"):
                        ui.button("Cancel", on_click=d.close).props("flat color=grey-7")
                        ui.button("Delete", on_click=lambda: (store.delete(c.id), ui.navigate.to("/concepts"))).props("color=negative")
                d.open()

            theme.section("Identity")
            with theme.card():
                with ui.row().classes("w-full gap-4 no-wrap items-start").style("flex-wrap:wrap"):
                    name = ui.input("Name", value=c.name).props(PROPS).classes("grow").style("min-width:240px")
                    accent = ui.color_input("Accent color", value=c.accent or "#7C3AED").props(PROPS).classes("w-48")
                tone = ui.textarea("Tone of voice", value=c.tone,
                                   placeholder="e.g. Warm, confident, plain language. Short sentences. Never use jargon.") \
                    .props(PROPS + " autogrow").classes("w-full")
                with ui.row().classes("items-center gap-4"):
                    logo_box = ui.row().classes("items-center gap-3")

                    @ui.refreshable
                    def logo_view() -> None:
                        cur = store.get(c.id)
                        concept_avatar(cur, 56)
                        if cur.logo:
                            ui.label(cur.logo).classes("s-hint")
                            ui.button("Remove logo", on_click=lambda: (store.clear_logo(c.id), logo_view.refresh())).props("flat dense color=negative")

                    async def on_logo(e) -> None:
                        dest = tmp / Path(e.file.name).name
                        await e.file.save(dest)
                        try:
                            store.set_logo(c.id, dest, e.file.name)
                        except ConceptError as exc:
                            ui.notify(str(exc), type="negative")
                            return
                        logo_view.refresh()

                    with logo_box:
                        logo_view()
                    ui.upload(auto_upload=True, on_upload=on_logo, label="Upload logo (PNG, JPG, SVG)") \
                        .props("flat bordered accept=.png,.jpg,.jpeg,.svg,.webp").classes("w-72")

            theme.section("Defaults for new videos")
            with theme.card():
                ui.label("Choosing this concept on the Create screen pre-fills these. Leave a field empty to keep the app default.").classes("s-muted")
                with ui.row().classes("w-full gap-4 no-wrap").style("flex-wrap:wrap"):
                    mode = ui.select({"": "No preference", **MODES}, value=c.mode, label="Template").props(PROPS).classes("w-56")
                    duration = ui.select({0: "No preference", **DURATIONS}, value=c.duration, label="Duration").props(PROPS).classes("w-44")
                    language = ui.select({"": "No preference", **languages.LANGUAGES}, value=c.language,
                                         label="Narration language").props(PROPS).classes("w-52")
                    voice = ui.select({"": "No preference", **VOICES}, value=c.voice, label="Voice").props(PROPS).classes("w-44")
                with ui.row().classes("w-full gap-4 no-wrap").style("flex-wrap:wrap"):
                    effect = ui.select({"": "No preference", **{e: e for e in effects.EFFECTS}}, value=c.effect,
                                       label="Entrance effect").props(PROPS).classes("w-56")
                    transition = ui.select({"": "No preference", **{t: t for t in effects.TRANSITIONS}}, value=c.transition,
                                           label="Scene transition").props(PROPS).classes("w-52")

            theme.section("Rules")
            with theme.card():
                with ui.row().classes("w-full gap-4 no-wrap").style("flex-wrap:wrap"):
                    dos = ui.textarea("Do", value=c.dos, placeholder="One rule per line, e.g. Always end with the website address") \
                        .props(PROPS + " autogrow").classes("grow").style("min-width:260px")
                    donts = ui.textarea("Don't", value=c.donts, placeholder="e.g. Never mention competitors") \
                        .props(PROPS + " autogrow").classes("grow").style("min-width:260px")

            theme.section("Memory")
            with theme.card():
                ui.label("Short facts and summaries the agent reads before every video for this concept. "
                         "Edit or delete anything; credentials are removed automatically.").classes("s-muted")
                auto = ui.switch("Update the memory automatically after each finished video (uses one extra agent call)",
                                 value=c.auto_memory)

                @ui.refreshable
                def memory_list() -> None:
                    entries = store.memory(c.id)
                    if not entries:
                        theme.empty_state("psychology", "Nothing remembered yet", "Facts and video summaries will appear here.")
                    for m in entries:
                        with ui.row().classes("w-full items-start gap-2 no-wrap"):
                            theme.badge("video" if m.kind == "video" else "fact", "info" if m.kind == "video" else "primary")
                            box = ui.textarea(value=m.text).props("outlined dense autogrow").classes("grow")
                            ui.button(icon="save", on_click=lambda m=m, box=box: _save_entry(m.id, box.value)).props("flat dense round")
                            ui.button(icon="delete_outline", on_click=lambda m=m: _drop(m.id)).props("flat dense round color=negative")

                def _save_entry(entry_id: int, text: str) -> None:
                    try:
                        store.update_memory(entry_id, text)
                    except ConceptError as exc:
                        ui.notify(str(exc), type="negative")
                        return
                    ui.notify("Memory updated", type="positive")

                def _drop(entry_id: int) -> None:
                    store.delete_memory(entry_id)
                    memory_list.refresh()

                def _add() -> None:
                    store.add_memory(c.id, "fact", new_fact.value or "")
                    new_fact.value = ""
                    memory_list.refresh()

                with ui.row().classes("w-full items-center gap-2 no-wrap"):
                    new_fact = ui.input(placeholder="Add a fact, e.g. Our customers call the product 'the board'").props(PROPS).classes("grow")
                    ui.button("Add", icon="add", on_click=_add)
                memory_list()

            def save() -> None:
                try:
                    store.save(c.id, name=name.value or "", tone=tone.value or "", accent=accent.value or "",
                               mode=mode.value or "", duration=duration.value or 0, language=language.value or "",
                               voice=voice.value or "", effect=effect.value or "", transition=transition.value or "",
                               dos=dos.value or "", donts=donts.value or "", auto_memory=auto.value)
                except ConceptError as exc:
                    ui.notify(str(exc), type="negative")
                    return
                ui.notify("Concept saved", type="positive")

            with ui.row().classes("w-full justify-end"):
                ui.button("Save concept", icon="check", on_click=save).props("size=lg")
