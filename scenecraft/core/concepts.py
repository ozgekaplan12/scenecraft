"""Concepts: a named brand / product / series with its own tone, defaults and a growing memory.

A concept pre-fills the brief on the New video screen and is injected into the agent prompt (see core/prompt.py).
Memory entries are short facts the agent learned and one-paragraph summaries of past videos. They are editable
and deletable by the user, and anything that looks like a secret is removed before it is stored.
"""
from __future__ import annotations

import re
import shutil
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scenecraft.core import languages
from scenecraft.core.registry import MODES, Registry, data_dir

VOICE_KEYS = ("female", "male")
LOGO_EXTS = (".png", ".jpg", ".jpeg", ".svg", ".webp")
KINDS = ("fact", "video")
MAX_TEXT = 600          # one memory entry
MAX_PROMPT_FACTS = 12   # most recent facts handed to the agent
MAX_PROMPT_VIDEOS = 5   # most recent video summaries handed to the agent
MAX_PROMPT_CHARS = 3500


class ConceptError(ValueError):
    """User-facing validation error."""


@dataclass
class Concept:
    id: str
    name: str
    tone: str = ""
    language: str = ""
    voice: str = ""
    accent: str = ""
    logo: str = ""        # file name inside the concept's folder ('' = none)
    mode: str = ""
    duration: int = 0
    effect: str = ""
    transition: str = ""
    dos: str = ""
    donts: str = ""
    auto_memory: bool = False
    created: str = ""
    updated: str = ""

    def logo_path(self) -> Path | None:
        return concept_dir(self.id) / self.logo if self.logo else None


@dataclass
class MemoryEntry:
    id: int
    concept_id: str
    kind: str
    text: str
    project_id: str
    ts: str


def concept_dir(concept_id: str) -> Path:
    return data_dir() / "concepts" / concept_id


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# ---- secrets never reach memory --------------------------------------------------------------
_SECRET_PATTERNS = [
    re.compile(r"\b(?:sk|xi|pk|rk|ghp|gho|xox[abps])[-_][A-Za-z0-9_\-]{12,}"),          # API-key like tokens
    re.compile(r"(?i)\b(?:bearer|token|api[_ -]?key|secret|password|passwd)\b\s*[:=]\s*\S+"),
    re.compile(r"\b[A-Fa-f0-9]{32,}\b"),                                                 # long hex
    re.compile(r"\b[A-Za-z0-9+/_\-]{40,}={0,2}"),                                        # long base64 / url-safe tokens
]


def redact(text: str) -> str:
    """Replace anything that looks like a credential with '[removed]'."""
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[removed]", text)
    return text


def _clean(text: str, limit: int = MAX_TEXT) -> str:
    text = redact(" ".join((text or "").split()))
    return text[:limit].rstrip()


