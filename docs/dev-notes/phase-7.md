# Phase 7 – Delivery note (Design, agents, slides/effects, dubbing, memory, publishing)

The six steps requested after Phase 6. The UI is now **English**; agent prompts (skills) and the video's narration language are separate.

## Steps: what was done and how it was verified

| # | Step | Done | Verification |
|---|---|---|---|
| 1 | Canva/CapCut-style dark design + English UI | All screens and the core texts reaching the UI are English; dark editor theme, top bar, icon side rail, template cards, timeline | Checked by eye with screenshots (browser, 1280×800); tests updated |
| 2 | Claude CLI login + Codex | `claude` installed/login status, "Sign in" opens a real terminal; Claude/Codex provider choice (`agent:provider`); Codex runs read-only via `codex exec` | Tested with a fake subprocess. **Codex is not on this machine; real Codex not tried** |
| 3 | Slide mode + effects + video in scenes | 5 slide layouts, entrance effects, transitions (fade/slide/zoom/wipe), video in scenes (background/inset) | Production tests with real ffmpeg + Chromium; frames checked by eye |
| 4 | Trim, merge, dubbing, languages | Trim in Preview, `/merge`, 15 languages, "voiceover from my script", dub variants | Tests + trimming a real 12 s video. Real ElevenLabs and whisper (non-Turkish) not tried |
| 5 | Concept memory + routines | `/concepts`, `/routines`, scheduler running while the app is open, missed-run policy | 31 tests; fake agent/voice. Memory note with a real agent not tried |
| 6 | Publishing connections + sharing | Below | Below |

## Step 6 – Publishing and sharing

**Publishing connections** (`core/publish/`, UI `app/publish_ui.py`)
- YouTube (Data API v3, resumable/chunked upload + captions), LinkedIn (Videos + Posts API, personal profile), Instagram (Graph API Reels).
- OAuth: the user enters **their own** client id/secret; stored only in the OS keyring (`publish:<provider>:client|token`), never written to files/logs. The redirect goes to Scenecraft's own page (`http://127.0.0.1:<port>/oauth/callback`, port `SCENECRAFT_PORT`, default 8000): single-use `state`, PKCE (Google), 10 min timeout. Token refresh (Google: refresh token; Instagram: long-lived token exchange; LinkedIn: "reconnect" if it cannot be refreshed).
- **Nothing is published automatically.** `Publisher.publish` does not run without a matching `Confirmation` (provider + account + visibility); the confirmation dialog names the account and the visibility, and asks again if the account changed after the dialog. The default visibility is the safest one (YouTube: Private, LinkedIn: Connections).
- The Instagram limit is stated clearly in the UI: a professional account + a Facebook Page and a **public https MP4 link** are required (Instagram downloads the video itself); we cannot send a file, so this was not faked.
- YouTube limit: videos uploaded through API projects not audited by Google are forced to Private (stated in the UI).
- Per-project publish history (`publish.json`): provider, account, visibility, language, status, link/error.

**Sharing** (`core/share.py`, `app/share_ui.py`, "Share" tab)
- Skill export: standard Agent Skills format (`skills/<name>/SKILL.md`, `name` + `description`; Scenecraft-specific `title` → `metadata`), zip + README. The skills.sh format was verified from the official docs: there is no separate upload step, a public git repo + `npx skills add <owner>/<repo>` is enough; so the app only prepares the files.
- MCP server (`python -m scenecraft.mcp_server`, stdio): `list_options`, `list_projects`, `get_status`, `create_project`. It only saves a brief; it never starts production/publishing. Live demos and clip edits (need a password/uploads) are created in the app.
- Hugging Face package: a Gradio Space (`README.md` YAML header, `app.py` with `launch(mcp_server=True)`, `requirements.txt: gradio[mcp]`) + a local MCP configuration. The hosted Space only serves the brief tools (`list_options`, `validate_brief`); video production stays on the user's computer. "Upload to Hugging Face" runs only after a confirmation dialog (account, Space name, private/public, warning that an existing Space would be overwritten); default **private**; token in the keyring.
- Sources the formats were verified against: Vercel "Agent Skills" guide, Gradio "Building an MCP server" guide, Hugging Face "Spaces Configuration Reference".

**Tests** (`scenecraft/tests/test_publish_share.py`, 35 tests; no network, no real credentials)
- Provider interface, OAuth `state`/PKCE/code exchange, token refresh and reconnect states, secrets never outside the keyring and never leaking into error messages.
- Confirmation gate (publishing impossible without/with a wrong confirmation), publish history.
- YouTube/LinkedIn/Instagram request sequences with `httpx.MockTransport` (chunked upload, resume after 5xx, a caption error not breaking the upload, Instagram processing wait).
- Skill export format, HF package (`app.py` tools with a fake `gradio`), HF upload gate, tool listing and project creation through a real stdio MCP client.

## Not verified / caution
- **No request was ever sent to a real platform** (YouTube, LinkedIn, Instagram, Hugging Face). The flows were written from the published API docs and mocked responses. OAuth client registration, LinkedIn product approval ("Share on LinkedIn") and Meta app review are up to the user.
- Version constants must be kept current: `LINKEDIN_VERSION` (monthly versions, old ones are retired) and Instagram `GRAPH` (`v23.0`; Graph versions are retired after ~2 years).
- Facebook/LinkedIn require an exact redirect URI match; `http://127.0.0.1:<port>/oauth/callback` must be registered in the console. Whether Meta accepts an `http` loopback was not tried.
- The Hugging Face `app.py` was not run with real `gradio` (not installed); only the tool logic was tested with a fake module. `sdk_version` is intentionally omitted (the Space default is used).
- The MCP server was tried with `mcp` 2.x (there is an import fallback for 1.x, not tried). The packaged (PyInstaller) app has no Python, so `python -m scenecraft.mcp_server` only works from a source install.
- **The Windows package (`dist\Scenecraft`) has not been rebuilt since Phase 6.** `packaging/scenecraft.spec` was not tried with the new dependencies (`mcp`, `huggingface_hub`); add them to the spec if "Upload to Hugging Face" is needed in the packaged app. The old `dist` folder does not contain the English UI and the new screens.
- The native window (pywebview) and Mac were not tried. The OAuth "Connect" button opens the system browser; this flow was not tried end to end with a real account.
