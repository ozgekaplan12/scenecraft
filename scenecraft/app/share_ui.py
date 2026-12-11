"""'Share' tab in Skills & connections: export skills, expose Scenecraft as an MCP server, package/upload it to Hugging Face."""
from __future__ import annotations

import json
import os
from pathlib import Path

from nicegui import run, ui

from scenecraft.app import theme
from scenecraft.core import secrets, share
from scenecraft.core.registry import get_registry

PROPS = "outlined dense"


def _fail(exc: Exception) -> None:
    ui.notify(str(exc), type="negative")


def _open_folder(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            import subprocess
            import sys
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
    except OSError as exc:
        ui.notify(f"Could not open the folder: {exc}", type="warning")


def _skills_card() -> None:
    reg = get_registry()
    skills = reg.list_skills()
    with theme.card():
        ui.label("Export skills").classes("s-card-title")
        ui.label("Saves the skills you pick as a ready-to-push folder in the standard Agent Skills format "
                 "(skills/<name>/SKILL.md). It stays on this computer.").classes("s-muted")
        boxes = {s.id: ui.checkbox(f"{s.name} · {s.description[:70]}", value=False) for s in skills}
        out = ui.column().classes("w-full gap-2")

        def select_all() -> None:
            for b in boxes.values():
                b.value = True

        def do_export() -> None:
            out.clear()
            ids = [sid for sid, b in boxes.items() if b.value]
            try:
                path, warns = share.export_skills(reg, ids)
            except Exception as exc:   # a broken skill folder must show a message, not a stack trace
                return _fail(exc)
            with out:
                theme.notice(f"Exported {len(ids)} skill(s): {path}", "ok")
                for w in warns:
                    theme.notice(w, "warn")
            ui.download.file(path, "scenecraft-skills.zip")

        with ui.row().classes("gap-2"):
            ui.button("Select all", on_click=select_all).props("flat")
            ui.button("Export as zip", icon="ios_share", on_click=do_export)
            ui.button("Show exports folder", icon="folder_open", on_click=lambda: _open_folder(share.exports_dir())).props("outline")
        ui.label("To list a skill on skills.sh: push the folder to a public git repository and install it with "
                 "'npx skills add <owner>/<repo>'. There is no separate upload step; add a license first.").classes("s-hint")


def _mcp_card() -> None:
    with theme.card():
        ui.label("Scenecraft as an MCP server").classes("s-card-title")
        ui.label("Lets another agent (Claude, Codex, Cursor…) list your Scenecraft projects, create a project from a brief and "
                 "follow its progress. It never starts a production or publishes anything: you still approve the script "
                 "and produce the video inside Scenecraft.").classes("s-muted")
        ui.label("Tools: list_options · list_projects · get_status · create_project").classes("s-hint")
        cfg = json.dumps(share.LOCAL_CONFIG, indent=2)
        ui.textarea(value=cfg).props("readonly outlined autogrow").classes("w-full s-mono")
        ui.label("Add this to your MCP client. Run it from the environment where Scenecraft is installed (use that "
                 "environment's Python as the command if 'python' is not it). It is not part of the packaged app.").classes("s-hint")
        ui.button("Copy config", icon="content_copy",
                  on_click=lambda: (ui.clipboard.write(cfg), ui.notify("Copied", type="positive"))).props("outline")


def _hf_card() -> None:
    state: dict = {"folder": None}
    with theme.card():
        ui.label("Hugging Face").classes("s-card-title")
        ui.label("Packages a Hugging Face Space (Gradio) that serves Scenecraft's brief tools over MCP: list_options and "
                 "validate_brief. Producing videos needs your computer, so that part stays on the local server above.").classes("s-muted")
        files_box = ui.column().classes("w-full gap-1")

        def build() -> None:
            try:
                state["folder"] = share.build_hf_package()
            except OSError as exc:
                return _fail(exc)
            files_box.clear()
            with files_box:
                theme.notice(f"Package ready in {state['folder']}", "ok")
                ui.label("Files: " + ", ".join(share.package_files(state["folder"]))).classes("s-hint")

        with ui.row().classes("gap-2"):
            ui.button("Build package", icon="inventory_2", on_click=build)
            ui.button("Show exports folder", icon="folder_open", on_click=lambda: _open_folder(share.exports_dir())).props("outline")

        ui.separator()
        ui.label("Upload to Hugging Face (optional)").classes("font-semibold")
        try:
            cur = secrets.mask(share.hf_token())
        except secrets.SecretError:
            cur = ""
        token = ui.input("Hugging Face token (write access)", password=True, password_toggle_button=True,
                         placeholder=cur or "No token saved").props(PROPS).classes("w-full")

        def save_token() -> None:
            try:
                share.set_hf_token(token.value or "")
            except (share.ShareError, secrets.SecretError) as exc:
                return _fail(exc)
            token.value = ""
            ui.notify("Token saved to the keychain.", type="positive")

        ui.button("Save token", on_click=save_token).props("outline")
        repo = ui.input("Space name", placeholder="your-username/scenecraft-mcp").props(PROPS).classes("w-full")
        public = ui.switch("Make the Space public (default: private)", value=False)
        result = ui.column().classes("w-full gap-1")

        async def upload() -> None:
            result.clear()
            try:
                tok = share.hf_token()
            except secrets.SecretError as exc:
                return _fail(exc)
            if not tok:
                return ui.notify("Save your Hugging Face token first.", type="warning")
            if not state["folder"] or not Path(state["folder"]).exists():
                return ui.notify("Build the package first.", type="warning")
            try:
                info = await run.io_bound(share.describe_target, repo.value or "", tok)
            except share.ShareError as exc:
                return _fail(exc)
            files = share.package_files(state["folder"])
            with ui.dialog() as dlg, ui.card().classes("w-[36rem] gap-3").style("border-radius:16px"):
                ui.label("Upload to Hugging Face?").classes("s-card-title")
                ui.label(f"Account: {info['account']}").classes("font-semibold")
                ui.label(f"Space: {repo.value}").classes("s-mono")
                theme.badge("Public: anyone can see it" if public.value else "Private: only you can see it",
                            "warn" if public.value else "info", "public" if public.value else "lock")
                if info["exists"]:
                    theme.notice("This Space already exists. Files with the same names will be overwritten.", "warn")
                else:
                    ui.label("A new Space will be created.").classes("s-muted")
                ui.label("Files: " + ", ".join(files)).classes("s-hint")
                with ui.row().classes("justify-end w-full"):
                    ui.button("Cancel", on_click=lambda: dlg.submit(False)).props("flat color=grey-7")
                    ui.button("Upload", icon="cloud_upload", on_click=lambda: dlg.submit(True))
            if not await dlg:
                return
            try:
                url = await run.io_bound(lambda: share.upload_to_hf(
                    state["folder"], repo.value, tok, private=not public.value, confirmed=True))
            except share.ShareError as exc:
                return _fail(exc)
            with result:
                theme.notice("Uploaded.", "ok")
                ui.link(url, url, new_tab=True)

        ui.button("Upload to Hugging Face…", icon="cloud_upload", on_click=upload)


def share_tab() -> None:
    ui.label("Share what Scenecraft has with other tools and people. Nothing leaves this computer unless you confirm it.").classes("s-muted")
    _skills_card()
    _mcp_card()
    _hf_card()
