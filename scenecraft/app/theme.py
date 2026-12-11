"""Design system: tokens, global CSS and small UI helpers shared by all screens.

Look and feel: a dark, editor-style workspace (think Canva + CapCut): charcoal canvas, raised panels,
a violet -> cyan accent gradient, rounded cards and a slim icon rail.
"""
from __future__ import annotations

from nicegui import ui

CSS = """
:root {
  --bg: #0D0E13; --bg2: #12141B; --surface: #181A22; --surface2: #1F222C; --surface3: #272B38;
  --border: #2A2E3B; --border2: #373C4D;
  --text: #ECEEF4; --muted: #A0A6B8; --faint: #6C7287;
  --primary: #8B5CF6; --primary2: #22D3EE; --primary-soft: rgba(139,92,246,.16); --primary-ink: #C4B5FD;
  --grad: linear-gradient(135deg, #8B5CF6 0%, #6366F1 45%, #22D3EE 100%);
  --ok: #4ADE80; --ok-soft: rgba(74,222,128,.13); --warn: #FBBF24; --warn-soft: rgba(251,191,36,.13);
  --err: #F87171; --err-soft: rgba(248,113,113,.14); --info: #60A5FA; --info-soft: rgba(96,165,250,.14);
  --muted-soft: rgba(255,255,255,.06);
}
body, .q-page, .q-layout, .nicegui-content { background: var(--bg) !important; color: var(--text);
  font-family: "Inter", "Segoe UI Variable Text", "Segoe UI", system-ui, -apple-system, sans-serif; }
.nicegui-content { padding: 0 !important; }
.q-btn { text-transform: none !important; font-weight: 600; border-radius: 10px; letter-spacing: 0; }
.q-btn.bg-primary, .q-btn--standard.bg-primary { background: var(--grad) !important; color: #fff !important; border: 0; }
.q-btn.bg-positive { background: #16A34A !important; }
.q-btn--outline { border-color: var(--border2) !important; color: var(--text) !important; }
.q-btn--outline:before { border-color: var(--border2) !important; }
.q-field--outlined .q-field__control { border-radius: 10px; background: var(--surface2); }
.q-field--outlined .q-field__control:before { border-color: var(--border2); }
.q-field__label, .q-field__native, .q-field__input { color: var(--text); }
.q-field__label { color: var(--muted); }
.q-tab { text-transform: none; font-weight: 600; color: var(--muted); }
.q-tab--active { color: var(--text); }
.q-tab__indicator { height: 3px; border-radius: 3px 3px 0 0; background: var(--grad) !important; color: transparent !important; }
.q-card { box-shadow: none; background: var(--surface); color: var(--text); border: 1px solid var(--border); }
.q-expansion-item { color: var(--text); }
.q-expansion-item__container > .q-item { border-radius: 10px; }
.q-menu, .q-dialog__inner > .q-card { background: var(--surface2); color: var(--text); }
.q-notification { border-radius: 12px; }
.q-tab-panels, .q-tab-panel { background: transparent !important; }
.q-linear-progress { border-radius: 999px; }
.q-linear-progress__track { background: rgba(255,255,255,.08) !important; opacity: 1 !important; }
.q-linear-progress__model { background: var(--grad) !important; }
.q-toggle__inner--truthy .q-toggle__track { background: var(--primary) !important; opacity: 1; }
.q-checkbox__inner--truthy { color: var(--primary) !important; }
a { color: var(--primary-ink); }
.text-gray-500, .text-gray-600 { color: var(--faint) !important; }
.text-gray-700 { color: var(--text) !important; }
.text-red-700 { color: var(--err) !important; }
.bg-gray-100 { background: var(--surface2) !important; color: var(--text); }
::-webkit-scrollbar { width: 10px; height: 10px; }
::-webkit-scrollbar-thumb { background: var(--surface3); border-radius: 10px; border: 2px solid var(--bg); }

/* top bar */
.s-top { background: rgba(13,14,19,.86) !important; backdrop-filter: blur(10px); border-bottom: 1px solid var(--border) !important;
  height: 56px; display: flex; align-items: center; padding: 0 20px; gap: 14px; color: var(--text); }
.s-top-title { font-size: 15px; font-weight: 700; letter-spacing: -.01em; }
.s-top-sep { width: 1px; height: 22px; background: var(--border2); }
.s-top-crumb { font-size: 13px; color: var(--muted); }
.s-chip-btn { display: inline-flex; align-items: center; gap: 6px; padding: 7px 14px; border-radius: 999px; background: var(--grad);
  color: #fff !important; font-weight: 700; font-size: 13px; text-decoration: none !important; box-shadow: 0 4px 16px rgba(99,102,241,.35); }
.s-chip-btn .q-icon { font-size: 18px; }

/* icon rail */
.s-side { background: var(--bg2) !important; border-right: 1px solid var(--border) !important; padding: 0 !important; }
.s-brand { display: flex; flex-direction: column; align-items: center; padding: 14px 0 10px; }
.s-logo { width: 42px; height: 42px; border-radius: 13px; display: grid; place-items: center; color: #fff;
  background: var(--grad); box-shadow: 0 6px 20px rgba(99,102,241,.45); }
.s-brand-name { font-size: 9.5px; font-weight: 800; letter-spacing: .02em; margin-top: 6px; }
.s-brand-sub { display: none; }
.s-group { display: none; }
.s-rail-sep { height: 1px; background: var(--border); margin: 10px 14px; }
.s-nav { display: flex; flex-direction: column; align-items: center; gap: 4px; margin: 4px 8px; padding: 10px 2px 8px; border-radius: 14px;
  color: var(--muted); text-decoration: none !important; font-weight: 600; font-size: 11px; line-height: 1.15; text-align: center;
  transition: background .12s, color .12s; }
.s-nav:hover { background: var(--muted-soft); color: var(--text); }
.s-nav .q-icon { font-size: 24px; color: var(--faint); }
.s-nav-active { background: var(--primary-soft); color: #fff; }
.s-nav-active .q-icon { color: var(--primary-ink); }
.s-nav { position: relative; }
.s-nav-badge { position: absolute; top: 4px; right: 12px; min-width: 18px; height: 18px; padding: 0 5px; border-radius: 999px;
  background: #F59E0B; color: #1A1204; font-size: 11px; font-weight: 800; display: grid; place-items: center; }
.s-chip-alert { background: #B45309 !important; box-shadow: 0 4px 16px rgba(245,158,11,.35) !important; margin-right: 8px; }
.s-side-foot { display: none; }

/* page */
.s-page { width: 100%; max-width: 1180px; margin: 0 auto; padding: 28px 32px 64px; gap: 18px; }
.s-head { width: 100%; display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.s-title { font-size: 28px; font-weight: 800; letter-spacing: -.025em; line-height: 1.15; }
.s-sub { color: var(--muted); font-size: 15px; margin-top: 4px; }
.s-section { font-size: 12px; font-weight: 800; letter-spacing: .1em; text-transform: uppercase; color: var(--faint); margin-top: 8px; }

.s-card { width: 100%; background: var(--surface); border: 1px solid var(--border); border-radius: 18px; padding: 20px; gap: 10px; }
.s-card-flat { box-shadow: none; }
.s-card-link { transition: border-color .12s, transform .12s, box-shadow .12s; cursor: pointer; }
.s-card-link:hover { border-color: #5B5FD6; box-shadow: 0 10px 30px rgba(99,102,241,.18); transform: translateY(-1px); }
.s-card-title { font-size: 16.5px; font-weight: 700; letter-spacing: -.01em; }
.s-muted { color: var(--muted); font-size: 14px; }
.s-hint { color: var(--faint); font-size: 12.5px; }
.s-mono { font-family: "JetBrains Mono", "Cascadia Mono", Consolas, monospace; }

.s-badge { display: inline-flex; align-items: center; gap: 5px; padding: 3px 10px; border-radius: 999px; font-size: 12px;
  font-weight: 700; white-space: nowrap; background: var(--muted-soft); color: var(--muted); }
.s-badge .q-icon { font-size: 14px; }
.s-badge-ok { background: var(--ok-soft); color: var(--ok); }
.s-badge-warn { background: var(--warn-soft); color: var(--warn); }
.s-badge-err { background: var(--err-soft); color: var(--err); }
.s-badge-info { background: var(--info-soft); color: var(--info); }
.s-badge-primary { background: var(--primary-soft); color: var(--primary-ink); }

.s-notice { display: flex; gap: 12px; align-items: flex-start; border-radius: 14px; padding: 13px 16px; font-size: 14px; width: 100%;
  border: 1px solid transparent; }
.s-notice-warn { background: var(--warn-soft); color: #FDE68A; border-color: rgba(251,191,36,.25); }
.s-notice-err { background: var(--err-soft); color: #FECACA; border-color: rgba(248,113,113,.28); }
.s-notice-ok { background: var(--ok-soft); color: #BBF7D0; border-color: rgba(74,222,128,.25); }
.s-notice-info { background: var(--info-soft); color: #BFDBFE; border-color: rgba(96,165,250,.25); }

.s-empty { width: 100%; text-align: center; padding: 56px 20px; border: 2px dashed var(--border2); border-radius: 20px;
  color: var(--muted); align-items: center; gap: 6px; background: rgba(255,255,255,.015); }
.s-empty .q-icon { font-size: 44px; color: var(--primary-ink); opacity: .8; }

.s-stat { flex: 1 1 200px; background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 16px 18px; gap: 2px; }
.s-stat-label { font-size: 12px; color: var(--faint); font-weight: 700; letter-spacing: .04em; text-transform: uppercase; }
.s-stat-value { font-size: 24px; font-weight: 800; letter-spacing: -.02em; }

/* template-style mode cards */
.s-mode { width: 100%; cursor: pointer; border: 2px solid var(--border); border-radius: 20px; padding: 0; background: var(--surface);
  transition: all .14s; gap: 0; overflow: hidden; }
.s-mode:hover { border-color: #5B5FD6; transform: translateY(-2px); }
.s-mode-on { border-color: var(--primary); box-shadow: 0 0 0 4px rgba(139,92,246,.20), 0 14px 34px rgba(99,102,241,.25); }
.s-mode-body { padding: 14px 18px 18px; gap: 4px; }
.s-thumb { height: 128px; width: 100%; position: relative; display: grid; place-items: center; overflow: hidden; }
.s-thumb .q-icon { font-size: 54px; color: rgba(255,255,255,.95); filter: drop-shadow(0 6px 16px rgba(0,0,0,.35)); position: relative; z-index: 2; }
.s-thumb:before, .s-thumb:after { content: ""; position: absolute; border-radius: 50%; background: rgba(255,255,255,.14); }
.s-thumb:before { width: 150px; height: 150px; left: -40px; top: -60px; }
.s-thumb:after { width: 110px; height: 110px; right: -24px; bottom: -50px; }
.s-thumb-animated { background: linear-gradient(135deg, #7C3AED, #EC4899); }
.s-thumb-slides { background: linear-gradient(135deg, #059669, #84CC16); }
.s-thumb-live_demo { background: linear-gradient(135deg, #2563EB, #22D3EE); }
.s-thumb-clips { background: linear-gradient(135deg, #F59E0B, #EF4444); }
.s-mode-check { position: absolute; top: 10px; right: 10px; width: 26px; height: 26px; border-radius: 50%; background: #fff; color: var(--primary);
  display: none; place-items: center; z-index: 3; }
.s-mode-on .s-mode-check { display: grid; }

.s-scene { width: 100%; background: var(--surface); border: 1px solid var(--border); border-radius: 18px; padding: 16px 20px; gap: 10px;
  border-left: 5px solid #475569; }
.s-scene-ok { border-left-color: #22C55E; }
.s-scene-wait { border-left-color: #F59E0B; }
.s-scene-run { border-left-color: var(--primary); }
.s-scene-err { border-left-color: #EF4444; }
.s-num { width: 32px; height: 32px; border-radius: 10px; display: grid; place-items: center; font-weight: 800; font-size: 13px;
  background: var(--surface3); color: var(--text); flex: none; }

.s-step { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px 4px 8px; border-radius: 999px; font-size: 12.5px;
  font-weight: 600; background: var(--muted-soft); color: var(--faint); }
.s-step .q-icon { font-size: 16px; }
.s-step-done { background: var(--ok-soft); color: var(--ok); }
.s-step-run { background: var(--primary-soft); color: var(--primary-ink); }
.s-step-err { background: var(--err-soft); color: var(--err); }

.s-log { background: #090A0E; color: #CBD5E1; border: 1px solid var(--border); border-radius: 16px; padding: 14px 16px; font-size: 12.5px;
  line-height: 1.65; max-height: 520px; overflow-y: auto; width: 100%; }
.s-log .t { color: #64748B; margin-right: 8px; }
.s-log .ok { color: #4ADE80; } .s-log .err { color: #F87171; } .s-log .acc { color: #A5B4FC; }

.q-uploader { width: 100%; max-height: 260px; border-radius: 14px; box-shadow: none; border: 1.5px dashed var(--border2); background: var(--surface2); color: var(--text); }
.q-uploader__header { background: var(--primary-soft) !important; color: var(--primary-ink) !important; }
.q-uploader__subtitle, .q-uploader__title { color: inherit; }

/* video stage + timeline */
.s-stage { width: 100%; background: #05060A; border: 1px solid var(--border); border-radius: 20px; padding: 14px; gap: 12px; align-items: center; }
.s-video { width: 100%; border-radius: 12px; background: #000; max-height: 540px; }
.s-timeline { display: flex; gap: 4px; width: 100%; padding: 10px; background: var(--bg2); border: 1px solid var(--border); border-radius: 14px; }
.s-tl-seg { min-width: 54px; height: 54px; border-radius: 9px; padding: 6px 9px; display: flex; flex-direction: column; justify-content: space-between;
  color: #fff; font-size: 11px; font-weight: 700; overflow: hidden; position: relative; }
.s-tl-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.s-tl-dur { opacity: .82; font-weight: 600; }
.s-tl-animated { background: linear-gradient(135deg, #7C3AED, #C026D3); }
.s-tl-live { background: linear-gradient(135deg, #2563EB, #0891B2); }
.s-tl-clip { background: linear-gradient(135deg, #D97706, #DC2626); }
.s-tl-ruler { display: flex; justify-content: space-between; width: 100%; font-size: 11px; color: var(--faint); padding: 0 4px; }

@media (max-width: 900px) { .s-page { padding: 20px 16px 48px; } }
"""

