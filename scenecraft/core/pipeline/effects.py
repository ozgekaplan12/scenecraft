"""Built-in effects. The agent only *chooses* from these lists; the look itself is fixed code.

- Entrance effects (``EFFECTS``) are injected into a rendered HTML scene as CSS animations, so they ride on the
  same paused-animation timeline as everything else and stay frame-exact.
- Transitions (``TRANSITIONS``) are applied when a scene's clip is built (ffmpeg ``xfade``), see ``assemble``.
- Media layers put an uploaded video clip behind or beside the scene. Chromium has no H.264 decoder, so the clip is
  turned into a JPEG frame sequence and the page swaps frames in step with the render clock.
"""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

EFFECTS = ("none", "fade-up", "pop", "typewriter", "kenburns")
TRANSITIONS = ("none", "fade", "slide", "zoom", "wipe")
MEDIA_MODES = ("background", "inset")

# transition name -> ffmpeg xfade transition
XFADE = {"fade": "fade", "slide": "slideleft", "zoom": "zoomin", "wipe": "wipeleft"}
TRANSITION_SECONDS = 0.4  # shorter than the voice lead-in + a little, so speech never starts mid-transition

FRAMES_DIR = ".sx-frames"

_FX_CSS = """
[data-fx]{animation-delay:var(--delay,0s);animation-fill-mode:both}
[data-fx="fade-up"]{animation-name:sx-fadeup;animation-duration:.7s;animation-timing-function:cubic-bezier(.2,.7,.2,1)}
[data-fx="pop"]{animation-name:sx-pop;animation-duration:.55s;animation-timing-function:cubic-bezier(.3,1.5,.5,1)}
[data-fx="typewriter"]{animation-name:sx-type;animation-duration:calc(var(--n,20) * .045s);animation-timing-function:steps(var(--n,20),end)}
[data-kb]{animation:sx-kb var(--d) ease-in-out both;transform-origin:50% 50%}
@keyframes sx-fadeup{from{opacity:0;transform:translateY(40px)}to{opacity:1;transform:none}}
@keyframes sx-pop{from{opacity:0;transform:scale(.6)}to{opacity:1;transform:none}}
@keyframes sx-type{from{clip-path:inset(0 100% 0 0)}to{clip-path:inset(0 0 0 0)}}
@keyframes sx-kb{from{transform:scale(1)}to{transform:scale(1.14) translate(-1.5%,-1%)}}
"""

_FX_JS = """
(function(){
  var eff = %(effect)s;
  var D = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--d')) || 6;
  if (eff === 'kenburns') {
    document.querySelectorAll('img:not(.sx-vid)').forEach(function(el){ el.setAttribute('data-kb','1'); });
    return;
  }
  var els = [], t = 0.2, delays = [];
  document.querySelectorAll('h1,h2,h3,li,p,figcaption,.sx-fx').forEach(function(el){
    if (el.hasAttribute('data-nofx') || el.closest('[data-nofx]')) return;
    if (el.parentElement && el.parentElement.closest('[data-fx]')) return;
    if (getComputedStyle(el).animationName !== 'none') return;
    var n = Math.min(60, Math.max(8, (el.textContent || '').trim().length));
    el.setAttribute('data-fx', eff);
    el.style.setProperty('--n', n);
    els.push(el); delays.push(t);
    t += (eff === 'typewriter') ? n * 0.045 + 0.2 : 0.22;
  });
  var last = delays.length ? delays[delays.length - 1] : 0;
  var k = last > 0 ? Math.min(1, (D * 0.55) / last) : 1;
  els.forEach(function(el, i){ el.style.setProperty('--delay', (delays[i] * k).toFixed(3) + 's'); });
})();
"""


def clean_effect(value: Any) -> str | None:
    """Validated effect name, or None when unset. Raises ValueError for an unknown name."""
    if value in (None, ""):
        return None
    if value not in EFFECTS:
        raise ValueError(f"unknown effect {value!r} (allowed: {', '.join(EFFECTS)})")
    return value


def clean_transition(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if value not in TRANSITIONS:
        raise ValueError(f"unknown transition {value!r} (allowed: {', '.join(TRANSITIONS)})")
    return value


def effective_transition(scene: dict[str, Any], board: dict[str, Any]) -> str:
    return scene.get("transition") or board.get("default_transition") or "none"


def effect_block(effect: str | None) -> str:
    """<style>+<script> that apply `effect` to a scene; empty for no effect."""
    if not effect or effect == "none":
        return ""
    import json

    return (f'<style id="scenecraft-fx">{_FX_CSS}</style>'
            f'<script id="scenecraft-fx-js">window.addEventListener("DOMContentLoaded",function(){{'
            f'{_FX_JS % {"effect": json.dumps(effect)}}}});</script>')


def media_block(mode: str, frames: int, fps: int) -> str:
    """Layer that shows frame `i` of the extracted clip; `window.__sxMedia(t)` is awaited by the renderer."""
    mode = mode if mode in MEDIA_MODES else "background"
    css = (
        "#scenecraft-media{position:fixed;overflow:hidden;z-index:-1;background:#000}"
        "#scenecraft-media img{width:100%;height:100%;object-fit:cover;display:block}"
        "#scenecraft-media.sx-background{left:0;top:0;width:1920px;height:1080px}"
        "#scenecraft-media.sx-background::after{content:'';position:absolute;inset:0;background:rgba(8,10,24,.52)}"
        "#scenecraft-media.sx-inset{right:96px;bottom:96px;width:760px;height:428px;border-radius:24px;z-index:5;"
        "box-shadow:0 24px 60px rgba(0,0,0,.45);border:2px solid rgba(255,255,255,.18)}"
    )
    js = (
        "(function(){var N=%d,F=%d,img=document.getElementById('sx-vid'),cur=-1;"
        "window.__sxMedia=async function(t){var i=Math.min(N-1,Math.max(0,Math.floor(t*F)));if(i===cur)return;cur=i;"
        "img.src='%s/'+String(i+1).padStart(5,'0')+'.jpg';try{await img.decode();}catch(e){}};})();"
    ) % (max(1, frames), fps, FRAMES_DIR)
    return (f'<style id="scenecraft-media-css">{css}</style>'
            f'<div id="scenecraft-media" class="sx-{mode}" data-nofx><img id="sx-vid" class="sx-vid" alt="" src="{FRAMES_DIR}/00001.jpg"></div>'
            f'<script id="scenecraft-media-js">{js}</script>')


def inject_layers(page: str, effect: str | None, media: dict[str, Any] | None, fps: int = 30) -> str:
    """Add the effect and media layers to the end of <body> (or the end of the document)."""
    extra = ""
    if media:
        extra += media_block(media.get("mode", "background"), int(media.get("frames", 1)), fps)
    extra += effect_block(effect)
    if not extra:
        return page
    m = list(re.finditer(r"</body\s*>", page, re.I))
    if m:
        i = m[-1].start()
        return page[:i] + extra + page[i:]
    return page + extra


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def frames_path(html_path: Path) -> Path:
    return html_path.parent / FRAMES_DIR
