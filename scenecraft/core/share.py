"""Sharing what Scenecraft has: export skills in the standard Agent Skills format, package Scenecraft's MCP server for
Hugging Face and (only after an explicit confirmation) upload it.

Formats were checked against public docs (see docs/dev-notes/phase-7.md):
- Agent Skills: a folder named like the skill, with ``SKILL.md`` (YAML frontmatter ``name`` + ``description``; optional
  ``license``, ``compatibility``, ``metadata``, ``allowed-tools``) and optional ``scripts/``, ``references/``, ``assets/``.
  skills.sh has no upload step: you publish a git repo and people install it with ``npx skills add owner/repo``.
- Hugging Face Space: ``README.md`` with a YAML header (``title``, ``sdk: gradio``, ``app_file``...), ``app.py`` and
  ``requirements.txt``; a Gradio app becomes an MCP server with ``launch(mcp_server=True)``.
"""
from __future__ import annotations

import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

from scenecraft.core import languages, secrets
from scenecraft.core.projects import DURATIONS, VOICES
from scenecraft.core.registry import MODES, Registry, data_dir
from scenecraft.core.skill_files import SKILL_FILE, parse_skill_text

HF_TOKEN_REF = "hf:token"
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_SKIP = shutil.ignore_patterns(".git", "__pycache__", "*.pyc")


class ShareError(RuntimeError):
    """Exporting or uploading failed (message is user-facing and never contains a token)."""


def exports_dir() -> Path:
    d = data_dir() / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---- skills ------------------------------------------------------------------
def standard_skill_md(text: str) -> tuple[str, list[str]]:
    """Rewrite a Scenecraft SKILL.md into standard Agent Skills frontmatter. Returns (text, warnings)."""
    meta, body = parse_skill_text(text)
    warnings: list[str] = []
    name, desc = meta["name"], meta["description"]
    if len(name) > 64:
        warnings.append(f"The name is longer than 64 characters ({len(name)}).")
    if len(desc) > 1024:
        warnings.append(f"The description is longer than 1024 characters ({len(desc)}); registries may reject it.")
    lines = ["---", f"name: {name}", f"description: {json.dumps(desc, ensure_ascii=False)}"]
    for key in ("license", "compatibility"):
        if meta.get(key):
            lines.append(f"{key}: {json.dumps(meta[key], ensure_ascii=False)}")
    if meta.get("title") and meta["title"] != name:          # Scenecraft's display title is not a standard field
        lines += ["metadata:", f"  title: {json.dumps(meta['title'], ensure_ascii=False)}"]
    lines += ["---", "", body.strip(), ""]
    return "\n".join(lines), warnings


_README = """# Scenecraft skills

Skills exported from Scenecraft in the standard Agent Skills format (`skills/<name>/SKILL.md`).

## Skills

{items}

## Use them

- Install with the skills CLI: `npx skills add <owner>/<repo>` (after you push this folder to a git repository).
- Or copy a folder from `skills/` into your agent's skills directory.

There is no separate publish step for skills.sh: a public git repository is enough, and the skill shows up there
after people install it. Add a license file that matches how you want others to use these skills before you publish.
"""