class ConceptStore:
    """Concepts and their memory, stored in the registry's SQLite database."""

    def __init__(self, reg: Registry):
        self.db = reg.db

    # ---- concepts ----------------------------------------------------
    @staticmethod
    def _row(row: sqlite3.Row) -> Concept:
        d = dict(row)
        d["auto_memory"] = bool(d["auto_memory"])
        return Concept(**d)

    def list(self) -> list[Concept]:
        return [self._row(r) for r in self.db.execute("SELECT * FROM concepts ORDER BY name COLLATE NOCASE")]

    def get(self, concept_id: str) -> Concept | None:
        row = self.db.execute("SELECT * FROM concepts WHERE id=?", (concept_id,)).fetchone()
        return self._row(row) if row else None

    def require(self, concept_id: str) -> Concept:
        c = self.get(concept_id)
        if c is None:
            raise ConceptError("Concept not found.")
        return c

    @staticmethod
    def _validate(f: dict[str, Any]) -> None:
        if not f["name"].strip():
            raise ConceptError("A concept needs a name.")
        if f["language"]:
            try:
                languages.validate(f["language"])
            except languages.LanguageError as exc:
                raise ConceptError(str(exc)) from None
        if f["voice"] and f["voice"] not in VOICE_KEYS:
            raise ConceptError("Choose a valid voice.")
        if f["mode"] and f["mode"] not in MODES:
            raise ConceptError("Choose a valid template.")
        if f["accent"] and not re.fullmatch(r"#[0-9A-Fa-f]{6}", f["accent"]):
            raise ConceptError("The accent color must look like #7C3AED.")
        if f["duration"] < 0:
            raise ConceptError("Invalid duration.")

    _FIELDS = ("name", "tone", "language", "voice", "accent", "mode", "duration", "effect", "transition", "dos", "donts")

    def save(self, concept_id: str | None = None, **fields: Any) -> Concept:
        """Create (concept_id None) or update a concept. Unknown fields are rejected."""
        unknown = set(fields) - set(self._FIELDS) - {"auto_memory"}
        if unknown:
            raise ConceptError("Unknown field: " + ", ".join(sorted(unknown)))
        cur = self.require(concept_id) if concept_id else None
        merged: dict[str, Any] = {k: getattr(cur, k) if cur else ("" if k != "duration" else 0) for k in self._FIELDS}
        merged.update({k: v for k, v in fields.items() if k in self._FIELDS})
        merged["name"] = merged["name"].strip()
        merged["duration"] = int(merged["duration"] or 0)
        self._validate(merged)
        auto = int(bool(fields.get("auto_memory", cur.auto_memory if cur else False)))
        clash = self.db.execute("SELECT id FROM concepts WHERE name=? COLLATE NOCASE AND id<>?",
                                (merged["name"], concept_id or "")).fetchone()
        if clash:
            raise ConceptError("A concept with this name already exists.")
        now = _now()
        with self.db:
            if cur is None:
                concept_id = uuid.uuid4().hex[:12]
                self.db.execute(
                    "INSERT INTO concepts(id,name,tone,language,voice,accent,mode,duration,effect,transition,dos,donts,"
                    "auto_memory,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (concept_id, *(merged[k] for k in self._FIELDS), auto, now, now))
            else:
                sets = ",".join(f"{k}=?" for k in self._FIELDS)
                self.db.execute(f"UPDATE concepts SET {sets},auto_memory=?,updated=? WHERE id=?",
                                (*(merged[k] for k in self._FIELDS), auto, now, concept_id))
        return self.require(concept_id)

    def delete(self, concept_id: str) -> None:
        self.require(concept_id)
        with self.db:
            self.db.execute("DELETE FROM concepts WHERE id=?", (concept_id,))
        shutil.rmtree(concept_dir(concept_id), ignore_errors=True)

    # ---- logo --------------------------------------------------------
    def set_logo(self, concept_id: str, source: Path, name: str | None = None) -> Concept:
        self.require(concept_id)
        ext = Path(name or source.name).suffix.lower()
        if ext not in LOGO_EXTS:
            raise ConceptError("The logo must be a PNG, JPG, SVG or WEBP image.")
        if source.stat().st_size > 5 * 1024 * 1024:
            raise ConceptError("The logo is larger than 5 MB.")
        d = concept_dir(concept_id)
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("logo.*"):
            old.unlink(missing_ok=True)
        shutil.copyfile(source, d / f"logo{ext}")
        with self.db:
            self.db.execute("UPDATE concepts SET logo=?,updated=? WHERE id=?", (f"logo{ext}", _now(), concept_id))
        return self.require(concept_id)

    def clear_logo(self, concept_id: str) -> None:
        self.require(concept_id)
        for old in concept_dir(concept_id).glob("logo.*"):
            old.unlink(missing_ok=True)
        with self.db:
            self.db.execute("UPDATE concepts SET logo='',updated=? WHERE id=?", (_now(), concept_id))

    # ---- memory ------------------------------------------------------
    def memory(self, concept_id: str, kind: str | None = None) -> list[MemoryEntry]:
        q = "SELECT * FROM concept_memory WHERE concept_id=?" + (" AND kind=?" if kind else "") + " ORDER BY id DESC"
        args = (concept_id, kind) if kind else (concept_id,)
        return [MemoryEntry(**dict(r)) for r in self.db.execute(q, args)]

    def add_memory(self, concept_id: str, kind: str, text: str, project_id: str = "") -> MemoryEntry | None:
        """Store one entry (secrets removed). Empty text or an exact duplicate of an existing entry is ignored."""
        self.require(concept_id)
        if kind not in KINDS:
            raise ConceptError("Unknown memory type.")
        text = _clean(text)
        if not text:
            return None
        if self.db.execute("SELECT 1 FROM concept_memory WHERE concept_id=? AND kind=? AND text=?",
                           (concept_id, kind, text)).fetchone():
            return None
        with self.db:
            cur = self.db.execute("INSERT INTO concept_memory(concept_id,kind,text,project_id,ts) VALUES(?,?,?,?,?)",
                                  (concept_id, kind, text, project_id, _now()))
        return MemoryEntry(cur.lastrowid, concept_id, kind, text, project_id, _now())

    def update_memory(self, entry_id: int, text: str) -> None:
        text = _clean(text)
        if not text:
            raise ConceptError("A memory entry cannot be empty.")
        with self.db:
            self.db.execute("UPDATE concept_memory SET text=? WHERE id=?", (text, entry_id))

    def delete_memory(self, entry_id: int) -> None:
        with self.db:
            self.db.execute("DELETE FROM concept_memory WHERE id=?", (entry_id,))

    def has_video_memory(self, concept_id: str, project_id: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM concept_memory WHERE concept_id=? AND kind='video' AND project_id=?",
                                    (concept_id, project_id)).fetchone())


