"""Preview & delivery: watch the result, request revisions, browse versions, hand over the files."""
from __future__ import annotations

import zipfile
from pathlib import Path

from nicegui import background_tasks, ui

from scenecraft.app import labels, media, publish_ui, theme
from scenecraft.app.layout import shell
from scenecraft.app.studio_page import RUNS, _fmt_money, _open_folder, _start
from scenecraft.core import concepts, languages, tools
from scenecraft.core.pipeline import dub as dubmod
from scenecraft.core.pipeline import production as prodmod
from scenecraft.core.pipeline import trim as trimmod
from scenecraft.core.pipeline import revision, versions
from scenecraft.core.projects import BriefError, Project
from scenecraft.core.registry import MODES, get_registry

PROPS = "outlined dense"
DUB_RUNS: dict[tuple[str, str], dubmod.Dub] = {}   # dubs running in this process


def _make_zip(project: Project, name: str) -> Path:
    out = project.dir / "output"
    zpath = out / "delivery.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for fname, arc in (("final.mp4", f"{name}.mp4"), ("subs.srt", f"{name}.srt"), ("transcript.txt", f"{name}.txt")):
            if (out / fname).exists():
                z.write(out / fname, arc)
        for lang in dubmod.variants(project):
            for fname, ext in (("final.mp4", "mp4"), ("subs.srt", "srt"), ("transcript.txt", "txt")):
                f = dubmod.out_dir(project, lang) / fname
                if f.exists():
                    z.write(f, f"{name}-{lang}.{ext}")
    return zpath


async def _run_dub(d: dubmod.Dub, key: tuple[str, str]) -> None:
    try:
        await d.run()
    except Exception:  # the reason is recorded in the dub's state (shown on the page)
        pass
    finally:
        DUB_RUNS.pop(key, None)


