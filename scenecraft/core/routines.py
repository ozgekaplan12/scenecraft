"""Routines: recurring or one-off productions that run from a brief template while the app is open.

Schedule math is pure (``next_after`` / ``evaluate``) and takes the clock as an argument so it can be tested.
The ``Scheduler`` evaluates every enabled routine, marks occurrences as handled *before* starting a run (so one
occurrence can never start twice) and applies the missed-run policy:

* ``run_once`` - if the app was closed when a run was due, run once now (never once per missed occurrence)
* ``skip``     - a run that is overdue by more than the grace period is dropped

Times are the computer's local time. Runs create a normal project and use the normal Production pipeline.
"""
from __future__ import annotations

import asyncio
import calendar
import json
import sqlite3
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from scenecraft.core import agent, concepts
from scenecraft.core.registry import MODES, Registry

KINDS = ("once", "daily", "weekly", "monthly")
POLICIES = ("run_once", "skip")
ROUTINE_MODES = ("animated", "slides")   # live demo needs a per-project password and clips needs uploads
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
GRACE = timedelta(minutes=10)            # a run this close to its time counts as on time
TICK_SECONDS = 30
BRIEF_FIELDS = ("mode", "duration", "product_name", "topics", "url", "audience", "voice", "subtitles", "transcript",
                "audio_description", "language", "script", "concept_id")
FMT = "%Y-%m-%dT%H:%M:%S"

AWAITING, RUNNING_, DONE_, FAILED_, SKIPPED_ = "awaiting_approval", "running", "done", "failed", "skipped"


class RoutineError(ValueError):
    """User-facing validation error."""


# ---- schedule math ---------------------------------------------------------------------------
def _hm(s: dict[str, Any]) -> tuple[int, int]:
    try:
        h, m = str(s["time"]).split(":")
        h, m = int(h), int(m)
    except (KeyError, ValueError):
        raise RoutineError("Enter the time as HH:MM.") from None
    if not (0 <= h < 24 and 0 <= m < 60):
        raise RoutineError("Enter the time as HH:MM.")
    return h, m


def validate_schedule(s: dict[str, Any]) -> dict[str, Any]:
    kind = s.get("kind")
    if kind not in KINDS:
        raise RoutineError("Choose how often the routine runs.")
    if kind == "once":
        try:
            datetime.strptime(str(s.get("at", "")), "%Y-%m-%dT%H:%M")
        except ValueError:
            raise RoutineError("Enter the date and time of the run.") from None
        return {"kind": "once", "at": s["at"]}
    h, m = _hm(s)
    out: dict[str, Any] = {"kind": kind, "time": f"{h:02d}:{m:02d}"}
    if kind == "weekly":
        wd = s.get("weekday")
        if not isinstance(wd, int) or not 0 <= wd <= 6:
            raise RoutineError("Choose a weekday.")
        out["weekday"] = wd
    if kind == "monthly":
        day = s.get("day")
        if not isinstance(day, int) or not 1 <= day <= 31:
            raise RoutineError("Choose a day of the month (1-31).")
        out["day"] = day
    return out


def next_after(s: dict[str, Any], after: datetime) -> datetime | None:
    """First occurrence strictly after `after` (None when a one-off run is already in the past)."""
    kind = s["kind"]
    if kind == "once":
        at = datetime.strptime(s["at"], "%Y-%m-%dT%H:%M")
        return at if at > after else None
    h, m = _hm(s)
    if kind == "daily":
        cand = after.replace(hour=h, minute=m, second=0, microsecond=0)
        return cand if cand > after else cand + timedelta(days=1)
    if kind == "weekly":
        day = after.replace(hour=h, minute=m, second=0, microsecond=0)
        for _ in range(8):
            if day.weekday() == s["weekday"] and day > after:
                return day
            day += timedelta(days=1)
    if kind == "monthly":
        y, mo = after.year, after.month
        for _ in range(14):
            d = min(s["day"], calendar.monthrange(y, mo)[1])   # "31st" runs on the last day of short months
            cand = datetime(y, mo, d, h, m)
            if cand > after:
                return cand
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return None


@dataclass
class Decision:
    action: str                       # 'wait' | 'run' | 'skip'
    scheduled_for: datetime | None = None
    missed: bool = False              # the run is late (the app was closed or busy at its time)
    handled_until: datetime | None = None
    finished: bool = False            # a one-off routine has no occurrences left


