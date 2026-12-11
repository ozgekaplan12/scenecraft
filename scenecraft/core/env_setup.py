"""First-run setup helpers so a non-technical user never has to open a terminal."""
from __future__ import annotations

import asyncio
import os
from collections.abc import Callable


class SetupError(RuntimeError):
    """Installing a component failed (message is user-facing)."""


async def install_chromium(on_line: Callable[[str], None] | None = None) -> None:
    """Download the Chromium that Playwright uses for animation and live recording (~150 MB, once)."""
    from playwright._impl._driver import compute_driver_executable, get_driver_env

    node, cli = compute_driver_executable()
    proc = await asyncio.create_subprocess_exec(
        node, cli, "install", "chromium", env={**os.environ, **get_driver_env()},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    assert proc.stdout is not None
    last = ""
    async for raw in proc.stdout:
        line = raw.decode("utf-8", "replace").strip()
        if line:
            last = line
            if on_line:
                on_line(line)
    if await proc.wait() != 0:
        raise SetupError("Could not download the browser: " + last[-200:] + " (check your internet connection).")
