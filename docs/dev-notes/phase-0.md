# Phase 0 – Delivery note

## Done
- Project skeleton: `scenecraft/{app,core,core/pipeline,skills,tests}`, `pyproject.toml`, `.gitignore`
- Main window and left menu (6 items); only **Environment check** works, the other screens are placeholders naming their phase
- Environment check (`core/env_check.py`): Python ≥ 3.11, ffmpeg, the Playwright package and Chromium. Missing items are shown by name with their install command
- 3 pytest tests pass

## Running
```
python -m venv .venv
.venv\Scripts\pip install -e .[dev]
.venv\Scripts\python -m scenecraft.main            # native window
.venv\Scripts\python -m scenecraft.main --browser  # in the browser (http://127.0.0.1:8000)
```

## Decision: UI library = NiceGUI (native mode)
- The prototype is web-like; screens are quick to adapt with HTML/Tailwind
- Playwright and the HTML scene preview are already web technology; video preview (`<video>`) and progress streaming are easy
- Background jobs and the agent log can stream to the live UI from the same asyncio loop
- Risk: native mode depends on pywebview (WebView2/pythonnet on Windows). Not yet tried on Mac. If it causes trouble, moving to PySide6 costs only the screen code; `core/` is unaffected

## Missing / open
- **Not tested on Mac** (this machine is Windows). The acceptance criterion "opens on Mac and Windows" needs a Mac run
- The native window could not be checked visually in this environment; the process stayed up without errors and all pages returned 200 in browser mode
- ffmpeg and Playwright are not installed on this machine; the screen should show them as "Missing"
- Tried with Python 3.14; the plan targets 3.11+, so 3.11/3.12 should be tried too
- The `playwright` dependency is in pyproject but not pinned (to be pinned in Phase 3)
