"""Deterministic HTML scene -> MP4 renderer.

The page is not recorded in real time. Every CSS/Web animation is paused and set to
t = frame / fps, then a screenshot is piped to ffmpeg. This gives exact durations and lets
the sync step re-time a scene by re-rendering with a new `--d` (scene length in seconds).
"""
from __future__ import annotations

import asyncio
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from scenecraft.core import tools

WIDTH, HEIGHT, FPS = 1920, 1080, 30

_SEEK_JS = """async (t) => {
  if (typeof window.scenecraftSeek === 'function') window.scenecraftSeek(t);
  for (const a of document.getAnimations()) { a.pause(); a.currentTime = t * 1000; }
  if (typeof window.__sxMedia === 'function') await window.__sxMedia(t);
}"""
_HAS_CONTENT_JS = """() => !!document.body && (document.body.innerText.trim().length > 0 ||
  document.querySelectorAll('svg,img,canvas,video').length > 0)"""
_ANIM_COUNT_JS = "() => document.getAnimations().length + (typeof window.scenecraftSeek === 'function' ? 1 : 0)"


class RenderError(RuntimeError):
    """The scene could not be rendered (message is user-facing)."""


class Cancelled(RuntimeError):
    """Production was cancelled by the user."""


def inject_duration(html: str, duration: float) -> str:
    """Put `:root{--d:<sec>s}` at the top of <head> so animations can scale with the scene length."""
    style = f'<style id="scenecraft-d">:root{{--d:{duration:.3f}s}}</style>'
    m = re.search(r"<head[^>]*>", html, re.I)
    if m:
        return html[: m.end()] + style + html[m.end():]
    m = re.search(r"<html[^>]*>", html, re.I)
    if m:
        return html[: m.end()] + "<head>" + style + "</head>" + html[m.end():]
    return style + html


async def extract_media_frames(clip: Path, start: float, duration: float, mode: str, frames_dir: Path,
                               fps: int = FPS) -> int:
    """Turn `clip[start : start+duration]` into 00001.jpg... (Chromium cannot decode H.264). Returns the frame count."""
    shutil.rmtree(frames_dir, ignore_errors=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    w, h = (1920, 1080) if mode == "background" else (1280, 720)
    await tools.run_ffmpeg([
        "-ss", f"{max(0.0, start):.3f}", "-t", f"{duration:.3f}", "-i", str(clip), "-an",
        "-vf", f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
        "-q:v", "3", str(frames_dir / "%05d.jpg"),
    ])
    n = len(list(frames_dir.glob("*.jpg")))
    if n == 0:
        raise RenderError("Could not read frames from the video clip.")
    return n


async def render_scene(
    html_path: Path,
    duration: float,
    out_path: Path,
    *,
    fps: int = FPS,
    on_progress: Callable[[float], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    effect: str | None = None,
    media: dict | None = None,
) -> dict[str, object]:
    """Render `html_path` to `out_path` (H.264, 1920x1080). Returns {'frames': n, 'animated': bool}.

    `effect` is one of effects.EFFECTS; `media` = {'path': Path, 'start': s, 'mode': 'background'|'inset'} puts a
    video clip behind or beside the scene.
    """
    from playwright.async_api import Error as PWError
    from playwright.async_api import async_playwright

    from scenecraft.core.pipeline import effects

    ffmpeg = tools.require_tool("ffmpeg")
    html_path = Path(html_path).resolve()
    work = html_path.with_name(".render.html")
    frames_dir = effects.frames_path(html_path)
    layer = None
    if media:
        n = await extract_media_frames(Path(media["path"]), float(media.get("start", 0)), duration,
                                       media.get("mode", "background"), frames_dir, fps)
        layer = {"mode": media.get("mode", "background"), "frames": n}
    page_html = effects.inject_layers(html_path.read_text(encoding="utf-8"), effect, layer, fps)
    work.write_text(inject_duration(page_html, duration), encoding="utf-8")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_name(out_path.stem + ".part.mp4")
    frames = max(1, round(duration * fps))
    page_errors: list[str] = []

    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "image2pipe", "-framerate", str(fps), "-vcodec", "mjpeg", "-i", "-",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps),
        "-movflags", "+faststart", str(tmp_out),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    animated = True
    try:
        async with async_playwright() as pw:
            try:
                browser = await pw.chromium.launch()
            except PWError:
                raise RenderError("Could not start Chromium. Install it from the Environment screen.") from None
            try:
                page = await browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)

                async def _block(route):  # scenes must be self-contained: no network, no surprises
                    url = route.request.url
                    await (route.continue_() if url.startswith(("file:", "data:", "about:", "blob:")) else route.abort())

                await page.route("**/*", _block)
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                await page.goto(work.as_uri(), wait_until="load")
                await page.evaluate("document.fonts.ready")
                if page_errors:
                    raise RenderError("Scene script error: " + page_errors[0][:200])
                if not await page.evaluate(_HAS_CONTENT_JS):
                    raise RenderError("The scene looks empty (no text or visuals on screen).")
                animated = bool(await page.evaluate(_ANIM_COUNT_JS))
                for i in range(frames):
                    if cancelled and cancelled():
                        raise Cancelled()
                    await page.evaluate(_SEEK_JS, i / fps)
                    shot = await page.screenshot(type="jpeg", quality=92)
                    if proc.returncode is not None:
                        raise RenderError("ffmpeg stopped unexpectedly.")
                    proc.stdin.write(shot)
                    await proc.stdin.drain()
                    if on_progress and i % 15 == 0:
                        on_progress(i / frames)
            finally:
                await browser.close()
        proc.stdin.close()
        _, err = await proc.communicate()
        if proc.returncode != 0:
            raise RenderError("Could not encode the video: " + err.decode("utf-8", "replace").strip()[-200:])
        tmp_out.replace(out_path)
    except BaseException:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        tmp_out.unlink(missing_ok=True)
        raise
    finally:
        work.unlink(missing_ok=True)
        shutil.rmtree(frames_dir, ignore_errors=True)
    if on_progress:
        on_progress(1.0)
    return {"frames": frames, "animated": animated}
