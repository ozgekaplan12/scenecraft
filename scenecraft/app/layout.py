"""Main window shell: slim icon rail + top bar + content column."""
from __future__ import annotations

from nicegui import ui

from scenecraft.app import theme

NAV = [
    ("CREATE", [
        ("/", "add_circle", "Create"),
        ("/script", "fact_check", "Script"),
        ("/studio", "movie_creation", "Studio"),
        ("/preview", "play_circle", "Projects"),
        ("/merge", "merge_type", "Merge"),
    ]),
    ("BRAND", [
        ("/concepts", "palette", "Concepts"),
        ("/routines", "event_repeat", "Routines"),
    ]),
    ("SETTINGS", [
        ("/skills", "extension", "Skills"),
        ("/setup", "build_circle", "Setup"),
    ]),
]
TITLES = {"/": "New video", "/script": "Script review", "/studio": "Production studio", "/preview": "Preview & delivery", "/merge": "Merge videos",
          "/concepts": "Concepts & memory", "/routines": "Routines", "/skills": "Skills & connections", "/setup": "Environment check"}


def _waiting_scripts() -> list:
    """Routine runs whose script waits for the user (drives the top-bar chip and the Routines badge)."""
    from scenecraft.core import routines
    from scenecraft.core.registry import get_registry

    try:
        return routines.pending_approvals(get_registry())
    except Exception:  # the badge is a convenience; never break a page over it
        return []


def shell(active: str):
    """Draw the top bar and icon rail, and return the content column (use as a context manager)."""
    theme.apply()
    waiting = _waiting_scripts()
    with ui.header(elevated=False).classes("s-top"):
        ui.label("Scenecraft").classes("s-top-title")
        ui.element("div").classes("s-top-sep")
        ui.label(TITLES.get(active, "")).classes("s-top-crumb")
        ui.space()
        if waiting:
            with ui.link(target=f"/script/{waiting[0].project_id}").classes("s-chip-btn s-chip-alert"):
                ui.icon("notifications_active")
                ui.label(f"{len(waiting)} script{'s' if len(waiting) != 1 else ''} to approve")
        with ui.link(target="/").classes("s-chip-btn"):
            ui.icon("add")
            ui.label("New video")
    with ui.left_drawer(fixed=True, bordered=False, elevated=False).props("width=92 breakpoint=0").classes("s-side p-0"):
        with ui.column().classes("s-brand w-full"):
            with ui.element("div").classes("s-logo"):
                ui.icon("play_arrow").classes("text-2xl")
            ui.label("SCENECRAFT").classes("s-brand-name")
        for i, (_group, items) in enumerate(NAV):
            if i:
                ui.element("div").classes("s-rail-sep")
            for path, icon, label in items:
                on = path == active
                with ui.link(target=path).classes("s-nav" + (" s-nav-active" if on else "")):
                    ui.icon(icon)
                    ui.label(label)
                    if path == "/routines" and waiting:
                        ui.label(str(len(waiting))).classes("s-nav-badge")
    return ui.column().classes("s-page")
