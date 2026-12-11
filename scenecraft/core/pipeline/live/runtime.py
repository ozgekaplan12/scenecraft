"""Browser action runtime shared by the exploring agent and generated replay.py files.

This file is embedded verbatim into every replay.py, so it may only import the standard library
(Playwright objects are passed in). Keep it self-contained.
"""
from __future__ import annotations

import asyncio
import os
import time
from urllib.parse import urljoin

VIEWPORT = {"width": 1920, "height": 1080}

CURSOR_JS = r"""
(() => {
  if (window.__scenecraftCursor) return; window.__scenecraftCursor = true;
  const make = () => {
    if (document.getElementById('__scenecraft_cursor')) return;
    const c = document.createElement('div'); c.id = '__scenecraft_cursor';
    c.style.cssText = 'position:fixed;left:0;top:0;width:34px;height:34px;z-index:2147483647;pointer-events:none;transform:translate(-100px,-100px)';
    c.innerHTML = '<svg width="34" height="34" viewBox="0 0 24 24"><path d="M3 2l7 18 2.6-7.4L20 10z" fill="#fff" stroke="#111" stroke-width="1.5" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(c);
    try { const p = JSON.parse(sessionStorage.getItem('__scenecraft_xy') || 'null'); if (p) c.style.transform = `translate(${p[0]}px,${p[1]}px)`; } catch (e) {}
    document.addEventListener('mousemove', e => {
      c.style.transform = `translate(${e.clientX}px,${e.clientY}px)`;
      try { sessionStorage.setItem('__scenecraft_xy', JSON.stringify([e.clientX, e.clientY])); } catch (_) {}
    }, true);
    document.addEventListener('mousedown', e => {
      const r = document.createElement('div');
      r.style.cssText = `position:fixed;left:${e.clientX - 22}px;top:${e.clientY - 22}px;width:44px;height:44px;border-radius:50%;border:3px solid #4F46E5;background:rgba(79,70,229,.18);z-index:2147483646;pointer-events:none;transform:scale(.3);opacity:1;transition:transform .45s ease-out,opacity .45s ease-out`;
      document.documentElement.appendChild(r);
      requestAnimationFrame(() => { r.style.transform = 'scale(1.4)'; r.style.opacity = '0'; });
      setTimeout(() => r.remove(), 650);
    }, true);
  };
  if (document.documentElement) make(); else document.addEventListener('DOMContentLoaded', make);
})();
"""

OPS = {"goto", "click", "hover", "fill", "fill_secret", "press", "scroll", "wait", "wait_for", "zoom", "zoom_reset"}
TARGET_BY = ("role", "text", "label", "placeholder", "css", "testid")


def new_ctx(base_url: str, pace: float = 1.0, creds: dict | None = None) -> dict:
    """Mutable run state: base URL, pacing (1.0 = human speed), mouse position, 'dead' intervals to trim later."""
    return {"base": base_url, "pace": pace, "mx": 960.0, "my": 540.0, "dead": [], "t0": time.monotonic(),
            "creds": creds}


def now(ctx: dict) -> float:
    return time.monotonic() - ctx["t0"]


def locate(page, t: dict):
    by, value = t.get("by"), t.get("value", "")
    if by == "role":
        return page.get_by_role(value, name=t.get("name") or None).first
    if by == "text":
        return page.get_by_text(value).first
    if by == "label":
        return page.get_by_label(value).first
    if by == "placeholder":
        return page.get_by_placeholder(value).first
    if by == "testid":
        return page.get_by_test_id(value).first
    if by == "css":
        return page.locator(value).first
    raise ValueError(f"unknown target type: {by!r}")


async def _pause(ctx: dict, seconds: float) -> None:
    await asyncio.sleep(max(0.0, seconds * ctx["pace"]))


