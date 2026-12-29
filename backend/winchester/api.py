"""HTTP API. Handlers are async so all database work happens on one thread."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timedelta
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select

from . import agents, bench, config, db, effects, events, memory, policy, providers, review, scheduler, secrets
from . import settings as settings_mod
from .contracts import AgentSpec
from .engine import FINAL, engine
from .models import (
    Agent,
    AgentTest,
    AgentVersion,
    Approval,
    Artifact,
    Benchmark,
    Connector,
    Event,
    Evidence,
    Goal,
    Memory,
    MemoryVersion,
    Message,
    Outcome,
    Preauthorization,
    Project,
    Run,
    Schedule,
    Skill,
    Task,
    ToolCall,
    WorkItem,
)
from .tools import all_tools, connectors

router = APIRouter(prefix="/api")
background: set[asyncio.Task] = set()


def spawn(coro) -> None:
    t = asyncio.create_task(coro)
    background.add(t)
    t.add_done_callback(background.discard)


def row(o, *skip: str) -> dict:
    out = {}
    for c in o.__table__.columns:
        if c.key not in skip:
            v = getattr(o, c.key)
            out[c.key] = v.isoformat() if isinstance(v, (date, datetime)) else v
    return out


def need(s, model, id: str):
    o = s.get(model, id)
    if o is None:
        raise HTTPException(404, "That no longer exists.")
    return o


# ---------------------------------------------------------------- home and events

@router.get("/health")
async def health():
    return {"ok": True, "app": "winchester"}


@router.get("/home")
async def home():
    week = db.now() - timedelta(days=7)
    with db.session() as s:
        goals = [row(g) | {"progress": review.goal_progress(s, g)} for g in
                 s.scalars(select(Goal).where(Goal.status == "active").order_by(Goal.created_at.desc()))]
        active = [row(r, "plan", "report") | {"tasks": _task_states(s, r.id)} for r in s.scalars(
            select(Run).where(Run.status.in_(["planning", "running", "waiting_approval", "verifying", "paused"]),
                              Run.kind != "agent_test").order_by(Run.created_at.desc()))]
        recent = [row(r, "plan", "report") | {"tasks": _task_states(s, r.id)} for r in s.scalars(
            select(Run).where(Run.status.in_(["completed"]), Run.kind != "agent_test").order_by(Run.finished_at.desc()).limit(4))]
        upcoming = [row(x) for x in s.scalars(select(Schedule).where(Schedule.status == "active", Schedule.next_run_at.is_not(None))
                                              .order_by(Schedule.next_run_at).limit(4))]
        def count(q):
            return s.scalar(select(func.count()).select_from(q.subquery()))
        activity = {"runs": count(select(Run.id).where(Run.created_at > week, Run.kind != "agent_test")),
                    "tasks": count(select(Task.id).where(Task.finished_at > week, Task.status == "done")),
                    "documents": count(select(Artifact.id).where(Artifact.created_at > week))}
        return {"goals": goals, "active": active, "recent": recent, "upcoming": upcoming,
                "blockers": review.blockers(s), "activity": activity}


def _task_states(s, run_id: str) -> list[dict]:
    return [{"title": t.title, "status": t.status} for t in
            s.scalars(select(Task).where(Task.run_id == run_id).order_by(Task.position))]


@router.get("/events")
async def list_events(before: int | None = None, type: str = "", run_id: str = "", limit: int = 60):
    with db.session() as s:
        q = select(Event).order_by(Event.id.desc()).limit(min(limit, 200))
        if before:
            q = q.where(Event.id < before)
        if type:
            q = q.where(Event.type.startswith(type, autoescape=True))
        if run_id:
            q = q.where(Event.run_id == run_id)
        return [events.serialize(e) for e in s.scalars(q)]


@router.get("/events/stream")
async def stream(request: Request, after: int | None = None):
    """Server-sent events with replay: reconnecting clients send Last-Event-ID and miss nothing."""
    header = request.headers.get("last-event-id", "")
    last = int(header) if header.isdigit() else after
    if last is None:
        with db.session() as s:
            last = s.scalar(select(func.max(Event.id))) or 0

    async def gen():
        cursor = last
        wake = events.bus.subscribe()
        try:
            yield ": connected\nretry: 1500\n\n"
            while not engine.closing:
                wake.clear()
                batch = events.after(cursor)
                for e in batch:
                    cursor = e["id"]
                    yield f"id: {e['id']}\ndata: {json.dumps(e)}\n\n"
                if batch:
                    continue
                try:
                    await asyncio.wait_for(wake.wait(), 15)
                except TimeoutError:
                    yield ": still here\n\n"
        finally:
            events.bus.unsubscribe(wake)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- runs

class CommandIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=8000)
    goal_id: str | None = None
    project_id: str | None = None
    auto_start: bool = False


@router.post("/runs", status_code=201)
async def create_run(body: CommandIn):
    with db.session() as s:
        if body.goal_id:
            need(s, Goal, body.goal_id)
        if body.project_id:
            p = need(s, Project, body.project_id)
            body.goal_id = body.goal_id or p.goal_id
        run = Run(kind="command", title=body.prompt[:80], prompt=body.prompt, goal_id=body.goal_id,
                  project_id=body.project_id, auto_start=body.auto_start, status="planning")
        s.add(run)
        s.flush()
        events.emit(s, "run.created", f"You asked: {body.prompt[:140]}", run.id)
        rid = run.id
    engine.launch(rid)
    return {"id": rid}


@router.get("/runs")
async def list_runs(goal_id: str = "", kind: str = "", limit: int = 50):
    with db.session() as s:
        q = select(Run).order_by(Run.created_at.desc()).limit(min(limit, 200))
        q = q.where(Run.kind == kind) if kind else q.where(Run.kind != "agent_test")
        if goal_id:
            q = q.where(Run.goal_id == goal_id)
        return [row(r, "plan", "report") | {"tasks": _task_states(s, r.id)} for r in s.scalars(q)]


@router.get("/runs/{id}")
async def get_run(id: str):
    with db.session() as s:
        run = need(s, Run, id)
        last = s.scalar(select(func.max(Event.id))) or 0
        return row(run) | {
            "last_event_id": last, "final": run.status in FINAL,
            "tasks": [row(t, "output_schema") | {"rendered": _rendered(t)} for t in s.scalars(select(Task).where(Task.run_id == id).order_by(Task.position))],
            "approvals": [row(a) for a in s.scalars(select(Approval).where(Approval.run_id == id).order_by(Approval.created_at))],
            "messages": [row(m) for m in s.scalars(select(Message).where(Message.run_id == id).order_by(Message.created_at))],
            "evidence": [row(e, "text") | {"excerpt": e.text[:300]} for e in s.scalars(select(Evidence).where(Evidence.run_id == id).order_by(Evidence.retrieved_at))],
            "artifacts": [row(a) for a in s.scalars(select(Artifact).where(Artifact.run_id == id).order_by(Artifact.created_at))],
            "tool_calls": [row(c, "idempotency_key") for c in s.scalars(select(ToolCall).where(ToolCall.run_id == id).order_by(ToolCall.started_at))],
        }


def _rendered(t: Task) -> str:
    if not t.output:
        return ""
    return t.output.get("body") or t.output["summary"] if t.kind in ("review", "review_schedule") else effects.render(t, t.output)


class AnswersIn(BaseModel):
    answers: dict[str, str]


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    task_key: str | None = None


@router.post("/runs/{id}/answers")
async def answer(id: str, body: AnswersIn):
    with db.session() as s:
        run = need(s, Run, id)
        known = {q["id"] for q in run.questions}
        if set(body.answers) - known:
            raise HTTPException(422, "That was not one of the questions.")
    engine.answer(id, {k: v.strip()[:2000] for k, v in body.answers.items() if v.strip()})
    return {"ok": True}


@router.post("/runs/{id}/replan")
async def replan(id: str, body: TextIn):
    with db.session() as s:
        need(s, Run, id)
    engine.replan(id, body.text)
    return {"ok": True}


@router.post("/runs/{id}/messages")
async def message(id: str, body: TextIn):
    with db.session() as s:
        need(s, Run, id)
    return {"id": engine.message(id, body.text, body.task_key)}


@router.post("/runs/{id}/{action}")
async def control(id: str, action: Literal["start", "pause", "resume", "cancel", "retry", "accept"]):
    with db.session() as s:
        need(s, Run, id)
    getattr(engine, action)(id)
    return {"ok": True}


# ---------------------------------------------------------------- approvals

class DecisionIn(BaseModel):
    approve: bool
    note: str = Field("", max_length=1000)


@router.get("/approvals")
async def approvals(status: str = "pending"):
    with db.session() as s:
        q = select(Approval, Run.title, Task.title).join(Run, Run.id == Approval.run_id).join(Task, Task.id == Approval.task_id)
        if status:
            q = q.where(Approval.status == status)
        return [row(a) | {"run_title": r, "task_title": t} for a, r, t in s.execute(q.order_by(Approval.created_at.desc()).limit(100))]


@router.post("/approvals/{id}")
async def decide(id: str, body: DecisionIn):
    with db.session() as s:
        need(s, Approval, id)
    engine.decide(id, body.approve, body.note)
    return {"ok": True}


class PreauthIn(BaseModel):
    tool: str
    match: dict = Field(min_length=1)
    uses: int = Field(1, ge=1, le=20)
    hours: int = Field(24, ge=1, le=24 * 30)


@router.get("/preauthorizations")
async def list_preauth():
    with db.session() as s:
        return [row(p) for p in s.scalars(select(Preauthorization).where(Preauthorization.expires_at > db.now(), Preauthorization.uses_left > 0))]


@router.post("/preauthorizations", status_code=201)
async def add_preauth(body: PreauthIn):
    t = all_tools().get(body.tool)
    if t is None or t.tier != "external":
        raise HTTPException(422, "Only connected external tools can be preauthorized.")
    if unknown := set(body.match) - set(t.schema.get("properties", {})):
        raise HTTPException(422, f"This tool has no input called {', '.join(sorted(unknown))}.")
    with db.session() as s:
        p = Preauthorization(tool=body.tool, match=body.match, uses_left=body.uses, expires_at=db.now() + timedelta(hours=body.hours))
        s.add(p)
        s.flush()
        events.emit(s, "approval.preauthorized", f"You preauthorized {body.tool}", preauthorization_id=p.id)
        return row(p)


@router.delete("/preauthorizations/{id}")
async def drop_preauth(id: str):
    with db.session() as s:
        s.delete(need(s, Preauthorization, id))
    return {"ok": True}


# ---------------------------------------------------------------- goals, outcomes, projects

class GoalIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    outcome: str = Field("", max_length=2000)
    metric: str = Field("", max_length=80)
    unit: str = Field("", max_length=40)
    target_value: float | None = Field(None, gt=0)
    period: Literal["total", "year", "month"] = "total"
    deadline: date | None = None
    constraints: str = Field("", max_length=4000)
    status: Literal["active", "paused", "achieved", "abandoned"] = "active"


@router.get("/goals")
async def goals():
    with db.session() as s:
        return [row(g) | {"progress": review.goal_progress(s, g)} for g in s.scalars(select(Goal).order_by(Goal.created_at.desc()))]


@router.post("/goals", status_code=201)
async def add_goal(body: GoalIn):
    with db.session() as s:
        g = Goal(**body.model_dump())
        s.add(g)
        s.flush()
        events.emit(s, "goal.created", f"Goal created: {g.title}", goal_id=g.id)
        return row(g)


@router.get("/goals/{id}")
async def goal(id: str):
    with db.session() as s:
        g = need(s, Goal, id)
        return row(g) | {
            "progress": review.goal_progress(s, g),
            "outcomes": [row(o) for o in s.scalars(select(Outcome).where(Outcome.goal_id == id).order_by(Outcome.occurred_on.desc(), Outcome.created_at.desc()))],
            "projects": [row(p) for p in s.scalars(select(Project).where(Project.goal_id == id).order_by(Project.created_at.desc()))],
            "runs": [row(r, "plan", "report") | {"tasks": _task_states(s, r.id)} for r in s.scalars(select(Run).where(Run.goal_id == id).order_by(Run.created_at.desc()).limit(20))]}


@router.put("/goals/{id}")
async def edit_goal(id: str, body: GoalIn):
    with db.session() as s:
        g = need(s, Goal, id)
        for k, v in body.model_dump().items():
            setattr(g, k, v)
        events.emit(s, "goal.updated", f"Goal updated: {g.title}", goal_id=g.id)
        return row(g)


@router.delete("/goals/{id}")
async def delete_goal(id: str):
    with db.session() as s:
        g = need(s, Goal, id)
        events.emit(s, "goal.deleted", "A goal was deleted", goal_id=g.id)
        s.delete(g)
    return {"ok": True}


class OutcomeIn(BaseModel):
    kind: Literal["conversation", "proposal", "customer", "revenue", "cost", "other"]
    value: float = Field(1, gt=0)
    occurred_on: date
    note: str = Field("", max_length=1000)
    evidence: str = Field("", max_length=1000)
    project_id: str | None = None


@router.post("/goals/{id}/outcomes", status_code=201)
async def add_outcome(id: str, body: OutcomeIn):
    if body.occurred_on > db.now().date() + timedelta(days=1):
        raise HTTPException(422, "Outcomes are things that already happened. Choose today or earlier.")
    with db.session() as s:
        need(s, Goal, id)
        o = Outcome(goal_id=id, **body.model_dump())
        s.add(o)
        s.flush()
        events.emit(s, "outcome.recorded", f"You recorded: {review.KINDS[o.kind].lower()}, {o.value:g}", goal_id=id, outcome_id=o.id)
        return row(o)


@router.delete("/outcomes/{id}")
async def delete_outcome(id: str):
    with db.session() as s:
        o = need(s, Outcome, id)
        events.emit(s, "outcome.removed", f"You removed an outcome: {review.KINDS[o.kind].lower()}, {o.value:g}", goal_id=o.goal_id)
        s.delete(o)
    return {"ok": True}


class ProjectIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    summary: str = Field("", max_length=4000)
    goal_id: str | None = None
    status: Literal["active", "paused", "done"] = "active"
    start_date: date | None = None
    due_date: date | None = None


def _project(s, p: Project) -> dict:
    items = list(s.scalars(select(WorkItem).where(WorkItem.project_id == p.id).order_by(WorkItem.position, WorkItem.created_at)))
    goal = s.get(Goal, p.goal_id) if p.goal_id else None
    return row(p) | {"goal_title": goal.title if goal else None, "items": [row(i) for i in items]}


@router.get("/projects")
async def projects():
    with db.session() as s:
        return [_project(s, p) for p in s.scalars(select(Project).order_by(Project.created_at.desc()))]


@router.post("/projects", status_code=201)
async def add_project(body: ProjectIn):
    with db.session() as s:
        if body.goal_id:
            need(s, Goal, body.goal_id)
        p = Project(**body.model_dump())
        s.add(p)
        s.flush()
        events.emit(s, "project.created", f"Project created: {p.title}", project_id=p.id)
        return _project(s, p)


@router.get("/projects/{id}")
async def project(id: str):
    with db.session() as s:
        p = need(s, Project, id)
        return _project(s, p) | {"artifacts": [row(a) for a in s.scalars(select(Artifact).where(Artifact.project_id == id).order_by(Artifact.created_at.desc()))]}


@router.put("/projects/{id}")
async def edit_project(id: str, body: ProjectIn):
    with db.session() as s:
        p = need(s, Project, id)
        if body.goal_id:
            need(s, Goal, body.goal_id)
        for k, v in body.model_dump().items():
            setattr(p, k, v)
        events.emit(s, "project.updated", f"Project updated: {p.title}", project_id=p.id)
        return _project(s, p)


@router.delete("/projects/{id}")
async def delete_project(id: str):
    with db.session() as s:
        s.delete(need(s, Project, id))
        events.emit(s, "project.deleted", "A project was deleted", project_id=id)
    return {"ok": True}


class ItemIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    detail: str = Field("", max_length=4000)
    owner: Literal["user", "agent"] = "user"
    status: Literal["todo", "doing", "done"] = "todo"
    due_date: date | None = None


@router.post("/projects/{id}/items", status_code=201)
async def add_item(id: str, body: ItemIn):
    with db.session() as s:
        need(s, Project, id)
        n = s.scalar(select(func.count()).select_from(WorkItem).where(WorkItem.project_id == id)) or 0
        i = WorkItem(project_id=id, position=n, **body.model_dump())
        s.add(i)
        s.flush()
        events.emit(s, "item.created", f"Added: {i.title}", project_id=id)
        return row(i)


@router.put("/items/{id}")
async def edit_item(id: str, body: ItemIn):
    with db.session() as s:
        i = need(s, WorkItem, id)
        done = body.status == "done" and i.status != "done"
        for k, v in body.model_dump().items():
            setattr(i, k, v)
        events.emit(s, "item.done" if done else "item.updated", f"{'Done' if done else 'Updated'}: {i.title}", project_id=i.project_id)
        return row(i)


@router.delete("/items/{id}")
async def delete_item(id: str):
    with db.session() as s:
        i = need(s, WorkItem, id)
        events.emit(s, "item.deleted", f"Removed: {i.title}", project_id=i.project_id)
        s.delete(i)
    return {"ok": True}


# ---------------------------------------------------------------- artifacts

@router.get("/artifacts/{id}", response_class=PlainTextResponse)
async def artifact(id: str):
    with db.session() as s:
        a = need(s, Artifact, id)
        try:
            return PlainTextResponse(effects.read_artifact(a), headers={"X-Content-Type-Options": "nosniff"})
        except FileNotFoundError as e:
            raise HTTPException(410, "The file is missing from the artifacts folder.") from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e


# ---------------------------------------------------------------- agents

def _agent(s, a: Agent, full: bool = False) -> dict:
    versions = list(s.scalars(select(AgentVersion).where(AgentVersion.agent_id == a.id).order_by(AgentVersion.version.desc())))
    out = row(a) | {"versions": [], "spec": versions[0].spec, "latest_version": versions[0].version}
    for v in versions if full else versions[:1]:
        tests = list(s.scalars(select(AgentTest).where(AgentTest.version_id == v.id).order_by(AgentTest.created_at.desc()).limit(5)))
        out["versions"].append(row(v) | {"tested": agents.passing_test(s, v) is not None,
                                         "tests": [row(t) | {"current": t.spec_hash == v.spec_hash} for t in tests]})
    if full:
        out["runs"] = [row(r, "plan") for r in s.scalars(select(Run).where(Run.agent_id == a.id, Run.kind == "agent").order_by(Run.created_at.desc()).limit(10))]
    return out


@router.get("/agents")
async def list_agents():
    with db.session() as s:
        return [_agent(s, a) for a in s.scalars(select(Agent).order_by(Agent.created_at.desc()))]


@router.post("/agents/draft")
async def draft_agent(body: TextIn):
    spec, simulated = await agents.draft_spec(settings_mod.load(), body.text)
    return {"spec": spec.model_dump(), "simulated": simulated}


@router.post("/agents", status_code=201)
async def add_agent(spec: AgentSpec):
    with db.session() as s:
        return _agent(s, agents.create(s, spec), True)


@router.get("/agents/{id}")
async def get_agent(id: str):
    with db.session() as s:
        return _agent(s, need(s, Agent, id), True)


@router.put("/agents/{id}")
async def edit_agent(id: str, spec: AgentSpec):
    with db.session() as s:
        a = need(s, Agent, id)
        agents.edit(s, a, spec)
        return _agent(s, a, True)


@router.post("/agents/{id}/run", status_code=201)
async def run_agent(id: str, body: TextIn):
    with db.session() as s:
        rid = agents.run_agent(s, need(s, Agent, id), body.text).id
    engine.launch(rid)
    return {"id": rid}


@router.post("/agents/{id}/clone", status_code=201)
async def clone_agent(id: str):
    with db.session() as s:
        spec = AgentSpec.model_validate(agents.latest(s, need(s, Agent, id).id).spec)
        spec.name = f"{spec.name[:70]} copy"
        return _agent(s, agents.create(s, spec), True)


@router.post("/agents/{id}/versions/{version}/{action}")
async def agent_version(id: str, version: int, action: Literal["test", "publish", "deploy"]):
    with db.session() as s:
        a = need(s, Agent, id)
        if action == "test":
            test_id = agents.start_test(s, a, version).id
        elif action == "publish":
            agents.publish(s, a, version)
        else:
            agents.deploy(s, a, version, settings_mod.load())
    if action == "test":
        spawn(agents.execute_test(test_id))
    return {"ok": True}


@router.post("/agents/{id}/{action}")
async def agent_status(id: str, action: Literal["pause", "resume", "retire"]):
    with db.session() as s:
        agents.set_status(s, need(s, Agent, id), action)
    return {"ok": True}


# ---------------------------------------------------------------- schedules

class ScheduleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["once", "interval", "cron", "event"]
    expr: str = Field(min_length=1, max_length=120)
    timezone: str = ""
    action: Literal["command", "agent", "review"] = "command"
    prompt: str = Field("", max_length=8000)
    agent_id: str | None = None
    goal_id: str | None = None
    missed_policy: Literal["skip", "run_once", "run_all"] = "run_once"


def _check_schedule(s, body: ScheduleIn) -> None:
    body.timezone = body.timezone or settings_mod.load().timezone
    scheduler.validate(body.kind, body.expr, body.timezone)
    if body.action == "command" and len(body.prompt.strip()) < 3:
        raise ValueError("Say what Winchester should do.")
    if body.action == "agent" and need(s, Agent, body.agent_id or "").status != "deployed":
        raise ValueError("Choose a deployed agent.")
    if body.goal_id:
        need(s, Goal, body.goal_id)


def _schedule(s, x: Schedule) -> dict:
    runs = list(s.scalars(select(Run).where(Run.schedule_id == x.id).order_by(Run.created_at.desc()).limit(8)))
    return row(x) | {"runs": [row(r, "plan") for r in runs]}


@router.get("/schedules")
async def schedules():
    with db.session() as s:
        return {"schedules": [_schedule(s, x) for x in s.scalars(select(Schedule).order_by(Schedule.created_at.desc()))],
                "triggers": scheduler.TRIGGERS, "timezone": settings_mod.load().timezone}


@router.post("/schedules", status_code=201)
async def add_schedule(body: ScheduleIn):
    with db.session() as s:
        _check_schedule(s, body)
        x = Schedule(**body.model_dump())
        s.add(x)
        scheduler.activate(s, x)
        s.flush()
        events.emit(s, "schedule.created", f"Scheduled: {x.name}", schedule_id=x.id)
        return _schedule(s, x)


@router.put("/schedules/{id}")
async def edit_schedule(id: str, body: ScheduleIn):
    with db.session() as s:
        x = need(s, Schedule, id)
        _check_schedule(s, body)
        paused = x.status == "paused"
        for k, v in body.model_dump().items():
            setattr(x, k, v)
        scheduler.activate(s, x)
        if paused:
            x.status = "paused"
        events.emit(s, "schedule.updated", f"Schedule changed: {x.name}", schedule_id=x.id)
        return _schedule(s, x)


@router.post("/schedules/{id}/{action}")
async def schedule_action(id: str, action: Literal["pause", "resume", "run"]):
    with db.session() as s:
        x = need(s, Schedule, id)
        if action == "pause":
            x.status = "paused"
        elif action == "resume":
            scheduler.activate(s, x)
        if action != "run":
            events.emit(s, f"schedule.{action}d", f"{x.name} {action}d", schedule_id=id)
    return {"run_id": scheduler.run_now(id)} if action == "run" else {"ok": True}


@router.delete("/schedules/{id}")
async def delete_schedule(id: str):
    with db.session() as s:
        x = need(s, Schedule, id)
        events.emit(s, "schedule.deleted", f"Schedule deleted: {x.name}", schedule_id=id)
        s.delete(x)
    return {"ok": True}


# ---------------------------------------------------------------- memory

class MemoryIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=20_000)
    scope: Literal["profile", "goal", "project", "episode", "knowledge", "agent"] = "knowledge"
    scope_ref: str | None = None
    sensitivity: Literal["public", "personal", "sensitive"] = "personal"
    pinned: bool = False


@router.get("/memory")
async def list_memory(q: str = "", scope: str = "", standing: str = ""):
    with db.session() as s:
        rows = memory.search(s, q, 200) if q.strip() else list(s.scalars(select(Memory).order_by(Memory.pinned.desc(), Memory.updated_at.desc()).limit(500)))
        return [memory.serialize(m) for m in rows if (not scope or m.scope == scope) and (not standing or m.standing == standing)]


@router.get("/memory/export")
async def export_memory():
    with db.session() as s:
        return {"exported_at": db.now().isoformat(), "memories": [
            memory.serialize(m) | {"history": [row(v, "id", "memory_id") for v in s.scalars(select(MemoryVersion).where(MemoryVersion.memory_id == m.id).order_by(MemoryVersion.version))]}
            for m in s.scalars(select(Memory).order_by(Memory.created_at))]}


@router.post("/memory", status_code=201)
async def add_memory(body: MemoryIn):
    with db.session() as s:
        return memory.serialize(memory.create(s, **body.model_dump(), source="user", standing="confirmed", confidence=1.0))


@router.get("/memory/{id}/history")
async def memory_history(id: str):
    with db.session() as s:
        need(s, Memory, id)
        return [row(v) for v in s.scalars(select(MemoryVersion).where(MemoryVersion.memory_id == id).order_by(MemoryVersion.version.desc()))]


@router.put("/memory/{id}")
async def edit_memory(id: str, body: MemoryIn):
    with db.session() as s:
        m = need(s, Memory, id)
        changes = {k: v for k, v in body.model_dump().items() if getattr(m, k) != v}
        if "title" in changes or "content" in changes:  # the user wrote this wording, so they stand behind it
            changes |= {"standing": "confirmed", "confidence": 1.0}
        return memory.serialize(memory.update(s, m, changes) if changes else m)


@router.post("/memory/{id}/confirm")
async def confirm_memory(id: str):
    with db.session() as s:
        return memory.serialize(memory.update(s, need(s, Memory, id), {"standing": "confirmed", "confidence": 1.0}))


class MergeIn(BaseModel):
    other_id: str


@router.post("/memory/{id}/merge")
async def merge_memory(id: str, body: MergeIn):
    if id == body.other_id:
        raise HTTPException(422, "Choose two different memories.")
    with db.session() as s:
        return memory.serialize(memory.merge(s, need(s, Memory, id), need(s, Memory, body.other_id)))


@router.delete("/memory/{id}")
async def delete_memory(id: str):
    with db.session() as s:
        s.delete(need(s, Memory, id))
        events.emit(s, "memory.deleted", "A memory was deleted", memory_id=id)
    return {"ok": True}


# ---------------------------------------------------------------- skills, tools, connectors

class SkillIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field("", max_length=400)
    instructions: str = Field(min_length=5, max_length=20_000)


@router.get("/tools")
async def tools():
    return [{"name": t.name, "description": t.description, "tier": t.tier, "egress": t.egress, "untrusted": t.untrusted,
             "connector": t.connector, "schema": t.schema} for t in all_tools().values()]


@router.get("/skills")
async def skills():
    with db.session() as s:
        return [row(k) for k in s.scalars(select(Skill).order_by(Skill.name))]


def _unique_name(s, model, name: str, id: str = "") -> None:
    other = s.scalar(select(model).where(model.name == name))
    if other and other.id != id:
        raise HTTPException(409, "That name is already used.")


@router.post("/skills", status_code=201)
async def add_skill(body: SkillIn):
    with db.session() as s:
        _unique_name(s, Skill, body.name)
        k = Skill(**body.model_dump())
        s.add(k)
        s.flush()
        events.emit(s, "skill.created", f"Skill added: {k.name}", skill_id=k.id)
        return row(k)


@router.put("/skills/{id}")
async def edit_skill(id: str, body: SkillIn):
    with db.session() as s:
        k = need(s, Skill, id)
        if k.name != body.name:
            raise HTTPException(422, "Agents refer to skills by name, so the name cannot change.")
        k.description, k.instructions = body.description, body.instructions
        events.emit(s, "skill.updated", f"Skill changed: {k.name}", skill_id=k.id)
        return row(k)


@router.delete("/skills/{id}")
async def delete_skill(id: str):
    with db.session() as s:
        k = need(s, Skill, id)
        users = [a.name for a in s.scalars(select(Agent).where(Agent.status != "retired")) if k.name in agents.latest(s, a.id).spec.get("skills", [])]
        if users:
            raise HTTPException(409, f"Still used by {', '.join(users)}.")
        events.emit(s, "skill.deleted", f"Skill deleted: {k.name}")
        s.delete(k)
    return {"ok": True}


class ConnectorIn(BaseModel):
    kind: Literal["mcp_stdio", "mcp_http", "openclaw", "webhook"]
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,30}$")
    command: str = Field("", max_length=1000)
    url: str = Field("", max_length=2000)
    secret_env: str = Field("", pattern=r"^[A-Z_][A-Z0-9_]*$|^$")
    field: str = Field("text", max_length=40)
    secret: str = Field("", max_length=4000)


@router.get("/connectors")
async def list_connectors():
    with db.session() as s:
        return [row(c) | {"has_secret": secrets.has(connectors.secret_name(c.id))} for c in s.scalars(select(Connector).order_by(Connector.name))]


@router.post("/connectors", status_code=201)
async def add_connector(body: ConnectorIn):
    cfg: dict = {}
    if body.kind == "mcp_stdio":
        if not body.command.strip():
            raise HTTPException(422, "Enter the command that starts the server.")
        cfg = {"command": body.command.strip(), "secret_env": body.secret_env}
    elif body.kind == "webhook":
        body.secret = connectors.check_url(body.url)  # webhook addresses are credentials, so they go to the Keychain
        cfg = {"field": body.field or "text"}
    else:
        cfg = {"url": connectors.check_url(body.url)}
    with db.session() as s:
        _unique_name(s, Connector, body.name)
        if body.name in ("web", "memory", "workspace"):
            raise HTTPException(422, "That name is reserved.")
        c = Connector(kind=body.kind, name=body.name, config=cfg)
        s.add(c)
        s.flush()
        events.emit(s, "connector.added", f"Connector added: {c.name}", connector_id=c.id)
        cid = c.id
        if body.secret:
            secrets.put(connectors.secret_name(cid), body.secret)
    await connectors.check(cid)
    with db.session() as s:
        return row(need(s, Connector, cid))


@router.post("/connectors/{id}/check")
async def check_connector(id: str):
    with db.session() as s:
        need(s, Connector, id)
    await connectors.check(id)
    with db.session() as s:
        return row(need(s, Connector, id))


class ConnectorToolIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    enabled: bool
    tier: Literal["read", "draft", "reversible_write", "external"] = "external"
    description: str = Field("", max_length=500)


@router.put("/connectors/{id}/tools")
async def set_connector_tool(id: str, body: ConnectorToolIn):
    with db.session() as s:
        c = need(s, Connector, id)
        found = next((t for t in c.tools if t["name"] == body.name), None)
        if found is None:
            if c.kind != "openclaw":  # OpenClaw has no HTTP tool listing, so its tools are named by the user
                raise HTTPException(404, "This connector has no such tool.")
            found = {"name": body.name, "description": body.description, "input_schema": {"type": "object"}}
        if body.enabled and policy.effective_tier(body.name, body.tier, True) == "high_impact":
            raise HTTPException(422, "This looks like a money or contract tool, which Winchester does not support.")
        tier = "external" if c.kind == "webhook" else body.tier
        c.tools = [t for t in c.tools if t["name"] != body.name] + [{**found, "enabled": body.enabled, "tier": tier}]
        events.emit(s, "connector.tool_changed", f"{c.name}.{body.name}: {'on' if body.enabled else 'off'}", connector_id=id, tier=tier)
        return row(c)


@router.post("/connectors/{id}/{action}")
async def toggle_connector(id: str, action: Literal["enable", "disable"]):
    with db.session() as s:
        c = need(s, Connector, id)
        c.enabled = action == "enable"
        events.emit(s, f"connector.{action}d", f"{c.name} {action}d", connector_id=id)
        return row(c)


@router.delete("/connectors/{id}")
async def delete_connector(id: str):
    with db.session() as s:
        c = need(s, Connector, id)
        events.emit(s, "connector.deleted", f"Connector deleted: {c.name}", connector_id=id)
        s.delete(c)
    secrets.delete(connectors.secret_name(id))
    return {"ok": True}


# ---------------------------------------------------------------- settings and models

SECRETS = {"provider:anthropic", "provider:openai", "search:brave"}


@router.get("/settings")
async def get_settings():
    return {"settings": settings_mod.load().model_dump(), "secrets": {k: secrets.has(k) for k in sorted(SECRETS)},
            "data_folder": str(config.home())}


@router.put("/settings")
async def put_settings(body: settings_mod.Settings):
    before = settings_mod.load()
    after = settings_mod.save(body)
    changed = [k for k in type(after).model_fields if getattr(before, k) != getattr(after, k)]
    if changed:
        with db.session() as s:
            events.emit(s, "settings.changed", f"Settings changed: {', '.join(k.replace('_', ' ') for k in changed)}", fields=changed)
    return {"settings": after.model_dump()}


class SecretIn(BaseModel):
    value: str = Field(min_length=8, max_length=4000)


@router.put("/secrets/{name}")
async def put_secret(name: str, body: SecretIn):
    if name not in SECRETS:
        raise HTTPException(404, "Unknown key.")
    secrets.put(name, body.value.strip())
    return {"saved": secrets.has(name)}


@router.delete("/secrets/{name}")
async def delete_secret(name: str):
    if name not in SECRETS:
        raise HTTPException(404, "Unknown key.")
    secrets.delete(name)
    return {"saved": secrets.has(name)}


@router.get("/models")
async def models():
    settings = settings_mod.load()
    out: dict = {"ollama": {"running": False, "models": []}, "roles": {}}
    try:
        out["ollama"] = {"running": True, "models": await providers.ollama_models(settings)}
    except httpx.HTTPError:
        pass
    for name in ("planner", "worker", "reviewer"):
        try:
            t = await providers.resolve(settings, getattr(settings.roles, name))
            blocked = settings.local_only and not t.is_local
            out["roles"][name] = {"ok": not blocked, "provider": t.provider, "model": t.model, "local": t.is_local,
                                  "problem": "Local-only mode blocks this cloud model." if blocked else ""}
        except providers.ProviderError as e:
            out["roles"][name] = {"ok": False, "provider": getattr(settings.roles, name).provider, "model": "", "local": None, "problem": str(e)}
    with db.session() as s:
        out["benchmarks"] = [row(b) for b in s.scalars(select(Benchmark).order_by(Benchmark.created_at.desc()).limit(10))]
    return out


class BenchIn(BaseModel):
    model: str


@router.post("/models/measure", status_code=201)
async def measure(body: BenchIn):
    settings = settings_mod.load()
    target = await providers.resolve(settings, settings_mod.RoleModel(provider="ollama", model=body.model))
    policy.check_model(settings, is_local=target.is_local, label=target.label)
    with db.session() as s:
        if s.scalar(select(Benchmark.id).where(Benchmark.status == "running")):
            raise HTTPException(409, "A measurement is already running.")
        b = Benchmark(provider="ollama", model=target.model)
        s.add(b)
        s.flush()
        bid = b.id
    spawn(bench.run(bid, settings, target))
    return {"id": bid}


def validation_message(e: ValidationError) -> str:
    err = e.errors()[0]
    where = ".".join(str(x) for x in err["loc"])
    return re.sub(r"^Value error, ", "", err["msg"]) + (f" ({where})" if where else "")