def evaluate(schedule: dict[str, Any], last_handled: datetime, now: datetime, policy: str = "run_once",
             grace: timedelta = GRACE) -> Decision:
    """What to do with a routine right now. Every occurrence in (last_handled, now] collapses into one decision."""
    latest, cur = None, last_handled
    for _ in range(100_000):
        nxt = next_after(schedule, cur)
        if nxt is None or nxt > now:
            break
        latest, cur = nxt, nxt
    if latest is None:
        return Decision("wait")
    once = schedule["kind"] == "once"
    late = now - latest > grace
    if late and policy == "skip":
        return Decision("skip", latest, True, latest, once)
    return Decision("run", latest, late, latest, once)


# ---- store -----------------------------------------------------------------------------------
@dataclass
class Routine:
    id: str
    name: str
    concept_id: str
    brief: dict[str, Any]
    schedule: dict[str, Any]
    enabled: bool
    auto_approve: bool
    missed_policy: str
    last_handled: datetime
    created: datetime

    def describe(self) -> str:
        s = self.schedule
        if s["kind"] == "once":
            return "Once, " + s["at"].replace("T", " ")
        if s["kind"] == "daily":
            return f"Every day at {s['time']}"
        if s["kind"] == "weekly":
            return f"Every {WEEKDAYS[s['weekday']]} at {s['time']}"
        return f"Monthly on day {s['day']} at {s['time']}"


@dataclass
class Run:
    id: int
    routine_id: str
    scheduled_for: str
    started: str
    finished: str
    project_id: str
    status: str
    cost_usd: float
    error: str
    trigger: str


def _dt(text: str) -> datetime:
    return datetime.strptime(text, FMT)


def _clean_brief(brief: dict[str, Any]) -> dict[str, Any]:
    from scenecraft.core.projects import Brief, BriefError

    data = {k: brief[k] for k in BRIEF_FIELDS if k in brief}
    if data.get("mode") not in ROUTINE_MODES:
        raise RoutineError("Routines support the Animated promo and Slide deck templates.")
    data.setdefault("duration", 60)
    data.setdefault("topics", "")
    data.setdefault("product_name", "")
    try:
        Brief(**_fill_dates(data, datetime.now())).validate()
    except BriefError as exc:
        raise RoutineError(str(exc)) from None
    return data


def _fill_dates(brief: dict[str, Any], when: datetime) -> dict[str, Any]:
    """{date} in the product name / topics / script becomes the run date (e.g. 'Weekly update {date}')."""
    stamp = when.strftime("%Y-%m-%d")
    out = dict(brief)
    for k in ("product_name", "topics", "script"):
        if isinstance(out.get(k), str):
            out[k] = out[k].replace("{date}", stamp)
    return out


