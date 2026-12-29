"""Durable schedules.

The next due time is stored in SQLite. Creating a run and moving the schedule forward happen in one transaction with a
unique key per occurrence, so a crash or a second scheduler can never run the same occurrence twice.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import agents, db, events
from .engine import engine, transition
from .models import Agent, Event, Run, Schedule, Task

log = logging.getLogger("winchester.scheduler")
GRACE = timedelta(seconds=90)  # later than this counts as missed (Mac asleep or Winchester closed)
MAX_CATCH_UP = 10
TRIGGERS = {"run.completed": "A run finishes", "run.failed": "A run fails", "run.needs_review": "A result needs checking",
            "outcome.recorded": "You record an outcome", "goal.created": "A goal is created", "project.created": "A project is created",
            "artifact.created": "A document is saved"}


def local_to_utc(naive: datetime, tz: ZoneInfo) -> datetime:
    """Wall-clock time to UTC. Times skipped by a clock change move forward; repeated times use the first one."""
    return naive.replace(tzinfo=tz, fold=0).astimezone(UTC)


def next_time(kind: str, expr: str, timezone: str, after: datetime) -> datetime | None:
    tz = ZoneInfo(timezone)
    if kind == "once":
        at = datetime.fromisoformat(expr)
        at = at.astimezone(UTC) if at.tzinfo else local_to_utc(at, tz)
        return at if at > after else None
    if kind == "interval":
        return after + timedelta(seconds=int(expr))
    if kind == "cron":
        # Start early enough that a repeated autumn hour cannot hide a due time.
        it = croniter(expr, after.astimezone(tz).replace(tzinfo=None) - timedelta(hours=2))
        for _ in range(100_000):
            at = local_to_utc(it.get_next(datetime), tz)
            if at > after:
                return at
    return None


def validate(kind: str, expr: str, timezone: str) -> None:
    try:
        ZoneInfo(timezone)
    except (KeyError, ValueError) as e:
        raise ValueError("Use an IANA timezone, for example America/New_York.") from e
    if kind == "once":
        try:
            datetime.fromisoformat(expr)
        except ValueError as e:
            raise ValueError("Enter a date and time.") from e
        if next_time(kind, expr, timezone, db.now()) is None:
            raise ValueError("That time has already passed.")
    elif kind == "interval":
        if not expr.isdigit() or not 60 <= int(expr) <= 366 * 86400:
            raise ValueError("Repeat every minute at most, and every year at least.")
    elif kind == "cron":
        if len(expr.split()) != 5 or not croniter.is_valid(expr):
            raise ValueError("Enter five cron fields, for example 0 9 * * 1.")
        if next_time(kind, expr, timezone, db.now()) is None:
            raise ValueError("That pattern never happens.")
    elif kind == "event":
        if expr not in TRIGGERS:
            raise ValueError("Choose one of the listed events.")
    else:
        raise ValueError("Unknown schedule type.")


def fire(s: Session, sch: Schedule, key: str, scheduled_for: datetime, note: str = "") -> str | None:
    """Create the run for one occurrence. Returns None if that occurrence already has one."""
    if s.scalar(select(Run.id).where(Run.idempotency_key == key)):
        return None
    common = {"schedule_id": sch.id, "scheduled_for": scheduled_for, "idempotency_key": key, "auto_start": True, "goal_id": sch.goal_id}
    if sch.action == "agent":
        agent = s.get(Agent, sch.agent_id) if sch.agent_id else None
        try:
            if agent is None:
                raise agents.AgentError("The agent for this schedule no longer exists.")
            run = agents.run_agent(s, agent, sch.prompt or f"Scheduled run: {sch.name}", **common)
        except agents.AgentError as e:
            run = Run(kind="agent", title=sch.name, prompt=sch.prompt, agent_id=sch.agent_id, **common)
            s.add(run)
            s.flush()
            transition(s, run, "failed", str(e))
    elif sch.action == "review":
        run = Run(kind="review", title=sch.name, prompt="Report recorded outcomes", **common)
        s.add(run)
        s.flush()
        s.add(Task(run_id=run.id, key="review", title="Pipeline review", mission="Report recorded outcomes", kind="review"))
        transition(s, run, "running", "Review started")
    else:
        run = Run(kind="command", title=sch.name, prompt=sch.prompt, status="planning", **common)
        s.add(run)
        s.flush()
    sch.last_run_at = db.now()
    events.emit(s, "schedule.fired", f"{sch.name} started{note}", run.id, schedule_id=sch.id)
    return run.id


def tick(at: datetime | None = None) -> list[str]:
    """Fire everything due. Pure database work, so tests can call it with any clock."""
    at = at or db.now()
    launched: list[str] = []
    with db.session() as s:
        due = list(s.scalars(select(Schedule.id).where(Schedule.status == "active", Schedule.next_run_at <= at)))
        triggers = list(s.scalars(select(Schedule.id).where(Schedule.status == "active", Schedule.kind == "event")))
    for sid in due:
        try:
            launched += _fire_due(sid, at)
        except IntegrityError:
            log.warning("occurrence already claimed for %s", sid)
        except Exception:
            log.exception("schedule %s failed to fire", sid)
    for sid in triggers:
        try:
            launched += _fire_events(sid)
        except Exception:
            log.exception("trigger %s failed to fire", sid)
    return launched


def _fire_due(sid: str, at: datetime) -> list[str]:
    out = []
    with db.session() as s:
        sch = s.get(Schedule, sid)
        if sch is None or sch.status != "active" or sch.next_run_at is None or sch.next_run_at > at:
            return []
        occurrences, t = [], sch.next_run_at
        while t is not None and t <= at and len(occurrences) < 5000:
            occurrences.append(t)
            t = next_time(sch.kind, sch.expr, sch.timezone, t)
        if t is not None and t <= at:
            t = next_time(sch.kind, sch.expr, sch.timezone, at)
        on_time = [o for o in occurrences if at - o <= GRACE]
        missed = [o for o in occurrences if at - o > GRACE]
        run = {"skip": on_time, "run_once": on_time or missed[-1:], "run_all": (missed + on_time)[-MAX_CATCH_UP:]}[sch.missed_policy]
        for o in run:
            late = " (catching up on a missed time)" if o in missed else ""
            if rid := fire(s, sch, f"{sch.id}:{o.isoformat()}", o, late):
                out.append(rid)
        if skipped := len(occurrences) - len(run):
            events.emit(s, "schedule.missed", f"{sch.name}: skipped {skipped} missed time{'s' if skipped > 1 else ''}", schedule_id=sch.id, skipped=skipped)
        sch.next_run_at = t
        if t is None:
            sch.status = "done"
    return out


def _fire_events(sid: str) -> list[str]:
    """React to persisted events after this schedule's cursor. Work started by a trigger never triggers again."""
    out = []
    with db.session() as s:
        sch = s.get(Schedule, sid)
        if sch is None or sch.status != "active":
            return []
        newest = sch.event_cursor
        for e in s.scalars(select(Event).where(Event.id > sch.event_cursor, Event.type == sch.expr).order_by(Event.id).limit(20)):
            newest = e.id
            source = s.get(Run, e.run_id) if e.run_id else None
            origin = s.get(Schedule, source.schedule_id) if source and source.schedule_id else None
            if (origin and origin.kind == "event") or (source and source.kind == "agent_test"):
                continue
            if rid := fire(s, sch, f"{sch.id}:event:{e.id}", db.now()):
                out.append(rid)
        if newest != sch.event_cursor:
            sch.event_cursor = newest
    return out


def run_now(sid: str) -> str:
    with db.session() as s:
        sch = s.get(Schedule, sid)
        rid = fire(s, sch, f"{sch.id}:manual:{db.new_id('m')}", db.now(), " by hand")
    engine.launch(rid)
    return rid


def activate(s: Session, sch: Schedule) -> None:
    """Resume or (re)arm: compute from now, so time spent paused is not treated as missed."""
    sch.status = "active"
    if sch.kind == "event":
        sch.event_cursor = s.scalar(select(func.max(Event.id))) or 0
        sch.next_run_at = None
    else:
        sch.next_run_at = next_time(sch.kind, sch.expr, sch.timezone, db.now())
        if sch.next_run_at is None:
            raise ValueError("That time has already passed.")


async def loop() -> None:
    while True:
        try:
            for run_id in tick():
                engine.launch(run_id)
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(2)