def export_skills(reg: Registry, skill_ids: list[str], dest_dir: Path | None = None) -> tuple[Path, list[str]]:
    """Zip the chosen skills as a ready-to-push repository (``scenecraft-skills/skills/<name>/...`` + README).
    Returns (zip path, warnings). Local files only; nothing is sent anywhere."""
    if not skill_ids:
        raise ShareError("Choose at least one skill to export.")
    dest_dir = Path(dest_dir) if dest_dir else exports_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    conns = {c.id: c.name for c in reg.list_connections()}
    warnings: list[str] = []
    items: list[str] = []
    zpath = dest_dir / "scenecraft-skills.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for sid in skill_ids:
            skill = reg.get_skill(sid)
            folder = Path(skill.path)
            try:
                text, warns = standard_skill_md((folder / SKILL_FILE).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError, KeyError):
                raise ShareError(f"Could not read the skill '{skill.name}'.") from None
            name = parse_skill_text(text)[0]["name"]
            warnings += [f"{name}: {w}" for w in warns]
            if skill.connections:
                warnings.append(f"{name}: written for Scenecraft; it expects the connections "
                                + ", ".join(conns.get(c, c) for c in skill.connections) + ".")
            root = f"scenecraft-skills/skills/{name}"
            z.writestr(f"{root}/SKILL.md", text)
            for f in sorted(folder.rglob("*")):
                rel = f.relative_to(folder)
                if f.is_file() and rel.as_posix() != SKILL_FILE and not any(p in (".git", "__pycache__") for p in rel.parts):
                    z.write(f, f"{root}/{rel.as_posix()}")
            items.append(f"- **{name}**: {skill.description}")
        z.writestr("scenecraft-skills/README.md", _README.format(items="\n".join(items)))
    return zpath, warnings


# ---- MCP server / Hugging Face package ---------------------------------------
LOCAL_CONFIG = {"mcpServers": {"scenecraft": {"command": "python", "args": ["-m", "scenecraft.mcp_server"]}}}

_README_HF = """---
title: Scenecraft MCP
emoji: 🎬
colorFrom: indigo
colorTo: purple
sdk: gradio
app_file: app.py
pinned: false
short_description: Check Scenecraft video briefs and list its options over MCP
tags:
  - mcp-server
---

# Scenecraft MCP

Scenecraft makes demo videos for software products. This Space exposes the **brief tools** over MCP:

| Tool | What it does |
|---|---|
| `list_options` | Video modes, durations, voices and narration languages Scenecraft supports |
| `validate_brief` | Checks a brief and says what is missing or invalid |

Producing a video needs ffmpeg, a browser and your agent login, so it runs **on your own computer** through Scenecraft's
stdio MCP server (`list_projects`, `get_status`, `create_project`, `list_options`).

## Use the hosted tools (this Space)

```json
{{
  "mcpServers": {{
    "scenecraft-briefs": {{ "url": "https://<your-username>-<this-space>.hf.space/gradio_api/mcp/" }}
  }}
}}
```

For a private Space add `"headers": {{ "Authorization": "Bearer <your Hugging Face token>" }}`.

## Use Scenecraft itself (local, stdio)

```json
{local}
```

Run it from the environment where Scenecraft is installed (`pip install -e .`); use that environment's Python path as
`command` if `python` is not it.
"""

_APP_PY = '''"""Scenecraft MCP brief tools as a Gradio Space (mcp_server=True)."""
import gradio as gr

MODES = __MODES__
DURATIONS = __DURATIONS__
VOICES = __VOICES__
LANGUAGES = __LANGUAGES__


def list_options() -> dict:
    """List what a Scenecraft brief can contain: video modes, durations in seconds, voices and narration languages."""
    return {"modes": MODES, "durations": DURATIONS, "voices": VOICES, "languages": LANGUAGES}


def validate_brief(mode: str, duration: int, product_name: str, topics: str, language: str = "en") -> dict:
    """Check a Scenecraft video brief and list what is wrong with it.

    Args:
        mode: One of the mode ids from list_options (for example "animated" or "slides").
        duration: Target length in seconds; one of the durations from list_options.
        product_name: Name of the product the video is about.
        topics: What the video should cover.
        language: Narration language code from list_options.
    """
    problems = []
    if mode not in MODES:
        problems.append("Unknown mode. Choose one of: " + ", ".join(MODES) + ".")
    if int(duration) not in DURATIONS:
        problems.append("Duration must be one of: " + ", ".join(str(d) for d in DURATIONS) + " seconds.")
    if not (product_name or "").strip():
        problems.append("The product name is empty.")
    if not (topics or "").strip():
        problems.append("Describe what the video should cover.")
    if language not in LANGUAGES:
        problems.append("Unsupported language code.")
    return {"valid": not problems, "problems": problems}


options_ui = gr.Interface(fn=list_options, inputs=[], outputs=gr.JSON(), api_name="list_options")
validate_ui = gr.Interface(
    fn=validate_brief,
    inputs=[gr.Dropdown(list(MODES), label="Mode"), gr.Dropdown(DURATIONS, label="Duration (s)"),
            gr.Textbox(label="Product name"), gr.Textbox(label="Topics"), gr.Dropdown(list(LANGUAGES), label="Language")],
    outputs=gr.JSON(), api_name="validate_brief")
demo = gr.TabbedInterface([options_ui, validate_ui], ["Options", "Check a brief"])

if __name__ == "__main__":
    demo.launch(mcp_server=True)
'''


