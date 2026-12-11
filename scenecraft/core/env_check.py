"""Environment check: Python, ffmpeg and Playwright browsers."""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from scenecraft.core import tools

MIN_PYTHON = (3, 11)


@dataclass
class CheckResult:
    id: str
    name: str
    ok: bool
    detail: str
    fix: str = ""


def check_python() -> CheckResult:
    v = sys.version_info
    ok = (v.major, v.minor) >= MIN_PYTHON
    return CheckResult(
        "python", "Python", ok,
        f"{v.major}.{v.minor}.{v.micro}",
        "" if ok else f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer is required.",
    )


def _ffmpeg_fix() -> str:
    system = platform.system()
    if system == "Darwin":
        return "Install: brew install ffmpeg"
    if system == "Windows":
        return "Install: winget install Gyan.FFmpeg (then restart the app)"
    return "Install: use your package manager to install ffmpeg"


def check_ffmpeg() -> CheckResult:
    path = tools.find_tool("ffmpeg")
    if not path:
        return CheckResult("ffmpeg", "ffmpeg", False, "Not found", _ffmpeg_fix())
    try:
        out = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=10).stdout
        first = out.splitlines()[0] if out else path
    except (OSError, subprocess.SubprocessError):
        return CheckResult("ffmpeg", "ffmpeg", False, f"Could not run {path}", _ffmpeg_fix())
    return CheckResult("ffmpeg", "ffmpeg", True, first)


def _playwright_browsers_dir() -> Path:
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env and env != "0":
        return Path(env)
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ms-playwright"
    if system == "Darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def check_playwright() -> CheckResult:
    if importlib.util.find_spec("playwright") is None:
        return CheckResult(
            "playwright", "Playwright", False, "Python package is not installed",
            "Install: pip install playwright",
        )
    d = _playwright_browsers_dir()
    found = sorted(p.name for pat in ("chromium-*", "chromium_headless_shell-*") for p in d.glob(pat)) if d.exists() else []
    if not found:
        return CheckResult(
            "playwright_browsers", "Playwright browsers", False,
            "Chromium is not installed", "Install: playwright install chromium",
        )
    return CheckResult("playwright_browsers", "Playwright browsers", True, found[-1])


def run_all() -> list[CheckResult]:
    return [check_python(), check_ffmpeg(), check_playwright()]
