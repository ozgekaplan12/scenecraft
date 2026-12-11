"""Step 5: concepts (brand memory), prompt layering, routines (schedule math, missed runs, runs). Fake agent + voice."""
import asyncio
import json
from datetime import datetime

import pytest

from scenecraft.core import agent, concepts, env_check, routines, tools
from scenecraft.core.pipeline import scenario
from scenecraft.core.prompt import build_instruction
from scenecraft.core.projects import Brief, Project
from scenecraft.core.registry import Registry


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SCENECRAFT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SCENECRAFT_TTS", "fake")


def dt(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- concepts
def test_concept_crud_validation_and_defaults(reg):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme", tone="Warm, plain", language="de", voice="male", accent="#7C3AED", mode="slides",
                   duration=60, dos="Short sentences", donts="No jargon")
    assert store.get(c.id).name == "Acme" and [x.name for x in store.list()] == ["Acme"]
    assert concepts.brief_defaults(c) == {"mode": "slides", "duration": 60, "language": "de", "voice": "male"}
    assert concepts.brief_defaults(store.save(name="Bare")) == {}
    with pytest.raises(concepts.ConceptError, match="already exists"):
        store.save(name="acme")
    with pytest.raises(concepts.ConceptError, match="name"):
        store.save(name="  ")
    with pytest.raises(concepts.ConceptError, match="accent"):
        store.save(c.id, accent="red")
    with pytest.raises(concepts.ConceptError, match="Unknown field"):
        store.save(c.id, nonsense=1)
    store.save(c.id, tone="Playful")
    assert store.get(c.id).tone == "Playful" and store.get(c.id).language == "de"   # other fields kept
    store.delete(c.id)
    assert store.get(c.id) is None


def test_logo_is_stored_under_the_data_dir_and_removed_with_the_concept(reg, tmp_path):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme")
    src = tmp_path / "x.png"
    src.write_bytes(b"\x89PNG fake")
    c = store.set_logo(c.id, src)
    assert c.logo == "logo.png" and c.logo_path().read_bytes() == b"\x89PNG fake"
    assert str(c.logo_path()).startswith(str(tmp_path / "home"))
    bad = tmp_path / "x.exe"
    bad.write_bytes(b"MZ")
    with pytest.raises(concepts.ConceptError, match="PNG"):
        store.set_logo(c.id, bad)
    folder = c.logo_path().parent
    store.delete(c.id)
    assert not folder.exists()


def test_memory_add_edit_delete_dedupe_and_cascade(reg):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme")
    a = store.add_memory(c.id, "fact", "Customers say 'plan', not 'project'.")
    assert store.add_memory(c.id, "fact", "Customers say 'plan', not 'project'.") is None   # duplicate ignored
    assert store.add_memory(c.id, "fact", "   ") is None
    store.add_memory(c.id, "video", "A 60 s tour of the planner.", "p1")
    assert store.has_video_memory(c.id, "p1") and not store.has_video_memory(c.id, "p2")
    store.update_memory(a.id, "Customers say plan.")
    assert [m.text for m in store.memory(c.id, "fact")] == ["Customers say plan."]
    with pytest.raises(concepts.ConceptError):
        store.update_memory(a.id, " ")
    store.delete_memory(a.id)
    assert store.memory(c.id, "fact") == []
    store.delete(c.id)
    assert reg.db.execute("SELECT COUNT(*) FROM concept_memory").fetchone()[0] == 0   # cascade


@pytest.mark.parametrize("secret", [
    "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUV",
    "password: hunter2hunter2",
    "api_key=abcdef12345",
    "a" * 40,
    "0123456789abcdef0123456789abcdef",
])
def test_secrets_never_reach_memory(reg, secret):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme")
    m = store.add_memory(c.id, "fact", f"Login with {secret} works")
    assert secret not in m.text and "[removed]" in m.text


