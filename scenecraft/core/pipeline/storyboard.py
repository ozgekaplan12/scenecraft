"""storyboard.json model: validation, editing and the approval gate."""
from __future__ import annotations

import re
from typing import Any

from scenecraft.core.pipeline import effects, slides
from scenecraft.core.projects import Brief

SCENE_TYPES = ("animated", "live", "clip")
TYPES_BY_MODE = {
    "animated": {"animated"},
    "slides": {"animated"},
    "live_demo": {"live", "animated"},
    "clips": {"clip"},
}
PENDING, APPROVED = "pending", "approved"
WORDS_PER_SECOND = 2.5  # ~150 words/min narration
_ID_RE = re.compile(r"^s\d{1,3}$")

SCENE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "type": {"type": "string", "enum": list(SCENE_TYPES)},
        "duration": {"type": "number"},
        "visual": {"type": "string"},
        "narration": {"type": "string"},
        "flagged_terms": {"type": "array", "items": {"type": "string"}},
        "clip": {"type": "string", "description": "clip scenes: uploaded file name"},
        "start": {"type": "number", "description": "clip scenes: cut start (s)"},
        "end": {"type": "number", "description": "clip scenes: cut end (s)"},
        "layout": {"type": "string", "enum": list(slides.LAYOUTS), "description": "slide mode: slide layout"},
        "title": {"type": "string", "description": "slide mode: slide title"},
        "points": {"type": "array", "items": {"type": "string"}, "description": "slide mode: bullet points / left column"},
        "points_b": {"type": "array", "items": {"type": "string"}, "description": "slide mode: two_column right column"},
        "number": {"type": "string", "description": "slide mode: the big number/text of the big_number layout"},
        "caption": {"type": "string", "description": "slide mode: subtitle / caption"},
        "image": {"type": "string", "description": "slide mode: uploaded image file name (image_caption)"},
        "effect": {"type": "string", "enum": list(effects.EFFECTS), "description": "optional entrance effect"},
        "transition": {"type": "string", "enum": list(effects.TRANSITIONS), "description": "optional: transition into this scene"},
        "media": {
            "type": "object",
            "description": "optional: an uploaded video used as the scene's background/inset window",
            "properties": {"clip": {"type": "string"}, "start": {"type": "number"},
                           "mode": {"type": "string", "enum": list(effects.MEDIA_MODES)}},
            "required": ["clip"],
        },
    },
    "required": ["id", "type", "duration", "visual", "narration"],
}
STORYBOARD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"scenes": {"type": "array", "items": SCENE_SCHEMA},
                   "default_transition": {"type": "string", "enum": list(effects.TRANSITIONS),
                                          "description": "optional: default transition between scenes"}},
    "required": ["scenes"],
}


class StoryboardError(ValueError):
    """Storyboard content is invalid; message says why."""


def _clean_scene(raw: dict[str, Any], mode: str, clips: dict[str, float] | None = None,
                 files: list[str] | None = None) -> dict[str, Any]:
    try:
        sid, typ = str(raw["id"]).strip(), str(raw["type"]).strip()
        dur = float(raw["duration"])
        visual, narration = str(raw["visual"]).strip(), str(raw["narration"]).strip()
    except (KeyError, TypeError, ValueError):
        raise StoryboardError("Scene fields are missing or invalid (id, type, duration, visual, narration).") from None
    if not _ID_RE.match(sid):
        raise StoryboardError(f"Scene id must look like 's1', 's2': {sid!r}")
    if typ not in TYPES_BY_MODE[mode]:
        raise StoryboardError(f"{sid}: scene type '{typ}' is not allowed in this mode.")
    if not 1 <= dur <= 120:
        raise StoryboardError(f"{sid}: duration must be between 1 and 120 seconds.")
    if not visual or not narration:
        raise StoryboardError(f"{sid}: visual description and narration cannot be empty.")
    flagged = [str(t).strip() for t in raw.get("flagged_terms") or [] if str(t).strip()]
    scene = {"id": sid, "type": typ, "duration": round(dur, 1), "visual": visual, "narration": narration,
             "flagged_terms": flagged, "approval": PENDING, "version": 1}
    if typ == "clip":
        scene.update(_clean_cut(sid, raw, clips))
        scene["duration"] = round(scene["end"] - scene["start"], 1)
    scene.update(_clean_options(sid, raw, typ, clips))
    if mode == "slides":
        scene.update(_clean_slide(sid, raw, files))
    return scene


