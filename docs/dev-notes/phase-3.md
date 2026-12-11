# Phase 3 – Delivery note

## Done
- **HTML scene generation** (`pipeline/html_scene.py`): the agent writes a self-contained HTML/CSS file per scene. The contract lives in `animation-builder/SKILL.md` (1920×1080, duration via `var(--d)`, no external resources). Invalid HTML is requested again once with feedback. After the first scene is done, the others (3 in parallel) use its style as a reference
- **Deterministic recording** (`pipeline/render.py`): the page is not captured in real time; all CSS/Web animations are paused and stepped to each frame, and screenshots are piped to ffmpeg → 1920×1080, 30 fps, exact duration. Network blocked. When the duration changes, re-rendering scales the timing
- **Voiceover** (`pipeline/tts.py`): ElevenLabs REST (`/v1/text-to-speech/{voice}`, `xi-api-key`, `eleven_multilingual_v2`, mp3_44100_128; endpoints verified against the official SDK source). Female/Male choice among the account's voices (Connections tab). The connection test really validates the key
- **Sync**: scene duration = 0.3 s lead-in + voice + 0.6 s tail (2–120 s)
- **Assembly** (`pipeline/assemble.py`): one video+audio clip per scene (audio padded/cut exactly to the scene length), then concatenation without re-encoding → `output/final.mp4`. Error if the drift after concatenation is >0.25 s
- **Subtitles** (`pipeline/subtitles.py`): `subs.srt` (≤42 characters, ≤2 lines, sentence boundaries) + `transcript.txt`. Timing is aligned with faster-whisper word timestamps (audio decoded with ffmpeg); if recognition is weak, timing is distributed by duration
- **Production orchestrator** (`pipeline/production.py`): hashes of step inputs in `production.json`; a step with the same hash and an existing output is skipped → an interrupted production resumes, and when one scene changes only that scene is reprocessed. Stop, errors, cost/token/character totals
- **Production screen** (`app/studio.py`): per-step scene status, progress, live agent log (`log.jsonl`), cost, video player, MP4/SRT/transcript download, "Regenerate visual" (per scene)
- **Design system** (`app/theme.py`, `app/layout.py`): branded sidebar, card/badge/notice/stat components, status colors; all screens (New video, Script, Production, Skills, Environment) moved to this system
- 70 pytest tests pass (end-to-end production, resuming, per-scene regeneration, drift check, subtitle rules)

## Acceptance criterion
With the real agent, through the UI (Playwright driving form → script → approval → production): a 4-scene, 32 s video + SRT + transcript (206 s). H.264 1920×1080 30 fps; audio and video lengths match in every clip, and the combined length matches the total. The agent's animations were checked by eye (typing effect, labelling, search; Turkish characters correct).

## Decisions / deviations
- Instead of the plan's order (video → voice → sync → re-render), **voice → duration → single render** was used; same result, half the renders
- HTML generation does not depend on the narration text; editing narration does not call the agent again, only voice/render are refreshed
- Voice choice is among the account's voices for now; the first suitable voice if none is chosen
- New dependencies: `playwright`, `faster-whisper`, `httpx`; ffmpeg is a system tool (installed with winget)
- `SCENECRAFT_TTS=fake` produces silent audio for tests/development only (a warning is shown on screen). `SCENECRAFT_MODEL` selects the agent model

## Missing / caution
- **Real ElevenLabs voice not tried** (no API key). The request format was verified against the SDK source; Turkish pronunciation quality, quota errors and the voice list were therefore not tested
- **Cost**: the 4-scene 32 s test ≈ 0.86 USD (mostly HTML generation, ~57k tokens; default model). A lighter model via `SCENECRAFT_MODEL` should be tried to lower costs
- Whisper alignment was only verified with an English speech sample; for Turkish the `small` model is downloaded on first use (~460 MB)
- Voiceover term flags (flagged_terms) are not applied to the voice yet, only shown on screen
- Playwright's Chromium does not play H.264; the app's video player must run in Edge/WebView2 and was not checked visually in the native window. The MP4 file is standard H.264/AAC
- Not tried on Mac
- The "Preview & delivery" screen is Phase 6; version history (v2, v3) is Phase 6
