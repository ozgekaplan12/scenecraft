"""Agent providers: CLI status, provider selection, and the Codex runner (fake subprocess, no real calls)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from scenecraft.core import agent, agent_cli, tools


def _events(*texts: str) -> str:
    lines = [json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": t}}) for t in texts]
    lines.append(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}}))
    return "\n".join(lines)


@pytest.fixture
def codex(monkeypatch, tmp_path):
    """Pretend codex is installed; each call pops the next scripted final message."""
    monkeypatch.setenv("SCENECRAFT_AGENT", "codex")
    monkeypatch.setattr(tools, "find_tool", lambda name: "codex" if name == "codex" else None)
    calls: list[dict] = []
    replies: list[tuple[int, str]] = []

    async def fake_exec(cmd, stdin_text, cwd, env):
        rc, final = replies.pop(0)
        out_file = Path(cmd[cmd.index("--output-last-message") + 1])
        out_file.write_text(final, "utf-8")
        calls.append({"cmd": cmd, "stdin": stdin_text, "cwd": cwd})
        return rc, _events(final), ""

    monkeypatch.setattr(agent_cli, "_exec_codex", fake_exec)
    return calls, replies


def run(coro):
    return asyncio.run(coro)


def test_provider_defaults_to_claude(monkeypatch):
    monkeypatch.delenv("SCENECRAFT_AGENT", raising=False)
    monkeypatch.setattr("scenecraft.core.registry.get_registry", lambda: type("R", (), {"get_setting": lambda self, k: ""})())
    assert agent_cli.get_provider() == "claude"


def test_provider_env_override_and_unknown_ignored(monkeypatch):
    monkeypatch.setenv("SCENECRAFT_AGENT", "codex")
    assert agent_cli.get_provider() == "codex"
    monkeypatch.setenv("SCENECRAFT_AGENT", "nonsense")
    monkeypatch.setattr("scenecraft.core.registry.get_registry", lambda: type("R", (), {"get_setting": lambda self, k: "codex"})())
    assert agent_cli.get_provider() == "codex"  # falls through to the saved setting


def test_set_provider_rejects_unknown():
    with pytest.raises(agent_cli.CliError):
        agent_cli.set_provider("gpt")


def test_codex_not_installed_status(monkeypatch):
    monkeypatch.setattr(tools, "find_tool", lambda name: None)
    st = agent_cli.codex_status()
    assert not st.installed and not st.logged_in
    assert "npm install" in agent_cli.install_hint("codex")


def test_claude_status_parses_login_json_without_email(monkeypatch):
    monkeypatch.setattr(tools, "find_tool", lambda name: "claude")
    payload = {"loggedIn": True, "authMethod": "claude.ai", "email": "someone@example.com"}

    class P:
        stdout = json.dumps(payload)
        returncode = 0

    monkeypatch.setattr(agent_cli, "_run_quiet", lambda cmd, timeout=15: P())
    st = agent_cli.claude_status()
    assert st.installed and st.logged_in
    assert "example.com" not in st.detail and "claude.ai" in st.detail


def test_claude_status_logged_out(monkeypatch):
    monkeypatch.setattr(tools, "find_tool", lambda name: "claude")

    class P:
        stdout = json.dumps({"loggedIn": False})
        returncode = 1

    monkeypatch.setattr(agent_cli, "_run_quiet", lambda cmd, timeout=15: P())
    st = agent_cli.claude_status()
    assert st.installed and not st.logged_in and st.detail == "Not signed in"


def test_login_terminal_requires_install(monkeypatch):
    monkeypatch.setattr(tools, "find_tool", lambda name: None)
    with pytest.raises(agent_cli.CliError, match="not installed"):
        agent_cli.open_login_terminal("codex")


def test_run_session_dispatches_to_codex_plain_text(codex, tmp_path):
    calls, replies = codex
    replies.append((0, "hello there"))
    res = run(agent.run_session("say hi", "SYSTEM", cwd=tmp_path))
    assert res.text == "hello there" and res.structured is None
    cmd = calls[0]["cmd"]
    assert cmd[:2] == ["codex", "exec"] and "read-only" in cmd and cmd[-1] == "-"
    assert "SYSTEM" in calls[0]["stdin"] and "say hi" in calls[0]["stdin"]
    assert calls[0]["cwd"] == tmp_path


def test_codex_structured_output_and_usage_event(codex, tmp_path):
    calls, replies = codex
    replies.append((0, 'Sure:\n```json\n{"scenes": [1, 2]}\n```'))
    events: list[tuple[str, dict]] = []
    schema = {"type": "object", "required": ["scenes"]}
    res = run(agent.run_session("plan", "S", cwd=tmp_path, output_schema=schema, on_event=lambda e, f: events.append((e, f))))
    assert res.structured == {"scenes": [1, 2]}
    assert "JSON Schema" in calls[0]["stdin"]
    assert events[-1][0] == "usage" and events[-1][1]["usage"]["input_tokens"] == 10


def test_codex_retries_once_on_invalid_json(codex, tmp_path):
    calls, replies = codex
    replies += [(0, "not json at all"), (0, '{"scenes": []}')]
    res = run(agent.run_session("plan", "S", cwd=tmp_path, output_schema={"type": "object", "required": ["scenes"]}))
    assert res.structured == {"scenes": []}
    assert len(calls) == 2 and "rejected" in calls[1]["stdin"]


def test_codex_gives_up_after_two_bad_answers(codex, tmp_path):
    _, replies = codex
    replies += [(0, "{}"), (0, "{}")]
    with pytest.raises(agent.AgentError, match="structured output"):
        run(agent.run_session("plan", "S", cwd=tmp_path, output_schema={"type": "object", "required": ["scenes"]}))


def test_codex_nonzero_exit_is_a_safe_error(codex, tmp_path):
    _, replies = codex
    replies.append((1, ""))
    with pytest.raises(agent.AgentError, match="code 1"):
        run(agent.run_session("x", "S", cwd=tmp_path))


def test_codex_refuses_browser_tools_without_crashing(codex, tmp_path):
    with pytest.raises(agent.AgentError, match="only work with Claude"):
        run(agent.run_session("x", "S", cwd=tmp_path, allowed_tools=["mcp__browser__goto"]))


def test_preflight_blocks_live_demo_on_codex(codex, tmp_path, monkeypatch):
    from scenecraft.core.pipeline import production

    monkeypatch.setattr(agent_cli, "codex_status", lambda: agent_cli.CliStatus("codex", "Codex", True, True, "Signed in"))
    problems = production.preflight(type("R", (), {})(), "live_demo", None)
    assert any("only works with Claude" in p for p in problems)
