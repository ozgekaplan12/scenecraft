"""'Voiceover from my script': split the user's own text (plain text, Markdown or SRT) into scenes.

The narration is the user's: it is never rewritten. Only the split into scenes is decided here, so a
scene is neither too long to voice in one go nor a one-liner that flashes by. The agent is then asked for
visuals only (see ``scenario``), and ``apply_script`` forces the user's wording back into the storyboard.
"""
from __future__ import annotations

import re
from typing import Any

MAX_WORDS = 70      # ~28 s of speech: the longest narration one scene should carry
MIN_WORDS = 12      # shorter paragraphs are merged into their neighbour when that still fits
TARGET_WORDS = 40   # SRT / unbroken text is grouped up to about this size
MAX_SCENES = 60

_SENTENCE = re.compile(r"(?<=[.!?…。！？])\s+")
_SRT_CUE = re.compile(r"^\s*\d+\s*\n\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->", re.M)
_SRT_TIME = re.compile(r"\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}.*")
_TAG = re.compile(r"</?[a-zA-Z][^>]*>|\{\\[^}]*\}")
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
_MD_MARK = re.compile(r"(\*\*|__|`)")


class ScriptError(ValueError):
    """The script cannot be turned into scenes (message is user-facing)."""


def _words(text: str) -> int:
    return len(text.split())


def _sentences(text: str) -> list[str]:
    return [s for s in (x.strip() for x in _SENTENCE.split(" ".join(text.split()))) if s]


def _split_long(text: str) -> list[str]:
    """A block over MAX_WORDS -> chunks of whole sentences (a single huge sentence is cut at a word boundary)."""
    chunks: list[str] = []
    cur: list[str] = []
    for sentence in _sentences(text):
        words = sentence.split()
        while len(words) > MAX_WORDS:  # one endless sentence
            if cur:
                chunks.append(" ".join(cur))
                cur = []
            chunks.append(" ".join(words[:MAX_WORDS]))
            words = words[MAX_WORDS:]
        sentence = " ".join(words)
        if cur and _words(" ".join(cur)) + len(words) > MAX_WORDS:
            chunks.append(" ".join(cur))
            cur = []
        if sentence:
            cur.append(sentence)
    if cur:
        chunks.append(" ".join(cur))
    return chunks


def _group(text: str, target: int = TARGET_WORDS) -> list[str]:
    """Unbroken text -> scenes of about `target` words made of whole sentences."""
    out: list[str] = []
    cur: list[str] = []
    for sentence in _sentences(text):
        if cur and _words(" ".join(cur)) >= target:
            out.append(" ".join(cur))
            cur = []
        cur.append(sentence)
    if cur:
        out.append(" ".join(cur))
    return [c for part in out for c in _split_long(part)]


def _srt_text(text: str) -> str:
    """SRT -> the spoken text (cue numbers, timings and styling dropped)."""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.isdigit() or _SRT_TIME.fullmatch(line):
            continue
        lines.append(_TAG.sub("", line))
    return " ".join(lines)


def _blocks(text: str) -> list[tuple[str, str]]:
    """Markdown/plain text -> [(heading_hint, paragraph)]; headings become hints for the paragraph after them."""
    out: list[tuple[str, str]] = []
    hint = ""
    for block in re.split(r"\n\s*\n", text):
        lines = [ln for ln in (x.rstrip() for x in block.splitlines()) if ln.strip()]
        body: list[str] = []
        for ln in lines:
            s = ln.strip()
            if s.startswith("#"):
                if body:
                    out.append((hint, " ".join(body)))
                    body, hint = [], ""
                hint = s.lstrip("#").strip()
            elif s.startswith("<!--") or set(s) <= set("-=_*"):  # comment / rule line
                continue
            else:
                body.append(_MD_MARK.sub("", _BULLET.sub("", s.lstrip(">").strip())))
        if body:
            out.append((hint, " ".join(" ".join(body).split())))
            hint = ""
    return out


def parse_script(text: str) -> list[dict[str, str]]:
    """Script text -> [{'narration', 'hint'}] in order. Raises ScriptError when nothing usable is in it."""
    text = (text or "").replace("﻿", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ScriptError("The script is empty.")
    if _SRT_CUE.search(text):
        parts = [{"narration": c, "hint": ""} for c in _group(_srt_text(text))]
    else:
        blocks = [(h, p) for h, p in _blocks(text) if p.strip()]
        if len(blocks) == 1 and not blocks[0][0]:  # one wall of text: break it at sentence boundaries
            parts = [{"narration": c, "hint": ""} for c in _group(blocks[0][1])]
        else:
            parts = []
            for hint, para in blocks:
                for i, chunk in enumerate(_split_long(para) if _words(para) > MAX_WORDS else [para]):
                    parts.append({"narration": chunk, "hint": hint if i == 0 else ""})
            parts = _merge_short(parts)
    parts = [p for p in parts if p["narration"].strip()]
    if not parts:
        raise ScriptError("The script has no readable text.")
    if len(parts) > MAX_SCENES:
        raise ScriptError(f"The script would need {len(parts)} scenes; the limit is {MAX_SCENES}. Split it into several videos.")
    return parts


def _merge_short(parts: list[dict[str, str]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    i = 0
    while i < len(parts):
        cur = dict(parts[i])
        while _words(cur["narration"]) < MIN_WORDS and i + 1 < len(parts) \
                and _words(cur["narration"]) + _words(parts[i + 1]["narration"]) <= MAX_WORDS:
            i += 1
            cur["narration"] += " " + parts[i]["narration"]
            cur["hint"] = cur["hint"] or parts[i]["hint"]
        out.append(cur)
        i += 1
    return out


def apply_script(raw: dict[str, Any], parts: list[dict[str, str]]) -> dict[str, Any]:
    """Force the user's narration into the agent's storyboard (one scene per part, in order).

    The agent only decides visuals. Whatever narration it wrote is replaced, ids are s1..sN and the duration is
    derived from the text. Raises ValueError (retry text for the agent) when the scene count does not match.
    """
    from scenecraft.core.pipeline.storyboard import narration_seconds

    scenes = raw.get("scenes") if isinstance(raw, dict) else None
    if not isinstance(scenes, list) or len(scenes) != len(parts):
        got = len(scenes) if isinstance(scenes, list) else 0
        raise ValueError(f"Return exactly {len(parts)} scenes (one per script part, in order); you returned {got}.")
    fixed = []
    for i, (scene, part) in enumerate(zip(scenes, parts), 1):
        scene = dict(scene) if isinstance(scene, dict) else {}
        scene["id"] = f"s{i}"
        scene["narration"] = part["narration"]
        scene["duration"] = round(min(120.0, max(1.0, narration_seconds(part["narration"]))), 1)
        if not str(scene.get("visual") or "").strip():
            scene["visual"] = part["hint"] or part["narration"][:120]
        fixed.append(scene)
    return {**raw, "scenes": fixed}
