"""Turn a recorded action list into a standalone replay.py (it embeds runtime.py)."""
from __future__ import annotations

import json
from pathlib import Path

_runtime_cache: list[str] = []


def runtime_source() -> str:
    """runtime.py as text (read lazily; in the packaged app it ships as a data file next to this module).
    Its own docstring and `from __future__` line are dropped: they must not appear mid-file in replay.py."""
    if not _runtime_cache:
        src = Path(__file__).with_name("runtime.py").read_text(encoding="utf-8")
        _runtime_cache.append(src[src.index("import asyncio"):])
    return _runtime_cache[0]


TEMPLATE = '''#!/usr/bin/env python3
"""Scenecraft replay for scene {scene_id}: re-records the same flow (1920x1080, with cursor and zoom).

Usage:
    pip install playwright && playwright install chromium
    DEMO_USER=... DEMO_PASS=... python replay.py [--out DIR] [--base-url URL] [--headed]

Output (in DIR): raw.webm (the recording) and trim.json (idle intervals Scenecraft cuts out).
Credentials are never stored in this file; they are read from DEMO_USER / DEMO_PASS.
"""
{runtime}

import argparse
import json as _json
import shutil
from pathlib import Path

BASE_URL = {base_url}
LOGIN_ACTIONS = _json.loads({login})
ACTIONS = _json.loads({actions})


def _merge(intervals):
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1] + 0.05:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


async def run(out_dir, base_url=None, headless=True, pace=1.0):
    from playwright.async_api import async_playwright

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tmp_video = out / "_video"
    shutil.rmtree(tmp_video, ignore_errors=True)
    base = base_url or BASE_URL
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=headless)
        context = await browser.new_context(viewport=VIEWPORT, locale="tr-TR", record_video_dir=str(tmp_video),
                                            record_video_size=VIEWPORT)
        await context.add_init_script(CURSOR_JS)
        page = await context.new_page()
        ctx = new_ctx(base, pace=pace)
        # prelude (open the app, log in) is recorded too, then cut out entirely via trim.json
        await page.goto(base, wait_until="load")
        for a in LOGIN_ACTIONS:
            await do_action(page, a, ctx)
        prelude_end = now(ctx) + 0.15
        for a in ACTIONS:
            await do_action(page, a, ctx)
        await asyncio.sleep(1.2 * pace)
        total = now(ctx)
        video = page.video
        await context.close()
        await browser.close()
        shutil.move(await video.path(), out / "raw.webm")
    shutil.rmtree(tmp_video, ignore_errors=True)
    dead = _merge([[0.0, prelude_end]] + ctx["dead"])
    (out / "trim.json").write_text(_json.dumps({{"dead": dead, "duration": total, "prelude_end": prelude_end}}), encoding="utf-8")
    return out / "raw.webm"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "rec"))
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    path = asyncio.run(run(args.out, args.base_url, headless=not args.headed))
    print("Recorded:", path)


if __name__ == "__main__":
    main()
'''


def build_replay(scene_id: str, base_url: str, actions: list[dict], login_actions: list[dict] | None = None) -> str:
    return TEMPLATE.format(
        scene_id=scene_id,
        runtime=runtime_source(),
        base_url=repr(base_url),
        login=repr(json.dumps(login_actions or [], ensure_ascii=False)),
        actions=repr(json.dumps(actions, ensure_ascii=False, indent=1)),
    )
