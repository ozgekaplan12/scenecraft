"""An exploring browser session the agent drives through tools. Successful actions are recorded
so they can be turned into a replayable script."""
from __future__ import annotations

import asyncio
from urllib.parse import urljoin, urlparse

from scenecraft.core.pipeline.live import runtime

ACTION_TIMEOUT = 20.0
EXPLORE_PACE = 0.12  # exploring runs much faster than the recorded replay


class SessionError(RuntimeError):
    """An action failed; the message is returned to the agent so it can adjust."""


def _origin(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


class BrowserSession:
    def __init__(self, base_url: str, login_actions: list[dict] | None = None, creds: dict | None = None,
                 headless: bool = True):
        self.base_url = base_url
        self.login_actions = login_actions or []
        self.creds = creds
        self.headless = headless
        self.actions: list[dict] = []
        self._pw = self._browser = self._context = self.page = None
        self.ctx: dict = {}

    async def start(self) -> None:
        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        try:
            self._browser = await self._pw.chromium.launch(headless=self.headless)
        except Exception:
            await self._pw.stop()
            raise SessionError("Could not start Chromium. Install the browsers from the Setup screen.") from None
        self._context = await self._browser.new_context(viewport=runtime.VIEWPORT, locale="tr-TR")
        await self._context.add_init_script(runtime.CURSOR_JS)
        self.page = await self._context.new_page()
        origin = _origin(self.base_url)

        async def guard(route):  # the agent may not navigate the browser away from the demo app
            req = route.request
            if req.is_navigation_request() and req.frame == self.page.main_frame and \
                    not req.url.startswith(("about:", "data:", "blob:")) and _origin(req.url) != origin:
                await route.abort()
            else:
                await route.continue_()

        await self._context.route("**/*", guard)
        self.ctx = runtime.new_ctx(self.base_url, pace=EXPLORE_PACE, creds=self.creds)
        try:
            await self.page.goto(self.base_url, wait_until="load", timeout=30000)
        except Exception as exc:
            await self.close()
            raise SessionError(f"Could not reach the app ({self.base_url}): {type(exc).__name__}") from None
        for a in self.login_actions:  # hidden prelude: the agent starts out logged in
            await runtime.do_action(self.page, a, self.ctx)

    async def close(self) -> None:
        for obj in (self._context, self._browser):
            try:
                if obj:
                    await obj.close()
            except Exception:
                pass
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
        self._pw = self._browser = self._context = self.page = None

    # -- observation
    async def snapshot(self, limit: int = 5000) -> str:
        title = await self.page.title()
        try:
            tree = await self.page.locator("body").aria_snapshot()
        except Exception:
            tree = (await self.page.inner_text("body"))[:limit]
        if len(tree) > limit:
            tree = tree[:limit] + "\n... (truncated)"
        return f"URL: {self.page.url}\nTitle: {title}\n\n{tree}"

    async def screenshot(self) -> bytes:
        return await self.page.screenshot(type="jpeg", quality=60)

    # -- actions
    def _check(self, a: dict) -> dict:
        op = a.get("op")
        if op not in runtime.OPS:
            raise SessionError(f"Unknown action: {op}")
        if op == "goto":
            url = urljoin(self.base_url, a.get("url", ""))
            if _origin(url) != _origin(self.base_url):
                raise SessionError("Only the demo app's own URLs can be visited.")
            a = {**a, "url": url}
        if "target" in a:
            t = a["target"]
            if not isinstance(t, dict) or t.get("by") not in runtime.TARGET_BY or not t.get("value"):
                raise SessionError("Invalid target: {by, value} required (by: " + "/".join(runtime.TARGET_BY) + ").")
        if op in ("fill",) and not isinstance(a.get("text"), str):
            raise SessionError("fill needs 'text'.")
        if op == "fill_secret" and a.get("which") not in ("username", "password"):
            raise SessionError("fill_secret needs which = username | password.")
        if op == "press" and not a.get("key"):
            raise SessionError("press needs 'key'.")
        return a

    async def act(self, a: dict) -> str:
        a = self._check(a)
        if "target" in a and a["op"] != "wait_for":
            n = await self._count(a["target"])
            if n == 0:
                raise SessionError("Target not found. Check the elements on the page with snapshot.")
            if n > 1:
                raise SessionError(f"The target matched {n} elements; use 'name' or a more specific criterion.")
        try:
            await asyncio.wait_for(runtime.do_action(self.page, a, self.ctx), ACTION_TIMEOUT)
        except asyncio.TimeoutError:
            raise SessionError("The action timed out.") from None
        except SessionError:
            raise
        except Exception as exc:
            raise SessionError(f"The action failed: {str(exc).splitlines()[0][:200]}") from None
        self.actions.append(a)
        return f"OK. URL: {self.page.url}"

    async def _count(self, t: dict) -> int:
        by, v, p = t["by"], t["value"], self.page
        loc = {"role": lambda: p.get_by_role(v, name=t.get("name") or None), "text": lambda: p.get_by_text(v),
               "label": lambda: p.get_by_label(v), "placeholder": lambda: p.get_by_placeholder(v),
               "testid": lambda: p.get_by_test_id(v), "css": lambda: p.locator(v)}[by]()
        return await loc.count()