# ---------------------------------------------------------------- prompt layering
def test_prompt_order_global_concept_mode_skills(reg):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme", tone="TONE-TEXT", dos="DO-TEXT", donts="DONT-TEXT", accent="#112233", language="fr")
    store.add_memory(c.id, "fact", "FACT-TEXT")
    store.add_memory(c.id, "video", "VIDEO-TEXT", "p1")
    reg.set_global_instruction("GLOBAL-TEXT")
    reg.set_mode_instruction("animated", "MODE-TEXT")
    text = build_instruction(reg, "animated", c.id)
    order = [text.index(x) for x in ("GLOBAL-TEXT", "# Concept: Acme", "TONE-TEXT", "FACT-TEXT", "VIDEO-TEXT", "MODE-TEXT",
                                      "# Skill: Router")]
    assert order == sorted(order)
    assert "French" in text and "#112233" in text and "DONT-TEXT" in text


def test_prompt_without_or_with_unknown_concept_is_unchanged(reg):
    base = build_instruction(reg, "animated")
    assert build_instruction(reg, "animated", "") == base
    assert build_instruction(reg, "animated", "does-not-exist") == base
    assert "# Concept" not in base


def test_prompt_memory_is_capped_newest_first(reg):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme")
    for i in range(30):
        store.add_memory(c.id, "fact", f"fact number {i:02d}")
    section = concepts.prompt_section(store, c.id)
    assert "fact number 29" in section and "fact number 00" not in section
    assert section.count("fact number") == concepts.MAX_PROMPT_FACTS
    assert len(section) <= concepts.MAX_PROMPT_CHARS


def test_concept_reaches_the_agent_through_the_scenario_call(reg, tmp_path):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme", tone="UNIQUE-TONE")
    project = Project.create(Brief(mode="animated", duration=30, product_name="Acme", topics="t", concept_id=c.id),
                             root=tmp_path / "p")
    seen = {}

    async def fake(prompt, system, **kw):
        seen["system"] = system
        data = {"scenes": [{"id": "s1", "type": "animated", "duration": 30, "visual": "v", "narration": "Hello there."}]}
        return agent.AgentResult(json.dumps(data), data, "x", 0.0, {}, 1)

    asyncio.run(scenario.generate_storyboard(reg, project, fake))
    assert "UNIQUE-TONE" in seen["system"]


# ---------------------------------------------------------------- memory update
def finished_project(tmp_path, concept_id):
    project = Project.create(Brief(mode="animated", duration=30, product_name="Acme", topics="planner", concept_id=concept_id,
                                   demo_user="", repo_path=""), root=tmp_path / "p")
    from scenecraft.core.pipeline import storyboard as sb
    raw = {"scenes": [{"id": "s1", "type": "animated", "duration": 30, "visual": "v", "narration": "Welcome to the planner."}]}
    board = sb.build_storyboard(raw, project.brief(), tolerance=30)
    project.write_storyboard(board)
    return project


def test_memory_update_stores_summary_and_facts_without_secrets(reg, tmp_path):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme")
    project = finished_project(tmp_path, c.id)
    prompts = []

    async def fake(prompt, system, **kw):
        prompts.append(prompt)
        data = {"summary": "A short tour of the planner.",
                "facts": ["Say plan, not project.", "token: abcd1234secret", "Say plan, not project."]}
        return agent.AgentResult(json.dumps(data), data, "x", 0.02, {}, 1)

    out = asyncio.run(concepts.update_memory(reg, project, runner=fake))
    assert out["summary"] == "A short tour of the planner."
    facts = [m.text for m in store.memory(c.id, "fact")]
    assert "Say plan, not project." in facts and len(facts) == 2          # duplicate dropped
    assert not any("abcd1234secret" in f for f in facts)
    assert store.has_video_memory(c.id, project.id)
    assert "Welcome to the planner." in prompts[0]
    again = asyncio.run(concepts.update_memory(reg, project, runner=fake))   # a second call adds nothing new
    assert again["facts"] == [] and len(store.memory(c.id, "video")) == 1


def test_memory_update_needs_a_concept_and_a_script(reg, tmp_path):
    project = Project.create(Brief(mode="animated", duration=30, product_name="A", topics="t"), root=tmp_path / "p")
    with pytest.raises(concepts.ConceptError, match="no concept"):
        asyncio.run(concepts.update_memory(reg, project, runner=lambda *a, **k: None))
    c = concepts.ConceptStore(reg).save(name="Acme")
    project = Project.create(Brief(mode="animated", duration=30, product_name="A", topics="t", concept_id=c.id),
                             root=tmp_path / "q")
    with pytest.raises(concepts.ConceptError, match="no script"):
        asyncio.run(concepts.update_memory(reg, project, runner=lambda *a, **k: None))


