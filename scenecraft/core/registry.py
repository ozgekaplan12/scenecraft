"""Skill and connection registry backed by SQLite."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from scenecraft.core import env_check, secrets
from scenecraft.core.skill_files import SkillError, install_from_folder, install_from_git, validate_skill_dir

MODES = {
    "animated": "Animated promo",
    "slides": "Slide deck",
    "live_demo": "Live app demo",
    "clips": "Edit from clips",
}
SOURCES = ("core", "ours", "external")
KINDS = ("stdio", "http", "local tool")
STATUSES = ("connected", "local", "disconnected")

BUILTIN_DIR = Path(__file__).resolve().parent.parent / "skills"

# Defaults for the shipped skills: (modes, connections, locked)
BUILTIN_DEFAULTS: dict[str, tuple[tuple[str, ...], tuple[str, ...], bool]] = {
    "router": (tuple(MODES), (), True),
    "script-writer": (tuple(MODES), (), False),
    "animation-builder": (("animated", "live_demo"), ("playwright", "ffmpeg"), False),
    "live-recording": (("live_demo",), ("playwright",), False),
    "clips": (("clips",), ("ffmpeg",), False),
    "slide-layouts": (("slides",), ("playwright", "ffmpeg"), False),
    "voiceover-sync": (tuple(MODES), ("elevenlabs", "ffmpeg"), False),
    "subtitles-accessibility": (tuple(MODES), ("faster-whisper", "ffmpeg"), False),
    "brand-kit": (tuple(MODES), (), False),
}

# id, name, kind, target, needs_key
BUILTIN_CONNECTIONS = [
    ("ffmpeg", "ffmpeg", "local tool", "ffmpeg", False),
    ("playwright", "Playwright", "local tool", "playwright", False),
    ("faster-whisper", "faster-whisper", "local tool", "faster_whisper", False),
    ("elevenlabs", "ElevenLabs", "http", "https://api.elevenlabs.io", True),
]

DEFAULT_MODE_INSTRUCTIONS = {
    "animated": "Mode: Animated promo. Produce the scenes as HTML/CSS; do not record the screen.",
    "slides": "Mode: Slide deck. Every scene is a slide; write only the slide layout fields (layout, title, points...), no HTML.",
    "live_demo": "Mode: Live app demo. Really use the app and record the flow as a replayable script.",
    "clips": "Mode: Edit from clips. Only cut, order and join the clips the user provided.",
}

@dataclass
class Skill:
    id: str
    name: str
    description: str
    source: str
    path: str
    enabled: bool
    locked: bool
    extra_instruction: str
    modes: list[str] = field(default_factory=list)
    connections: list[str] = field(default_factory=list)


@dataclass
class Connection:
    id: str
    name: str
    kind: str
    target: str
    status: str
    key_ref: str | None
    needs_key: bool
    used_by: list[str] = field(default_factory=list)


class RegistryError(ValueError):
    """User-facing error."""


def data_dir() -> Path:
    d = Path(os.environ.get("SCENECRAFT_HOME") or Path.home() / ".scenecraft")
    d.mkdir(parents=True, exist_ok=True)
    return d


SCHEMA = """
CREATE TABLE IF NOT EXISTS skills (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL, path TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1, locked INTEGER NOT NULL DEFAULT 0,
  extra_instruction TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS connections (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'disconnected', key_ref TEXT, needs_key INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mode_skills (
  mode TEXT NOT NULL, skill_id TEXT NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
  PRIMARY KEY (mode, skill_id)
);
CREATE TABLE IF NOT EXISTS skill_connections (
  skill_id TEXT NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
  connection_id TEXT NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
  PRIMARY KEY (skill_id, connection_id)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# concepts (brand/series memory) and routines (scheduled productions)
SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS concepts (
  id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
  tone TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT '', voice TEXT NOT NULL DEFAULT '',
  accent TEXT NOT NULL DEFAULT '', logo TEXT NOT NULL DEFAULT '',
  mode TEXT NOT NULL DEFAULT '', duration INTEGER NOT NULL DEFAULT 0,
  effect TEXT NOT NULL DEFAULT '', transition TEXT NOT NULL DEFAULT '',
  dos TEXT NOT NULL DEFAULT '', donts TEXT NOT NULL DEFAULT '',
  auto_memory INTEGER NOT NULL DEFAULT 0,
  created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concept_memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  concept_id TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, text TEXT NOT NULL, project_id TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS routines (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, concept_id TEXT NOT NULL DEFAULT '',
  brief_json TEXT NOT NULL, schedule_json TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1, auto_approve INTEGER NOT NULL DEFAULT 0,
  missed_policy TEXT NOT NULL DEFAULT 'run_once',
  last_handled TEXT NOT NULL DEFAULT '', created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS routine_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  routine_id TEXT NOT NULL REFERENCES routines(id) ON DELETE CASCADE,
  scheduled_for TEXT NOT NULL DEFAULT '', started TEXT NOT NULL, finished TEXT NOT NULL DEFAULT '',
  project_id TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, cost_usd REAL NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '', trigger TEXT NOT NULL DEFAULT 'schedule'
);
"""


class Registry:
    def __init__(self, db_path: Path | str, skills_dir: Path | None = None, builtin_dir: Path = BUILTIN_DIR):
        self.db_path = str(db_path)
        self.skills_dir = Path(skills_dir) if skills_dir else data_dir() / "skills"
        self.builtin_dir = Path(builtin_dir)
        self.db = sqlite3.connect(self.db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA + SCHEMA_V4)
        self._seed()

    # ---- seeding -------------------------------------------------------
    def _seed(self) -> None:
        with self.db:
            for cid, name, kind, target, needs_key in BUILTIN_CONNECTIONS:
                self.db.execute(
                    "INSERT OR IGNORE INTO connections(id,name,kind,target,status,key_ref,needs_key) VALUES(?,?,?,?,?,?,?)",
                    (cid, name, kind, target, "disconnected", f"conn:{cid}" if needs_key else None, int(needs_key)),
                )
            for sid, (modes, conns, locked) in BUILTIN_DEFAULTS.items():
                folder = self.builtin_dir / sid
                if not (folder / "SKILL.md").exists():
                    continue
                meta = validate_skill_dir(folder)
                exists = self.db.execute("SELECT 1 FROM skills WHERE id=?", (sid,)).fetchone()
                if exists:  # keep user toggles, refresh file-derived fields
                    self.db.execute(
                        "UPDATE skills SET name=?, description=?, path=?, locked=? WHERE id=?",
                        (meta.title, meta.description, str(folder), int(locked), sid),
                    )
                    continue
                self.db.execute(
                    "INSERT INTO skills(id,name,description,source,path,enabled,locked) VALUES(?,?,?,?,?,1,?)",
                    (sid, meta.title, meta.description, "core", str(folder), int(locked)),
                )
                self.db.executemany("INSERT INTO mode_skills VALUES(?,?)", [(m, sid) for m in modes])
                self.db.executemany("INSERT INTO skill_connections VALUES(?,?)", [(sid, c) for c in conns])
            for mode, text in DEFAULT_MODE_INSTRUCTIONS.items():
                self.db.execute("INSERT OR IGNORE INTO settings VALUES(?,?)", (f"mode_instruction:{mode}", text))
            self.db.execute("INSERT OR IGNORE INTO settings VALUES('global_instruction','')")

    # ---- skills --------------------------------------------------------
    def _skill(self, row: sqlite3.Row) -> Skill:
        sid = row["id"]
        modes = [r[0] for r in self.db.execute("SELECT mode FROM mode_skills WHERE skill_id=? ORDER BY mode", (sid,))]
        conns = [r[0] for r in self.db.execute("SELECT connection_id FROM skill_connections WHERE skill_id=? ORDER BY 1", (sid,))]
        return Skill(sid, row["name"], row["description"], row["source"], row["path"], bool(row["enabled"]),
                     bool(row["locked"]), row["extra_instruction"], modes, conns)

    def list_skills(self) -> list[Skill]:
        rows = self.db.execute("SELECT * FROM skills ORDER BY CASE source WHEN 'core' THEN 0 ELSE 1 END, rowid").fetchall()
        return [self._skill(r) for r in rows]

    def get_skill(self, sid: str) -> Skill:
        row = self.db.execute("SELECT * FROM skills WHERE id=?", (sid,)).fetchone()
        if not row:
            raise RegistryError("Skill not found.")
        return self._skill(row)

    def set_skill_enabled(self, sid: str, enabled: bool) -> None:
        if self.get_skill(sid).locked and not enabled:
            raise RegistryError("This skill is locked and cannot be turned off.")
        with self.db:
            self.db.execute("UPDATE skills SET enabled=? WHERE id=?", (int(enabled), sid))

    def set_skill_extra(self, sid: str, text: str) -> None:
        self.get_skill(sid)
        with self.db:
            self.db.execute("UPDATE skills SET extra_instruction=? WHERE id=?", (text, sid))

    def add_skill(self, location: str, source: str = "external", modes: list[str] | None = None) -> Skill:
        """Add from a local folder or a git URL. Raises RegistryError with the reason if invalid."""
        if source not in SOURCES[1:]:
            raise RegistryError("Source must be 'ours' or 'external'.")
        location = location.strip()
        if not location:
            raise RegistryError("Enter a folder path or a git URL.")
        try:
            if location.startswith(("http://", "https://", "ssh://", "git@")):
                meta, dest = install_from_git(location, self.skills_dir)
            else:
                meta, dest = install_from_folder(Path(location), self.skills_dir)
        except SkillError as exc:
            raise RegistryError(str(exc)) from None
        if self.db.execute("SELECT 1 FROM skills WHERE id=?", (meta.name,)).fetchone():
            shutil.rmtree(dest, ignore_errors=True)
            raise RegistryError(f"A skill named '{meta.name}' is already registered.")
        with self.db:
            self.db.execute(
                "INSERT INTO skills(id,name,description,source,path,enabled,locked) VALUES(?,?,?,?,?,1,0)",
                (meta.name, meta.title, meta.description, source, str(dest)),
            )
            self.db.executemany("INSERT INTO mode_skills VALUES(?,?)", [(m, meta.name) for m in (modes or []) if m in MODES])
        return self.get_skill(meta.name)

    def remove_skill(self, sid: str) -> None:
        s = self.get_skill(sid)
        if s.source == "core":
            raise RegistryError("Core skills cannot be deleted; you can turn them off.")
        with self.db:
            self.db.execute("DELETE FROM skills WHERE id=?", (sid,))
        p = Path(s.path)
        if self.skills_dir in p.parents:
            shutil.rmtree(p, ignore_errors=True)

    def set_skill_modes(self, sid: str, modes: list[str]) -> None:
        s = self.get_skill(sid)
        if s.locked:
            modes = list(MODES)
        with self.db:
            self.db.execute("DELETE FROM mode_skills WHERE skill_id=?", (sid,))
            self.db.executemany("INSERT INTO mode_skills VALUES(?,?)", [(m, sid) for m in modes if m in MODES])

    def set_skill_connections(self, sid: str, conn_ids: list[str]) -> None:
        self.get_skill(sid)
        with self.db:
            self.db.execute("DELETE FROM skill_connections WHERE skill_id=?", (sid,))
            for c in conn_ids:
                self.get_connection(c)
                self.db.execute("INSERT INTO skill_connections VALUES(?,?)", (sid, c))

    def skills_for_mode(self, mode: str) -> list[Skill]:
        """Enabled skills mapped to `mode`, in registry order."""
        ids = {r[0] for r in self.db.execute("SELECT skill_id FROM mode_skills WHERE mode=?", (mode,))}
        return [s for s in self.list_skills() if s.id in ids and s.enabled]

    # ---- connections ---------------------------------------------------
    def _conn(self, row: sqlite3.Row) -> Connection:
        used = [r[0] for r in self.db.execute(
            "SELECT s.name FROM skill_connections sc JOIN skills s ON s.id=sc.skill_id WHERE sc.connection_id=? ORDER BY s.rowid",
            (row["id"],))]
        return Connection(row["id"], row["name"], row["kind"], row["target"], row["status"], row["key_ref"],
                          bool(row["needs_key"]), used)

    def list_connections(self) -> list[Connection]:
        return [self._conn(r) for r in self.db.execute("SELECT * FROM connections ORDER BY rowid")]

    def get_connection(self, cid: str) -> Connection:
        row = self.db.execute("SELECT * FROM connections WHERE id=?", (cid,)).fetchone()
        if not row:
            raise RegistryError("Connection not found.")
        return self._conn(row)

    def add_connection(self, cid: str, name: str, kind: str, target: str, needs_key: bool = False) -> Connection:
        cid = cid.strip().lower()
        if not cid or not all(ch.isalnum() or ch in "-_" for ch in cid):
            raise RegistryError("The id may only contain letters, digits, '-' and '_'.")
        if kind not in KINDS:
            raise RegistryError("Invalid type.")
        if not name.strip() or not target.strip():
            raise RegistryError("Name and command/address cannot be empty.")
        if self.db.execute("SELECT 1 FROM connections WHERE id=?", (cid,)).fetchone():
            raise RegistryError("A connection with this id already exists.")
        with self.db:
            self.db.execute(
                "INSERT INTO connections(id,name,kind,target,status,key_ref,needs_key) VALUES(?,?,?,?,?,?,?)",
                (cid, name.strip(), kind, target.strip(), "disconnected", f"conn:{cid}" if needs_key else None, int(needs_key)))
        return self.get_connection(cid)

    def remove_connection(self, cid: str) -> None:
        c = self.get_connection(cid)
        builtin_ids = {b[0] for b in BUILTIN_CONNECTIONS}
        if cid in builtin_ids:
            raise RegistryError("Built-in connections cannot be deleted.")
        if c.key_ref:
            secrets.delete_secret(c.key_ref)
        with self.db:
            self.db.execute("DELETE FROM connections WHERE id=?", (cid,))

    def save_key(self, cid: str, value: str) -> None:
        c = self.get_connection(cid)
        if not c.key_ref:
            raise RegistryError("This connection does not use a key.")
        value = value.strip()
        if not value:
            raise RegistryError("The key cannot be empty.")
        try:
            secrets.set_secret(c.key_ref, value)
        except secrets.SecretError as exc:
            raise RegistryError(str(exc)) from None
        self._set_status(cid, "disconnected")  # must be re-tested with the new key

    def key_mask(self, cid: str) -> str:
        c = self.get_connection(cid)
        if not c.key_ref:
            return ""
        try:
            return secrets.mask(secrets.get_secret(c.key_ref))
        except secrets.SecretError:
            return ""

    def _set_status(self, cid: str, status: str) -> None:
        with self.db:
            self.db.execute("UPDATE connections SET status=? WHERE id=?", (status, cid))

    def test_connection(self, cid: str) -> tuple[str, str]:
        """Run the connection test, store the result, return (status, detail)."""
        c = self.get_connection(cid)
        status, detail = _run_test(c)
        if status != "disconnected" and c.needs_key:
            try:
                if not secrets.has_secret(c.key_ref or ""):
                    status, detail = "disconnected", "No API key entered."
            except secrets.SecretError as exc:
                status, detail = "disconnected", str(exc)
        self._set_status(cid, status)
        return status, detail

    def missing_connections(self, mode: str) -> list[Connection]:
        """Connections needed by enabled skills of `mode` that are not connected."""
        needed: dict[str, Connection] = {}
        for s in self.skills_for_mode(mode):
            for cid in s.connections:
                c = self.get_connection(cid)
                if c.status == "disconnected":
                    needed[cid] = c
        return list(needed.values())

    def active_connections(self, mode: str) -> list[Connection]:
        """Connected connections to hand to the agent for `mode` (disconnected ones are never given)."""
        out: dict[str, Connection] = {}
        for s in self.skills_for_mode(mode):
            for cid in s.connections:
                c = self.get_connection(cid)
                if c.status != "disconnected":
                    out[cid] = c
        return list(out.values())

    # ---- instructions --------------------------------------------------
    def _setting(self, key: str) -> str:
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else ""

    def _set_setting(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def get_setting(self, key: str) -> str:
        return self._setting(key)

    def set_setting(self, key: str, value: str) -> None:
        self._set_setting(key, value)

    def get_global_instruction(self) -> str:
        return self._setting("global_instruction")

    def set_global_instruction(self, text: str) -> None:
        self._set_setting("global_instruction", text)

    def get_mode_instruction(self, mode: str) -> str:
        self._check_mode(mode)
        return self._setting(f"mode_instruction:{mode}")

    def set_mode_instruction(self, mode: str, text: str) -> None:
        self._check_mode(mode)
        self._set_setting(f"mode_instruction:{mode}", text)

    @staticmethod
    def _check_mode(mode: str) -> None:
        if mode not in MODES:
            raise RegistryError("Unknown mode.")

    def close(self) -> None:
        self.db.close()


def _run_test(c: Connection) -> tuple[str, str]:
    if c.kind == "local tool":
        if c.id == "ffmpeg":
            r = env_check.check_ffmpeg()
            return ("local", r.detail) if r.ok else ("disconnected", r.detail)
        if c.id == "playwright":
            r = env_check.check_playwright()
            return ("local", r.detail) if r.ok else ("disconnected", f"{r.detail}. {r.fix}")
        if importlib.util.find_spec(c.target) is not None:
            return "local", "Python package installed"
        path = shutil.which(c.target)
        return ("local", path) if path else ("disconnected", "Tool not found")
    if c.kind == "stdio":
        exe = c.target.split()[0] if c.target.split() else ""
        path = shutil.which(exe) if exe else None
        return ("connected", f"Command found: {path}") if path else ("disconnected", f"Command not found: {exe}")
    if c.id == "elevenlabs":  # validates the key against the real API, not just reachability
        try:
            key = secrets.get_secret(c.key_ref or "")
        except secrets.SecretError as exc:
            return "disconnected", str(exc)
        if not key:
            return "disconnected", "No API key entered."
        try:
            r = urllib.request.Request(c.target.rstrip("/") + "/v1/voices", headers={"xi-api-key": key, "User-Agent": "scenecraft"})
            urllib.request.urlopen(r, timeout=10).close()
            return "connected", "API key is valid"
        except urllib.error.HTTPError as exc:
            return "disconnected", "API key is invalid" if exc.code in (401, 403) else f"Server returned an error (HTTP {exc.code})"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return "disconnected", f"Unreachable: {type(exc).__name__}"
    if c.kind == "http":
        if not c.target.startswith(("http://", "https://")):
            return "disconnected", "The address must start with http:// or https://"
        try:
            req = urllib.request.Request(c.target, method="GET", headers={"User-Agent": "scenecraft"})
            urllib.request.urlopen(req, timeout=8).close()
            return "connected", "Server reachable"
        except urllib.error.HTTPError as exc:  # server answered, so it is reachable
            return "connected", f"Server reachable (HTTP {exc.code})"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return "disconnected", f"Unreachable: {type(exc).__name__}"
    return "disconnected", "Invalid type"


_registry: Registry | None = None


def get_registry() -> Registry:
    global _registry
    if _registry is None:
        _registry = Registry(data_dir() / "scenecraft.db")
    return _registry
