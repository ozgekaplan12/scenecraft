"""Page routes: registers every screen; hosts the environment check."""
from __future__ import annotations

from nicegui import ui

from scenecraft.app import concept_page, merge, preview_page, publish_ui, routine_page, script_page, theme, studio_page, create_page, skills_page
from scenecraft.app.layout import shell
from scenecraft.core import env_check, env_setup


def _placeholder(path: str, title: str, phase: str) -> None:
    @ui.page(path)
    def _page():
        with shell(path):
            theme.page_header(title)
            theme.empty_state("construction", "This screen comes in a later phase", f"Planned phase: {phase}")


def _render_results(box: ui.column) -> None:
    box.clear()
    results = env_check.run_all()
    with box:
        missing = [r.name for r in results if not r.ok]
        if missing:
            theme.notice("Missing: " + ", ".join(missing), "warn")
        else:
            theme.notice("All tools are ready.", "ok")
        for r in results:
            with theme.card():
                with ui.row().classes("items-center gap-3 w-full justify-between"):
                    with ui.row().classes("items-center gap-3"):
                        ui.icon("check_circle" if r.ok else "error").classes("text-2xl " + ("text-green-600" if r.ok else "text-red-600"))
                        with ui.column().classes("gap-0"):
                            ui.label(r.name).classes("s-card-title")
                            ui.label(r.detail).classes("s-muted")
                    theme.badge("Ready" if r.ok else "Missing", "ok" if r.ok else "err")
                if r.fix:
                    ui.label(r.fix).classes("s-mono text-sm bg-gray-100 p-3 rounded-lg w-full")
                if not r.ok and r.id == "playwright_browsers":
                    log = ui.label().classes("s-mono text-xs text-gray-500")

                    async def install(log=log, box=box) -> None:
                        log.text = "Downloading (about 150 MB)..."
                        try:
                            await env_setup.install_chromium(lambda line: setattr(log, "text", line[:120]))
                        except env_setup.SetupError as exc:
                            ui.notify(str(exc), type="negative")
                            return
                        ui.notify("Browser installed.", type="positive")
                        _render_results(box)

                    ui.button("Install automatically", icon="download", on_click=install)


def _agent_card() -> None:
    """Choose the agent (Claude Code / Codex) and show whether each CLI is installed and signed in."""
    from nicegui import run

    from scenecraft.core import agent_cli

    with theme.card():
        ui.label("Agent").classes("s-card-title")
        ui.label("Scenecraft drives the agent CLI installed on this computer. Sign in once; no API key is needed.").classes("s-muted")
        body = ui.column().classes("w-full gap-3")

        async def refresh() -> None:
            statuses = {pid: await run.io_bound(agent_cli.status_of, pid) for pid in agent_cli.PROVIDERS}
            body.clear()
            with body:
                chosen = agent_cli.get_provider()

                def pick(e) -> None:
                    agent_cli.set_provider(e.value)
                    ui.notify(f"Agent set to {agent_cli.PROVIDERS[e.value]}.", type="positive")
                    ui.timer(0.1, refresh, once=True)

                ui.toggle(agent_cli.PROVIDERS, value=chosen, on_change=pick)
                for pid, st in statuses.items():
                    with ui.row().classes("w-full items-center justify-between"):
                        with ui.column().classes("gap-0"):
                            ui.label(st.name).classes("font-semibold")
                            if not st.installed:
                                ui.label(agent_cli.install_hint(pid)).classes("s-hint")
                        with ui.row().classes("items-center gap-2"):
                            kind = "ok" if st.logged_in else ("warn" if st.installed else "err")
                            theme.badge(st.detail, kind)

                            def sign_in(pid=pid) -> None:
                                try:
                                    agent_cli.open_login_terminal(pid)
                                except agent_cli.CliError as exc:
                                    ui.notify(str(exc), type="negative")
                                    return
                                ui.notify("A terminal opened. Finish signing in there, then press Re-check.", type="info")

                            ui.button("Sign in", icon="login", on_click=sign_in).props("outline dense").set_visibility(st.installed)
                if chosen == "codex":
                    theme.notice("Live demo recording needs the browser tools and only works with Claude.", "info")
                ui.button("Re-check", icon="refresh", on_click=refresh).props("flat dense")

        ui.timer(0.1, refresh, once=True)


def _claude_access_card() -> None:
    """Claude access. Open question for the team: own API key vs. own subscription.
    Until decided: an optional key in the keyring, otherwise the local Claude login is used."""
    from scenecraft.core import secrets
    from scenecraft.core.agent import CLAUDE_KEY_REF

    with theme.card():
        ui.label("Claude API key (optional)").classes("s-card-title")
        try:
            current = secrets.mask(secrets.get_secret(CLAUDE_KEY_REF))
        except secrets.SecretError:
            current = ""
        ui.label("Only needed if you do not sign in to Claude Code. A saved key takes priority over the sign-in.").classes("s-muted")
        key = ui.input("Anthropic API key", password=True, placeholder=current or "No key entered").props("outlined dense").classes("w-full")

        def save() -> None:
            if not (key.value or "").strip():
                ui.notify("The key cannot be empty.", type="warning")
                return
            try:
                secrets.set_secret(CLAUDE_KEY_REF, key.value.strip())
            except secrets.SecretError as exc:
                ui.notify(str(exc), type="negative")
                return
            key.value = ""
            ui.notify("Key saved to the system keychain.", type="positive")

        def clear() -> None:
            secrets.delete_secret(CLAUDE_KEY_REF)
            ui.notify("Key deleted.", type="positive")

        with ui.row():
            ui.button("Save", on_click=save)
            ui.button("Delete", on_click=clear).props("flat color=negative")


def register() -> None:
    @ui.page("/setup")
    def env_page():
        with shell("/setup"):
            actions = theme.page_header("Environment check", "The tools Scenecraft needs to run.")
            box = ui.column().classes("w-full gap-3")
            with actions:
                ui.button("Check again", icon="refresh", on_click=lambda: _render_results(box)).props("outline")
            _render_results(box)
            _agent_card()
            _claude_access_card()

    create_page.register()
    concept_page.register()
    routine_page.register()
    script_page.register()
    studio_page.register()
    preview_page.register()
    merge.register()
    skills_page.register()
    publish_ui.register()
