"""Version history. Before a revision changes anything, the current result is archived as v{n}.
Nothing is ever deleted: versions/v1, v2, ... keep the final video, subtitles, storyboard and the revised scene's files."""
from __future__ import annotations

import shutil
import time
from typing import Any

from scenecraft.core.projects import Project

_SKIP = shutil.ignore_patterns(".render.html", "*.part.mp4", "*.part")


def _load(project: Project) -> dict[str, Any]:
    return project.read_json("versions.json") or {"history": []}


def current_number(project: Project) -> int:
    """Number of the live version (archived versions + 1)."""
    return len(_load(project)["history"]) + 1


def has_output(project: Project) -> bool:
    return (project.dir / "output" / "final.mp4").exists()


def snapshot(project: Project, request: str, scene_id: str | None = None) -> int | None:
    """Archive the current result as the next v{n}. Returns n, or None when nothing has been produced yet."""
    if not has_output(project):
        return None
    data = _load(project)
    n = len(data["history"]) + 1
    dest = project.dir / "versions" / f"v{n}"
    if dest.exists():  # a crashed earlier attempt; never overwrite an archive
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    shutil.copytree(project.dir / "output", dest / "output", ignore=_SKIP)
    for name in ("storyboard.json", "production.json"):
        if (project.dir / name).exists():
            shutil.copy2(project.dir / name, dest / name)
    if scene_id and (project.dir / "scenes" / scene_id).is_dir():
        shutil.copytree(project.dir / "scenes" / scene_id, dest / "scenes" / scene_id, ignore=_SKIP)
    data["history"].append({"version": n, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "request": request,
                            "scene": scene_id, "final": f"versions/v{n}/output/final.mp4"})
    project.write_json("versions.json", data)
    project.log("version_archived", version=n, scene=scene_id)
    return n


def discard_last(project: Project, n: int) -> None:
    """Undo a snapshot whose revision failed before changing anything (so no empty version appears)."""
    data = _load(project)
    if data["history"] and data["history"][-1]["version"] == n:
        data["history"].pop()
        project.write_json("versions.json", data)
        shutil.rmtree(project.dir / "versions" / f"v{n}", ignore_errors=True)


def history(project: Project) -> list[dict[str, Any]]:
    """Archived versions, oldest first."""
    return _load(project)["history"]
