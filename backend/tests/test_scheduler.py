"""Durability of schedules: due times, restarts, missed-run policy, idempotency and event triggers."""
from datetime import timedelta

import pytest
from conftest import go
from sqlalchemy import select

from winchester import config, db, events, scheduler
from winchester.engine import engine
from winchester.models import Run, Schedule


def add(**kw):
    with db.session() as s:
        x = Schedule(**{"name": "S", "kind": "interval", "expr": "3600", "action": "review", "next_run_at": db.now()} | kw)
        s.add(x)
        s.flush()
        return x.id


def sched(id):
    with db.session() as s:
        return s.get(Schedule, id)


def runs():
    with db.session() as s:
        return list(s.scalars(select(Run).order_by(Run.scheduled_for)))


def test_fires_once_and_moves_on():
    sid = add()
    due = sched(sid).next_run_at
    at = due + timedelta(seconds=1)
    assert len(scheduler.tick(at)) == 1 and scheduler.tick(at) == []
    assert sched(sid).next_run_at == due + timedelta(hours=1) and runs()[0].scheduled_for == due


def test_same_occurrence_cannot_run_twice_even_if_the_clock_is_rewound():
    sid = add()
    due = sched(sid).next_run_at
    scheduler.tick(due)
    with db.session() as s:
        s.get(Schedule, sid).next_run_at = due
    assert scheduler.tick(due) == [] and len(runs()) == 1


@pytest.mark.parametrize("policy,count", [("skip", 0), ("run_once", 1), ("run_all", 5)])
def test_missed_runs_after_downtime(policy, count):
    start = db.now() - timedelta(hours=4, minutes=30)
    sid = add(missed_policy=policy, next_run_at=start)
    db.init_db(config.db_path())  # restart: only what is on disk survives
    assert len(scheduler.tick()) == count
    assert sched(sid).next_run_at > db.now()
    if policy == "run_once":
        assert runs()[0].scheduled_for == start + timedelta(hours=4)


def test_long_downtime_is_capped():
    sid = add(expr="60", missed_policy="run_all", next_run_at=db.now() - timedelta(days=30))
    assert len(scheduler.tick()) == scheduler.MAX_CATCH_UP and sched(sid).next_run_at > db.now()


def test_once_finishes_and_paused_does_not_fire():
    at = db.now()
    one, two = add(kind="once", expr=at.isoformat(), next_run_at=at), add(status="paused")
    scheduler.tick()
    assert sched(one).status == "done" and sched(two).last_run_at is None and len(runs()) == 1
    with db.session() as s:
        x = s.get(Schedule, two)
        scheduler.activate(s, x)
    assert sched(two).next_run_at > db.now()  # time spent paused is not "missed"


def test_event_trigger_fires_once_without_loops():
    sid = add(kind="event", expr="run.completed", next_run_at=None)

    async def main():
        with db.session() as s:
            events.emit(s, "run.completed", "x")
        first = scheduler.tick()
        assert len(first) == 1
        engine.launch(first[0])
        await engine.wait(first[0])
        assert scheduler.tick() == [] and scheduler.tick() == []  # its own completion does not retrigger it
    go(main())
    assert len(runs()) == 1 and runs()[0].status == "completed" and sched(sid).event_cursor > 0


def test_missing_agent_is_reported_not_hidden():
    add(action="agent", agent_id=None)
    scheduler.tick()
    assert runs()[0].status == "failed" and "no longer exists" in runs()[0].status_detail


def test_validation():
    for bad in [("cron", "* * *"), ("cron", "0 0 31 2 *"), ("interval", "5"), ("once", "2020-01-01T00:00"), ("event", "x"), ("once", "soon")]:
        with pytest.raises(ValueError):
            scheduler.validate(*bad, "UTC")
    scheduler.validate("cron", "0 9 * * 1", "Europe/London")


def test_repeating_requests_do_not_pile_up_goals():
    from conftest import use_mock

    from winchester.models import Goal
    use_mock()

    async def main():
        add(action="command", prompt="Grow my newsletter to 500 readers in 6 months")
        [rid] = scheduler.tick(db.now() + timedelta(seconds=1))
        engine.launch(rid)
        await engine.wait(rid)
        with db.session() as s:
            assert s.get(Run, rid).intent["kind"] == "goal" and not list(s.scalars(select(Goal)))
    go(main())
