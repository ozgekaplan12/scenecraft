"""Skills & connections screen: Skills, MCP connections, Instructions."""
from __future__ import annotations

from nicegui import run, ui

from scenecraft.app import labels, publish_ui, share_ui, theme
from scenecraft.app.layout import shell
from scenecraft.core import secrets
from scenecraft.core.pipeline import tts
from scenecraft.core.prompt import build_instruction
from scenecraft.core.registry import KINDS, MODES, SOURCES, RegistryError, get_registry

STATUS_KIND = {"connected": "ok", "local": "info", "disconnected": "err"}
SOURCE_KIND = {"core": "primary", "ours": "info", "external": "muted"}
PROPS = "outlined dense"
BUILTIN_CONNS = {"ffmpeg", "playwright", "faster-whisper", "elevenlabs"}


def _fail(exc: Exception) -> None:
    ui.notify(str(exc), type="negative")


# ---- Skills ---------------------------------------------------------------
@ui.refreshable
def skills_tab() -> None:
    reg = get_registry()
    conns = {c.id: c for c in reg.list_connections()}
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Skills the agent may use. Turned-off skills are never given to the agent.").classes("s-muted")
        ui.button("Add skill", icon="add", on_click=lambda: add_skill_dialog().open())
    for s in reg.list_skills():
        missing = [conns[c].name for c in s.connections if conns[c].status == "disconnected"]
        with theme.card():
            with ui.row().classes("w-full items-start justify-between no-wrap"):
                with ui.column().classes("gap-1"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(s.name).classes("s-card-title")
                        theme.badge(labels.SOURCE.get(s.source, s.source), SOURCE_KIND[s.source])
                        if s.locked:
                            theme.badge("locked", "warn", "lock")
                    ui.label(s.description).classes("s-muted")
                sw = ui.switch(value=s.enabled)
                if s.locked:
                    sw.disable()
                sw.on_value_change(lambda e, sid=s.id: _toggle(sid, e.value))
            with ui.row().classes("gap-2 items-center"):
                for m in s.modes:
                    theme.badge(MODES[m], "primary")
                for c in s.connections:
                    theme.badge(conns[c].name, STATUS_KIND[conns[c].status], "bolt")
            if s.enabled and missing:
                theme.notice("Not connected: " + ", ".join(missing) + ". Connect before production starts.", "warn")
            with ui.expansion("Extra instruction", icon="edit_note").classes("w-full"):
                ta = ui.textarea(value=s.extra_instruction, placeholder="Extra instruction for this skill (SKILL.md stays unchanged)").props(PROPS + " autogrow").classes("w-full")
                with ui.row():
                    ui.button("Save", on_click=lambda sid=s.id, ta=ta: _save_extra(sid, ta.value))
                    if s.source != "core":
                        ui.button("Delete skill", on_click=lambda sid=s.id: _remove_skill(sid)).props("flat color=negative")


def _toggle(sid: str, value: bool) -> None:
    try:
        get_registry().set_skill_enabled(sid, value)
    except RegistryError as exc:
        _fail(exc)
    skills_tab.refresh()


def _save_extra(sid: str, text: str) -> None:
    get_registry().set_skill_extra(sid, text)
    ui.notify("Extra instruction saved", type="positive")


def _remove_skill(sid: str) -> None:
    try:
        get_registry().remove_skill(sid)
    except RegistryError as exc:
        return _fail(exc)
    skills_tab.refresh()


def add_skill_dialog() -> ui.dialog:
    with ui.dialog() as dlg, ui.card().classes("w-[34rem] gap-3").style("border-radius:16px"):
        ui.label("Add skill").classes("s-card-title")
        ui.label("Enter the path of a folder containing SKILL.md, or a git URL.").classes("s-muted")
        loc = ui.input("Folder path or git URL").props(PROPS).classes("w-full")
        src = ui.select({k: labels.SOURCE[k] for k in SOURCES[1:]}, value="external", label="Source").props(PROPS).classes("w-full")
        modes = ui.select(MODES, multiple=True, value=list(MODES), label="Modes it applies to").props(PROPS).classes("w-full")
        err = ui.label().classes("text-sm text-red-700")
        busy = ui.spinner().props("size=sm")
        busy.visible = False

        async def submit() -> None:
            err.text = ""
            busy.visible = True
            try:
                await run.io_bound(get_registry().add_skill, loc.value, src.value, list(modes.value))
            except RegistryError as exc:
                err.text = f"Rejected: {exc}"
                return
            finally:
                busy.visible = False
            dlg.close()
            ui.notify("Skill added", type="positive")
            skills_tab.refresh()

        with ui.row().classes("justify-end w-full"):
            ui.button("Cancel", on_click=dlg.close).props("flat color=grey-7")
            ui.button("Validate and add", on_click=submit)
    return dlg


# ---- MCP connections ----------------------------------------------------------
def _voice_picker(reg) -> None:
    """Default female/male voices, chosen from the ElevenLabs account."""
    box = ui.column().classes("w-full gap-2")

    async def load() -> None:
        try:
            key = secrets.get_secret(tts.KEY_REF)
            voices = await run.io_bound(tts.list_voices, key) if key else []
        except (secrets.SecretError, tts.TTSError) as exc:
            return _fail(exc)
        if not voices:
            ui.notify("No voices found in the account, or no key entered.", type="warning")
            return
        opts = {v["id"]: f"{v['name']}" + (f" ({v['gender']})" if v["gender"] else "") for v in voices}
        box.clear()
        with box:
            with ui.row().classes("w-full gap-3 no-wrap"):
                for slot, label in (("female", "Female voice"), ("male", "Male voice")):
                    cur = reg.get_setting(f"voice_id:{slot}")
                    sel = ui.select(opts, value=cur if cur in opts else None, label=label).props(PROPS).classes("grow")
                    sel.on_value_change(lambda e, slot=slot: (reg.set_setting(f"voice_id:{slot}", e.value or ""),
                                                              ui.notify("Voice saved", type="positive")))

    ui.button("Load voices", icon="record_voice_over", on_click=load).props("flat")
    ui.label("If you pick none, a voice that speaks the video's language (and matches the gender) is chosen automatically.").classes("s-hint")


@ui.refreshable
def connections_tab() -> None:
    reg = get_registry()
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("MCP servers and local tools. API keys are kept only in the operating system keychain.").classes("s-muted")
        ui.button("Add connection", icon="add", on_click=lambda: add_connection_dialog().open())
    for c in reg.list_connections():
        with theme.card():
            with ui.row().classes("w-full items-start justify-between no-wrap"):
                with ui.column().classes("gap-1"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(c.name).classes("s-card-title")
                        theme.badge(labels.CONN_KIND.get(c.kind, c.kind), "muted")
                        theme.badge(labels.CONN_STATUS.get(c.status, c.status), STATUS_KIND[c.status])
                    ui.label(c.target).classes("s-mono s-muted")
                    if c.used_by:
                        ui.label("Used by skills: " + ", ".join(c.used_by)).classes("s-hint")
                ui.button("Test connection", icon="bolt", on_click=lambda cid=c.id: _test(cid)).props("outline")
            if c.needs_key:
                with ui.row().classes("items-center gap-2 w-full no-wrap"):
                    key = ui.input("API key", password=True, placeholder=reg.key_mask(c.id) or "No key entered").props(PROPS).classes("grow")
                    ui.button("Save", on_click=lambda cid=c.id, key=key: _save_key(cid, key))
            if c.id == "elevenlabs" and c.status == "connected":
                _voice_picker(reg)
            if c.id not in BUILTIN_CONNS:
                ui.button("Delete", on_click=lambda cid=c.id: _remove_conn(cid)).props("flat color=negative")


async def _test(cid: str) -> None:
    status, detail = await run.io_bound(get_registry().test_connection, cid)
    ui.notify(f"{labels.CONN_STATUS.get(status, status)}: {detail}", type="positive" if status != "disconnected" else "warning")
    connections_tab.refresh()
    skills_tab.refresh()


def _save_key(cid: str, key: ui.input) -> None:
    try:
        get_registry().save_key(cid, key.value)
    except RegistryError as exc:
        return _fail(exc)
    key.value = ""  # never keep the plain key in the UI
    ui.notify("Key saved to the keychain. Now test the connection.", type="positive")
    connections_tab.refresh()


def _remove_conn(cid: str) -> None:
    try:
        get_registry().remove_connection(cid)
    except RegistryError as exc:
        return _fail(exc)
    connections_tab.refresh()
    skills_tab.refresh()


def add_connection_dialog() -> ui.dialog:
    with ui.dialog() as dlg, ui.card().classes("w-[34rem] gap-3").style("border-radius:16px"):
        ui.label("Add connection").classes("s-card-title")
        cid = ui.input("Id (e.g. notion-mcp)").props(PROPS).classes("w-full")
        name = ui.input("Name").props(PROPS).classes("w-full")
        kind = ui.select({k: labels.CONN_KIND[k] for k in KINDS}, value="stdio", label="Type").props(PROPS).classes("w-full")
        target = ui.input("Command or address").props(PROPS).classes("w-full")
        needs_key = ui.checkbox("Needs an API key")
        err = ui.label().classes("text-sm text-red-700")

        def submit() -> None:
            try:
                get_registry().add_connection(cid.value, name.value, kind.value, target.value, needs_key.value)
            except RegistryError as exc:
                err.text = str(exc)
                return
            dlg.close()
            connections_tab.refresh()

        with ui.row().classes("justify-end w-full"):
            ui.button("Cancel", on_click=dlg.close).props("flat color=grey-7")
            ui.button("Add", on_click=submit)
    return dlg


# ---- Instructions----------------------------------------------------------
def instructions_tab() -> None:
    reg = get_registry()
    with theme.card():
        ui.label("Global instruction").classes("s-card-title")
        ui.label("Applies to every video, in every mode.").classes("s-muted")
        glob = ui.textarea(value=reg.get_global_instruction()).props(PROPS + " autogrow").classes("w-full")
        ui.button("Save", on_click=lambda: (reg.set_global_instruction(glob.value), ui.notify("Saved", type="positive")))

    theme.section("Mode instructions and skill mapping")
    skill_opts = {s.id: s.name for s in reg.list_skills()}
    for mode, label in MODES.items():
        with theme.card():
            ui.label(label).classes("s-card-title")
            ta = ui.textarea("Mode instruction", value=reg.get_mode_instruction(mode)).props(PROPS + " autogrow").classes("w-full")
            sel = ui.select(skill_opts, multiple=True, label="Skills used in this mode",
                            value=[s.id for s in reg.list_skills() if mode in s.modes]).props(PROPS + " use-chips").classes("w-full")

            def save(mode=mode, ta=ta, sel=sel) -> None:
                reg.set_mode_instruction(mode, ta.value)
                chosen = set(sel.value)
                for s in reg.list_skills():
                    cur = set(s.modes)
                    new = cur | {mode} if s.id in chosen else cur - {mode}
                    if s.locked:
                        new = set(MODES)
                    if new != cur:
                        reg.set_skill_modes(s.id, sorted(new))
                ui.notify("Saved", type="positive")
                skills_tab.refresh()

            ui.button("Save", on_click=save)

    theme.section("Combined instruction preview")
    with theme.card():
        ui.label("The text the agent actually receives: global → mode → enabled skills (+ extras).").classes("s-muted")
        pick = ui.select(MODES, value="animated", label="Mode").props(PROPS).classes("w-64")
        out = ui.textarea().props("readonly outlined autogrow").classes("w-full s-mono")

        def preview() -> None:
            out.value = build_instruction(reg, pick.value)
            warn = reg.missing_connections(pick.value)
            if warn:
                ui.notify("Not connected: " + ", ".join(c.name for c in warn), type="warning")

        ui.button("Preview", on_click=preview).props("outline")


def register() -> None:
    @ui.page("/skills")
    def page():
        with shell("/skills"):
            theme.page_header("Skills & connections", "Manage which skills and tools the agent can use.")
            with ui.tabs().classes("w-full").props("align=left active-color=primary indicator-color=primary") as tabs:
                t1 = ui.tab("Skills")
                t2 = ui.tab("Connections")
                t3 = ui.tab("Instructions")
                t4 = ui.tab("Share")
            with ui.tab_panels(tabs, value=t1).classes("w-full bg-transparent"):
                with ui.tab_panel(t1).classes("p-0 pt-4 gap-3"):
                    skills_tab()
                with ui.tab_panel(t2).classes("p-0 pt-4 gap-3"):
                    connections_tab()
                    publish_ui.connections_section()
                with ui.tab_panel(t3).classes("p-0 pt-4 gap-3"):
                    instructions_tab()
                with ui.tab_panel(t4).classes("p-0 pt-4 gap-3"):
                    share_ui.share_tab()