# ---- prompt text ---------------------------------------------------------------------------------
def prompt_section(store: ConceptStore, concept_id: str) -> str:
    """The '# Concept' block for the agent prompt ('' when the concept does not exist)."""
    c = store.get(concept_id) if concept_id else None
    if c is None:
        return ""
    lines = [f"# Concept: {c.name}", "Everything below describes this brand/series. Follow it in every scene."]
    if c.tone.strip():
        lines.append(f"Tone of voice: {c.tone.strip()}")
    if c.language:
        lines.append(f"Narration language: {languages.name(c.language)}")
    if c.accent:
        lines.append(f"Brand accent color: {c.accent}")
    if c.logo:
        lines.append(f"A brand logo ({c.logo}) is attached to the project uploads; use it where a logo belongs.")
    if c.effect and c.effect != "none":
        lines.append(f"Preferred entrance effect: {c.effect}")
    if c.transition and c.transition != "none":
        lines.append(f"Preferred scene transition (default_transition): {c.transition}")
    if c.dos.strip():
        lines.append("Do:\n" + c.dos.strip())
    if c.donts.strip():
        lines.append("Don't:\n" + c.donts.strip())
    facts = store.memory(c.id, "fact")[:MAX_PROMPT_FACTS]
    videos = store.memory(c.id, "video")[:MAX_PROMPT_VIDEOS]
    if facts:
        lines.append("What we have learned so far (newest first):\n" + "\n".join(f"- {m.text}" for m in facts))
    if videos:
        lines.append("Previous videos (newest first; keep the new one consistent but not repetitive):\n"
                     + "\n".join(f"- {m.text}" for m in videos))
    return "\n".join(lines)[:MAX_PROMPT_CHARS]


def brief_defaults(c: Concept) -> dict[str, Any]:
    """Brief fields a concept pre-fills (only the ones the concept actually sets)."""
    out: dict[str, Any] = {}
    if c.mode:
        out["mode"] = c.mode
    if c.duration:
        out["duration"] = c.duration
    if c.language:
        out["language"] = c.language
    if c.voice:
        out["voice"] = c.voice
    return out


# ---- memory update after a video -----------------------------------------------------------------
MEMORY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "One or two sentences: what this video covered and how it felt."},
        "facts": {"type": "array", "maxItems": 5, "items": {"type": "string"},
                  "description": "Short, reusable lessons about this brand/product that future videos should remember."},
    },
    "required": ["summary", "facts"],
}


async def update_memory(reg: Registry, project, runner=None) -> dict[str, Any]:
    """Ask the agent to summarize a finished video into its concept's memory. Returns what was stored.

    Only the script and the public brief fields are sent; demo account names, repo paths and passwords are not."""
    from scenecraft.core import agent

    runner = runner or agent.run_session
    brief = project.brief()
    store = ConceptStore(reg)
    concept = store.get(brief.concept_id) if brief.concept_id else None
    if concept is None:
        raise ConceptError("This project has no concept.")
    board = project.read_storyboard()
    if board is None:
        raise ConceptError("This project has no script yet.")
    scenes = "\n".join(f"- {s['id']}: {s['narration']}" for s in board["scenes"])
    prompt = (
        "A video for the concept below was just produced. Write a short memory note for the next videos.\n"
        "Return `summary` (what this video covered and its feel) and up to 5 `facts`: short reusable lessons "
        "(product facts, wording that worked, things to avoid). Never include credentials, API keys, passwords, "
        "e-mail addresses or personal data.\n\n"
        f"Concept: {concept.name}\nProduct: {brief.product_name}\nTemplate: {MODES[brief.mode]}, {brief.duration} s\n"
        f"Topics: {brief.topics[:600]}\nNarration:\n{scenes}"
    )
    res = await runner(prompt, "You maintain a brand memory. Be concise and factual.", cwd=project.dir,
                       output_schema=MEMORY_SCHEMA, max_turns=2,
                       on_event=lambda ev, f: project.log(ev, **f) if ev == "usage" else None)
    data = res.structured
    if not isinstance(data, dict):
        import json
        try:
            data = json.loads(res.text)
        except (ValueError, TypeError):
            raise ConceptError("The agent's memory note could not be read.") from None
    summary = store.add_memory(concept.id, "video", str(data.get("summary", "")), project.id)
    facts = [e for f in (data.get("facts") or [])[:5] if (e := store.add_memory(concept.id, "fact", str(f), project.id))]
    project.log("memory_updated", concept=concept.id, facts=len(facts))
    return {"summary": summary.text if summary else "", "facts": [f.text for f in facts], "cost_usd": res.cost_usd or 0.0}
