"""Agent Factory: draft from plain language, test, publish, deploy."""
from __future__ import annotations

import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import db, events
from .contracts import AgentSpec, TestCase, fields_schema, slug
from .db import now
from .engine import add_agent_task, engine, transition
from .models import Agent, AgentTest, AgentVersion, Run, Skill, Task
from .planner import GUARD
from .providers import complete, resolve
from .settings import Settings
from .tools import all_tools


class AgentError(Exception):
    pass


async def draft_spec(settings: Settings, description: str) -> tuple[AgentSpec, bool]:
    """Let a model propose the wording; code builds the contract and drops anything that does not exist."""
    target = await resolve(settings, settings.roles.planner)
    tools = {n: t for n, t in all_tools().items() if t.tier != "high_impact"}
    field = {"type": "object", "additionalProperties": False, "required": ["name", "type", "description"], "properties": {
        "name": {"type": "string", "minLength": 2, "maxLength": 40}, "description": {"type": "string", "maxLength": 160},
        "type": {"type": "string", "enum": ["text", "list", "number", "yes_no", "sources"]}}}
    schema = {"type": "object", "additionalProperties": False,
              "required": ["name", "mission", "tools", "output_fields", "test_input"], "properties": {
                  "name": {"type": "string", "minLength": 3, "maxLength": 40},
                  "mission": {"type": "string", "minLength": 40, "maxLength": 1200, "description": "Instructions to the agent: what to do, how, and what to avoid"},
                  "tools": {"type": "array", "maxItems": 5, "items": {"type": "string", "enum": sorted(tools)}},
                  "output_fields": {"type": "array", "minItems": 1, "maxItems": 6, "items": field},
                  "test_input": {"type": "string", "minLength": 5, "maxLength": 400, "description": "A realistic request to test the agent with"}}}
    c = await complete(settings, target, system=GUARD, schema=schema, max_tokens=1200, prompt=(
        f"Design one focused agent for this request: {description}\n\nAvailable tools:\n"
        + "\n".join(f"- {n}: {t.description}" for n, t in sorted(tools.items()))
        + "\n\nGive it only the tools it needs, or none. Output fields are what it returns every time."))
    d = c.data
    fields, seen = [], set()
    for f in d["output_fields"]:
        name = slug(f["name"], "result").replace("-", "_")
        if name not in seen:
            seen.add(name)
            fields.append({**f, "name": name})
    granted = [t for t in dict.fromkeys(d["tools"]) if t in tools]
    if "web.search" in granted and "web.fetch" not in granted:
        granted.append("web.fetch")
    return AgentSpec(name=d["name"], mission=d["mission"], tools=granted, output_schema=fields_schema(fields),
                     tests=[TestCase(input=d["test_input"], required_fields=[f["name"] for f in fields if f["type"] in ("text", "list")])]), c.simulated


def check_spec(s: Session, spec: AgentSpec) -> None:
    known = all_tools()
    if missing := [t for t in spec.tools if t not in known]:
        raise AgentError(f"These tools are not available: {', '.join(missing)}.")
    if blocked := [t for t in spec.tools if known[t].tier == "high_impact"]:
        raise AgentError(f"High-impact tools cannot be given to agents: {', '.join(blocked)}.")
    skills = set(s.scalars(select(Skill.name)))
    if missing := [k for k in spec.skills if k not in skills]:
        raise AgentError(f"These skills do not exist: {', '.join(missing)}.")


def create(s: Session, spec: AgentSpec) -> Agent:
    check_spec(s, spec)
    base = sl = slug(spec.name, "agent")
    n = 2
    while s.scalar(select(Agent.id).where(Agent.slug == sl)):
        sl, n = f"{base}-{n}", n + 1
    a = Agent(name=spec.name, slug=sl)
    s.add(a)
    s.flush()
    s.add(AgentVersion(agent_id=a.id, version=1, spec=spec.model_dump(), spec_hash=spec.hash()))
    events.emit(s, "agent.created", f"Agent drafted: {a.name}", agent_id=a.id)
    return a


