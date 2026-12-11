"""Slide deck mode: deterministic slide layouts.

The agent writes *content* (layout, title, points, number, caption, image); this module turns it into a
self-contained 1920x1080 HTML scene. No agent call is needed to draw a slide, so slides are cheap, consistent and
identical on every render.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any
from urllib.parse import quote

from scenecraft.core.pipeline.effects import esc

LAYOUTS = ("title", "bullets", "two_column", "big_number", "image_caption")
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
SLIDE_FIELDS = ("layout", "title", "points", "points_b", "number", "caption", "image")
MAX_POINTS = 7


def is_image(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXT


def accent_for(product: str) -> tuple[str, str]:
    """Two accent colours derived from the product name, so each product gets its own (stable) look."""
    hue = int(hashlib.sha1(product.strip().lower().encode()).hexdigest()[:4], 16) % 360
    return f"hsl({hue} 85% 62%)", f"hsl({(hue + 48) % 360} 90% 58%)"


_CSS = """
html,body{width:1920px;height:1080px;margin:0;overflow:hidden}
body{background:radial-gradient(1200px 700px at 12% 8%,#1f2447 0%,#0c0f1f 60%);color:#f4f6ff;
  font-family:system-ui,'Segoe UI',Arial,sans-serif;position:relative}
.sx-slide{position:absolute;left:120px;top:96px;right:120px;bottom:96px;display:flex;flex-direction:column;justify-content:center;gap:44px}
.sx-slide.has-inset{right:940px}
.sx-bar{width:120px;height:10px;border-radius:6px;background:linear-gradient(90deg,var(--a),var(--b))}
h1{margin:0;font-size:104px;line-height:1.08;letter-spacing:-.02em;font-weight:800}
h2{margin:0;font-size:76px;line-height:1.12;letter-spacing:-.015em;font-weight:800}
.sx-sub{font-size:48px;line-height:1.3;color:#b9c0e6;margin:0;max-width:1500px}
ul{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:26px}
li{font-size:48px;line-height:1.28;padding-left:56px;position:relative;max-width:1500px}
li::before{content:'';position:absolute;left:0;top:.42em;width:22px;height:22px;border-radius:7px;background:linear-gradient(135deg,var(--a),var(--b))}
.sx-cols{display:grid;grid-template-columns:1fr 1fr;gap:80px}
.sx-num{font-size:300px;line-height:1;font-weight:900;letter-spacing:-.04em;
  background:linear-gradient(90deg,var(--a),var(--b));-webkit-background-clip:text;background-clip:text;color:transparent}
.sx-cap{font-size:60px;line-height:1.25;color:#e3e7ff;max-width:1400px}
.sx-media-row{display:grid;grid-template-columns:1020px 1fr;gap:72px;align-items:center}
.sx-imgwrap{width:1020px;height:720px;border-radius:32px;overflow:hidden;box-shadow:0 30px 80px rgba(0,0,0,.5);background:#151a33}
.sx-imgwrap img{width:100%;height:100%;object-fit:cover;display:block}
figcaption{font-size:46px;line-height:1.3;color:#cfd5f5}
.sx-center{align-items:flex-start}
"""


def _list(points: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{esc(p)}</li>" for p in points) + "</ul>"


def _image_src(name: str) -> str:
    # scene.html lives in scenes/<id>/, uploads in uploads/
    return "../../uploads/" + quote(Path(name).name)


def build_slide_html(scene: dict[str, Any], product: str, *, has_inset: bool = False,
                     image_exists: bool = True) -> str:
    """Complete HTML document for one slide. All text is escaped; nothing external is referenced."""
    a, b = accent_for(product)
    layout = scene.get("layout") or "bullets"
    title = scene.get("title", "")
    points = [p for p in scene.get("points") or [] if p]
    cls = "sx-slide" + (" has-inset" if has_inset else "")
    if layout == "title":
        body = (f'<div class="sx-bar"></div><h1>{esc(title)}</h1>'
                + (f'<p class="sx-sub">{esc(scene["caption"])}</p>' if scene.get("caption") else ""))
    elif layout == "two_column":
        body = (f"<h2>{esc(title)}</h2><div class=\"sx-cols\">{_list(points)}"
                f"{_list([p for p in scene.get('points_b') or [] if p])}</div>")
    elif layout == "big_number":
        body = (f'<h2 style="font-size:56px;color:#b9c0e6">{esc(title)}</h2>'
                f'<div class="sx-num">{esc(scene.get("number", ""))}</div>'
                f'<div class="sx-cap">{esc(scene.get("caption", ""))}</div>')
    elif layout == "image_caption":
        img = (f'<div class="sx-imgwrap"><img alt="" src="{esc(_image_src(scene["image"]))}"></div>'
               if scene.get("image") and image_exists else '<div class="sx-imgwrap"></div>')
        body = (f'<div class="sx-media-row">{img}<figure style="margin:0;display:flex;flex-direction:column;gap:32px">'
                f'<h2 style="font-size:64px">{esc(title)}</h2><figcaption>{esc(scene.get("caption", ""))}</figcaption></figure></div>')
    else:  # bullets
        body = f"<h2>{esc(title)}</h2>{_list(points)}"
    return (f'<!doctype html><html><head><meta charset="utf-8"><style>:root{{--a:{a};--b:{b}}}{_CSS}</style></head>'
            f'<body><div class="{cls}">{body}</div></body></html>')


def slide_signature(scene: dict[str, Any]) -> list[Any]:
    """The part of a scene that determines its slide picture (for step hashing)."""
    return [scene.get(k) for k in SLIDE_FIELDS]


def write_slide(project_dir: Path, scene: dict[str, Any], product: str, *, has_inset: bool = False) -> Path:
    image_ok = not scene.get("image") or (project_dir / "uploads" / Path(scene["image"]).name).exists()
    path = project_dir / "scenes" / scene["id"] / "scene.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_slide_html(scene, product, has_inset=has_inset, image_exists=image_ok), encoding="utf-8")
    return path
