"""Agent sessions. Everything the pipeline asks of the agent goes through run_session(),
which dispatches to the selected provider (Claude Agent SDK by default, or the Codex CLI)."""
from __future__ import annotations

import os
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scenecraft.core import secrets
from scenecraft.core.registry import BUILTIN_CONNECTIONS, Connection, Registry

CLAUDE_KEY_REF = "claude:api_key"
_BUILTIN_IDS = {c[0] for c in BUILTIN_CONNECTIONS}


class AgentError(RuntimeError):
    """The agent session failed (message is safe to show; never contains keys)."""


@dataclass
class AgentResult:
    text: str
    structured: Any
    session_id: str
    cost_usd: float | None
    usage: dict[str, Any] | None
    turns: int


def claude_env() -> dict[str, str]:
    """Environment for the SDK. A key saved in the keyring wins; otherwise the local Claude login is used."""
    try:
        key = secrets.get_secret(CLAUDE_KEY_REF)
    except secrets.SecretError:
        key = None
    return {"ANTHROPIC_API_KEY": key} if key else {}


def mcp_servers_for(connections: list[Connection]) -> dict[str, dict[str, Any]]:
    """Connected user-added MCP connections only (built-in local tools are not MCP servers)."""
    out: dict[str, dict[str, Any]] = {}
    for c in connections:
        if c.id in _BUILTIN_IDS or c.status == "disconnected":
            continue
        if c.kind == "stdio":
            parts = shlex.split(c.target, posix=os.name != "nt")
            out[c.id] = {"type": "stdio", "command": parts[0], "args": parts[1:]}
        elif c.kind == "http":
            out[c.id] = {"type": "http", "url": c.target}
    return out


Runner = Callable[..., Any]  # async (prompt, system_prompt, ...) -> AgentResult


async def run_session(
    prompt: str,
    system_prompt: str,
    *,
    cwd: Path,
    output_schema: dict[str, Any] | None = None,
    mcp_servers: dict[str, Any] | None = None,
    allowed_tools: list[str] | None = None,
    builtin_tools: list[str] | None = None,
    add_dirs: list[str] | None = None,
    max_turns: int = 6,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> AgentResult:
    """Run one agent session with the selected provider ('agent:provider' setting: claude | codex)."""
    from scenecraft.core import agent_cli

    if agent_cli.get_provider() == "codex":
        return await agent_cli.run_codex(prompt, system_prompt, cwd=cwd, output_schema=output_schema,
                                         allowed_tools=allowed_tools, max_turns=max_turns, on_event=on_event)
    return await _run_claude(prompt, system_prompt, cwd=cwd, output_schema=output_schema, mcp_servers=mcp_servers,
                             allowed_tools=allowed_tools, builtin_tools=builtin_tools, add_dirs=add_dirs,
                             max_turns=max_turns, on_event=on_event)


async def _run_claude(
    prompt: str,
    system_prompt: str,
    *,
    cwd: Path,
    output_schema: dict[str, Any] | None = None,
    mcp_servers: dict[str, Any] | None = None,
    allowed_tools: list[str] | None = None,
    builtin_tools: list[str] | None = None,
    add_dirs: list[str] | None = None,
    max_turns: int = 6,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> AgentResult:
    """Claude Agent SDK session; reports progress through on_event(event, fields)."""
    from claude_agent_sdk import (  # imported lazily so the UI starts without the SDK being usable
        AssistantMessage, ClaudeAgentOptions, ClaudeSDKError, ResultMessage, TextBlock, ToolUseBlock, query,
    )

    emit = on_event or (lambda *_: None)
    options = ClaudeAgentOptions(
        system_prompt=system_prompt,
        cwd=str(cwd),
        tools=list(builtin_tools or []),  # built-in Claude Code tools offered (e.g. Read, Glob, Grep)
        allowed_tools=list(allowed_tools or []) + list(builtin_tools or []),  # auto-approved, nothing else can run
        add_dirs=list(add_dirs or []),
        mcp_servers=mcp_servers or {},
        max_turns=max_turns,
        env=claude_env(),
        model=os.environ.get("SCENECRAFT_MODEL") or None,  # unset = the SDK/CLI default model
        output_format={"type": "json_schema", "schema": output_schema} if output_schema else None,
        setting_sources=[],  # do not inherit the developer's own Claude Code settings/skills
    )
    text_parts: list[str] = []
    result: ResultMessage | None = None
    try:
        async for msg in query(prompt=prompt, options=options):
            if isinstance(msg, AssistantMessage):
                for block in msg.content:
                    if isinstance(block, TextBlock) and block.text.strip():
                        text_parts.append(block.text)
                        emit("agent_text", {"text": block.text[:500]})
                    elif isinstance(block, ToolUseBlock):
                        emit("tool_use", {"tool": block.name})
            elif isinstance(msg, ResultMessage):
                result = msg
    except ClaudeSDKError as exc:
        raise AgentError(f"Could not start the agent session: {type(exc).__name__}. Check your Claude access.") from None
    if result is None:
        raise AgentError("The agent returned no result.")
    if result.is_error:
        raise AgentError("The agent returned an error" + (f" (HTTP {result.api_error_status})" if result.api_error_status else "") + ".")
    emit("usage", {"cost_usd": result.total_cost_usd, "usage": result.usage, "turns": result.num_turns})
    return AgentResult("\n".join(text_parts) or (result.result or ""), result.structured_output,
                       result.session_id, result.total_cost_usd, result.usage, result.num_turns)


def session_for(reg: Registry, mode: str, concept_id: str = "") -> tuple[str, dict[str, dict[str, Any]]]:
    """(system prompt, mcp servers) for a mode, from the registry (disabled skills/disconnected connections excluded).
    A concept id adds that concept's notes and memory to the prompt."""
    from scenecraft.core.prompt import build_instruction
    return build_instruction(reg, mode, concept_id), mcp_servers_for(reg.active_connections(mode))