class RoutineStore:
    def __init__(self, reg: Registry):
        self.db = reg.db

    @staticmethod
    def _row(r: sqlite3.Row) -> Routine:
        return Routine(r["id"], r["name"], r["concept_id"], json.loads(r["brief_json"]), json.loads(r["schedule_json"]),
                       bool(r["enabled"]), bool(r["auto_approve"]), r["missed_policy"],
                       _dt(r["last_handled"] or r["created"]), _dt(r["created"]))

    def list(self) -> list[Routine]:
        return [self._row(r) for r in self.db.execute("SELECT * FROM routines ORDER BY created, rowid")]

    def get(self, routine_id: str) -> Routine | None:
        r = self.db.execute("SELECT * FROM routines WHERE id=?", (routine_id,)).fetchone()
        return self._row(r) if r else None

    def require(self, routine_id: str) -> Routine:
        r = self.get(routine_id)
        if r is None:
            raise RoutineError("Routine not found.")
        return r

    def save(self, routine_id: str | None, *, name: str, brief: dict[str, Any], schedule: dict[str, Any],
             concept_id: str = "", auto_approve: bool = False, missed_policy: str = "run_once",
             enabled: bool = True, now: datetime | None = None) -> Routine:
        if not name.strip():
            raise RoutineError("A routine needs a name.")
        if missed_policy not in POLICIES:
            raise RoutineError("Choose what happens to missed runs.")
        schedule = validate_schedule(schedule)
        brief = _clean_brief({**brief, "concept_id": concept_id})
        now = now or datetime.now()
        stamp = now.strftime(FMT)
        with self.db:
            if routine_id is None:
                routine_id = uuid.uuid4().hex[:12]
                self.db.execute(
                    "INSERT INTO routines(id,name,concept_id,brief_json,schedule_json,enabled,auto_approve,missed_policy,"
                    "last_handled,created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (routine_id, name.strip(), concept_id, json.dumps(brief, ensure_ascii=False), json.dumps(schedule),
                     int(enabled), int(auto_approve), missed_policy, stamp, stamp))
            else:
                self.require(routine_id)
                # a changed schedule starts counting from now, so old occurrences are never treated as missed
                self.db.execute(
                    "UPDATE routines SET name=?,concept_id=?,brief_json=?,schedule_json=?,enabled=?,auto_approve=?,"
                    "missed_policy=?,last_handled=? WHERE id=?",
                    (name.strip(), concept_id, json.dumps(brief, ensure_ascii=False), json.dumps(schedule),
                     int(enabled), int(auto_approve), missed_policy, stamp, routine_id))
        return self.require(routine_id)

    def set_enabled(self, routine_id: str, enabled: bool, now: datetime | None = None) -> None:
        self.require(routine_id)
        # time spent disabled is not "missed": counting restarts when the routine is switched on
        with self.db:
            self.db.execute("UPDATE routines SET enabled=?,last_handled=? WHERE id=?",
                            (int(enabled), (now or datetime.now()).strftime(FMT), routine_id))

    def mark_handled(self, routine_id: str, until: datetime, disable: bool = False) -> None:
        with self.db:
            self.db.execute("UPDATE routines SET last_handled=?,enabled=CASE WHEN ? THEN 0 ELSE enabled END WHERE id=?",
                            (until.strftime(FMT), int(disable), routine_id))

    def delete(self, routine_id: str) -> None:
        self.require(routine_id)
        with self.db:
            self.db.execute("DELETE FROM routines WHERE id=?", (routine_id,))

    # ---- runs ----
    def start_run(self, routine_id: str, scheduled_for: datetime | None, trigger: str, status: str = RUNNING_,
                  error: str = "") -> int:
        with self.db:
            cur = self.db.execute(
                "INSERT INTO routine_runs(routine_id,scheduled_for,started,status,trigger,error) VALUES(?,?,?,?,?,?)",
                (routine_id, scheduled_for.strftime(FMT) if scheduled_for else "", time.strftime(FMT), status, trigger, error))
        return cur.lastrowid

    def finish_run(self, run_id: int, status: str, project_id: str = "", cost: float = 0.0, error: str = "") -> None:
        with self.db:
            self.db.execute("UPDATE routine_runs SET status=?,project_id=?,cost_usd=?,error=?,finished=? WHERE id=?",
                            (status, project_id, round(cost, 4), error[:400], time.strftime(FMT), run_id))

    def runs(self, routine_id: str | None = None, limit: int = 30) -> list[Run]:
        q, args = "SELECT * FROM routine_runs", ()
        if routine_id:
            q, args = q + " WHERE routine_id=?", (routine_id,)
        rows = self.db.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit))
        return [Run(**dict(r)) for r in rows]

    def interrupted_runs(self) -> int:
        """Runs left 'running' by a previous app session are marked failed (they cannot still be running)."""
        with self.db:
            cur = self.db.execute("UPDATE routine_runs SET status='failed',error='The app was closed during this run.',"
                                  "finished=? WHERE status='running'", (time.strftime(FMT),))
        return cur.rowcount


def pending_approvals(reg: Registry) -> list[Run]:
    """Routine runs whose script is waiting for the user (the sidebar badge counts these)."""
    from scenecraft.core.projects import BriefError, Project

    out = []
    for run in RoutineStore(reg).runs(limit=200):
        if run.status != AWAITING or not run.project_id:
            continue
        try:
            board = Project(run.project_id).read_storyboard()
        except BriefError:
            continue
        if board is not None and board.get("status") != "approved":
            out.append(run)
    return out


def run_label(reg: Registry, run: Run) -> str:
    """Display status: an awaiting run whose script has since been approved reads 'script approved'."""
    if run.status == AWAITING and run.project_id and run not in pending_approvals(reg):
        return "script approved"
    return {AWAITING: "waiting for approval", RUNNING_: "running", DONE_: "done", FAILED_: "failed",
            SKIPPED_: "skipped"}.get(run.status, run.status)


# ---- running one routine ---------------------------------------------------------------------
def _project_cost(project) -> float:
    return round(sum(float(e.get("cost_usd") or 0) for e in project.read_log() if e["event"] in ("usage", "agent_usage")), 4)