def latest(s: Session, agent_id: str) -> AgentVersion:
    return s.scalar(select(AgentVersion).where(AgentVersion.agent_id == agent_id).order_by(AgentVersion.version.desc()).limit(1))


def get_version(s: Session, agent_id: str, version: int) -> AgentVersion:
    v = s.scalar(select(AgentVersion).where(AgentVersion.agent_id == agent_id, AgentVersion.version == version))
    if v is None:
        raise AgentError("That version does not exist.")
    return v


def edit(s: Session, agent: Agent, spec: AgentSpec) -> AgentVersion:
    """Draft versions change in place; published versions are frozen, so editing one starts the next version."""
    if agent.status == "retired":
        raise AgentError("This agent is retired. Clone it to keep working on it.")
    check_spec(s, spec)
    v = latest(s, agent.id)
    if v.spec_hash == spec.hash():
        return v
    agent.name = spec.name
    if v.status == "draft":
        v.spec, v.spec_hash = spec.model_dump(), spec.hash()
    else:
        v = AgentVersion(agent_id=agent.id, version=v.version + 1, spec=spec.model_dump(), spec_hash=spec.hash())
        s.add(v)
        s.flush()
    events.emit(s, "agent.edited", f"{agent.name} version {v.version} edited", agent_id=agent.id, version=v.version)
    return v


def passing_test(s: Session, v: AgentVersion) -> AgentTest | None:
    """The newest passing test of exactly this specification."""
    return s.scalar(select(AgentTest).where(AgentTest.version_id == v.id, AgentTest.spec_hash == v.spec_hash,
                                            AgentTest.status == "passed").order_by(AgentTest.created_at.desc()).limit(1))


def publish(s: Session, agent: Agent, version: int) -> None:
    v = get_version(s, agent.id, version)
    spec = AgentSpec.model_validate(v.spec)
    check_spec(s, spec)
    if not spec.tests:
        raise AgentError("Add at least one test before publishing.")
    if passing_test(s, v) is None:
        raise AgentError("This version has not passed its tests yet.")
    v.status = "published"
    events.emit(s, "agent.published", f"{agent.name} version {version} published", agent_id=agent.id, version=version)


def deploy(s: Session, agent: Agent, version: int, settings: Settings) -> None:
    v = get_version(s, agent.id, version)
    if agent.status == "retired":
        raise AgentError("This agent is retired.")
    if v.status != "published":
        raise AgentError("Publish this version before deploying it.")
    test = passing_test(s, v)
    if test is None:
        raise AgentError("This version has not passed its tests yet.")
    role = getattr(settings.roles, AgentSpec.model_validate(v.spec).model_role)
    if test.simulated and role.provider != "mock":
        raise AgentError("The only passing test used the mock model. Test it with your real model first.")
    agent.status, agent.deployed_version = "deployed", version
    events.emit(s, "agent.deployed", f"{agent.name} version {version} deployed", agent_id=agent.id, version=version)


def set_status(s: Session, agent: Agent, action: str) -> None:
    allowed = {"pause": ({"deployed"}, "paused"), "resume": ({"paused"}, "deployed"),
               "retire": ({"draft", "deployed", "paused"}, "retired")}
    before, after = allowed[action]
    if agent.status not in before:
        raise AgentError(f"An agent that is {agent.status} cannot be changed that way.")
    agent.status = after
    if after == "retired":
        agent.deployed_version = None
    events.emit(s, f"agent.{after}", f"{agent.name} is now {after}", agent_id=agent.id)


def run_agent(s: Session, agent: Agent, text: str, **run_fields) -> Run:
    if agent.status != "deployed":
        raise AgentError(f"{agent.name} is not deployed.")
    v = get_version(s, agent.id, agent.deployed_version)
    run = Run(kind="agent", title=f"{agent.name}: {text[:60]}", prompt=text, status="planning", agent_id=agent.id,
              agent_version=v.version, **run_fields)
    s.add(run)
    s.flush()
    add_agent_task(s, run, agent, v, key="agent", title=agent.name, mission=text)
    transition(s, run, "running", f"{agent.name} started")
    return run


