"""MCP tools (in-process) that let the agent drive a BrowserSession."""
from __future__ import annotations

import base64
from typing import Any

from claude_agent_sdk import create_sdk_mcp_server, tool

from scenecraft.core.pipeline.live import runtime
from scenecraft.core.pipeline.live.session import BrowserSession, SessionError

SERVER_NAME = "browser"
TOOL_NAMES = [f"mcp__{SERVER_NAME}__{n}" for n in (
    "snapshot", "screenshot", "goto", "click", "hover", "fill", "fill_secret", "press", "scroll", "wait",
    "wait_for", "zoom", "zoom_reset", "finish")]

_TARGET = {
    "type": "object",
    "description": "Element selector. by=role: value is the role name (button, link, textbox...), name the accessible name. "
                   "by=text/label/placeholder/testid/css: value is the matching text or selector.",
    "properties": {
        "by": {"type": "string", "enum": list(runtime.TARGET_BY)},
        "value": {"type": "string"},
        "name": {"type": "string"},
    },
    "required": ["by", "value"],
}


def _text(msg: str, error: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"content": [{"type": "text", "text": msg}]}
    if error:
        out["is_error"] = True
    return out


class Finished:
    """Set by the `finish` tool."""
    done = False
    summary = ""


def build_server(session: BrowserSession, finished: Finished):
    async def run(action: dict) -> dict[str, Any]:
        try:
            msg = await session.act(action)
        except SessionError as exc:
            return _text(str(exc), error=True)
        return _text(msg + "\n\n" + await session.snapshot(limit=1200))

    @tool("snapshot", "Returns the page's accessibility tree (elements, roles, names) and the URL.", {"type": "object", "properties": {}})
    async def snapshot(args):
        return _text(await session.snapshot())

    @tool("screenshot", "Returns a screenshot of the current screen.", {"type": "object", "properties": {}})
    async def screenshot(args):
        data = base64.b64encode(await session.screenshot()).decode()
        return {"content": [{"type": "image", "data": data, "mimeType": "image/jpeg"}]}

    @tool("goto", "Goes to a URL of the demo app (relative path or full same-origin URL).",
          {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]})
    async def goto(args):
        return await run({"op": "goto", "url": args["url"]})

    @tool("click", "Clicks an element (the cursor moves visibly).",
          {"type": "object", "properties": {"target": _TARGET}, "required": ["target"]})
    async def click(args):
        return await run({"op": "click", "target": args["target"]})

    @tool("hover", "Moves the cursor over an element.",
          {"type": "object", "properties": {"target": _TARGET}, "required": ["target"]})
    async def hover(args):
        return await run({"op": "hover", "target": args["target"]})

    @tool("fill", "Clicks a field and types at human speed (replaces the current content). Use fill_secret for passwords.",
          {"type": "object", "properties": {"target": _TARGET, "text": {"type": "string"}}, "required": ["target", "text"]})
    async def fill(args):
        return await run({"op": "fill", "target": args["target"], "text": args["text"]})

    @tool("fill_secret", "Types the demo account's user name or password into the field. You never see the value.",
          {"type": "object", "properties": {"target": _TARGET, "which": {"type": "string", "enum": ["username", "password"]}},
           "required": ["target", "which"]})
    async def fill_secret(args):
        return await run({"op": "fill_secret", "target": args["target"], "which": args["which"]})

    @tool("press", "Presses a keyboard key (e.g. Enter, Tab, Escape).",
          {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]})
    async def press(args):
        return await run({"op": "press", "key": args["key"]})

    @tool("scroll", "Scrolls the page smoothly (positive dy is down).",
          {"type": "object", "properties": {"dy": {"type": "integer"}}, "required": ["dy"]})
    async def scroll(args):
        return await run({"op": "scroll", "dy": args["dy"]})

    @tool("wait", "Waits so the viewer can see the result (seconds, at most 4). Visible in the video.",
          {"type": "object", "properties": {"seconds": {"type": "number"}}, "required": ["seconds"]})
    async def wait(args):
        return await run({"op": "wait", "seconds": min(4.0, max(0.2, float(args["seconds"])))})

    @tool("wait_for", "Waits for an element to appear (a loading wait; trimmed from the video).",
          {"type": "object", "properties": {"target": _TARGET, "timeout": {"type": "number"}}, "required": ["target"]})
    async def wait_for(args):
        return await run({"op": "wait_for", "target": args["target"], "timeout": min(20, float(args.get("timeout", 10)))})

    @tool("zoom", "Smoothly zooms in on an element (scale 1.2–2.5). Use it for important moments.",
          {"type": "object", "properties": {"target": _TARGET, "scale": {"type": "number"}}, "required": ["target"]})
    async def zoom(args):
        return await run({"op": "zoom", "target": args["target"], "scale": args.get("scale", 1.6)})

    @tool("zoom_reset", "Removes the zoom.", {"type": "object", "properties": {}})
    async def zoom_reset(args):
        return await run({"op": "zoom_reset"})

    @tool("finish", "The scene is complete. Write a short summary. Do not perform any action after this.",
          {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]})
    async def finish(args):
        finished.done, finished.summary = True, str(args.get("summary", ""))
        return _text("Saved.")

    return create_sdk_mcp_server(
        SERVER_NAME, tools=[snapshot, screenshot, goto, click, hover, fill, fill_secret, press, scroll, wait,
                            wait_for, zoom, zoom_reset, finish])