def register() -> None:
    @ui.page("/preview")
    def list_page():
        with shell("/preview"):
            theme.page_header("Preview & delivery", "Watch finished videos, request revisions and hand them over.")
            done = [i for i in Project.list_ids() if versions.has_output(Project(i))]
            if not done:
                theme.empty_state("play_circle_outline", "No finished videos yet", "Your video will appear here once production is done.")
            for pid in done:
                p = Project(pid)
                b = p.brief()
                v = versions.current_number(p)
                with ui.link(target=f"/preview/{pid}").classes("no-underline w-full"):
                    with theme.card(link=True):
                        with ui.row().classes("w-full items-center justify-between"):
                            with ui.column().classes("gap-0"):
                                ui.label(b.product_name).classes("s-card-title")
                                ui.label(f"{MODES[b.mode]} · {pid}").classes("s-muted")
                            theme.badge(f"v{v}", "primary")

    @ui.page("/preview/{project_id}")
    def detail_page(project_id: str):
        with shell("/preview"):
            try:
                project = Project(project_id)
            except BriefError:
                theme.notice("Invalid project.", "err")
                return
            if not project.exists() or not versions.has_output(project):
                theme.notice("This project has no video to deliver yet.", "warn")
                ui.link("Go to the production studio →", f"/studio/{project_id}")
                return
            media.ensure(project)
            brief = project.brief()
            board = project.read_storyboard()
            state = prodmod.load_state(project)
            out = project.dir / "output"
            cur = versions.current_number(project)
            archived = versions.history(project)

            actions = theme.page_header(brief.product_name, f"{MODES[brief.mode]} · current version v{cur}")
            with actions:
                ui.button("Delivery package (.zip)", icon="inventory_2",
                          on_click=lambda: ui.download.file(_make_zip(project, brief.product_name), f"{brief.product_name}.zip"))
                ui.button("Show in folder", icon="folder_open", on_click=lambda: _open_folder(out)).props("outline")

            if project.id in RUNS:
                theme.notice("A production is running; this page updates when it finishes.", "info")
                ui.link("Watch production →", f"/studio/{project.id}")

            langs = dubmod.variants(project)
            view = {"lang": brief.language}
            main_src = f"/media/{project.id}/final.mp4?v={int((out / 'final.mp4').stat().st_mtime)}"

            def lang_dir(code: str) -> Path:
                return out if code == brief.language else dubmod.out_dir(project, code)

            trim_now = trimmod.trim_info(project)

            # ---- player stage + timeline strip
            durs = [state["scenes"].get(s["id"], {}).get("duration", s["duration"]) for s in board["scenes"]]
            total = sum(durs) or 1.0
            with ui.column().classes("s-stage"):
                video = ui.video(main_src).classes("s-video")
                with ui.element("div").classes("s-timeline"):
                    for i, (s, d) in enumerate(zip(board["scenes"], durs), 1):
                        with ui.element("div").classes("s-tl-seg " + labels.SCENE_TL_CLASS.get(s["type"], "s-tl-animated")) \
                                .style(f"flex:{max(d, 0.5):.2f} 1 0") as seg:
                            ui.label(f"{i} · {labels.scene_type(s['type'])}").classes("s-tl-name")
                            ui.label(f"{d:.1f}s").classes("s-tl-dur")
                            seg.tooltip(s["narration"][:120])
                with ui.element("div").classes("s-tl-ruler"):
                    ui.label("0s")
                    ui.label(f"{total / 2:.0f}s")
                    ui.label(f"{total:.0f}s")

            # ---- versions + languages + downloads
            with theme.card():
                versions_opts = {cur: f"v{cur} (current)"}
                for h in reversed(archived):
                    versions_opts[h["version"]] = f"v{h['version']}" + (f" · {h['request'][:40]}" if h.get("request") else "")
                lang_toggle = None
                if langs:
                    lang_opts = {brief.language: f"{languages.name(brief.language)} (original)"}
                    for c in langs:
                        lang_opts[c] = languages.name(c) + (" · outdated" if dubmod.is_stale(project, c) else "")

                    def pick_lang(e) -> None:
                        if e.value == view["lang"]:
                            return
                        view["lang"] = e.value
                        video.set_source(main_src if e.value == brief.language else f"/media/{project.id}/{e.value}/final.mp4")
                        downloads.refresh()

                    lang_toggle = ui.toggle(lang_opts, value=brief.language, on_change=pick_lang).props("no-caps")
                if archived:
                    def pick(e) -> None:
                        v = e.value
                        view["lang"] = brief.language
                        if lang_toggle is not None:
                            lang_toggle.value = brief.language
                        video.set_source(main_src if v == cur else f"/versions/{project.id}/v{v}/output/final.mp4")
                        downloads.refresh()
                    ui.select(versions_opts, value=cur, label="Version", on_change=pick).props(PROPS).classes("w-96")
                    ui.label("Old versions are never deleted; the state before each revision or trim is kept.").classes("s-hint")

                @ui.refreshable
                def downloads() -> None:
                    d = lang_dir(view["lang"])
                    stem = brief.product_name + ("" if view["lang"] == brief.language else f"-{view['lang']}")
                    with ui.row().classes("gap-2"):
                        ui.button("Download MP4", icon="download", on_click=lambda: ui.download.file(d / "final.mp4", f"{stem}.mp4"))
                        if (d / "subs.srt").exists():
                            ui.button("SRT", icon="subtitles", on_click=lambda: ui.download.file(d / "subs.srt", f"{stem}.srt")).props("outline")
                        if (d / "transcript.txt").exists():
                            ui.button("Transcript", icon="description",
                                      on_click=lambda: ui.download.file(d / "transcript.txt", f"{stem}.txt")).props("outline")

                downloads()

            # ---- summary (cost/time transparency)
            t = state["totals"]
            with ui.row().classes("w-full gap-3"):
                theme.stat("Video length", f"{sum(state['scenes'].get(s['id'], {}).get('duration', 0) for s in board['scenes']):.0f} s",
                           f"{len(board['scenes'])} scenes · 1920×1080 · 30 fps")
                theme.stat("Agent cost", _fmt_money(t["agent_cost_usd"]),
                           f"{t['agent_input_tokens'] + t['agent_output_tokens']:,} tokens")
                theme.stat("Voiceover", f"{t['tts_chars']} characters", f"{t['voice_seconds']:.0f} s of audio")
                theme.stat("Versions", str(cur), "current + archive")

            # ---- trim
            theme.section("Trim")
            with theme.card():
                try:
                    total_len = round(tools.probe_duration(out / "final.mp4"), 1)
                except tools.ToolError:
                    total_len = 0.0
                if trim_now:
                    theme.notice(f"Trimmed to {trim_now['start']:.1f}–{trim_now['end']:.1f} s of the previous cut. "
                                 "The scene timeline above shows the original timing.", "info")
                ui.label("Cut the start and end of the main video. The version before the trim is kept, and subtitles move with it. "
                         "Language variants are not changed.").classes("s-muted")
                if total_len < 1:
                    ui.label("The video length could not be read.").classes("s-hint")
                else:
                    trim_view = {"s": 0.0, "e": total_len}

                    def seek(t: float) -> None:
                        ui.run_javascript(f"const v=document.getElementById('c{video.id}'); if(v){{v.currentTime={t:.2f};}}")

                    def on_range(e) -> None:
                        s, en = round(float(e.value["min"]), 1), round(float(e.value["max"]), 1)
                        moved_start = s != trim_view["s"]
                        trim_view.update(s=s, e=en)
                        kept.text = f"{max(0.0, en - s):.1f} s kept"
                        if t_start.value != s:
                            t_start.value = s
                        if t_end.value != en:
                            t_end.value = en
                        seek(s if moved_start else max(0.0, en - 0.5))

                    def on_numbers(_e=None) -> None:
                        try:
                            s, en = round(float(t_start.value or 0), 1), round(float(t_end.value if t_end.value is not None else total_len), 1)
                        except (TypeError, ValueError):
                            return
                        if 0 <= s < en <= total_len and (s, en) != (trim_view["s"], trim_view["e"]):
                            trim_view.update(s=s, e=en)
                            kept.text = f"{en - s:.1f} s kept"
                            rng.value = {"min": s, "max": en}

                    rng = ui.range(min=0, max=total_len, step=0.1, value={"min": 0, "max": total_len},
                                   on_change=on_range).props("label-always color=primary").classes("w-full mt-6")
                    with ui.row().classes("items-center gap-3"):
                        t_start = ui.number("Start (s)", value=0, min=0, max=total_len, step=0.1, format="%.1f",
                                            on_change=on_numbers).props(PROPS).classes("w-36")
                        t_end = ui.number("End (s)", value=total_len, min=0, max=total_len, step=0.1, format="%.1f",
                                          on_change=on_numbers).props(PROPS).classes("w-36")
                        kept = ui.label(f"{total_len:.1f} s kept").classes("s-hint")

                    def play_selection() -> None:
                        s, en = trim_view["s"], trim_view["e"]
                        ui.run_javascript(
                            f"const v=document.getElementById('c{video.id}'); if(v){{v.currentTime={s:.2f}; v.play(); "
                            f"v.ontimeupdate=()=>{{if(v.currentTime>={en:.2f}){{v.pause(); v.ontimeupdate=null;}}}};}}")

                    async def apply_trim() -> None:
                        if project.id in RUNS:
                            ui.notify("Cannot trim while production is running.", type="warning")
                            return
                        trim_btn.props("loading")
                        try:
                            info = await trimmod.trim_project(project, trim_view["s"], trim_view["e"])
                        except (trimmod.TrimError, tools.ToolError) as exc:
                            ui.notify(str(exc), type="negative")
                            return
                        finally:
                            trim_btn.props(remove="loading")
                        ui.notify(f"Trimmed to {info['duration']:.1f} s. The earlier cut is kept as v{info['archived_version']}.", type="positive")
                        ui.navigate.reload()

                    with ui.row().classes("gap-2"):
                        ui.button("Play selection", icon="play_arrow", on_click=play_selection).props("outline")
                        trim_btn = ui.button("Apply trim", icon="content_cut", on_click=apply_trim)

            # ---- dub
            theme.section("Dub into another language")
            with theme.card():
                ui.label("Translates the narration, records a new voice and subtitles, and keeps your pictures as they are. "
                         "The original video is not changed.").classes("s-muted")
                targets = {c: n for c, n in languages.LANGUAGES.items() if c != brief.language}
                with ui.row().classes("items-center gap-3"):
                    target = ui.select(targets, value=next(iter(targets)), label="Target language").props(PROPS).classes("w-56")
                    dub_btn = ui.button("Create dub", icon="translate")
                dub_status = ui.label().classes("s-hint")
                for c in langs:
                    with ui.row().classes("items-center gap-2"):
                        theme.badge(languages.name(c), "ok", "check_circle")
                        if dubmod.is_stale(project, c):
                            theme.badge("outdated: the video or script changed", "warn")
                watch: set[tuple[str, str]] = {k for k in DUB_RUNS if k[0] == project.id}

                def start_dub() -> None:
                    key = (project.id, target.value)
                    if project.id in RUNS or key in DUB_RUNS:
                        ui.notify("Something is already running for this project.", type="warning")
                        return
                    DUB_RUNS[key] = d = dubmod.Dub(get_registry(), project, target.value)
                    watch.add(key)
                    background_tasks.create(_run_dub(d, key))
                    ui.notify(f"Dubbing into {languages.name(target.value)}…", type="info")

                dub_btn.on_click(start_dub)

                def dub_tick() -> None:
                    running = [k for k in watch if k in DUB_RUNS]
                    for k in list(watch):
                        if k in DUB_RUNS:
                            st = DUB_RUNS[k].state
                            dub_status.text = f"Dubbing into {languages.name(k[1])}: {st.get('step') or 'starting'}…"
                            continue
                        watch.discard(k)
                        st = project.read_json(f"dubs/{k[1]}/state.json") or {}
                        if st.get("status") == "done":
                            ui.notify(f"{languages.name(k[1])} dub is ready.", type="positive")
                            ui.navigate.reload()
                        else:
                            dub_status.text = f"The {languages.name(k[1])} dub failed: {st.get('error') or 'unknown error'}"
                    dub_btn.set_enabled(not running)

                ui.timer(1.5, dub_tick)

            # ---- publish (nothing is sent without the confirmation dialog)
            publish_ui.publish_card(project, brief.product_name, brief.language, langs)

            # ---- concept memory
            cstore = concepts.ConceptStore(get_registry())
            concept = cstore.get(brief.concept_id) if brief.concept_id else None
            if concept is not None:
                theme.section("Concept memory")
                with theme.card():
                    remembered = cstore.has_video_memory(concept.id, project.id)
                    ui.label(f"This video was made for the concept '{concept.name}'. The agent can note what it covered and what "
                             "it learned, so the next video for this concept stays consistent.").classes("s-muted")
                    mem_status = ui.label("Saved to the concept's memory." if remembered else "").classes("s-hint")
                    with ui.row().classes("gap-2 items-center"):
                        mem_btn = ui.button("Save to memory", icon="psychology")
                        mem_busy = ui.spinner().props("size=sm")
                        mem_busy.visible = False
                        ui.link("Open concept →", f"/concepts/{concept.id}").classes("text-sm")
                    mem_btn.set_enabled(not remembered)

                    async def save_memory() -> None:
                        mem_busy.visible, mem_btn.enabled = True, False
                        try:
                            out = await concepts.update_memory(get_registry(), project)
                        except Exception as exc:
                            mem_status.text = f"Could not update the memory: {exc}"
                            mem_btn.enabled = True
                            return
                        finally:
                            mem_busy.visible = False
                        mem_status.text = f"Saved: {len(out['facts'])} new facts and a summary of this video."

                    mem_btn.on_click(save_memory)

            # ---- revision
            theme.section("Request a revision")
            with theme.card():
                ui.label("What should change? e.g. \"shorten scene 3\" or \"use friendlier language in scene 2\". "
                         "Only that scene is re-rendered; the current version is archived.").classes("s-muted")
                text = ui.textarea(placeholder="Describe the change you want").props(PROPS + " autogrow").classes("w-full")
                scene_opts = {"": "Detect automatically"} | {s["id"]: f"{s['id']} · {s['narration'][:50]}" for s in board["scenes"]}
                which = ui.select(scene_opts, value="", label="Scene").props(PROPS).classes("w-full")
                busy = ui.spinner().props("size=sm")
                busy.visible = False

                async def request() -> None:
                    if project.id in RUNS:
                        ui.notify("Cannot request a revision while production is running.", type="warning")
                        return
                    busy.visible = True
                    try:
                        info = await revision.prepare(get_registry(), project, text.value or "", which.value or None)
                    except Exception as exc:
                        ui.notify(f"Could not start the revision: {exc}", type="negative")
                        return
                    finally:
                        busy.visible = False
                    _start(project, only=[info["scene_id"]])
                    ui.notify(f"{info['scene_id']} is being re-rendered (v{info['new_version']}).", type="positive")
                    ui.navigate.to(f"/studio/{project.id}")

                ui.button("Start revision", icon="auto_fix_high", on_click=request)

            # ---- scenes
            theme.section("Scenes")
            offset = 0.0
            for i, s in enumerate(board["scenes"], 1):
                d = state["scenes"].get(s["id"], {}).get("duration", s["duration"])
                with ui.column().classes("s-scene s-scene-ok"):
                    with ui.row().classes("w-full items-center justify-between"):
                        with ui.row().classes("items-center gap-3"):
                            ui.label(str(i)).classes("s-num")
                            ui.label(f"{s['id']} · {labels.scene_type(s['type'])}").classes("font-semibold")
                            theme.badge(f"scene v{s['version']}", "muted")
                        ui.label(f"{offset:.1f} – {offset + d:.1f} s").classes("s-hint")
                    ui.label(s["narration"]).classes("s-muted")
                offset += d

            # ---- history
            if archived:
                theme.section("Version history")
                for h in reversed(archived):
                    with theme.card():
                        with ui.row().classes("w-full items-center justify-between"):
                            with ui.column().classes("gap-0"):
                                ui.label(f"v{h['version']}" + (f" · {h['scene']}" if h.get("scene") else "")).classes("font-semibold")
                                ui.label(h.get("request") or "—").classes("s-muted")
                            ui.label(h["ts"].replace("T", " ")).classes("s-hint")