def _clean_options(sid: str, raw: dict[str, Any], typ: str, clips: dict[str, float] | None) -> dict[str, Any]:
    """Optional effect / transition / video media of a scene (missing = nothing)."""
    out: dict[str, Any] = {}
    try:
        effect, transition = effects.clean_effect(raw.get("effect")), effects.clean_transition(raw.get("transition"))
    except ValueError as exc:
        raise StoryboardError(f"{sid}: {exc}") from None
    if effect:
        out["effect"] = effect
    if transition:
        out["transition"] = transition
    media = raw.get("media")
    if media:
        if typ != "animated":
            raise StoryboardError(f"{sid}: only animated/slide scenes can carry a video layer.")
        out["media"] = _clean_media(sid, media, clips)
    return out


def _clean_media(sid: str, media: Any, clips: dict[str, float] | None) -> dict[str, Any]:
    if not isinstance(media, dict) or not str(media.get("clip", "")).strip():
        raise StoryboardError(f"{sid}: media needs a 'clip' file name.")
    clip = str(media["clip"]).strip()
    mode = media.get("mode") or "background"
    if mode not in effects.MEDIA_MODES:
        raise StoryboardError(f"{sid}: media mode must be one of {', '.join(effects.MEDIA_MODES)}.")
    try:
        start = float(media.get("start") or 0)
    except (TypeError, ValueError):
        raise StoryboardError(f"{sid}: media start must be a number.") from None
    if clips is not None:
        if clip not in clips:
            raise StoryboardError(f"{sid}: '{clip}' is not among the uploaded videos ({', '.join(clips) or '-'}).")
        if not 0 <= start < clips[clip]:
            raise StoryboardError(f"{sid}: media start ({start:.1f} s) is outside the clip ({clips[clip]:.1f} s).")
    elif start < 0:
        raise StoryboardError(f"{sid}: media start cannot be negative.")
    return {"clip": clip, "start": round(start, 2), "mode": mode}


def _clean_slide(sid: str, raw: dict[str, Any], files: list[str] | None) -> dict[str, Any]:
    """Slide content of a 'slides' mode scene. Each layout needs its own fields."""
    layout = str(raw.get("layout") or "bullets").strip()
    if layout not in slides.LAYOUTS:
        raise StoryboardError(f"{sid}: layout must be one of {', '.join(slides.LAYOUTS)}.")
    title = str(raw.get("title") or "").strip()
    if not title:
        raise StoryboardError(f"{sid}: a slide needs a title.")
    if len(title) > 120:
        raise StoryboardError(f"{sid}: slide title is too long (max 120 characters).")

    def items(key: str) -> list[str]:
        vals = raw.get(key) or []
        if not isinstance(vals, list):
            raise StoryboardError(f"{sid}: '{key}' must be a list.")
        return [str(v).strip() for v in vals if str(v).strip()]

    slide: dict[str, Any] = {"layout": layout, "title": title}
    points, points_b = items("points"), items("points_b")
    number, caption = str(raw.get("number") or "").strip(), str(raw.get("caption") or "").strip()
    image = str(raw.get("image") or "").strip()
    if layout in ("bullets", "two_column") and not points:
        raise StoryboardError(f"{sid}: layout '{layout}' needs 'points'.")
    if layout == "two_column" and not points_b:
        raise StoryboardError(f"{sid}: layout 'two_column' needs 'points_b' too.")
    if max(len(points), len(points_b)) > slides.MAX_POINTS:
        raise StoryboardError(f"{sid}: at most {slides.MAX_POINTS} points per column.")
    if layout == "big_number" and not number:
        raise StoryboardError(f"{sid}: layout 'big_number' needs 'number'.")
    if layout == "image_caption":
        if not image:
            raise StoryboardError(f"{sid}: layout 'image_caption' needs 'image' (an uploaded image).")
        if not slides.is_image(image):
            raise StoryboardError(f"{sid}: '{image}' is not an image file.")
        if files is not None and image not in files:
            raise StoryboardError(f"{sid}: '{image}' is not among the uploaded files ({', '.join(files) or '-'}).")
    for key, val in (("points", points), ("points_b", points_b), ("number", number), ("caption", caption), ("image", image)):
        if val:
            slide[key] = val
    return slide


