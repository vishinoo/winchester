"""Database tables. SQLite is the source of truth for every piece of Winchester state."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.ext.mutable import MutableDict, MutableList
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, UTCDateTime, new_id, now


def pk(prefix: str):
    return mapped_column(String(40), primary_key=True, default=lambda: new_id(prefix))


def jdict():
    return mapped_column(MutableDict.as_mutable(JSON), default=dict)


def jlist():
    return mapped_column(MutableList.as_mutable(JSON), default=list)


def fk(target: str, ondelete: str = "SET NULL", **kw):
    return mapped_column(ForeignKey(target, ondelete=ondelete), **kw)


class Stamped:
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict | list | str | int | bool | None] = mapped_column(JSON)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    type: Mapped[str] = mapped_column(String(80), index=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    run_id: Mapped[str | None] = mapped_column(String(40), index=True)
    data: Mapped[dict] = jdict()
    __table_args__ = {"sqlite_autoincrement": True}


class Goal(Stamped, Base):
    __tablename__ = "goals"
    id: Mapped[str] = pk("goal")
    title: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text, default="")
    metric: Mapped[str] = mapped_column(String(80), default="")
    unit: Mapped[str] = mapped_column(String(40), default="")
    target_value: Mapped[float | None] = mapped_column(Float)
    period: Mapped[str] = mapped_column(String(20), default="total")  # total | year | month
    deadline: Mapped[date | None] = mapped_column(Date)
    timeframe: Mapped[str] = mapped_column(Text, default="")
    constraints: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="active")


class Project(Stamped, Base):
    __tablename__ = "projects"
    id: Mapped[str] = pk("proj")
    goal_id: Mapped[str | None] = fk("goals.id")
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="active")
    start_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    source_task_id: Mapped[str | None] = mapped_column(String(40), unique=True)


class WorkItem(Stamped, Base):
    __tablename__ = "work_items"
    id: Mapped[str] = pk("item")
    project_id: Mapped[str] = fk("projects.id", "CASCADE", index=True)
    title: Mapped[str] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(Text, default="")
    owner: Mapped[str] = mapped_column(String(20), default="user")
    status: Mapped[str] = mapped_column(String(20), default="todo")
    due_date: Mapped[date | None] = mapped_column(Date)
    position: Mapped[int] = mapped_column(Integer, default=0)


class Outcome(Base):
    """A real-world result. Only the user creates these; agents never do."""

    __tablename__ = "outcomes"
    id: Mapped[str] = pk("out")
    goal_id: Mapped[str | None] = fk("goals.id", "CASCADE", index=True)
    project_id: Mapped[str | None] = fk("projects.id")
    kind: Mapped[str] = mapped_column(String(40))
    value: Mapped[float] = mapped_column(Float, default=1)
    occurred_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Agent(Stamped, Base):
    __tablename__ = "agents"
    id: Mapped[str] = pk("agt")
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|deployed|paused|retired
    deployed_version: Mapped[int | None] = mapped_column(Integer)


class AgentVersion(Base):
    __tablename__ = "agent_versions"
    id: Mapped[str] = pk("agv")
    agent_id: Mapped[str] = fk("agents.id", "CASCADE", index=True)
    version: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict] = jdict()
    spec_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|published
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    __table_args__ = (UniqueConstraint("agent_id", "version"),)


class AgentTest(Base):
    __tablename__ = "agent_tests"
    id: Mapped[str] = pk("tst")
    version_id: Mapped[str] = fk("agent_versions.id", "CASCADE", index=True)
    spec_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|passed|failed
    provider: Mapped[str] = mapped_column(String(40), default="")
    model: Mapped[str] = mapped_column(String(120), default="")
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    results: Mapped[list] = jlist()
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Schedule(Stamped, Base):
    __tablename__ = "schedules"
    id: Mapped[str] = pk("sch")
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20))  # once|interval|cron|event
    expr: Mapped[str] = mapped_column(Text)  # ISO time | seconds | cron | event type
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    action: Mapped[str] = mapped_column(String(20), default="command")  # command|agent|review
    prompt: Mapped[str] = mapped_column(Text, default="")
    agent_id: Mapped[str | None] = fk("agents.id")
    goal_id: Mapped[str | None] = fk("goals.id")
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|paused|done
    missed_policy: Mapped[str] = mapped_column(String(20), default="run_once")  # skip|run_once|run_all
    next_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    event_cursor: Mapped[int] = mapped_column(Integer, default=0)
    source_task_id: Mapped[str | None] = mapped_column(String(40), unique=True)


class Run(Stamped, Base):
    __tablename__ = "runs"
    id: Mapped[str] = pk("run")
    kind: Mapped[str] = mapped_column(String(20), default="command")  # command|agent|agent_test|review
    title: Mapped[str] = mapped_column(Text)
    prompt: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), index=True, default="planning")
    status_detail: Mapped[str] = mapped_column(Text, default="")
    auto_start: Mapped[bool] = mapped_column(Boolean, default=False)
    intent: Mapped[dict] = jdict()
    questions: Mapped[list] = jlist()
    answers: Mapped[dict] = jdict()
    plan: Mapped[dict] = jdict()
    verification: Mapped[dict] = jdict()
    report: Mapped[str] = mapped_column(Text, default="")
    goal_id: Mapped[str | None] = fk("goals.id", index=True)
    project_id: Mapped[str | None] = fk("projects.id")
    agent_id: Mapped[str | None] = fk("agents.id", index=True)
    agent_version: Mapped[int | None] = mapped_column(Integer)
    schedule_id: Mapped[str | None] = fk("schedules.id", index=True)
    scheduled_for: Mapped[datetime | None] = mapped_column(UTCDateTime)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float, default=0)  # None once a price is unknown
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = pk("task")
    run_id: Mapped[str] = fk("runs.id", "CASCADE", index=True)
    key: Mapped[str] = mapped_column(String(60))
    position: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(Text)
    mission: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(40), default="text")
    agent_id: Mapped[str | None] = fk("agents.id")
    agent_version: Mapped[int | None] = mapped_column(Integer)
    instructions: Mapped[str] = mapped_column(Text, default="")
    depends_on: Mapped[list] = jlist()
    tools: Mapped[list] = jlist()
    memory_scopes: Mapped[list] = jlist()
    output_schema: Mapped[dict] = jdict()
    permission: Mapped[str] = mapped_column(String(20), default="draft")
    model_role: Mapped[str] = mapped_column(String(20), default="worker")
    max_steps: Mapped[int] = mapped_column(Integer, default=6)
    min_tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    deadline_seconds: Mapped[int] = mapped_column(Integer, default=600)
    token_budget: Mapped[int] = mapped_column(Integer, default=60000)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    error: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    transcript: Mapped[list] = jlist()
    pending_action: Mapped[dict | None] = mapped_column(JSON)
    output: Mapped[dict | None] = mapped_column(JSON)
    context_manifest: Mapped[dict] = jdict()
    tainted: Mapped[bool] = mapped_column(Boolean, default=False)
    model_used: Mapped[str] = mapped_column(String(160), default="")
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    active_seconds: Mapped[float] = mapped_column(Float, default=0)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    __table_args__ = (UniqueConstraint("run_id", "key"),)


class ToolCall(Base):
    """Audit log and idempotency ledger for every tool invocation."""

    __tablename__ = "tool_calls"
    id: Mapped[str] = pk("call")
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True)
    run_id: Mapped[str | None] = fk("runs.id", "CASCADE", index=True)
    task_id: Mapped[str | None] = fk("tasks.id", "CASCADE")
    tool: Mapped[str] = mapped_column(String(160))
    tier: Mapped[str] = mapped_column(String(30))
    args: Mapped[dict] = jdict()
    decision: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="started")  # started|ok|error|unknown|blocked
    result: Mapped[dict | None] = mapped_column(JSON)
    readback: Mapped[str] = mapped_column(Text, default="")
    approval_id: Mapped[str | None] = mapped_column(String(40))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[str] = pk("apr")
    run_id: Mapped[str] = fk("runs.id", "CASCADE", index=True)
    task_id: Mapped[str] = fk("tasks.id", "CASCADE")
    tool: Mapped[str] = mapped_column(String(160))
    tier: Mapped[str] = mapped_column(String(30))
    args: Mapped[dict] = jdict()
    action_hash: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Preauthorization(Base):
    """Narrow, expiring permission for one external tool with exact argument constraints."""

    __tablename__ = "preauthorizations"
    id: Mapped[str] = pk("pre")
    tool: Mapped[str] = mapped_column(String(160))
    match: Mapped[dict] = jdict()
    uses_left: Mapped[int] = mapped_column(Integer, default=1)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = pk("msg")
    run_id: Mapped[str] = fk("runs.id", "CASCADE", index=True)
    task_key: Mapped[str | None] = mapped_column(String(60))
    sender: Mapped[str] = mapped_column(String(80), default="user")
    content: Mapped[str] = mapped_column(Text)
    delivered_to: Mapped[list] = jlist()
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[str] = pk("ev")
    run_id: Mapped[str] = fk("runs.id", "CASCADE", index=True)
    task_id: Mapped[str | None] = fk("tasks.id", "CASCADE")
    ref: Mapped[str] = mapped_column(String(12))
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")
    fetched: Mapped[bool] = mapped_column(Boolean, default=False)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    __table_args__ = (UniqueConstraint("run_id", "url"), UniqueConstraint("run_id", "ref"))


class Artifact(Base):
    __tablename__ = "artifacts"
    id: Mapped[str] = pk("art")
    run_id: Mapped[str | None] = fk("runs.id", index=True)
    task_id: Mapped[str | None] = mapped_column(String(40))
    goal_id: Mapped[str | None] = fk("goals.id")
    project_id: Mapped[str | None] = fk("projects.id")
    title: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(40), default="document")
    path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Memory(Stamped, Base):
    __tablename__ = "memories"
    id: Mapped[str] = pk("mem")
    scope: Mapped[str] = mapped_column(String(20), default="knowledge")
    scope_ref: Mapped[str | None] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(40), default="user")
    source_ref: Mapped[str] = mapped_column(Text, default="")
    standing: Mapped[str] = mapped_column(String(20), default="inferred")  # inferred|recorded|confirmed
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    sensitivity: Mapped[str] = mapped_column(String(20), default="personal")  # public|personal|sensitive
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)


class MemoryVersion(Base):
    __tablename__ = "memory_versions"
    id: Mapped[str] = pk("mvr")
    memory_id: Mapped[str] = fk("memories.id", "CASCADE", index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = jdict()
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Skill(Stamped, Base):
    __tablename__ = "skills"
    id: Mapped[str] = pk("skl")
    name: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    instructions: Mapped[str] = mapped_column(Text)


class Connector(Stamped, Base):
    __tablename__ = "connectors"
    id: Mapped[str] = pk("con")
    kind: Mapped[str] = mapped_column(String(20))  # mcp_stdio|mcp_http|openclaw|webhook
    name: Mapped[str] = mapped_column(String(60), unique=True)
    config: Mapped[dict] = jdict()
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    health: Mapped[str] = mapped_column(String(20), default="unchecked")  # unchecked|ok|error
    health_detail: Mapped[str] = mapped_column(Text, default="")
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    tools: Mapped[list] = jlist()  # [{name, description, input_schema, tier, enabled}]


class Benchmark(Base):
    __tablename__ = "benchmarks"
    id: Mapped[str] = pk("bch")
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20), default="running")
    result: Mapped[dict] = jdict()
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
