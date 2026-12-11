# Phase 1 – Delivery note

## Done
- **SQLite registry** (`core/registry.py`): skills, connections, mode mapping, skill↔connection, global/mode instructions. Data in `~/.scenecraft/scenecraft.db` (override with `SCENECRAFT_HOME`)
- **8 built-in skills** (`scenecraft/skills/*/SKILL.md`) with default mode mapping and connections. The router is locked
- **Adding skills** (`core/skill_files.py`): from a folder or a git URL; SKILL.md, `name` and `description` are validated, and the reason is shown when invalid
- **Connections**: add/delete, "test connection", result written to the status field. Built-in: ffmpeg, Playwright, faster-whisper, ElevenLabs
- **Keys** (`core/secrets.py`): OS keyring only; masked in the UI, the input field is cleared after saving
- **`core/prompt.py`**: global → mode → enabled skills (SKILL.md + extra instruction) → connected connections. Disabled skills and unconnected connections are never passed on
- **Screen** (`app/skills.py`): Skills / MCP connections / Instructions tabs, combined instruction preview, missing-connection warning
- 31 pytest tests pass (with a fake keyring; the real keyring is never touched)

## Acceptance criteria
- A disabled skill is absent from the combined instruction → `test_prompt.py::test_disabled_skill_not_in_instruction`
- The key is not in the SQLite file, the logs or the instruction → `test_secrets.py::test_key_only_in_keyring`

## Decisions
- The extra instruction is stored separately in the DB, never written into SKILL.md (tested)
- An added skill folder is copied under `~/.scenecraft/skills/` (same for git)
- If a connection needs a key, the key must also be stored for it to count as "connected"
- The HTTP test only checks that the server is reachable (it does not validate the ElevenLabs key against the real API; added in Phase 3 from the ElevenLabs docs)
- New dependency: `keyring`

## Missing / caution
- UI interactions (key, dialog, switch) were not tried by hand in a browser; pages load without errors (HTTP 200) and the logic is covered by tests
- Adding a skill from git was not tried against a real remote; only URL validation is tested
- The stdio MCP test only checks that the command exists; it does no MCP handshake (Phase 2, with the Agent SDK)
- Passing skills/MCP to the Agent SDK (`core/agent.py`) comes in Phase 2
- Tried with Windows Credential Manager; Mac Keychain not tried
