# Phase 2 – Delivery note

## Done
- **New video form** (`app/create_page.py`): 3 modes, duration (30 s–5 min), voice, product name, URL, what to cover, target audience, accessibility, file upload. Mode-specific required fields (live demo → URL, editing → clip)
- **Project folder** (`core/projects.py`): `brief.json`, `storyboard.json` (atomic writes), `log.jsonl`, `uploads/`. Data in `~/.scenecraft/projects/<id>/`
- **Agent layer** (`core/agent.py`): Claude Agent SDK 0.2.189, structured output (JSON schema). The system instruction comes from Phase 1's `prompt.py`; only connected, user-added MCP servers are passed. Usage (cost/tokens) is written to `log.jsonl`
- **Script generation** (`core/pipeline/scenario.py`): validation + one retry with the error reason; rewriting a single scene (other scenes untouched, the scene version increases)
- **Storyboard model** (`core/pipeline/storyboard.py`): validation (mode–type compatibility, total duration ±30%), editing, approval, and the **approval gate** `require_approved`
- **Script approval screen** (`app/script.py`): edit narration/screen/duration, approve a scene, approve all, rewrite, voiceover term flags. Editing resets approval. "Go to production" is disabled until approved; warns about unconnected connections
- **Claude access card** (Environment check screen): optional API key (keyring); otherwise the Claude login on this computer
- 52 pytest tests pass (with a fake runner)

## Acceptance criterion
With a sample brief (animation, 30 s, "Sample Notebook"), a real agent call produced a valid 5-scene storyboard (~0.05 USD). It can be edited and approved.

## Decisions
- Claude access remains an open question; interim solution: the keyring key if present, otherwise the local Claude login
- The script agent gets no tools (`tools=[]`); it only produces text
- `setting_sources=[]`: the developer's own Claude Code settings/skills do not leak in
- The contents of uploaded brief files are not yet read by the agent; only their names are passed (Phase 5)
- New dependency: `claude-agent-sdk`

## Missing / caution
- UI interactions (form, editing, approval, rewrite) were not tried by hand in a browser; pages load without errors and the logic is covered by tests
- Rewriting was tested with the fake runner only (not with the real agent)
- Voice choice is "female/male" for now; real ElevenLabs voice ids in Phase 3
- "Go to production" only shows an info message until Phase 3
- Some brief fields (voice, accessibility) do not affect the storyboard yet; used in later phases
