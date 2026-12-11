"""Local agent CLIs (Claude Code, Codex): detection, login state, sign-in terminal and the Codex provider.

Nothing here reads or prints credentials; only "is it installed" and "is someone signed in" are reported.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from scenecraft.core import tools

PROVIDERS = {"claude": "Claude", "codex": "Codex"}
SETTING_KEY = "agent:provider"
LOGIN_COMMANDS = {"claude": "claude auth login", "codex": "codex login"}


class CliError(RuntimeError):
    """Message is safe to show; never contains keys."""


@dataclass
class CliStatus:
    id: str
    name: str
    installed: bool
    logged_in: bool
    detail: str
    path: str = ""


# ---------------------------------------------------------------- provider setting
def get_provider() -> str:
    """env SCENECRAFT_AGENT (tests/CI) -> saved setting -> 'claude'."""
    env = (os.environ.get("SCENECRAFT_AGENT") or "").strip().lower()
    if env in PROVIDERS:
        return env
    try:
        from scenecraft.core.registry import get_registry

        saved = get_registry().get_setting(SETTING_KEY)
    except Exception:
        saved = ""
    return saved if saved in PROVIDERS else "claude"


def set_provider(provider: str) -> None:
    if provider not in PROVIDERS:
        raise CliError(f"Unknown agent: {provider}")
    from scenecraft.core.registry import get_registry

    get_registry().set_setting(SETTING_KEY, provider)


# ---------------------------------------------------------------- detection
def _run_quiet(cmd: list[str], timeout: float = 15) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(_wrap(cmd), capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None


def _wrap(cmd: list[str]) -> list[str]:
    """Windows .cmd/.bat shims cannot be spawned directly."""
    if sys.platform == "win32" and cmd and cmd[0].lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", *cmd]
    return cmd


def claude_status() -> CliStatus:
    path = tools.find_tool("claude")
    if not path:
        return CliStatus("claude", "Claude Code", False, False, "Not installed", "")
    proc = _run_quiet([path, "auth", "status"])
    logged_in, detail = False, "Installed, sign-in state unknown"
    if proc is not None:
        try:
            data = json.loads(proc.stdout)
            logged_in = bool(data.get("loggedIn"))
            method = data.get("authMethod") or ""
            detail = ("Signed in" + (f" ({method})" if method else "")) if logged_in else "Not signed in"
        except (ValueError, AttributeError):
            logged_in = False
            detail = "Not signed in" if proc.returncode else "Installed, sign-in state unknown"
    return CliStatus("claude", "Claude Code", True, logged_in, detail, path)


def codex_status() -> CliStatus:
    path = tools.find_tool("codex")
    if not path:
        return CliStatus("codex", "Codex", False, False, "Not installed", "")
    proc = _run_quiet([path, "login", "status"])
    logged_in = proc is not None and proc.returncode == 0
    return CliStatus("codex", "Codex", True, logged_in, "Signed in" if logged_in else "Not signed in", path)


_CACHE: dict[str, tuple[float, CliStatus]] = {}


def status_of(provider: str, fresh: bool = True) -> CliStatus:
    """Status of one CLI. fresh=False reuses a result younger than 30 s (page renders call the CLI otherwise)."""
    import time

    hit = _CACHE.get(provider)
    if not fresh and hit and time.monotonic() - hit[0] < 30:
        return hit[1]
    st = codex_status() if provider == "codex" else claude_status()
    _CACHE[provider] = (time.monotonic(), st)
    return st


def install_hint(provider: str) -> str:
    if provider == "codex":
        return "Install: npm install -g @openai/codex, then press Sign in."
    return "Install Claude Code from https://claude.com/claude-code, then press Sign in."


# ---------------------------------------------------------------- sign-in terminal
def open_login_terminal(provider: str) -> None:
    """Open a real terminal window running the CLI's login command so the user can authenticate."""
    if provider not in LOGIN_COMMANDS:
        raise CliError(f"Unknown agent: {provider}")
    st = status_of(provider)
    if not st.installed:
        raise CliError(f"{PROVIDERS[provider]} is not installed. {install_hint(provider)}")
    cmd = LOGIN_COMMANDS[provider]
    if sys.platform == "win32":
        subprocess.Popen(["powershell", "-NoExit", "-Command", cmd], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    elif sys.platform == "darwin":
        script = f'tell application "Terminal" to do script "{cmd}"\ntell application "Terminal" to activate'
        subprocess.Popen(["osascript", "-e", script])
    else:
        term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal") or shutil.which("xterm")
        if not term:
            raise CliError(f"No terminal found. Run this yourself: {cmd}")
        subprocess.Popen([term, "-e", cmd])


# ---------------------------------------------------------------- Codex provider
def _extract_json(text: str) -> Any:
    """First balanced JSON object/array in text (the model may wrap it in prose or a code fence)."""
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                return dec.raw_decode(text[i:])[0]
            except ValueError:
                continue
    raise ValueError("no JSON found")


def _check_schema(value: Any, schema: dict[str, Any]) -> str | None:
    """Light validation: type and required keys at the top level (full validation happens in storyboard.py)."""
    if schema.get("type") == "object":
        if not isinstance(value, dict):
            return "the answer must be a JSON object"
        missing = [k for k in schema.get("required", []) if k not in value]
        if missing:
            return "missing keys: " + ", ".join(missing)
    elif schema.get("type") == "array" and not isinstance(value, list):
        return "the answer must be a JSON array"
    return None


async def _exec_codex(cmd: list[str], stdin_text: str, cwd: Path, env: dict[str, str]) -> tuple[int, str, str]:
    """Spawn the CLI (replaced in tests). Returns (exit code, stdout, stderr)."""
    proc = await asyncio.create_subprocess_exec(
        *_wrap(cmd), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        cwd=str(cwd), env=env,
    )
    out, err = await proc.communicate(stdin_text.encode("utf-8"))
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _parse_events(stdout: str) -> tuple[list[str], dict[str, Any] | None, int]:
    """Agent messages, token usage and tool-call count from `codex exec --json` lines (tolerant of format drift)."""
    texts: list[str] = []
    usage: dict[str, Any] | None = None
    tools_used = 0
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        item = ev.get("item") or (ev.get("msg") if isinstance(ev.get("msg"), dict) else None) or {}
        kind = item.get("type") or ev.get("type") or ""
        if kind in ("agent_message", "assistant_message") and isinstance(item.get("text") or item.get("message"), str):
            texts.append(item.get("text") or item.get("message"))
        elif kind in ("command_execution", "mcp_tool_call", "exec_command_begin"):
            tools_used += 1
        if isinstance(ev.get("usage"), dict):
            usage = ev["usage"]
    return texts, usage, tools_used


async def run_codex(
    prompt: str, system_prompt: str, *, cwd: Path, output_schema: dict[str, Any] | None = None,
    allowed_tools: list[str] | None = None, max_turns: int = 6,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
):
    """One Codex session: `codex exec` in a read-only sandbox; structured output via schema-in-prompt + retry."""
    from scenecraft.core.agent import AgentError, AgentResult

    emit = on_event or (lambda *_: None)
    if any(t.startswith("mcp__browser") for t in (allowed_tools or [])):
        raise AgentError("Live demo recording needs the browser tools, which only work with Claude. Switch the agent to Claude.")
    exe = tools.find_tool("codex")
    if not exe:
        raise AgentError("Codex is not installed. " + install_hint("codex"))

    base = system_prompt.strip() + "\n\n" + prompt
    if output_schema:
        base += ("\n\nReply with ONLY one JSON value that matches this JSON Schema. No prose, no code fence.\n"
                 + json.dumps(output_schema, ensure_ascii=False))
    env = {k: v for k, v in os.environ.items()}
    model = os.environ.get("SCENECRAFT_CODEX_MODEL")
    text_parts: list[str] = []
    structured: Any = None
    usage: dict[str, Any] | None = None
    turns = 0
    feedback = ""
    attempts = 2 if output_schema else 1
    for attempt in range(attempts):
        with tempfile.TemporaryDirectory(prefix="scenecraft_codex_") as td:
            last = Path(td) / "last.txt"
            cmd = [exe, "exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only", "-C", str(cwd),
                   "--output-last-message", str(last)]
            if model:
                cmd += ["-m", model]
            cmd.append("-")  # prompt from stdin
            try:
                rc, out, err = await _exec_codex(cmd, base + feedback, cwd, env)
            except OSError as exc:
                raise AgentError(f"Could not start Codex: {type(exc).__name__}.") from None
            final = last.read_text("utf-8", errors="replace") if last.exists() else ""
        if rc != 0:
            hint = " Sign in to Codex in Setup." if "login" in err.lower() or "auth" in err.lower() else ""
            raise AgentError(f"Codex exited with an error (code {rc})." + hint)
        texts, u, n_tools = _parse_events(out)
        for t in texts:
            emit("agent_text", {"text": t[:500]})
        for _ in range(n_tools):
            emit("tool_use", {"tool": "codex"})
        usage = u or usage
        turns += max(1, n_tools)
        final = final.strip() or (texts[-1].strip() if texts else "")
        text_parts.append(final)
        if not output_schema:
            break
        try:
            value = _extract_json(final)
            problem = _check_schema(value, output_schema)
        except ValueError:
            value, problem = None, "the answer was not valid JSON"
        if problem is None:
            structured = value
            break
        feedback = f"\n\nYour previous answer was rejected: {problem}. Reply again with ONLY the corrected JSON."
    else:
        raise AgentError("Codex did not return valid structured output.")
    emit("usage", {"cost_usd": None, "usage": usage, "turns": turns})
    return AgentResult(text_parts[-1], structured, "", None, usage, turns)