def _clean_cut(sid: str, raw: dict[str, Any], clips: dict[str, float] | None) -> dict[str, Any]:
    """Validate the clip reference of a 'clip' scene: file name, start and end."""
    clip = str(raw.get("clip", "")).strip()
    try:
        start, end = float(raw["start"]), float(raw["end"])
    except (KeyError, TypeError, ValueError):
        raise StoryboardError(f"{sid}: a clip scene needs 'clip', 'start' and 'end'.") from None
    if not clip:
        raise StoryboardError(f"{sid}: clip file name is empty.")
    if clips is not None and clip not in clips:
        raise StoryboardError(f"{sid}: '{clip}' is not among the uploaded files ({', '.join(clips) or '-'}).")
    if not 0 <= start < end:
        raise StoryboardError(f"{sid}: invalid cut range ({start}–{end}).")
    if clips is not None and end > clips[clip] + 0.05:
        raise StoryboardError(f"{sid}: end ({end:.1f} s) exceeds the clip length ({clips[clip]:.1f} s).")
    if end - start > 120:
        raise StoryboardError(f"{sid}: a cut cannot be longer than 120 seconds.")
    return {"clip": clip, "start": round(start, 2), "end": round(end, 2)}


def build_storyboard(raw: dict[str, Any], brief: Brief, tolerance: float = 0.3,
                     clips: dict[str, float] | None = None, files: list[str] | None = None) -> dict[str, Any]:
    """Validate agent output and turn it into a storyboard dict (all scenes pending approval)."""
    scenes_raw = raw.get("scenes") if isinstance(raw, dict) else None
    if not isinstance(scenes_raw, list) or not scenes_raw:
        raise StoryboardError("The script has no scenes.")
    scenes = [_clean_scene(s, brief.mode, clips, files if files is not None else list(brief.files)) for s in scenes_raw]
    ids = [s["id"] for s in scenes]
    if len(set(ids)) != len(ids):
        raise StoryboardError("Scene ids must be unique.")
    total = sum(s["duration"] for s in scenes)
    if brief.mode == "clips":
        # the result can only be as long as the footage that was uploaded: the target is a ceiling, not a goal
        if total > brief.duration * (1 + tolerance):
            raise StoryboardError(f"Total duration is {total:.0f} s; it must be at most {brief.duration * (1 + tolerance):.0f} s.")
    elif abs(total - brief.duration) > brief.duration * tolerance:
        raise StoryboardError(f"Total duration is {total:.0f} s; target is {brief.duration} s (±{int(tolerance * 100)}%).")
    board = {"version": 1, "mode": brief.mode, "target_duration": brief.duration,
             "status": "draft", "scenes": scenes}
    try:
        default = effects.clean_transition(raw.get("default_transition"))
    except ValueError as exc:
        raise StoryboardError(f"default_transition: {exc}") from None
    if default:
        board["default_transition"] = default
    return board


def narration_seconds(text: str) -> float:
    return len(text.split()) / WORDS_PER_SECOND


def find(sb: dict[str, Any], scene_id: str) -> dict[str, Any]:
    for s in sb["scenes"]:
        if s["id"] == scene_id:
            return s
    raise StoryboardError(f"Scene not found: {scene_id}")


def edit_scene(sb: dict[str, Any], scene_id: str, *, narration: str | None = None,
               visual: str | None = None, duration: float | None = None,
               start: float | None = None, end: float | None = None,
               clips: dict[str, float] | None = None) -> None:
    """Edit a scene. Any content change resets its approval and the overall status."""
    s = find(sb, scene_id)
    changed = False
    for key, val in (("narration", narration), ("visual", visual)):
        if val is not None and val.strip() != s[key]:
            if not val.strip():
                raise StoryboardError("Cannot be left empty.")
            s[key] = val.strip()
            changed = True
    if s["type"] == "clip" and (start is not None or end is not None):
        new = _clean_cut(scene_id, {"clip": s["clip"], "start": s["start"] if start is None else start,
                                    "end": s["end"] if end is None else end}, clips)
        if (new["start"], new["end"]) != (s["start"], s["end"]):
            s.update(new)
            s["duration"] = round(new["end"] - new["start"], 1)
            changed = True
        duration = None
    if duration is not None and s["type"] != "clip" and round(float(duration), 1) != s["duration"]:
        if not 1 <= float(duration) <= 120:
            raise StoryboardError("Duration must be between 1 and 120 seconds.")
        s["duration"] = round(float(duration), 1)
        changed = True
    if changed:
        s["approval"] = PENDING
        sb["status"] = "draft"


