# Phase 4 – Delivery note (Live demo with the agent)

## Done
- **Demo account and login**: user name + password in the brief. The password lives only in the OS keyring (`demo:<project>`) and is never written to `brief.json`, the log or the agent. The agent learns the login flow once (`login.json`); the `fill_secret` tool types the value without showing it to the model
- **Optional code repository**: if given, the agent learns routes and flows from the code read-only (Read/Glob/Grep) and writes the script
- **Browser tools** (`pipeline/live/`): the agent uses the app through in-process MCP tools (snapshot, screenshot, goto, click, hover, fill, fill_secret, press, scroll, wait, wait_for, zoom, zoom_reset, finish). Successful actions are recorded; failed ones leave no trace. The browser cannot leave the demo app
- **`replay.py`** (`pipeline/live/replay_gen.py`): a self-contained script is generated from the recorded actions (the shared `runtime.py` is embedded; no dependency on Scenecraft). `DEMO_USER=… DEMO_PASS=… python replay.py` records the same flow at 1920×1080 on its own, with cursor, click ripple, human-speed typing and smooth zoom. The production pipeline also captures the video with this file
- **Wait trimming**: load/navigation waits and the hidden login part are written to `trim.json` and cut from the video
- **Sync**: the picture is sped up/slowed down 0.8×–1.5× to fit the voice; if it still doesn't fit, the last frame is held or the scene is extended
- **Scene verification**: 3 frames from the recording are shown to the agent (Read), which decides whether they match the script; if not, it re-explores/re-records **at most twice**, then production continues with a warning on screen
- Live demo fields in the brief form; step names per scene type on the production screen

## Acceptance criterion
On a local demo web app (login + task board), a 60 s demo was produced with the **real agent**: 5 scenes (2 animation + 3 live recording), the agent learned the login flow, the 3 live scenes were verified on the first recording, `replay.py` worked, and speed factors 0.80×/1.27×/1.50× were applied. Automated tests run `replay.py` in a separate Python process and verify through the app's event log that it performs **the same flow**.

## Decisions / limits
- Each scene is independent (fresh browser, logged in, home page); the previous scene's state is not relied on. The demo app's server data may persist between scenes → the demo account should be reset regularly
- Because the login is really performed during recording and then cut from the video, apps using `sessionStorage` also work
- `live` (live recording) scenes can be mixed with `animated` opening/closing scenes (the animation skill is enabled in this mode too; added once automatically to existing installs)
- **High cost**: this 60 s run ≈ **2.2 USD** (231k input tokens; mostly screenshots/snapshots during exploration). Action results were shortened afterwards; a lighter model can be selected with `SCENECRAFT_MODEL` (not tried)
- The target was 2 minutes; the run is 60 s (because of cost). The logic does not depend on duration

## Missing / caution
- The verification step was seen only once with the real agent, as "passed"; the mismatch/re-record path was tested with a fake verifier
- Apps without a login page, or with two-step/OTP login, are not supported
- Elements inside iframes/shadow DOM and file upload/download flows were not tried
- Tried on Windows; not tried on Mac
