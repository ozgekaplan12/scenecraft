"""Project folders: brief.json, storyboard.json, log.jsonl and uploads."""
from __future__ import annotations

import json
import os
import re
import secrets as _rand
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from scenecraft.core import languages, secrets
from scenecraft.core.registry import MODES, data_dir

DURATIONS = {30: "30 seconds", 60: "1 minute", 120: "2 minutes", 180: "3 minutes", 300: "5 minutes"}
VOICES = {"female": "Female voice", "male": "Male voice"}
_ID_RE = re.compile(r"^[a-z0-9-]{8,40}$")


class BriefError(ValueError):
    """User-facing validation error."""


@dataclass
class Brief:
    mode: str
    duration: int
    product_name: str
    topics: str
    url: str = ""
    audience: str = ""
    voice: str = "female"
    subtitles: bool = True
    transcript: bool = True
    audio_description: bool = False
    files: list[str] = field(default_factory=list)  # file names inside uploads/
    demo_user: str = ""   # live demo: demo account user name (the password lives only in the OS keyring)
    repo_path: str = ""   # live demo: optional local code repository the agent may read (routes, flows)
    language: str = languages.DEFAULT   # narration / on-screen / subtitle language (code from core.languages)
    script: str = ""      # the user's own script: narration is used verbatim, the agent only proposes visuals
    concept_id: str = ""  # optional concept (brand/series): its notes and memory go into the agent prompt

    def validate(self) -> None:
        if self.mode not in MODES:
            raise BriefError("Choose a video mode.")
        if self.duration not in DURATIONS:
            raise BriefError("Choose a valid duration.")
        if not self.product_name.strip():
            raise BriefError("Product name cannot be empty.")
        if not self.topics.strip() and not self.script.strip():
            raise BriefError("Describe what the video should cover.")
        try:
            languages.validate(self.language)
        except languages.LanguageError as exc:
            raise BriefError(str(exc)) from None
        if self.url and not self.url.startswith(("http://", "https://")):
            raise BriefError("The address must start with http:// or https://.")
        if self.mode == "live_demo" and not self.url:
            raise BriefError("Live demo needs the app address.")
        if self.mode == "clips" and not self.files:
            raise BriefError("Upload at least one clip for Edit from clips.")
        if self.voice not in VOICES:
            raise BriefError("Choose a valid voice.")
        if self.repo_path and not Path(self.repo_path).is_dir():
            raise BriefError("Code repository folder not found.")


def projects_root() -> Path:
    d = Path(os.environ.get("SCENECRAFT_HOME") or data_dir()) / "projects"
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_project_id() -> str:
    return time.strftime("%Y%m%d-") + _rand.token_hex(3)


class Project:
    def __init__(self, project_id: str, root: Path | None = None):
        if not _ID_RE.match(project_id):
            raise BriefError("Invalid project id.")
        self.id = project_id
        self.dir = (root or projects_root()) / project_id

    # -- creation / lookup
    @classmethod
    def create(cls, brief: Brief, uploads: dict[str, Path] | None = None, root: Path | None = None,
               demo_password: str | None = None) -> "Project":
        """Create the folder, copy uploaded files and write brief.json. Validates first.
        The demo password (if any) goes to the OS keyring, never to brief.json."""
        names = list(uploads or {})
        brief.files = [Path(n).name for n in names]
        brief.validate()
        if brief.mode == "live_demo" and brief.demo_user and not demo_password:
            raise BriefError("Enter the demo account password.")
        p = cls(new_project_id(), root)
        if brief.mode == "live_demo" and brief.demo_user:
            try:
                secrets.set_secret(p.demo_secret_ref, demo_password or "")
            except secrets.SecretError as exc:
                raise BriefError(str(exc)) from None
        (p.dir / "uploads").mkdir(parents=True)
        for name, src in (uploads or {}).items():
            shutil.copyfile(src, p.dir / "uploads" / Path(name).name)
        p._write_json(p.dir / "brief.json", asdict(brief))
        p.log("project_created", mode=brief.mode)
        return p

    @classmethod
    def list_ids(cls, root: Path | None = None) -> list[str]:
        base = root or projects_root()
        return sorted((d.name for d in base.iterdir() if (d / "brief.json").exists()), reverse=True)

    def exists(self) -> bool:
        return (self.dir / "brief.json").exists()

    @property
    def demo_secret_ref(self) -> str:
        return f"demo:{self.id}"

    def demo_creds(self) -> dict[str, str] | None:
        """{'username','password'} for the live demo, or None when the project has no demo account."""
        b = self.brief()
        if not b.demo_user:
            return None
        try:
            pw = secrets.get_secret(self.demo_secret_ref)
        except secrets.SecretError:
            pw = None
        return {"username": b.demo_user, "password": pw or ""}

    # -- files
    def brief(self) -> Brief:
        data = self._read_json(self.dir / "brief.json")
        data.setdefault("language", languages.DEFAULT)
        return Brief(**data)

    def storyboard_path(self) -> Path:
        return self.dir / "storyboard.json"

    def read_storyboard(self) -> dict[str, Any] | None:
        p = self.storyboard_path()
        return self._read_json(p) if p.exists() else None

    def write_storyboard(self, data: dict[str, Any]) -> None:
        self._write_json(self.storyboard_path(), data)

    def read_json(self, name: str) -> Any | None:
        p = self.dir / name
        return self._read_json(p) if p.exists() else None

    def write_json(self, name: str, data: Any) -> None:
        self._write_json(self.dir / name, data)

    # -- log (agent log shown on the production screen is read from here)
    def log(self, event: str, **fields: Any) -> None:
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **fields}
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / "log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    def read_log(self) -> list[dict[str, Any]]:
        p = self.dir / "log.jsonl"
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]

    # -- helpers
    @staticmethod
    def _read_json(path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _write_json(path: Path, data: Any) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)  # atomic: an interrupted write never leaves a half file