def replace_scene(sb: dict[str, Any], scene_id: str, new: dict[str, Any], mode: str,
                  clips: dict[str, float] | None = None, files: list[str] | None = None) -> None:
    """Swap one scene for a rewritten one (keeps its id and position, bumps its version)."""
    old = find(sb, scene_id)
    cleaned = _clean_scene({**new, "id": scene_id}, mode, clips, files)
    for key in ("effect", "transition", "media"):  # the user's look choices survive a rewrite
        if key not in cleaned and key in old:
            cleaned[key] = old[key]
    cleaned["version"] = old["version"] + 1
    sb["scenes"][sb["scenes"].index(old)] = cleaned
    sb["status"] = "draft"


def approve_scene(sb: dict[str, Any], scene_id: str, approved: bool = True) -> None:
    find(sb, scene_id)["approval"] = APPROVED if approved else PENDING
    _refresh_status(sb)


def approve_all(sb: dict[str, Any]) -> None:
    for s in sb["scenes"]:
        s["approval"] = APPROVED
    _refresh_status(sb)


def all_approved(sb: dict[str, Any]) -> bool:
    return bool(sb["scenes"]) and all(s["approval"] == APPROVED for s in sb["scenes"])


def _refresh_status(sb: dict[str, Any]) -> None:
    sb["status"] = "approved" if all_approved(sb) else "draft"


def require_approved(sb: dict[str, Any] | None) -> None:
    """Approval gate: later pipeline steps call this before they start."""
    if sb is None:
        raise StoryboardError("The script has not been created yet.")
    pending = [s["id"] for s in sb["scenes"] if s["approval"] != APPROVED]
    if pending:
        raise StoryboardError("Scenes still need approval: " + ", ".join(pending))


def set_scene_options(sb: dict[str, Any], scene_id: str, *, effect: str | None = ..., transition: str | None = ...,
                      media: dict[str, Any] | None = ..., clips: dict[str, float] | None = None) -> bool:
    """Set (or clear with None / "") a scene's effect, transition or video layer. Cosmetic: approval is kept.

    Pass only the options to change (Ellipsis = leave alone). Returns True when something changed.
    """
    s = find(sb, scene_id)
    before = {k: s.get(k) for k in ("effect", "transition", "media")}
    try:
        if effect is not ...:
            _put(s, "effect", effects.clean_effect(effect))
        if transition is not ...:
            _put(s, "transition", effects.clean_transition(transition))
    except ValueError as exc:
        raise StoryboardError(f"{scene_id}: {exc}") from None
    if media is not ...:
        if media and s["type"] != "animated":
            raise StoryboardError(f"{scene_id}: only animated/slide scenes can carry a video layer.")
        _put(s, "media", _clean_media(scene_id, media, clips) if media else None)
    return before != {k: s.get(k) for k in ("effect", "transition", "media")}


def set_default_transition(sb: dict[str, Any], transition: str | None) -> None:
    try:
        _put(sb, "default_transition", effects.clean_transition(transition))
    except ValueError as exc:
        raise StoryboardError(str(exc)) from None


def edit_slide(sb: dict[str, Any], scene_id: str, files: list[str] | None = None, **fields: Any) -> None:
    """Change slide content (layout/title/points/...). Resets the scene's approval like any content edit."""
    s = find(sb, scene_id)
    if sb.get("mode") != "slides":
        raise StoryboardError("Only slide decks have slide content.")
    merged = {**{k: s.get(k) for k in slides.SLIDE_FIELDS if s.get(k) is not None}, **fields}
    new = _clean_slide(scene_id, merged, files)
    old = {k: s.get(k) for k in slides.SLIDE_FIELDS if s.get(k) is not None}
    if new == old:
        return
    for k in slides.SLIDE_FIELDS:
        s.pop(k, None)
    s.update(new)
    s["approval"] = PENDING
    sb["status"] = "draft"


def _put(d: dict[str, Any], key: str, value: Any) -> None:
    if value in (None, "", {}):
        d.pop(key, None)
    else:
        d[key] = value
