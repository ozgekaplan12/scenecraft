"""Serve a project's finished files to the in-app video player."""
from __future__ import annotations

from nicegui import app

from scenecraft.core.projects import Project

_registered: set[str] = set()


def ensure(project: Project) -> None:
    """/media/<id>/... -> output/, /versions/<id>/... -> versions/ (only those two folders are exposed)."""
    if project.id in _registered:
        return
    (project.dir / "output").mkdir(parents=True, exist_ok=True)
    (project.dir / "versions").mkdir(parents=True, exist_ok=True)
    app.add_media_files(f"/media/{project.id}", project.dir / "output")
    app.add_media_files(f"/versions/{project.id}", project.dir / "versions")
    _registered.add(project.id)