async def _move(page, ctx: dict, x: float, y: float) -> None:
    dist = ((x - ctx["mx"]) ** 2 + (y - ctx["my"]) ** 2) ** 0.5
    steps = max(2, int(dist / 18 * min(1.0, ctx["pace"] * 1.5)))
    await page.mouse.move(x, y, steps=steps)
    ctx["mx"], ctx["my"] = x, y


async def _center(page, loc, ctx: dict) -> tuple[float, float]:
    await loc.scroll_into_view_if_needed(timeout=8000)
    box = await loc.bounding_box()
    if not box:
        raise RuntimeError("element is not visible")
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


async def _settle(page, ctx: dict, url_before: str) -> None:
    """After an action: if it navigated, wait for the load (that wait is 'dead' time to trim)."""
    await _pause(ctx, 0.45)
    if page.url != url_before:
        t = now(ctx)
        try:
            await page.wait_for_load_state("load", timeout=10000)
        except Exception:
            pass
        ctx["dead"].append([t, now(ctx)])
        await _pause(ctx, 0.3)


def _secret(ctx: dict, which: str) -> str:
    creds = ctx.get("creds") or {"username": os.environ.get("DEMO_USER", ""), "password": os.environ.get("DEMO_PASS", "")}
    val = creds.get(which, "")
    if not val:
        raise RuntimeError(f"demo {which} is not set")
    return val


async def do_action(page, a: dict, ctx: dict) -> None:
    op = a["op"]
    if op not in OPS:
        raise ValueError(f"unknown action: {op}")
    before = page.url
    if op == "goto":
        url = urljoin(ctx["base"], a["url"])
        t = now(ctx)
        await page.goto(url, wait_until="load")
        ctx["dead"].append([t, now(ctx)])
        await _pause(ctx, 0.5)
    elif op in ("click", "hover"):
        loc = locate(page, a["target"])
        x, y = await _center(page, loc, ctx)
        await _move(page, ctx, x, y)
        await _pause(ctx, 0.3)
        if op == "click":
            await page.mouse.click(x, y)
            await _settle(page, ctx, before)
    elif op in ("fill", "fill_secret"):
        loc = locate(page, a["target"])
        x, y = await _center(page, loc, ctx)
        await _move(page, ctx, x, y)
        await page.mouse.click(x, y)
        await _pause(ctx, 0.25)
        await page.keyboard.press("ControlOrMeta+A")
        text = a["text"] if op == "fill" else _secret(ctx, a["which"])
        await page.keyboard.type(text, delay=int(55 * max(ctx["pace"], 0.05)))
        await _pause(ctx, 0.4)
    elif op == "press":
        await page.keyboard.press(a["key"])
        await _settle(page, ctx, before)
    elif op == "scroll":
        dy, done = int(a.get("dy", 400)), 0
        step = 60 if dy > 0 else -60
        while abs(done) < abs(dy):
            await page.mouse.wheel(0, step)
            done += step
            await asyncio.sleep(0.016 * max(ctx["pace"], 0.2))
        await _pause(ctx, 0.5)
    elif op == "wait":
        await _pause(ctx, float(a.get("seconds", 1)))
    elif op == "wait_for":
        t = now(ctx)
        await locate(page, a["target"]).wait_for(state="visible", timeout=int(float(a.get("timeout", 10)) * 1000))
        ctx["dead"].append([t, now(ctx)])
    elif op == "zoom":
        loc = locate(page, a["target"])
        x, y = await _center(page, loc, ctx)
        scale = max(1.1, min(2.5, float(a.get("scale", 1.6))))
        await page.evaluate(
            """([x, y, s]) => { const b = document.body; b.style.transition = 'transform .9s ease-in-out';
                b.style.transformOrigin = (x + window.scrollX) + 'px ' + (y + window.scrollY) + 'px'; b.style.transform = 'scale(' + s + ')'; }""",
            [x, y, scale])
        await _pause(ctx, 1.1)
    elif op == "zoom_reset":
        await page.evaluate("() => { const b = document.body; b.style.transition = 'transform .8s ease-in-out'; b.style.transform = 'none'; }")
        await _pause(ctx, 1.0)
