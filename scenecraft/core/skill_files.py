"""SKILL.md parsing and validation; adding skills from a folder or git URL."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

SKILL_FILE = "SKILL.md"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


@dataclass
class SkillMeta:
    name: str
    description: str
    title: str
    body: str


class SkillError(ValueError):
    """Raised with a user-facing reason when a skill is invalid."""


def parse_skill_text(text: str) -> tuple[dict[str, str], str]:
    """Split a SKILL.md into (frontmatter dict, body). Frontmatter is simple `key: value` lines."""
    text = text.lstrip("﻿")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillError("SKILL.md must start with frontmatter (---) containing 'name' and 'description'.")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise SkillError("Frontmatter is not closed (missing second '---' line).") from None
    meta: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            raise SkillError(f"Could not parse frontmatter line: {line.strip()[:40]}")
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip().strip("\"'")
    return meta, "\n".join(lines[end + 1:]).strip()


def validate_skill_dir(folder: Path) -> SkillMeta:
    folder = Path(folder)
    if not folder.is_dir():
        raise SkillError("Folder not found.")
    f = folder / SKILL_FILE
    if not f.is_file():
        raise SkillError("The folder has no SKILL.md file.")
    try:
        text = f.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise SkillError("Could not read SKILL.md (must be UTF-8 text).") from None
    meta, body = parse_skill_text(text)
    for field in ("name", "description"):
        if not meta.get(field):
            raise SkillError(f"Frontmatter is missing the '{field}' field.")
    if not _ID_RE.match(meta["name"]):
        raise SkillError("'name' may only contain lowercase letters, digits and dashes (e.g. customer-note).")
    if not body:
        raise SkillError("SKILL.md is empty.")
    return SkillMeta(meta["name"], meta["description"], meta.get("title") or meta["name"], body)


def read_skill_body(folder: Path) -> str:
    return validate_skill_dir(folder).body


def install_from_folder(src: Path, dest_root: Path) -> tuple[SkillMeta, Path]:
    meta = validate_skill_dir(src)
    dest = dest_root / meta.name
    if dest.exists():
        raise SkillError(f"A skill named '{meta.name}' is already installed.")
    dest_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".git"))
    return meta, dest


def install_from_git(url: str, dest_root: Path) -> tuple[SkillMeta, Path]:
    if not re.match(r"^(https://|http://|ssh://|git@)", url):
        raise SkillError("The git URL must start with https://, ssh:// or git@.")
    if shutil.which("git") is None:
        raise SkillError("git is not installed.")
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "repo"
        # `--` stops option parsing so a URL can never be read as a git flag.
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--", url, str(target)],
            capture_output=True, text=True, timeout=120,
        )
        if proc.returncode != 0:
            raise SkillError("Could not download the repository: " + (proc.stderr.strip().splitlines() or ["unknown error"])[-1][:200])
        return install_from_folder(target, dest_root)