async def run_routine(reg: Registry, routine: Routine, scheduled_for: datetime | None = None, *,
                      trigger: str = "schedule", runner=agent.run_session, now: datetime | None = None,
                      prod_hook: Callable[[Any, bool], None] | None = None) -> int:
    """Create a project from the template, write its script and (if auto_approve) produce the video.
    Returns the run id. Failures are recorded on the run, never raised."""
    from scenecraft.core.pipeline import production as prodmod
    from scenecraft.core.pipeline import scenario
    from scenecraft.core.pipeline import storyboard as sb
    from scenecraft.core.projects import Brief, Project

    store = RoutineStore(reg)
    run_id = store.start_run(routine.id, scheduled_for, trigger)
    project = None
    try:
        data = _fill_dates(routine.brief, now or datetime.now())
        data["concept_id"] = routine.concept_id
        uploads: dict[str, Any] = {}
        cstore = concepts.ConceptStore(reg)
        concept = cstore.get(routine.concept_id) if routine.concept_id else None
        if concept and concept.logo_path() and concept.logo_path().exists():
            uploads[concept.logo] = concept.logo_path()
        project = Project.create(Brief(**data), uploads=uploads)
        await scenario.generate_storyboard(reg, project, runner=runner)
        if not routine.auto_approve:
            store.finish_run(run_id, AWAITING, project.id, _project_cost(project))
            return run_id
        board = project.read_storyboard()
        sb.approve_all(board)
        project.write_storyboard(board)
        prod = prodmod.Production(reg, project, runner=runner)
        if prod_hook:
            prod_hook(prod, True)
        try:
            await prod.run()
        finally:
            if prod_hook:
                prod_hook(prod, False)
        if prod.state["status"] != "done":
            store.finish_run(run_id, FAILED_, project.id, _project_cost(project), prod.state.get("error") or "Production did not finish.")
            return run_id
        if concept and concept.auto_memory:
            try:
                await concepts.update_memory(reg, project, runner=runner)
            except Exception as exc:  # the video is done; a failed memory note must not fail the run
                project.log("memory_failed", error=str(exc)[:200])
        store.finish_run(run_id, DONE_, project.id, _project_cost(project))
    except Exception as exc:
        store.finish_run(run_id, FAILED_, project.id if project else "", _project_cost(project) if project else 0.0, str(exc))
    return run_id


# ---- scheduler -------------------------------------------------------------------------------
@dataclass
class Scheduler:
    reg: Registry
    clock: Callable[[], datetime] = datetime.now
    runner: Callable[..., Any] = agent.run_session
    prod_hook: Callable[[Any, bool], None] | None = None
    inflight: set[str] = field(default_factory=set)
    tasks: set[asyncio.Task] = field(default_factory=set)

    def tick(self, now: datetime | None = None) -> list[tuple[Routine, Decision]]:
        """Evaluate every enabled routine. Occurrences are marked handled here (before any run starts);
        the returned list holds the routines that should run now. Skipped runs are recorded in the history."""
        now = now or self.clock()
        store = RoutineStore(self.reg)
        due: list[tuple[Routine, Decision]] = []
        for r in store.list():
            if not r.enabled:
                continue
            d = evaluate(r.schedule, r.last_handled, now, r.missed_policy)
            if d.action == "wait":
                continue
            store.mark_handled(r.id, d.handled_until or now, disable=d.finished)
            if d.action == "skip":
                store.start_run(r.id, d.scheduled_for, "schedule", SKIPPED_, "Missed while the app was closed.")
                continue
            if r.id in self.inflight:
                store.start_run(r.id, d.scheduled_for, "schedule", SKIPPED_, "The previous run was still going.")
                continue
            due.append((r, d))
        return due

    def launch(self, routine: Routine, scheduled_for: datetime | None, trigger: str = "schedule") -> asyncio.Task | None:
        if routine.id in self.inflight:
            return None
        self.inflight.add(routine.id)

        async def go() -> None:
            try:
                await run_routine(self.reg, routine, scheduled_for, trigger=trigger, runner=self.runner,
                                  now=self.clock(), prod_hook=self.prod_hook)
            finally:
                self.inflight.discard(routine.id)

        task = asyncio.get_running_loop().create_task(go())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def run_due(self, now: datetime | None = None) -> int:
        due = self.tick(now)
        for r, d in due:
            self.launch(r, d.scheduled_for)
        return len(due)

    async def loop(self) -> None:
        RoutineStore(self.reg).interrupted_runs()
        while True:
            try:
                self.run_due()
            except Exception:  # the scheduler must survive any single bad routine
                pass
            await asyncio.sleep(TICK_SECONDS)
