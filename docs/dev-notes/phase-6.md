# Phase 6 – Delivery note (Revisions and packaging)

## Done
- **Preview & delivery screen** (`app/preview.py`): video player, version picker, scene timeline, project summary (length, agent cost/tokens, voiceover characters), MP4/SRT/transcript download, "Delivery package (.zip)", show in folder
- **Revisions** (`pipeline/revision.py`): a request like "shorten scene 3" → used directly if a scene number is given, otherwise the agent determines which scene is meant → the current result is archived → only that scene is rewritten and auto-approved → production runs only for that scene (HTML/recording is refreshed if the visual changed; if only the narration changed, voice + timing + render)
- **Version history** (`pipeline/versions.py`): before each revision the final video, subtitles, transcript, storyboard and the changed scene's files are copied to `versions/v{n}/`; **nothing is deleted**. A failed revision leaves no fake version. Old versions can be played in Preview
- **First-run setup for non-technical users**: ffmpeg is now bundled in the package (`imageio-ffmpeg`; no ffprobe needed), Chromium is downloaded with the "Install automatically" button, and the New video screen shows what is missing (setup, ElevenLabs key, Claude access) as a checklist
- **Packaging**: `packaging/scenecraft.spec` (PyInstaller), `launcher.py`, `build_windows.ps1`, `scenecraft.iss` (Inno Setup, per-user install), `build_mac.sh` (.app + .dmg), `.github/workflows/build.yml` (Windows + macOS builds)

## Verification
- **Windows package built** (`dist\Scenecraft\Scenecraft.exe`, ~710 MB) and run: all pages HTTP 200. This run caught a real packaging bug (`runtime.py` was not included in the package); fixed and rebuilt
- Tests: a revision regenerates only the requested scene, the old version stays byte-for-byte identical, a second revision adds v2, routing goes to the agent, empty/unclear requests have no side effects, rollback on a failed rewrite
- Preview/Production/Brief screens checked by eye with screenshots

## Missing / caution
- **No installer (Setup.exe / .dmg) was produced**: on Windows only the app folder was built; Inno Setup is not installed on this machine (the script is ready but was not run). **The Mac package was never built/tried**; the CI workflow was written but not run. On Mac an unsigned app needs right-click → Open; distribution requires Apple Developer ID signing/notarization
- By default the package is built **without faster-whisper** (size); subtitle timing is then distributed by duration. It can be included with `SCENECRAFT_WITH_WHISPER=1` (not tried)
- Native window (pywebview) mode was not checked visually in the packaged app; only `--browser` mode was verified
- **The criterion "a non-technical person can produce their first video without reading docs" was not verified**: not tried with a real user. Claude access is still an open question: in the packaged app the user may have to enter an Anthropic API key (if there is no Claude login)
- Revision routing (finding the scene from free text) was tested only with a fake agent; revisions were not tried with the real agent
- During a revision only the changed scene's files are archived, not a backup of the whole project