def build_hf_package(dest: Path | None = None) -> Path:
    """Write a Hugging Face Space folder (README + app.py + requirements.txt + local MCP config) and return it."""
    dest = Path(dest) if dest else exports_dir() / "scenecraft-mcp-space"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    app = (_APP_PY.replace("__MODES__", repr(dict(MODES))).replace("__DURATIONS__", repr(sorted(DURATIONS)))
           .replace("__VOICES__", repr(dict(VOICES))).replace("__LANGUAGES__", repr(dict(languages.LANGUAGES))))
    config = json.dumps(LOCAL_CONFIG, indent=2)
    (dest / "app.py").write_text(app, encoding="utf-8")
    (dest / "requirements.txt").write_text("gradio[mcp]\n", encoding="utf-8")
    (dest / "README.md").write_text(_README_HF.format(local=config), encoding="utf-8")
    (dest / "scenecraft-local-mcp.json").write_text(config + "\n", encoding="utf-8")
    return dest


def package_files(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in Path(folder).rglob("*") if p.is_file())


def hf_token() -> str | None:
    return secrets.get_secret(HF_TOKEN_REF)


def set_hf_token(token: str) -> None:
    token = (token or "").strip()
    if not token:
        raise ShareError("Enter a Hugging Face token.")
    secrets.set_secret(HF_TOKEN_REF, token)


def _api(token: str):
    from huggingface_hub import HfApi
    return HfApi(token=token)


def describe_target(repo_id: str, token: str, api: Any = None) -> dict[str, Any]:
    """What the confirmation dialog shows: the account the token belongs to and whether the Space already exists."""
    if not REPO_RE.match(repo_id or ""):
        raise ShareError("The Space name must look like username/space-name.")
    api = api or _api(token)
    try:
        account = api.whoami()["name"]
        exists = bool(api.repo_exists(repo_id=repo_id, repo_type="space"))
    except Exception as exc:   # network, bad token... the message below never includes the token
        raise ShareError(f"Could not check the Hugging Face account: {type(exc).__name__}") from None
    return {"account": account, "exists": exists}


def upload_to_hf(folder: Path, repo_id: str, token: str, *, private: bool = True, confirmed: bool = False,
                 api: Any = None) -> str:
    """Create/update the Space and upload the package. Refuses to run unless ``confirmed`` is True (the UI sets it only
    after the user approved a dialog naming the repo and its visibility). Returns the Space URL."""
    if confirmed is not True:
        raise ShareError("Uploading needs your confirmation first.")
    if not REPO_RE.match(repo_id or ""):
        raise ShareError("The Space name must look like username/space-name.")
    if not (Path(folder) / "app.py").exists():
        raise ShareError("Build the package first.")
    api = api or _api(token)
    try:
        api.create_repo(repo_id=repo_id, repo_type="space", space_sdk="gradio", private=private, exist_ok=True)
        api.upload_folder(folder_path=str(folder), repo_id=repo_id, repo_type="space",
                          commit_message="Upload Scenecraft MCP package")
    except Exception as exc:
        raise ShareError(f"The upload failed: {type(exc).__name__}") from None
    return f"https://huggingface.co/spaces/{repo_id}"