# ---------------------------------------------------------------- schedule math
def test_validate_schedule():
    assert routines.validate_schedule({"kind": "daily", "time": "9:05"}) == {"kind": "daily", "time": "09:05"}
    for bad in ({"kind": "hourly"}, {"kind": "daily", "time": "25:00"}, {"kind": "daily"}, {"kind": "weekly", "time": "09:00"},
                {"kind": "monthly", "time": "09:00", "day": 32}, {"kind": "once", "at": "tomorrow"}):
        with pytest.raises(routines.RoutineError):
            routines.validate_schedule(bad)


def test_next_after_daily_weekly_monthly_once():
    daily = {"kind": "daily", "time": "09:00"}
    assert routines.next_after(daily, dt("2026-03-10 08:59")) == dt("2026-03-10 09:00")
    assert routines.next_after(daily, dt("2026-03-10 09:00")) == dt("2026-03-11 09:00")   # strictly after
    monday = {"kind": "weekly", "time": "09:00", "weekday": 0}
    assert dt("2026-03-09 00:00").weekday() == 0
    assert routines.next_after(monday, dt("2026-03-09 09:00")) == dt("2026-03-16 09:00")
    assert routines.next_after(monday, dt("2026-03-10 12:00")) == dt("2026-03-16 09:00")
    month = {"kind": "monthly", "time": "08:30", "day": 31}
    assert routines.next_after(month, dt("2026-01-31 09:00")) == dt("2026-02-28 08:30")   # short month: last day
    assert routines.next_after(month, dt("2026-02-28 08:30")) == dt("2026-03-31 08:30")
    assert routines.next_after({"kind": "monthly", "time": "08:30", "day": 5}, dt("2026-12-06 00:00")) == dt("2027-01-05 08:30")
    once = {"kind": "once", "at": "2026-03-10T09:00"}
    assert routines.next_after(once, dt("2026-03-10 08:00")) == dt("2026-03-10 09:00")
    assert routines.next_after(once, dt("2026-03-10 09:00")) is None


def test_evaluate_on_time_late_and_collapsed():
    daily = {"kind": "daily", "time": "09:00"}
    assert routines.evaluate(daily, dt("2026-03-10 09:00"), dt("2026-03-10 20:00")).action == "wait"
    d = routines.evaluate(daily, dt("2026-03-09 09:00"), dt("2026-03-10 09:01"))
    assert d.action == "run" and not d.missed and d.scheduled_for == dt("2026-03-10 09:00")
    # the app was closed for 5 days: one run, not five
    d = routines.evaluate(daily, dt("2026-03-05 09:00"), dt("2026-03-10 12:00"))
    assert d.action == "run" and d.missed and d.scheduled_for == dt("2026-03-10 09:00")
    # the 'skip' policy drops a late run but still runs an on-time one
    assert routines.evaluate(daily, dt("2026-03-05 09:00"), dt("2026-03-10 12:00"), "skip").action == "skip"
    assert routines.evaluate(daily, dt("2026-03-09 09:00"), dt("2026-03-10 09:03"), "skip").action == "run"


# ---------------------------------------------------------------- store + scheduler
BRIEF = {"mode": "animated", "duration": 30, "product_name": "Weekly update {date}", "topics": "what shipped"}
SCENES = {"scenes": [{"id": "s1", "type": "animated", "duration": 30, "visual": "v", "narration": "Here is the weekly update."}]}


def scenario_agent(calls=None):
    async def run(prompt, system, **kw):
        if calls is not None:
            calls.append(system)
        if kw.get("on_event"):
            kw["on_event"]("usage", {"cost_usd": 0.05, "usage": {}, "turns": 1})
        return agent.AgentResult(json.dumps(SCENES), SCENES, "x", 0.05, {}, 1)
    return run


def make_routine(reg, *, schedule=None, now=dt("2026-03-09 08:00"), **kw):
    return routines.RoutineStore(reg).save(
        None, name="Monday update", brief=BRIEF, schedule=schedule or {"kind": "weekly", "time": "09:00", "weekday": 0},
        now=now, **kw)