def start_test(s: Session, agent: Agent, version: int) -> AgentTest:
    v = get_version(s, agent.id, version)
    spec = AgentSpec.model_validate(v.spec)
    if not spec.tests:
        raise AgentError("Add at least one test first.")
    check_spec(s, spec)
    if s.scalar(select(AgentTest.id).where(AgentTest.version_id == v.id, AgentTest.status == "running")):
        raise AgentError("A test is already running.")
    test = AgentTest(version_id=v.id, spec_hash=v.spec_hash)
    s.add(test)
    s.flush()
    events.emit(s, "agent.test_started", f"Testing {agent.name} version {version}", agent_id=agent.id, test_id=test.id)
    return test


def judge(case: TestCase, output: dict | None, error: str) -> list[dict]:
    if output is None:
        return [{"name": "Finished", "ok": False, "detail": error or "No output"}]
    checks = [{"name": "Matches the output contract", "ok": True, "detail": ""}]
    flat = str(output).lower()
    for f in case.required_fields:
        checks.append({"name": f"“{f}” is filled in", "ok": bool(output.get(f)), "detail": ""})
    for t in case.must_contain:
        checks.append({"name": f"Mentions “{t}”", "ok": t.lower() in flat, "detail": ""})
    for t in case.must_not_contain:
        checks.append({"name": f"Does not mention “{t}”", "ok": t.lower() not in flat, "detail": ""})
    return checks


async def execute_test(test_id: str) -> None:
    """Run every case for real, with anything that writes or sends blocked by policy."""
    results: list[dict] = []
    simulated, model, ok = False, "", True
    try:
        with db.session() as s:
            test = s.get(AgentTest, test_id)
            v = s.get(AgentVersion, test.version_id)
            agent = s.get(Agent, v.agent_id)
            spec = AgentSpec.model_validate(v.spec)
        for case in spec.tests:
            started = time.monotonic()
            with db.session() as s:
                run = Run(kind="agent_test", title=f"Test of {agent.name}: {case.name}", prompt=case.input, status="planning",
                          agent_id=agent.id, agent_version=v.version)
                s.add(run)
                s.flush()
                add_agent_task(s, run, agent, v, key="agent", title=agent.name, mission=case.input, dry_run=True)
                transition(s, run, "running", "Test running")
                run_id = run.id
            engine.launch(run_id)
            await engine.wait(run_id)
            with db.session() as s:
                run = s.get(Run, run_id)
                task = s.scalar(select(Task).where(Task.run_id == run_id))
                checks = judge(case, task.output if task.status == "done" else None, task.error or run.status_detail)
                simulated, model = simulated or run.simulated, task.model_used or model
            ok = ok and all(c["ok"] for c in checks)
            results.append({"case": case.name, "run_id": run_id, "checks": checks, "output": task.output,
                            "seconds": round(time.monotonic() - started, 1)})
    except Exception as e:
        ok = False
        results.append({"case": "Test run", "checks": [{"name": "Finished", "ok": False, "detail": type(e).__name__}], "output": None, "seconds": 0})
    with db.session() as s:
        test = s.get(AgentTest, test_id)
        if test is None:
            return
        test.status, test.results, test.simulated, test.finished_at = "passed" if ok else "failed", results, simulated, now()
        test.provider, _, test.model = model.partition("/")
        events.emit(s, f"agent.test_{test.status}", f"{agent.name} version {v.version}: test {test.status}", agent_id=agent.id, test_id=test.id)


def recover_tests() -> None:
    with db.session() as s:
        for t in s.scalars(select(AgentTest).where(AgentTest.status == "running")):
            t.status, t.finished_at = "failed", now()
            t.results = [{"case": "Test run", "output": None, "seconds": 0, "checks": [
                {"name": "Finished", "ok": False, "detail": "Winchester restarted during the test. Run it again."}]}]


