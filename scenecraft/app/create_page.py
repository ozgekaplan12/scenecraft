"""New video (brief) screen."""
from __future__ import annotations

import tempfile
from pathlib import Path

from nicegui import ui

from scenecraft.app import theme
from scenecraft.app.layout import shell
from scenecraft.core import agent_cli, concepts, env_check, languages
from scenecraft.core.pipeline import script_import
from scenecraft.core.projects import DURATIONS, VOICES, Brief, BriefError, Project
from scenecraft.core.registry import MODES, get_registry

MODE_INFO = {
    "animated": ("movie_filter", "A product promo built from animated scenes. No access to your app needed."),
    "slides": ("slideshow", "A narrated slide deck: titles, bullet lists, big numbers and your own images."),
    "live_demo": ("smart_toy", "The agent really uses your app and records the flow."),
    "clips": ("content_cut", "Trims, orders and voices the clips you upload."),
}
PROPS = "outlined dense"


def _first_run_checklist() -> None:
    """What a new user still has to do before the first video (shown only while something is missing)."""
    import os

    from scenecraft.core import secrets
    from scenecraft.core.agent import CLAUDE_KEY_REF
    from scenecraft.core.pipeline.tts import KEY_REF

    todo: list[tuple[str, str, str, str]] = []  # (kind, text, link, link label)
    missing = [r.name for r in env_check.run_all() if not r.ok]
    if missing:
        todo.append(("warn", "Setup is not finished: " + ", ".join(missing) + " missing.", "/setup", "Finish setup →"))
    try:
        if os.environ.get("SCENECRAFT_TTS") != "fake" and not secrets.has_secret(KEY_REF):
            todo.append(("warn", "No ElevenLabs API key entered for voiceover.", "/skills", "Enter key →"))
        provider = agent_cli.get_provider()
        st = agent_cli.status_of(provider, fresh=False)
        has_key = secrets.has_secret(CLAUDE_KEY_REF) or bool(os.environ.get("ANTHROPIC_API_KEY"))
        if not st.installed:
            todo.append(("warn", f"{st.name} is not installed on this computer.", "/setup", "Set up the agent →"))
        elif not st.logged_in and not (provider == "claude" and has_key):
            todo.append(("warn", f"You are not signed in to {st.name}.", "/setup", "Sign in →"))
    except secrets.SecretError:
        pass
    for kind, text, link, label in todo:
        with ui.row().classes("w-full items-center gap-3"):
            theme.notice(text, kind)
            ui.link(label, link)