def test_routine_validation(reg):
    store = routines.RoutineStore(reg)
    with pytest.raises(routines.RoutineError, match="name"):
        store.save(None, name=" ", brief=BRIEF, schedule={"kind": "daily", "time": "09:00"})
    with pytest.raises(routines.RoutineError, match="Animated promo"):
        store.save(None, name="x", brief={**BRIEF, "mode": "live_demo"}, schedule={"kind": "daily", "time": "09:00"})
    with pytest.raises(routines.RoutineError, match="missed"):
        store.save(None, name="x", brief=BRIEF, schedule={"kind": "daily", "time": "09:00"}, missed_policy="later")
    r = make_routine(reg)
    assert r.describe() == "Every Monday at 09:00" and r.enabled and not r.auto_approve


def test_tick_marks_occurrence_handled_so_it_never_starts_twice(reg):
    r = make_routine(reg)
    sched = routines.Scheduler(reg)
    assert sched.tick(dt("2026-03-09 08:30")) == []
    due = sched.tick(dt("2026-03-09 09:00"))
    assert [x.id for x, _ in due] == [r.id]
    assert sched.tick(dt("2026-03-09 09:00")) == []          # the same occurrence is not due again
    assert [x.id for x, _ in sched.tick(dt("2026-03-16 09:01"))] == [r.id]   # next Monday


def test_missed_run_policies(reg):
    store = routines.RoutineStore(reg)
    once = make_routine(reg, missed_policy="run_once")
    skip = store.save(None, name="Skipper", brief=BRIEF, schedule={"kind": "weekly", "time": "09:00", "weekday": 0},
                      missed_policy="skip", now=dt("2026-03-09 08:00"))
    sched = routines.Scheduler(reg)
    due = sched.tick(dt("2026-03-12 10:00"))       # app opened on Thursday; Monday's 09:00 was missed
    assert [r.id for r, _ in due] == [once.id] and due[0][1].missed
    skipped = store.runs(skip.id)
    assert len(skipped) == 1 and skipped[0].status == "skipped" and "closed" in skipped[0].error
    assert sched.tick(dt("2026-03-12 10:05")) == []  # neither fires again for the same Monday


def test_disabled_routines_do_not_run_and_time_disabled_is_not_missed(reg):
    r = make_routine(reg)
    store = routines.RoutineStore(reg)
    store.set_enabled(r.id, False, now=dt("2026-03-09 08:00"))
    assert routines.Scheduler(reg).tick(dt("2026-03-09 09:30")) == []
    store.set_enabled(r.id, True, now=dt("2026-03-12 12:00"))   # switched on after Monday: nothing is "missed"
    assert routines.Scheduler(reg).tick(dt("2026-03-12 12:01")) == []


def test_one_off_routine_runs_once_then_disables_itself(reg):
    r = make_routine(reg, schedule={"kind": "once", "at": "2026-03-10T09:00"})
    sched = routines.Scheduler(reg)
    assert [x.id for x, _ in sched.tick(dt("2026-03-10 09:00"))] == [r.id]
    after = routines.RoutineStore(reg).get(r.id)
    assert not after.enabled
    assert sched.tick(dt("2026-03-11 09:00")) == []


def test_changed_schedule_counts_from_now(reg):
    r = make_routine(reg, now=dt("2026-03-01 08:00"))
    routines.RoutineStore(reg).save(r.id, name=r.name, brief=BRIEF, schedule={"kind": "daily", "time": "09:00"},
                                    now=dt("2026-03-10 10:00"))
    assert routines.Scheduler(reg).tick(dt("2026-03-10 10:30")) == []   # old Mondays are not replayed


def test_busy_routine_is_skipped_not_doubled(reg):
    r = make_routine(reg)
    sched = routines.Scheduler(reg)
    sched.inflight.add(r.id)
    assert sched.tick(dt("2026-03-09 09:00")) == []
    runs = routines.RoutineStore(reg).runs(r.id)
    assert runs[0].status == "skipped" and "still going" in runs[0].error


def test_interrupted_runs_are_marked_failed_on_start(reg):
    r = make_routine(reg)
    store = routines.RoutineStore(reg)
    store.start_run(r.id, None, "manual")
    assert store.interrupted_runs() == 1
    assert store.runs(r.id)[0].status == "failed"


