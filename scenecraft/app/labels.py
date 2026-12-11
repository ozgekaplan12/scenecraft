"""English display labels for values that are stored under their original (internal) names."""
from __future__ import annotations

SCENE_TYPE = {"animated": "Animation", "live": "Live recording", "clip": "Clip"}
SCENE_ICON = {"animated": "movie_filter", "live": "smart_toy", "clip": "content_cut"}
SCENE_TL_CLASS = {"animated": "s-tl-animated", "live": "s-tl-live", "clip": "s-tl-clip"}
BOARD_STATUS = {"draft": "Draft", "approved": "Approved", "no script": "No script"}
CONN_STATUS = {"connected": "Connected", "local": "Local", "disconnected": "Not connected"}
SOURCE = {"core": "Core", "ours": "Ours", "external": "External"}
CONN_KIND = {"stdio": "stdio", "http": "http", "local tool": "Local tool"}
RUN_STATUS = {
    "idle": ("Not started", "muted"), "running": ("Rendering", "primary"), "done": ("Done", "ok"),
    "error": ("Error", "err"), "interrupted": ("Interrupted", "warn"), "stopped": ("Stopped", "warn"),
}


EFFECT = {"none": "None", "fade-up": "Fade up", "pop": "Pop", "typewriter": "Typewriter", "kenburns": "Ken Burns zoom"}
TRANSITION = {"none": "None (hard cut)", "fade": "Fade", "slide": "Slide", "zoom": "Zoom", "wipe": "Wipe"}
MEDIA_MODE = {"background": "Full-screen background", "inset": "Corner window"}
LAYOUT = {"title": "Title", "bullets": "Bullet list", "two_column": "Two columns", "big_number": "Big number",
          "image_caption": "Image + caption"}


def scene_type(t: str) -> str:
    return SCENE_TYPE.get(t, t)
