# Scenecraft

**AI-directed demo videos for software products.** Write a brief, approve the script, and Scenecraft renders the video,
voices it, adds subtitles and hands you the files.

<p align="center"><img src="docs/screenshots/demo.gif" alt="A slide deck rendered by Scenecraft" width="760"></p>

![Create a video](docs/screenshots/create.png)

## What it does

| | |
|---|---|
| **Four templates** | Animated promo (HTML/CSS scenes) · Slide deck · Live app demo (the agent really uses your app in a browser and records it) · Edit from clips |
| **Script approval** | The agent (Claude or Codex CLI) writes a scene-by-scene script; nothing is rendered until you approve it |
| **Effects** | Built-in entrance effects (fade-up, pop, typewriter, Ken Burns) and transitions (fade, slide, zoom, wipe) |
| **Voice & languages** | ElevenLabs voiceover in 15 languages, your own script voiced verbatim, one-click dubbing into another language |
| **Editing** | Timeline trim, merge several videos, per-scene revisions with version history |
| **Memory & routines** | Brand/concept memory that grows with every video; scheduled routines ("every Monday 09:00 …") |
| **Delivery** | MP4 (1920×1080, 30 fps), SRT, transcript, zip package; optional publishing to YouTube / LinkedIn / Instagram behind a confirmation dialog |
| **Share** | Export skills in Agent Skills format, a stdio MCP server, a Hugging Face Space package |

## Screens

| Script review | Preview & timeline |
|---|---|
| ![Script review](docs/screenshots/script-review.png) | ![Preview](docs/screenshots/preview.png) |
| **Trim, dub, publish** | **Merge** |
| ![Trim, dub and publish](docs/screenshots/trim-dub-publish.png) | ![Merge](docs/screenshots/merge.png) |
| **Concepts (brand memory)** | **Routines** |
| ![Concepts](docs/screenshots/concepts.png) | ![Routines](docs/screenshots/routines.png) |

## How it works

```
Brief ─► Agent writes storyboard ─► You approve ─► Production (resumable, hash-based)
                                                    ├─ scene visuals: HTML render · slide template · live browser recording · clip cut
                                                    ├─ voice (ElevenLabs) ─► word timing (faster-whisper)
                                                    └─ per-scene clip + transition ─► final.mp4 + subs.srt + transcript
```

- Desktop UI: NiceGUI (native window via pywebview), dark editor theme.
- Agents: Claude Agent SDK using your local `claude` login (API key optional), or the Codex CLI.
- Deterministic rendering: Chromium (Playwright) with paused animations stepped frame by frame, piped into ffmpeg.
- Secrets (ElevenLabs key, demo passwords, OAuth tokens) live only in the OS keyring — never in files, logs or agent prompts.

## Run from source

```bash
python -m venv .venv && .venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m playwright install chromium
.venv\Scripts\python -m scenecraft.main            # native window
.venv\Scripts\python -m scenecraft.main --browser  # http://127.0.0.1:8000
.venv\Scripts\python -m pytest -q
```

Environment: `SCENECRAFT_HOME` (data folder, default `~/.scenecraft`), `SCENECRAFT_PORT`, `SCENECRAFT_MODEL`, `SCENECRAFT_AGENT` (`claude` / `codex`),
`SCENECRAFT_TTS=fake` (tests only: silent voice).

Packaging: `packaging/build_windows.ps1`, `packaging/build_mac.sh`, CI: `.github/workflows/build.yml`.
MCP server: `python -m scenecraft.mcp_server`. OAuth redirect for publishing: `http://127.0.0.1:<SCENECRAFT_PORT>/oauth/callback`.

Development notes per phase: [docs/dev-notes](docs/dev-notes/) (`phase-0.md` … `phase-7.md`).

## Status

Working prototype. Tested on Windows; macOS build and real ElevenLabs / platform publishing are not yet verified end to end.