# ---------------------------------------------------------------- running a routine
def test_run_creates_a_project_and_waits_for_script_approval(reg):
    c = concepts.ConceptStore(reg).save(name="Acme", tone="UNIQUE-TONE")
    r = make_routine(reg, concept_id=c.id)
    systems = []
    run_id = asyncio.run(routines.run_routine(reg, r, dt("2026-03-09 09:00"), trigger="manual",
                                              runner=scenario_agent(systems), now=dt("2026-03-09 09:00")))
    run = routines.RoutineStore(reg).runs(r.id)[0]
    assert run.id == run_id and run.status == "awaiting_approval" and run.trigger == "manual"
    assert run.cost_usd == pytest.approx(0.05)
    project = Project(run.project_id)
    brief = project.brief()
    assert brief.product_name == "Weekly update 2026-03-09" and brief.concept_id == c.id    # {date} filled in
    board = project.read_storyboard()
    assert board["status"] != "approved"                                  # the user still has to approve
    assert "UNIQUE-TONE" in systems[0]
    assert [x.project_id for x in routines.pending_approvals(reg)] == [project.id]
    assert routines.run_label(reg, run) == "waiting for approval"
    from scenecraft.core.pipeline import storyboard as sb
    sb.approve_all(board)
    project.write_storyboard(board)
    assert routines.pending_approvals(reg) == []
    assert routines.run_label(reg, run) == "script approved"


def test_run_records_agent_failures_without_raising(reg):
    r = make_routine(reg)

    async def broken(prompt, system, **kw):
        raise RuntimeError("agent offline")

    asyncio.run(routines.run_routine(reg, r, None, runner=broken))
    run = routines.RoutineStore(reg).runs(r.id)[0]
    assert run.status == "failed" and "agent offline" in run.error


def test_concept_logo_is_attached_to_routine_projects(reg, tmp_path):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme")
    logo = tmp_path / "l.png"
    logo.write_bytes(b"png")
    store.set_logo(c.id, logo)
    r = make_routine(reg, concept_id=c.id)
    asyncio.run(routines.run_routine(reg, r, None, runner=scenario_agent()))
    project = Project(routines.RoutineStore(reg).runs(r.id)[0].project_id)
    assert "logo.png" in project.brief().files


@pytest.mark.skipif(not (tools.find_tool("ffmpeg") and env_check.check_playwright().ok), reason="ffmpeg / Chromium missing")
def test_auto_approved_run_produces_the_video_and_updates_memory(reg):
    store = concepts.ConceptStore(reg)
    c = store.save(name="Acme", auto_memory=True)
    r = make_routine(reg, concept_id=c.id, auto_approve=True)
    html = ("<!doctype html><html><head><meta charset='utf-8'><style>html,body{width:1920px;height:1080px;margin:0;"
            "background:#223}h1{color:#fff;font-size:120px;animation:a calc(var(--d)*.3) both}"
            "@keyframes a{from{opacity:0}to{opacity:1}}</style></head><body><h1>Hi</h1></body></html>")

    async def fake(prompt, system, **kw):
        if kw.get("output_schema") is concepts.MEMORY_SCHEMA:
            data = {"summary": "Weekly update.", "facts": ["Keep it short."]}
        elif "html" in json.dumps(kw.get("output_schema") or {}):
            data = {"html": html}
        else:
            data = SCENES
        return agent.AgentResult(json.dumps(data), data, "x", 0.01, {}, 1)

    asyncio.run(routines.run_routine(reg, r, None, runner=fake))
    run = routines.RoutineStore(reg).runs(r.id)[0]
    assert run.status == "done", run.error
    assert (Project(run.project_id).dir / "output" / "final.mp4").exists()
    assert store.has_video_memory(c.id, run.project_id) and [m.text for m in store.memory(c.id, "fact")] == ["Keep it short."]


# ---------------------------------------------------------------- scheduler task wiring
def test_run_due_launches_tasks_and_clears_inflight(reg):
    r = make_routine(reg)

    async def go():
        sched = routines.Scheduler(reg, clock=lambda: dt("2026-03-09 09:00"), runner=scenario_agent())
        assert sched.run_due() == 1 and r.id in sched.inflight
        await asyncio.gather(*sched.tasks)
        return sched

    sched = asyncio.run(go())
    assert not sched.inflight
    assert routines.RoutineStore(reg).runs(r.id)[0].status == "awaiting_approval"
