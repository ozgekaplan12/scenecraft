"""Publishing screens: account connections (Skills & connections → Connections) and the Publish card on Preview.

Nothing is ever sent without the confirmation dialog, which names the account and the visibility.
"""
from __future__ import annotations

import webbrowser

from nicegui import ui

from scenecraft.app import theme
from scenecraft.core import languages, secrets
from scenecraft.core.projects import Project
from scenecraft.core.publish import (CALLBACK_PATH, Confirmation, NeedsReconnect, PublishError, PublishRequest,
                                get_flow, get_publisher, read_history, video_files)

PROPS = "outlined dense"
STATUS_BADGE = {"connected": ("Connected", "ok"), "configured": ("Ready to connect", "info"),
                "not_configured": ("Not set up", "muted")}


def _account_text(store, pid: str) -> str:
    tok = store.token(pid)
    return tok.account if tok and tok.account else ""


# ---- accounts (Connections tab) ---------------------------------------------
@ui.refreshable
def _cards(pending: set[str]) -> None:
    pub, flow = get_publisher(), get_flow()
    for pid, provider in pub.providers.items():
        try:
            status = pub.store.status(pid)
        except secrets.SecretError as exc:
            theme.notice(str(exc), "err")
            return
        label, kind = STATUS_BADGE[status]
        with theme.card():
            with ui.row().classes("w-full items-start justify-between no-wrap"):
                with ui.column().classes("gap-1"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(provider.label).classes("s-card-title")
                        theme.badge(label, kind)
                    if status == "connected":
                        ui.label("Publishes to: " + (_account_text(pub.store, pid) or "your account")).classes("s-muted")
                    ui.label(provider.limits).classes("s-hint")
                with ui.row().classes("gap-2 items-center"):
                    if status != "not_configured":
                        if status == "connected":
                            ui.button("Disconnect", icon="link_off", on_click=lambda pid=pid: _disconnect(pid, pending)) \
                                .props("outline color=negative")
                        else:
                            ui.button("Connect", icon="link", on_click=lambda pid=pid: _connect(pid, pending))
            if pid in pending and status != "connected":
                ui.label("Finish signing in in the browser window that opened, then come back here.").classes("s-hint")
            with ui.expansion("Setup: your own client id and secret", icon="vpn_key").classes("w-full"):
                ui.label(provider.setup_hint).classes("s-muted")
                ui.label("Redirect URI to register (copy exactly):").classes("s-hint mt-2")
                with ui.row().classes("items-center gap-2 w-full no-wrap"):
                    ui.label(flow.redirect).classes("s-mono s-muted grow")
                    ui.button(icon="content_copy", on_click=lambda: (
                        ui.clipboard.write(flow.redirect), ui.notify("Copied", type="positive"))).props("flat dense")
                cid = ui.input("Client id", password=True, password_toggle_button=True,
                               placeholder="Saved" if pub.store.client(pid) else "").props(PROPS).classes("w-full")
                sec = ui.input("Client secret", password=True, password_toggle_button=True,
                               placeholder="Saved" if pub.store.client(pid) else "").props(PROPS).classes("w-full")
                ui.label("Kept only in the operating system keychain, never in files or logs.").classes("s-hint")
                with ui.row():
                    ui.button("Save", on_click=lambda pid=pid, cid=cid, sec=sec: _save_client(pid, cid, sec, pending))
                    if status != "not_configured":
                        ui.button("Remove everything", on_click=lambda pid=pid: _forget(pid, pending)) \
                            .props("flat color=negative")


def _save_client(pid: str, cid: ui.input, sec: ui.input, pending: set[str]) -> None:
    try:
        get_publisher().store.set_client(pid, cid.value or "", sec.value or "")
    except (PublishError, secrets.SecretError) as exc:
        ui.notify(str(exc), type="negative")
        return
    cid.value = sec.value = ""   # never keep the secret in the UI
    ui.notify("Saved to the keychain. You can connect now.", type="positive")
    _cards.refresh()


def _connect(pid: str, pending: set[str]) -> None:
    try:
        url = get_flow().start(get_publisher().providers[pid])
    except (PublishError, secrets.SecretError) as exc:
        ui.notify(str(exc), type="negative")
        return
    pending.add(pid)
    if not webbrowser.open(url):
        ui.notify("Could not open the browser automatically.", type="warning")
    ui.notify("Sign in in the browser window that opened.", type="info")
    _cards.refresh()


def _disconnect(pid: str, pending: set[str]) -> None:
    get_publisher().store.disconnect(pid)
    pending.discard(pid)
    ui.notify("Disconnected. Your client id and secret are still saved.", type="positive")
    _cards.refresh()


def _forget(pid: str, pending: set[str]) -> None:
    get_publisher().store.forget(pid)
    pending.discard(pid)
    ui.notify("Removed the connection and its saved credentials.", type="positive")
    _cards.refresh()


def connections_section() -> None:
    """The 'Publishing accounts' block shown under the Connections tab."""
    theme.section("Publishing accounts")
    ui.label("Connect your own YouTube, LinkedIn or Instagram account to publish finished videos. "
             "You use your own app credentials; nothing is published unless you confirm it.").classes("s-muted")
    pending: set[str] = set()
    seen: dict[str, str] = {}
    pub = get_publisher()

    def tick() -> None:   # a sign-in finished in the browser: show the new status
        try:
            now = {pid: pub.store.status(pid) for pid in pub.providers}
        except secrets.SecretError:
            return
        if seen and now != seen:
            for pid, st in now.items():
                if st == "connected":
                    pending.discard(pid)
            _cards.refresh()
        seen.clear()
        seen.update(now)

    _cards(pending)
    ui.timer(2.0, tick)


# ---- OAuth callback page -----------------------------------------------------
def register() -> None:
    @ui.page(CALLBACK_PATH)
    async def oauth_callback(code: str = "", state: str = "", error: str = ""):
        theme.apply()
        pub = get_publisher()
        message, kind = "", "ok"
        try:
            token = await get_flow().complete(pub.providers, state, code, error)
            message = f"Connected as {token.account or 'your account'}. You can close this tab and go back to Scenecraft."
        except (PublishError, secrets.SecretError) as exc:
            message, kind = str(exc), "err"
        with ui.column().classes("s-page items-center"):
            ui.label("Scenecraft").classes("s-title")
            with theme.card():
                theme.notice(message, kind)


# ---- Publish card (Preview) ---------------------------------------------------
def publish_card(project: Project, product_name: str, original_language: str, dub_languages: list[str]) -> None:
    pub = get_publisher()
    theme.section("Publish")
    with theme.card():
        ui.label("Send this video to your own channel. Nothing is uploaded until you confirm the account and the "
                 "visibility in the next step.").classes("s-muted")
        try:
            connected = [pid for pid in pub.providers if pub.store.status(pid) == "connected"]
        except secrets.SecretError as exc:
            theme.notice(str(exc), "err")
            connected = []
        if not connected:
            theme.notice("No publishing account is connected yet.", "info")
            ui.link("Connect YouTube, LinkedIn or Instagram →", "/skills")
        else:
            _publish_form(project, product_name, original_language, dub_languages, connected)
        _history_block(project)


def _publish_form(project: Project, product_name: str, original_language: str, dub_languages: list[str],
                  connected: list[str]) -> None:
    pub = get_publisher()
    targets: dict[str, dict] = {}
    for pid in connected:
        p = pub.providers[pid]
        with ui.column().classes("w-full gap-1"):
            with ui.row().classes("items-center gap-3 w-full no-wrap"):
                on = ui.checkbox(f"{p.label} · {_account_text(pub.store, pid) or 'connected'}")
                vis = ui.select(p.visibilities, value=p.default_visibility, label="Visibility").props(PROPS).classes("w-72")
            url_in = None
            if p.needs_public_url:
                url_in = ui.input("Public https link to the MP4",
                                  placeholder="https://… (Instagram downloads the video from here)").props(PROPS).classes("w-full")
                ui.label(p.limits).classes("s-hint")
            targets[pid] = {"on": on, "vis": vis, "url": url_in}

    title = ui.input("Title", value=product_name).props(PROPS).classes("w-full")
    desc = ui.textarea("Description").props(PROPS + " autogrow").classes("w-full")
    tags = ui.input("Tags (comma separated)").props(PROPS).classes("w-full")
    lang_opts = {original_language: f"{languages.name(original_language)} (original)"}
    lang_opts.update({c: languages.name(c) for c in dub_languages})
    with ui.row().classes("items-center gap-4"):
        lang = ui.select(lang_opts, value=original_language, label="Language version").props(PROPS).classes("w-64")
        subs = ui.checkbox("Include subtitles (where the platform supports it)", value=True)
    status = ui.label().classes("s-hint")
    results = ui.column().classes("w-full gap-1")
    btn = ui.button("Review and publish…", icon="publish")

    async def start() -> None:
        results.clear()
        chosen = [pid for pid, t in targets.items() if t["on"].value]
        if not chosen:
            ui.notify("Choose at least one account.", type="warning")
            return
        if not (title.value or "").strip():
            ui.notify("The title cannot be empty.", type="warning")
            return
        try:
            video, srt = video_files(project, lang.value)
        except PublishError as exc:
            ui.notify(str(exc), type="negative")
            return
        reqs: dict[str, PublishRequest] = {}
        for pid in chosen:
            t, p = targets[pid], pub.providers[pid]
            public_url = (t["url"].value or "").strip() if t["url"] else ""
            if p.needs_public_url and not public_url.startswith("https://"):
                ui.notify(f"{p.label} needs a public https link to the video.", type="warning")
                return
            reqs[pid] = PublishRequest(
                video=video, title=title.value.strip(), description=desc.value or "",
                tags=[x.strip() for x in (tags.value or "").split(",") if x.strip()], visibility=t["vis"].value,
                language=lang.value, subtitles=srt if subs.value and p.supports_subtitles else None, public_url=public_url)
        btn.props("loading")
        try:
            accounts = {pid: await pub.account(pid) for pid in chosen}
        except (PublishError, NeedsReconnect) as exc:
            ui.notify(str(exc), type="negative")
            return
        finally:
            btn.props(remove="loading")
        if not await _confirm_dialog(pub, chosen, accounts, reqs, subs.value):
            return
        btn.set_enabled(False)
        try:
            for pid in chosen:
                p = pub.providers[pid]
                status.text = f"{p.label}: starting…"
                try:
                    res = await pub.publish(project, pid, reqs[pid],
                                            confirmation=Confirmation(pid, accounts[pid], reqs[pid].visibility),
                                            progress=lambda m, p=p: setattr(status, "text", f"{p.label}: {m}"))
                except (PublishError, NeedsReconnect) as exc:
                    with results:
                        theme.notice(f"{p.label}: {exc}", "err")
                    continue
                with results:
                    theme.notice(f"{p.label}: published." + (f" {res.note}" if res.note else ""), "ok" if not res.note else "warn")
                    if res.url:
                        ui.link(res.url, res.url, new_tab=True)
        finally:
            status.text = ""
            btn.set_enabled(True)
            _history_block.refresh(project)

    btn.on_click(start)


async def _confirm_dialog(pub, chosen: list[str], accounts: dict[str, str], reqs: dict[str, PublishRequest],
                          with_subs: bool) -> bool:
    with ui.dialog() as dlg, ui.card().classes("w-[36rem] gap-3").style("border-radius:16px"):
        ui.label("Publish this video?").classes("s-card-title")
        for pid in chosen:
            p, r = pub.providers[pid], reqs[pid]
            public = r.visibility == "public"
            with ui.column().classes("w-full gap-1 p-3").style("border:1px solid var(--border);border-radius:12px"):
                with ui.row().classes("items-center gap-2"):
                    ui.label(p.label).classes("font-semibold")
                    ui.label("→ " + accounts[pid]).classes("s-muted")
                with ui.row().classes("items-center gap-2"):
                    theme.badge(p.visibilities[r.visibility], "warn" if public else "info", "public" if public else "lock")
                    theme.badge(languages.name(r.language), "muted")
                    theme.badge("with subtitles" if r.subtitles else "no subtitles", "muted")
                ui.label(r.title).classes("s-hint")
        ui.label("The video will be uploaded from this computer to the accounts above. Scenecraft cannot take a "
                 "published video back; you would have to remove it on the platform.").classes("s-muted")
        with ui.row().classes("justify-end w-full"):
            ui.button("Cancel", on_click=lambda: dlg.submit(False)).props("flat color=grey-7")
            ui.button("Publish now", icon="publish", on_click=lambda: dlg.submit(True))
    return bool(await dlg)


@ui.refreshable
def _history_block(project: Project) -> None:
    items = read_history(project)
    if not items:
        return
    ui.label("Publish history").classes("s-section")
    for h in reversed(items):
        ok = h.get("status") == "done"
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            theme.badge("Published" if ok else "Failed", "ok" if ok else "err")
            ui.label(f"{h.get('provider', '')} · {h.get('account', '')} · {h.get('visibility', '')} · "
                     f"{languages.name(h.get('language', '')) if h.get('language') else ''}").classes("s-muted")
            ui.label(h["ts"].replace("T", " ")).classes("s-hint")
            if ok and h.get("url"):
                ui.link("Open", h["url"], new_tab=True)
            elif not ok:
                ui.label(h.get("error", "")).classes("s-hint")