BADGE_ICON = {"ok": "check_circle", "warn": "warning", "err": "error", "info": "info", "primary": None, "muted": None}


def apply() -> None:
    ui.dark_mode(True)
    ui.colors(primary="#8B5CF6", secondary="#22D3EE", accent="#6366F1", positive="#16A34A", negative="#EF4444",
              warning="#F59E0B", info="#3B82F6")
    ui.add_css(CSS)


def card(extra: str = "", link: bool = False) -> ui.column:
    return ui.column().classes("s-card " + ("s-card-link " if link else "") + extra)


def badge(text: str, kind: str = "muted", icon: str | None = None) -> ui.element:
    el = ui.element("span").classes(f"s-badge s-badge-{kind}")
    with el:
        if icon:
            ui.icon(icon)
        ui.label(text)
    return el


def page_header(title: str, subtitle: str = "") -> ui.row:
    """Title block; returns the (right-aligned) row for action buttons."""
    with ui.element("div").classes("s-head"):
        with ui.column().classes("gap-0"):
            ui.label(title).classes("s-title")
            if subtitle:
                ui.label(subtitle).classes("s-sub")
        return ui.row().classes("items-center gap-2")


def section(text: str) -> None:
    ui.label(text).classes("s-section")


def notice(text: str, kind: str = "info", icon: str | None = None) -> ui.element:
    icons = {"warn": "warning_amber", "err": "error_outline", "ok": "check_circle_outline", "info": "info_outline"}
    el = ui.element("div").classes(f"s-notice s-notice-{kind}")
    with el:
        ui.icon(icon or icons[kind]).classes("text-xl")
        ui.label(text)
    return el


def empty_state(icon: str, title: str, hint: str = "") -> None:
    with ui.column().classes("s-empty"):
        ui.icon(icon)
        ui.label(title).classes("text-base font-semibold")
        if hint:
            ui.label(hint).classes("s-hint")


def stat(label: str, value: str, hint: str = "") -> ui.column:
    box = ui.column().classes("s-stat")
    with box:
        ui.label(label).classes("s-stat-label")
        ui.label(value).classes("s-stat-value")
        if hint:
            ui.label(hint).classes("s-hint")
    return box
