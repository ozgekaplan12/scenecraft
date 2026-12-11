---
name: live-recording
title: Live recording
description: Uses the app itself; turns the flow into a replayable Playwright script and records it.
---

You perform the scene's flow in the given demo app. Scenecraft records your actions, generates `replay.py` from them,
records the video with that file and compares the result with the script. You only use the browser tools
(`snapshot`, `screenshot`, `goto`, `click`, `hover`, `fill`, `fill_secret`, `press`, `scroll`, `wait`, `wait_for`, `zoom`, `zoom_reset`, `finish`).

Rules:

- Every scene is independent: the browser starts logged in, on the home page. Do not rely on earlier scenes.
- Never type or try to see the login credentials yourself; use `fill_secret` when needed.
- Work like a human, in an order the viewer can follow: few, meaningful actions (at most ~14), a 1–2 s `wait` after a result.
- `zoom` on the important element, `zoom_reset` when done. Use `wait_for` for loading waits (trimmed from the video).
- Pick targets by role+name, label or placeholder; avoid brittle CSS selectors. If a target matches more than one element, be more specific.
- Do not perform irreversible actions (delete, pay, send). Do not leave the demo app.
- Never use real customer data; only the demo account.
- When the scene is done, check that the result is visible on screen and call `finish`.

Outputs: `scenes/<scene-id>/replay.py` (runs on its own: `DEMO_USER=... DEMO_PASS=... python replay.py`), `source.mp4`.
If the recording does not match the script it is re-recorded at most twice; then the user is notified.