def register() -> None:
    @ui.page("/")
    def page():
        uploads: dict[str, Path] = {}
        tmp = Path(tempfile.mkdtemp(prefix="scenecraft_up_"))
        state = {"mode": "animated"}

        with shell("/"):
            theme.page_header("Create a video", "Fill in the brief, let the agent write a script, then approve it.")
            _first_run_checklist()

            codex_note = theme.notice("Live demo recording needs the browser tools and only works with Claude. Switch the agent in Setup.", "warn")
            codex_note.set_visibility(False)

            theme.section("1 · Pick a template")
            cards: dict[str, ui.column] = {}

            def pick(mode: str) -> None:
                state["mode"] = mode
                for m, c in cards.items():
                    c.classes(add="s-mode-on") if m == mode else c.classes(remove="s-mode-on")
                url_hint.text = "Required: the app address" if mode == "live_demo" else "Optional"
                demo_box.set_visibility(mode == "live_demo")
                codex_note.set_visibility(mode == "live_demo" and agent_cli.get_provider() == "codex")
                upload_hint.text = ("Required: at least one clip" if mode == "clips" else
                                    "Optional: images for your slides, video clips to show behind or beside them"
                                    if mode == "slides" else "Optional: logo, screenshots, video clips, documents...")

            with ui.element("div").classes("w-full").style("display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px"):
                for mode, (icon, desc) in MODE_INFO.items():
                    with ui.column().classes("s-mode").on("click", lambda m=mode: pick(m)) as c:
                        with ui.element("div").classes(f"s-thumb s-thumb-{mode}"):
                            ui.icon(icon)
                            with ui.element("div").classes("s-mode-check"):
                                ui.icon("check").classes("text-base").style("font-size:18px;filter:none;color:#8B5CF6")
                        with ui.column().classes("s-mode-body"):
                            ui.label(MODES[mode]).classes("s-card-title")
                            ui.label(desc).classes("s-muted")
                    cards[mode] = c

            theme.section("2 · Product and content")
            with theme.card():
                cstore = concepts.ConceptStore(get_registry())
                with ui.row().classes("w-full items-center gap-3"):
                    concept = ui.select({"": "No concept", **{c.id: c.name for c in cstore.list()}}, value="",
                                        label="Concept (brand or series)").props(PROPS).classes("w-72")
                    ui.link("Manage concepts →", "/concepts").classes("text-sm")
                concept_hint = ui.label().classes("s-hint -mt-2")
                with ui.row().classes("w-full gap-4 no-wrap").style("flex-wrap:wrap"):
                    product = ui.input("Product name").props(PROPS).classes("grow").style("min-width:260px")
                    duration = ui.select(DURATIONS, value=60, label="Duration").props(PROPS).classes("w-44")
                    voice = ui.select(VOICES, value="female", label="Voice").props(PROPS).classes("w-44")
                    language = ui.select(languages.LANGUAGES, value=languages.DEFAULT, label="Narration language") \
                        .props(PROPS).classes("w-52")
                url = ui.input("App address", placeholder="https://").props(PROPS).classes("w-full")
                url_hint = ui.label().classes("s-hint -mt-2")
                demo_box = ui.column().classes("w-full gap-3")
                with demo_box:
                    ui.label("Live demo account").classes("font-semibold")
                    ui.label("The agent signs in with this account. The password is stored only in this computer's keychain and is never shown to the agent.").classes("s-hint")
                    with ui.row().classes("w-full gap-4 no-wrap").style("flex-wrap:wrap"):
                        demo_user = ui.input("Demo username").props(PROPS).classes("grow").style("min-width:240px")
                        demo_pass = ui.input("Demo password", password=True, password_toggle_button=True).props(PROPS).classes("grow").style("min-width:240px")
                    repo = ui.input("Code repository folder (optional)", placeholder="C:\\projects\\app").props(PROPS).classes("w-full")
                    ui.label("If given, the agent reads routes and flows from the code to write a more accurate script (read-only).").classes("s-hint")
                topics = ui.textarea("What to cover", placeholder="Which features and flows should stand out? (optional if you paste a script)") \
                    .props(PROPS + " autogrow").classes("w-full")
                audience = ui.input("Target audience", placeholder="e.g. small business owners").props(PROPS).classes("w-full")

            theme.section("3 · Your own script (optional)")
            with theme.card():
                ui.label("Already have the words? Paste or load your script and it is voiced exactly as written, "
                         "in the language chosen above. The agent only proposes the pictures. Blank lines separate scenes; "
                         "plain text, Markdown and SRT files work.").classes("s-muted")
                script = ui.textarea("Script", placeholder="Paste your narration here…").props(PROPS + " autogrow").classes("w-full")
                script_hint = ui.label().classes("s-hint")

                def show_split() -> None:
                    try:
                        parts = script_import.parse_script(script.value or "") if (script.value or "").strip() else []
                    except script_import.ScriptError as exc:
                        script_hint.text = str(exc)
                        return
                    script_hint.text = f"{len(parts)} scenes" if parts else ""

                script.on_value_change(lambda _e: show_split())

                async def on_script_file(e) -> None:
                    raw = await e.file.read()
                    try:
                        script.value = raw.decode("utf-8-sig")
                    except UnicodeDecodeError:
                        ui.notify("The script file must be UTF-8 text.", type="negative")

                ui.upload(auto_upload=True, on_upload=on_script_file, label="…or load a .txt, .md or .srt file") \
                    .props("flat bordered accept=.txt,.md,.srt").classes("w-full")

            theme.section("4 · Accessibility and files")
            with theme.card():
                with ui.row().classes("gap-6"):
                    subs = ui.checkbox("Subtitles (SRT)", value=True)
                    trans = ui.checkbox("Text transcript", value=True)
                    desc_audio = ui.checkbox("Audio description")
                upload_hint = ui.label().classes("s-hint")
                files_list = ui.column().classes("gap-1")

                async def on_upload(e) -> None:
                    name = Path(e.file.name).name
                    dest = tmp / name
                    await e.file.save(dest)
                    uploads[name] = dest
                    with files_list:
                        with ui.row().classes("items-center gap-2"):
                            ui.icon("attach_file").classes("text-gray-500")
                            ui.label(name).classes("text-sm")

                ui.upload(multiple=True, auto_upload=True, on_upload=on_upload, label="Drop files here or browse").props("flat bordered").classes("w-full")

            def apply_concept(e) -> None:
                """Pre-fill the brief from the concept; the user can still change every field."""
                c = cstore.get(e.value) if e.value else None
                if c is None:
                    concept_hint.text = ""
                    return
                d = concepts.brief_defaults(c)
                if "mode" in d:
                    pick(d["mode"])
                for key, el in (("duration", duration), ("language", language), ("voice", voice)):
                    if key in d:
                        el.value = d[key]
                n = len(cstore.memory(c.id))
                concept_hint.text = (f"Tone, rules and {n} remembered {'item' if n == 1 else 'items'} are given to the agent."
                                     + (" The brand logo is attached automatically." if c.logo else ""))

            concept.on_value_change(apply_concept)

            err = ui.label().classes("text-red-700 font-medium")

            def submit() -> None:
                err.text = ""
                if state["mode"] == "live_demo" and agent_cli.get_provider() == "codex":
                    err.text = "Live demo recording only works with Claude. Switch the agent in Setup."
                    return
                brief = Brief(mode=state["mode"], duration=duration.value, product_name=product.value or "",
                              topics=topics.value or "", url=(url.value or "").strip(), audience=audience.value or "",
                              voice=voice.value, subtitles=subs.value, transcript=trans.value,
                              audio_description=desc_audio.value, language=language.value,
                              script=(script.value or "").strip(), concept_id=concept.value or "",
                              demo_user=(demo_user.value or "").strip() if state["mode"] == "live_demo" else "",
                              repo_path=(repo.value or "").strip() if state["mode"] == "live_demo" else "")
                if brief.script:
                    try:
                        script_import.parse_script(brief.script)
                    except script_import.ScriptError as exc:
                        err.text = str(exc)
                        return
                files = dict(uploads)
                chosen = cstore.get(brief.concept_id) if brief.concept_id else None
                if chosen and chosen.logo_path() and chosen.logo_path().exists() and chosen.logo not in files:
                    files[chosen.logo] = chosen.logo_path()   # the brand logo travels with the project
                try:
                    project = Project.create(brief, uploads=files, demo_password=demo_pass.value or None)
                    demo_pass.value = ""  # never keep the password in the UI
                except BriefError as exc:
                    err.text = str(exc)
                    return
                ui.navigate.to(f"/script/{project.id}")

            with ui.row().classes("w-full justify-end"):
                ui.button("Generate script", icon="auto_awesome", on_click=submit).props("size=lg")
            pick("animated")
