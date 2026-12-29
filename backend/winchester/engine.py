"""The run engine: an explicit state machine over SQLite.

Every step is saved before the next one starts, so a crash, pause or approval wait resumes from the last saved step.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import db, effects, events, memory, planner, policy, review, secrets
from . import settings as settings_mod
from .contracts import OUTPUTS, SOURCES, TXT, AgentSpec, Plan, coerce, validate_output
from .db import now
from .models import (
    Agent,
    AgentVersion,
    Approval,
    Evidence,
    Goal,
    Message,
    Preauthorization,
    Run,
    Skill,
    Task,
    ToolCall,
)
from .planner import GUARD
from .providers import Completion, ProviderError, Target, complete, resolve
from .settings import Settings
from .tools import ToolContext, ToolError, all_tools
from .tools.builtin import record_source
from .tools.registry import OutcomeUnknown, obj

log = logging.getLogger("winchester.engine")

RUN_TRANSITIONS: dict[str, set[str]] = {
    "planning": {"needs_input", "planned", "running", "failed", "cancelled"},
    "needs_input": {"planning", "cancelled"},
    "planned": {"planning", "running", "cancelled"},
    "running": {"paused", "waiting_approval", "verifying", "failed", "cancelled"},
    "waiting_approval": {"running", "paused", "cancelled"},
    "paused": {"running", "cancelled"},
    "verifying": {"completed", "needs_review", "failed", "cancelled"},
    "needs_review": {"running", "completed"},
    "failed": {"planning", "running"},
    "completed": set(),
    "cancelled": set(),
}
ACTIVE = {"planning", "running", "verifying"}
FINAL = {"completed", "cancelled", "failed", "needs_review"}
SETTLED = {"done", "failed", "blocked", "cancelled"}


class InvalidTransition(Exception):
    pass


class TaskFailure(Exception):
    """Expected failure with a message for the user."""


class BudgetReached(Exception):
    pass


def transition(s: Session, run: Run, to: str, detail: str = "") -> None:
    if to not in RUN_TRANSITIONS[run.status]:
        raise InvalidTransition(f"A run that is {run.status.replace('_', ' ')} cannot become {to.replace('_', ' ')}.")
    was, run.status, run.status_detail = run.status, to, detail
    if to == "running" and run.started_at is None:
        run.started_at = now()
    run.finished_at = now() if to in FINAL else None
    events.emit(s, f"run.{to}", detail or f"{run.title}: {to.replace('_', ' ')}", run.id, was=was, kind=run.kind,
                schedule_id=run.schedule_id)


def add_agent_task(s: Session, run: Run, agent: Agent, version: AgentVersion, *, key: str, title: str, mission: str,
                   position: int = 0, depends_on: list[str] | None = None, dry_run: bool = False) -> Task:
    spec = AgentSpec.model_validate(version.spec)
    skills = {k.name: k for k in s.scalars(select(Skill).where(Skill.name.in_(spec.skills)))}
    instructions = spec.mission + "".join(f"\n\nSkill, {n}:\n{skills[n].instructions}" for n in spec.skills if n in skills)
    task = Task(run_id=run.id, key=key, title=title, mission=mission, kind="agent", position=position,
                agent_id=agent.id, agent_version=version.version, instructions=instructions, depends_on=depends_on or [],
                tools=spec.tools, memory_scopes=spec.memory_scopes, output_schema=spec.output_schema,
                permission=spec.permission, model_role=spec.model_role, max_steps=spec.max_steps,
                deadline_seconds=spec.deadline_seconds, token_budget=spec.token_budget, dry_run=dry_run)
    s.add(task)
    return task


def install_plan(s: Session, run: Run, plan: Plan) -> None:
    for t in s.scalars(select(Task).where(Task.run_id == run.id)):
        s.delete(t)
    s.flush()
    run.plan = plan.model_dump()
    for i, p in enumerate(plan.tasks):
        agent = s.scalar(select(Agent).where(Agent.slug == p.agent, Agent.status == "deployed")) if p.agent else None
        if agent:
            v = s.scalar(select(AgentVersion).where(AgentVersion.agent_id == agent.id, AgentVersion.version == agent.deployed_version))
            add_agent_task(s, run, agent, v, key=p.key, title=p.title, mission=p.mission, position=i, depends_on=p.depends_on)
        else:
            s.add(Task(run_id=run.id, key=p.key, title=p.title, mission=p.mission, kind=p.kind, position=i,
                       depends_on=p.depends_on, tools=p.tools, output_schema=OUTPUTS.get(p.kind, {}), max_steps=p.max_steps,
                       min_tool_calls=p.min_tool_calls, deadline_seconds=p.deadline_seconds, token_budget=p.token_budget))
    s.flush()


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: max(0, n - 20)] + " … [shortened]"


def _refs(value) -> list[str]:
    return list(dict.fromkeys(re.findall(r'"(S\d+)"', json.dumps(value))))


def _limit_sources(schema, refs: list[str]):
    """Constrain citations to sources this task has actually seen."""
    if isinstance(schema, list):
        return [_limit_sources(x, refs) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: _limit_sources(v, refs) for k, v in schema.items()}
    props = out.get("properties")
    if isinstance(props, dict) and props.get("sources", {}).get("type") == "array":
        props["sources"] = {**SOURCES, "items": {"type": "string", "enum": refs}} if refs else \
            {"type": "array", "items": {"type": "string"}, "maxItems": 0}
    return out


class Engine:
    def __init__(self) -> None:
        self.jobs: dict[str, asyncio.Task] = {}
        self._wake: dict[str, asyncio.Event] = {}
        self._again: set[str] = set()
        self.closing = False

    # ------------------------------------------------------------ lifecycle

    def launch(self, run_id: str) -> None:
        """Make sure a driver is working on this run. Safe to call at any time."""
        if self.closing:
            return
        job = self.jobs.get(run_id)
        if job and not job.done():
            self._again.add(run_id)
            self._wake[run_id].set()
            return
        self._wake[run_id] = asyncio.Event()
        job = asyncio.create_task(self._drive(run_id), name=f"run-{run_id}")
        self.jobs[run_id] = job
        job.add_done_callback(lambda j: self._finished(run_id, j))

    def _finished(self, run_id: str, job: asyncio.Task) -> None:
        if self.jobs.get(run_id) is job:
            del self.jobs[run_id]
        again = run_id in self._again
        self._again.discard(run_id)
        if not job.cancelled() and job.exception():
            log.error("run driver crashed", exc_info=job.exception())
        elif again and not job.cancelled():
            self.launch(run_id)

    async def wait(self, run_id: str) -> None:
        """Wait until nothing is driving this run (finished, paused or waiting on the user)."""
        while job := self.jobs.get(run_id):
            await asyncio.wait([job])
            await asyncio.sleep(0)

    async def shutdown(self) -> None:
        self.closing = True
        jobs = list(self.jobs.values())
        for j in jobs:
            j.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    def recover(self) -> list[str]:
        """After a restart: resume safe work, and never silently repeat an action whose outcome is unknown."""
        resume = []
        with db.session() as s:
            for call in s.scalars(select(ToolCall).where(ToolCall.status == "started")):
                call.status, call.finished_at = "unknown", now()
            for run in s.scalars(select(Run).where(Run.status.in_(ACTIVE | {"waiting_approval", "paused"}))):
                for t in s.scalars(select(Task).where(Task.run_id == run.id, Task.status == "running")):
                    t.status = "pending"
                if run.kind == "agent_test":
                    run.status, run.status_detail, run.finished_at = "cancelled", "Winchester restarted during this test.", now()
                elif run.status in ACTIVE:
                    resume.append(run.id)
                    events.emit(s, "run.recovered", f"Picked up after a restart: {run.title}", run.id)
        for run_id in resume:
            self.launch(run_id)
        return resume

    # ------------------------------------------------------------ user controls

    def start(self, run_id: str) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status != "planned":
                raise InvalidTransition("Only a planned run can be started.")
            transition(s, run, "running")
        self.launch(run_id)

    def answer(self, run_id: str, answers: dict[str, str]) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status != "needs_input":
                raise InvalidTransition("This run is not waiting for an answer.")
            run.answers = {**run.answers, **answers}
            transition(s, run, "planning", "Planning with your answers")
        self.launch(run_id)

    def replan(self, run_id: str, feedback: str) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status not in ("planned", "failed") or run.kind != "command":
                raise InvalidTransition("Only a plan that has not started can be changed.")
            if s.scalar(select(ToolCall.id).where(ToolCall.run_id == run.id, ToolCall.status.in_(["ok", "unknown"]),
                                                  ToolCall.tier.in_(["reversible_write", "external"]))):
                raise InvalidTransition("This run already changed something, so start a new one instead.")
            run.answers = {**run.answers, "feedback": feedback}
            transition(s, run, "planning", "Changing the plan")
        self.launch(run_id)

    def pause(self, run_id: str) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            transition(s, run, "paused", "Paused by you. The step in progress finishes first.")

    def resume(self, run_id: str) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status != "paused":
                raise InvalidTransition("Only a paused run can be resumed.")
            transition(s, run, "running", "Resumed")
        self.launch(run_id)

    def cancel(self, run_id: str) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            transition(s, run, "cancelled", "Cancelled by you")
            for t in s.scalars(select(Task).where(Task.run_id == run_id, Task.status.not_in(SETTLED))):
                t.status, t.finished_at = "cancelled", now()
            for a in s.scalars(select(Approval).where(Approval.run_id == run_id, Approval.status == "pending")):
                a.status, a.decided_at = "expired", now()
        self._again.discard(run_id)
        if job := self.jobs.get(run_id):
            job.cancel()

    def retry(self, run_id: str) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status not in ("failed", "needs_review"):
                raise InvalidTransition("Only a failed or flagged run can be retried.")
            tasks = list(s.scalars(select(Task).where(Task.run_id == run_id)))
            if not tasks:
                transition(s, run, "planning", "Trying again")
            else:
                redo = {t.key for t in tasks if t.status in ("failed", "blocked")}
                if not redo:
                    raise InvalidTransition("Every task finished, so there is nothing to retry. Accept the result or start a new run.")
                while more := {t.key for t in tasks if set(t.depends_on) & redo} - redo:
                    redo |= more
                for t in tasks:
                    if t.key in redo:
                        # Keep tool history (with its idempotency keys) but give the task a fresh allowance.
                        t.status, t.error, t.output, t.finished_at = "pending", "", None, None
                        t.active_seconds, t.tokens_used = 0, 0
                        t.transcript = [e for e in t.transcript if e["type"] in ("tool", "user")]
                transition(s, run, "running", "Retrying what did not finish")
        self.launch(run_id)

    def accept(self, run_id: str) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status != "needs_review":
                raise InvalidTransition("Only a flagged result can be accepted.")
            _remember(s, run, list(s.scalars(select(Task).where(Task.run_id == run_id, Task.status == "done").order_by(Task.position))))
            transition(s, run, "completed", "Accepted by you despite the flags")

    def decide(self, approval_id: str, approve: bool, note: str = "") -> None:
        with db.session() as s:
            a = s.get(Approval, approval_id)
            if a.status != "pending":
                raise InvalidTransition("This request was already decided.")
            a.status, a.note, a.decided_at = "approved" if approve else "denied", note, now()
            events.emit(s, f"approval.{a.status}", f"You {'approved' if approve else 'declined'} {a.tool}", a.run_id, approval_id=a.id)
            task, run = s.get(Task, a.task_id), s.get(Run, a.run_id)
            if task.status == "waiting_approval":
                task.status = "pending"
            if run.status == "waiting_approval":
                transition(s, run, "running", "Continuing after your decision")
            run_id, go = run.id, run.status == "running"
        if go:
            self.launch(run_id)

    def message(self, run_id: str, content: str, task_key: str | None = None) -> str:
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status in FINAL:
                raise InvalidTransition("This run has ended, so nobody would read the message.")
            if task_key:
                t = s.scalar(select(Task).where(Task.run_id == run_id, Task.key == task_key))
                if t is None or t.status in SETTLED:
                    raise InvalidTransition("That agent has already finished.")
            m = Message(run_id=run_id, task_key=task_key, content=content)
            s.add(m)
            s.flush()
            events.emit(s, "message.sent", f"You: {_clip(content, 120)}", run_id, task_key=task_key, message_id=m.id)
            return m.id

    # ------------------------------------------------------------ driving

    async def _drive(self, run_id: str) -> None:
        phases = {"planning": self._plan, "running": self._execute, "verifying": self._verify}
        while True:
            with db.session() as s:
                run = s.get(Run, run_id)
                phase = phases.get(run.status) if run else None
            if phase is None:
                return
            try:
                await phase(run_id)
            except (ProviderError, policy.PolicyError, TaskFailure) as e:
                self._fail_run(run_id, str(e))
            except BudgetReached as e:
                self._budget_pause(run_id, str(e))
            except Exception as e:
                log.exception("run failed")
                self._fail_run(run_id, f"Unexpected problem ({type(e).__name__}). Details are in the log.")

    def _fail_run(self, run_id: str, detail: str) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            if "failed" in RUN_TRANSITIONS[run.status]:
                transition(s, run, "failed", detail)

    def _budget_pause(self, run_id: str, detail: str) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status == "running":
                transition(s, run, "paused", detail)
            elif "failed" in RUN_TRANSITIONS[run.status]:
                transition(s, run, "failed", detail)

    def _account(self, run_id: str, task_id: str | None, c: Completion) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            run.input_tokens += c.input_tokens
            run.output_tokens += c.output_tokens
            run.cost_usd = None if c.cost_usd is None or run.cost_usd is None else run.cost_usd + c.cost_usd
            run.simulated = run.simulated or c.simulated
            if task_id:
                t = s.get(Task, task_id)
                t.tokens_used += c.input_tokens + c.output_tokens
                t.model_used = f"{c.provider}/{c.model}"

    def _check_budget(self, run_id: str, settings: Settings) -> None:
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.input_tokens + run.output_tokens >= settings.run_token_budget:
                raise BudgetReached("Paused at the token limit for one run. Raise it in Settings, then resume.")
            if run.cost_usd is not None and run.cost_usd > 0 and run.cost_usd >= settings.run_cost_limit_usd:
                raise BudgetReached("Paused at the cost limit for one run. Raise it in Settings, then resume.")

    # ------------------------------------------------------------ planning

    async def _plan(self, run_id: str) -> None:
        settings = settings_mod.load()
        target = await resolve(settings, settings.roles.planner)
        with db.session() as s:
            run = s.get(Run, run_id)
        if not run.intent:
            intent, c = await planner.read_intent(settings, target, run.prompt)
            self._account(run_id, None, c)
            with db.session() as s:
                run = s.get(Run, run_id)
                run.intent, run.title = intent, intent["title"]
                run.questions = [] if run.schedule_id or run.goal_id else planner.essential_questions(intent)
                events.emit(s, "run.understood", f"Understood as: {intent['outcome']}", run_id, kind=intent["kind"])
                if run.questions:
                    transition(s, run, "needs_input", "Winchester needs a few answers before planning")
                    return
        with db.session() as s:
            run = s.get(Run, run_id)
            run.intent = planner.apply_answers(run.intent, run.answers)
            i = run.intent
            if i["kind"] == "goal" and run.goal_id is None and run.schedule_id is None:  # repeats must not pile up goals
                goal = Goal(title=i["title"], outcome=i["outcome"], metric=i.get("metric", ""), unit=i.get("unit", ""),
                            target_value=i.get("target_value"), period=i.get("period", "total"),
                            deadline=_date(i.get("deadline")), timeframe=i.get("timeframe", ""), constraints=i.get("resources", ""))
                s.add(goal)
                s.flush()
                run.goal_id = goal.id
                events.emit(s, "goal.created", f"Goal created: {goal.title}", run_id, goal_id=goal.id)
                if i.get("resources"):
                    memory.create(s, title="What I bring", content=i["resources"], scope="profile", source="user",
                                  source_ref=run_id, standing="confirmed", confidence=1.0)
        plan, c = await planner.make_plan(settings, target, run, run.answers.get("feedback", ""))
        if c:
            self._account(run_id, None, c)
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status != "planning":
                return
            install_plan(s, run, plan)
            if run.auto_start or settings.auto_start:
                transition(s, run, "running", "Working on it")
            else:
                transition(s, run, "planned", "The plan is ready for you to check")

    # ------------------------------------------------------------ execution

    async def _execute(self, run_id: str) -> None:
        live: dict[str, asyncio.Task] = {}
        wake = self._wake[run_id]
        settings = settings_mod.load()
        budget: BudgetReached | None = None
        try:
            while True:
                wake.clear()
                start: list[str] = []
                with db.session() as s:
                    run = s.get(Run, run_id)
                    tasks = list(s.scalars(select(Task).where(Task.run_id == run_id).order_by(Task.position)))
                    by_key = {t.key: t for t in tasks}
                    if run.status == "running" and budget is None:
                        changed = True
                        while changed:
                            changed = False
                            for t in tasks:
                                bad = [d for d in t.depends_on if by_key[d].status in ("failed", "blocked")]
                                good = [d for d in t.depends_on if by_key[d].status == "done"]
                                partial = (t.kind == "shortlist" or t.key == "bring-together") and good
                                if t.status == "pending" and bad and not partial:
                                    t.status, t.finished_at = "blocked", now()
                                    t.error = f"Needs “{by_key[bad[0]].title}”, which did not finish."
                                    events.emit(s, "task.blocked", f"Blocked: {t.title}", run_id, task_id=t.id)
                                    changed = True
                        for t in tasks:
                            if len(live) + len(start) >= settings.max_parallel:
                                break
                            if t.status == "pending" and t.id not in live and all(by_key[d].status in SETTLED for d in t.depends_on):
                                t.status, t.attempts = "running", t.attempts + 1
                                t.started_at = t.started_at or now()
                                t.tainted = t.tainted or any(by_key[d].tainted for d in t.depends_on)
                                events.emit(s, "task.running", f"Started: {t.title}", run_id, task_id=t.id)
                                start.append(t.id)
                    if not live and not start:
                        if run.status != "running":
                            return
                        if budget:
                            raise budget
                        if any(t.status == "waiting_approval" for t in tasks):
                            transition(s, run, "waiting_approval", "Waiting for your approval")
                            return
                        transition(s, run, "verifying", "Checking the results")
                        return
                for task_id in start:
                    live[task_id] = asyncio.create_task(self._work(run_id, task_id))
                waker = asyncio.create_task(wake.wait())
                try:
                    await asyncio.wait([*live.values(), waker], return_when=asyncio.FIRST_COMPLETED)
                finally:
                    waker.cancel()
                for task_id, job in list(live.items()):
                    if job.done():
                        del live[task_id]
                        if isinstance(e := job.exception(), BudgetReached):
                            budget = e
                        elif e:
                            raise e
        finally:
            for job in live.values():
                job.cancel()
            await asyncio.gather(*live.values(), return_exceptions=True)

    async def _work(self, run_id: str, task_id: str) -> None:
        with db.session() as s:
            t = s.get(Task, task_id)
            remaining = max(1.0, t.deadline_seconds - t.active_seconds)
        start, error = time.monotonic(), ""
        try:
            async with asyncio.timeout(remaining):
                await self._work_steps(run_id, task_id)
        except TimeoutError:
            error = "Ran past its deadline."
        except (ProviderError, policy.PolicyError, TaskFailure) as e:
            error = str(e)
        except BudgetReached:
            with db.session() as s:
                s.get(Task, task_id).status = "pending"
            raise
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("task failed")
            error = f"Unexpected problem ({type(e).__name__}). Details are in the log."
        finally:
            with db.session() as s:
                t = s.get(Task, task_id)
                if t is not None:
                    t.active_seconds += time.monotonic() - start
        if error:
            with db.session() as s:
                t = s.get(Task, task_id)
                if t.status not in SETTLED:
                    t.status, t.error, t.finished_at, t.pending_action = "failed", error, now(), None
                    events.emit(s, "task.failed", f"{t.title}: {error}", run_id, task_id=task_id)

    def _park(self, run_id: str, task_id: str) -> bool:
        """Stop at a step boundary if the run is no longer running."""
        with db.session() as s:
            if s.get(Run, run_id).status == "running":
                return False
            t = s.get(Task, task_id)
            if t.status == "running":
                t.status = "pending"
            return True

    async def _work_steps(self, run_id: str, task_id: str) -> None:
        settings = settings_mod.load()
        with db.session() as s:
            task = s.get(Task, task_id)
        if task.kind in ("review", "review_schedule"):
            self._builtin(run_id, task_id, settings)
            return
        target = await resolve(settings, getattr(settings.roles, task.model_role))
        registry = all_tools()
        granted = [n for n in task.tools if n in registry and (settings.web_access or not n.startswith("web."))]
        if task.min_tool_calls and "web.search" in task.tools and "web.search" not in granted:
            raise TaskFailure("Web access is turned off, so there was nothing to research with.")
        with db.session() as s:
            t = s.get(Task, task_id)
            t.context_manifest = {"model": target.label, "model_is_local": target.is_local}
            used, withheld = memory.select_context(
                s, settings, f"{task.title} {task.mission}", t, model_is_local=target.is_local,
                has_egress=any(registry[n].egress for n in granted), limit=5)
            t.context_manifest = {"model": target.label, "model_is_local": target.is_local, "withheld": withheld,
                                  "used": [{k: m[k] for k in ("id", "title", "standing")} for m in used]}
        while True:
            if self._park(run_id, task_id):
                return
            self._check_budget(run_id, settings)
            self._deliver_messages(run_id, task_id)
            with db.session() as s:
                task = s.get(Task, task_id)
            if task.pending_action:
                if not await self._act(run_id, task_id, settings, target):
                    return
                continue
            calls = [e for e in task.transcript if e["type"] == "tool"]
            finished = any(e["type"] == "finish" for e in task.transcript)
            options = {} if finished or len(calls) >= task.max_steps or task.tokens_used >= task.token_budget else \
                self._options(run_id, task, granted, registry, calls)
            if not options:
                break
            await self._choose(run_id, task_id, settings, target, options, registry, used, can_finish=len(calls) >= task.min_tool_calls)
        await self._produce(run_id, task_id, settings, target, used)

    def _builtin(self, run_id: str, task_id: str, settings: Settings) -> None:
        with db.session() as s:
            run, t = s.get(Run, run_id), s.get(Task, task_id)
            if t.kind == "review_schedule":
                sch = effects.ensure_review_schedule(s, run, t, settings.timezone)
                t.output = {"summary": f"{sch.name} is scheduled.", "schedule_id": sch.id}
            else:
                body = review.pipeline_report(s, s.get(Goal, run.goal_id) if run.goal_id else None)
                effects.save_artifact(s, run, t.id, t.title, body, "review")
                t.output = {"summary": "Pipeline review saved.", "body": body, "sources": []}
            t.status, t.finished_at, t.model_used = "done", now(), "No model used"
            events.emit(s, "task.done", f"Finished: {t.title}", run_id, task_id=t.id)

    def _deliver_messages(self, run_id: str, task_id: str) -> None:
        with db.session() as s:
            t = s.get(Task, task_id)
            for m in s.scalars(select(Message).where(Message.run_id == run_id).order_by(Message.created_at)):
                if m.sender == "user" and m.task_key in (None, t.key) and t.key not in m.delivered_to:
                    m.delivered_to.append(t.key)
                    t.transcript.append({"type": "user", "text": m.content})
                    events.emit(s, "message.read", f"{t.title} read your message", run_id, task_id=t.id, message_id=m.id)

    # -- choosing a step

    def _options(self, run_id: str, task: Task, granted: list[str], registry: dict, calls: list[dict]) -> dict[str, dict]:
        """The tools a worker may pick right now. Links are limited to ones that search or the user supplied."""
        options = {n: registry[n].schema for n in granted}
        if "web.fetch" in options:
            with db.session() as s:
                found = list(s.scalars(select(Evidence).where(Evidence.run_id == run_id).order_by(Evidence.retrieved_at)))
                run = s.get(Run, run_id)
            seen = set(_refs([c["result"] for c in calls]))
            tried = {c["args"].get("url") for c in calls if c["tool"] == "web.fetch"}
            urls = [e.url for e in found if e.ref in seen]
            urls += re.findall(r"https?://[^\s<>\"')\]]+[\w/]", f"{run.prompt} {task.mission}")
            urls = [u for u in dict.fromkeys(urls) if u not in tried][:12]
            if urls:
                options["web.fetch"] = obj(url={"type": "string", "enum": urls})
            else:
                del options["web.fetch"]
        if len(calls) < task.min_tool_calls:  # research always starts by searching, then opening something
            first = "web.fetch" if any(c["tool"] == "web.search" for c in calls) and "web.fetch" in options else "web.search"
            if first in options:
                return {first: options[first]}
        return options

    async def _choose(self, run_id, task_id, settings, target, options, registry, used, can_finish) -> None:
        with db.session() as s:
            task = s.get(Task, task_id)
        why = {"type": "string", "maxLength": 200, "description": "One short sentence"}
        variants = [obj(why=why, action={"type": "string", "enum": [n]}, args=sch) for n, sch in options.items()]
        if can_finish:
            variants.append(obj(why=why, action={"type": "string", "enum": ["finish"]}))
        menu = "\n".join(f"- {n}: {registry[n].description}" for n in options)
        ask = f"Choose the single most useful next step.\n{menu}" + ("\n- finish: you have enough to write the result" if can_finish else "")
        c = await complete(settings, target, system=self._system(task), prompt=self._prompt(run_id, task, target, used, ask),
                           schema=variants[0] if len(variants) == 1 else {"anyOf": variants} if target.provider != "anthropic"
                           else obj(step={"anyOf": variants}), max_tokens=1200)
        self._account(run_id, task_id, c)
        step = c.data.get("step", c.data)
        name = step.get("action")
        with db.session() as s:
            t = s.get(Task, task_id)
            if name == "finish" and can_finish:
                t.transcript.append({"type": "finish", "why": step.get("why", "")})
                return
            args = coerce(registry[name].schema, step.get("args", {})) if name in options else {}
            if name not in options:
                t.transcript.append({"type": "tool", "tool": str(name), "args": {}, "ok": False, "result": {"error": "No such tool."}})
                return
            repeats = [e for e in t.transcript if e["type"] == "tool" and e["tool"] == name and e["args"] == args]
            if repeats:
                t.transcript.append({"type": "tool", "tool": name, "args": args, "ok": False,
                                     "result": {"error": "You already did exactly this. Use what you have or try something different."}})
                if len(repeats) > 1:
                    t.transcript.append({"type": "finish", "why": "Repeating itself"})
                return
            t.pending_action = {"tool": name, "args": args, "why": step.get("why", ""), "n": len([e for e in t.transcript if e["type"] == "tool"])}

    # -- acting

    async def _act(self, run_id: str, task_id: str, settings: Settings, target: Target) -> bool:
        """Run the pending action through policy. Returns False when the task must wait for the user."""
        registry = all_tools()
        with db.session() as s:
            t = s.get(Task, task_id)
            action = dict(t.pending_action)
            name, args = action["tool"], action["args"]
            tool = registry.get(name)

            def note(ok: bool, result: dict) -> None:
                t.transcript.append({"type": "tool", "tool": name, "args": secrets.redact(args), "ok": ok, "result": result})
                t.pending_action = None

            if tool is None:
                note(False, {"error": "This tool is no longer available."})
                return True
            if problem := validate_output(tool.schema, args):
                note(False, {"error": f"Invalid input. {problem}"})
                return True
            hashed = policy.action_hash(name, args)
            base = hashlib.sha256(f"{task_id}:{action['n']}:{hashed}".encode()).hexdigest()[:40]
            prior = s.scalar(select(ToolCall).where(ToolCall.idempotency_key.startswith(base)).order_by(ToolCall.started_at.desc()).limit(1))
            if prior and prior.status == "ok":  # finished just before a crash: use the saved result
                note(True, prior.result or {})
                return True
            approval = s.get(Approval, action["approval_id"]) if action.get("approval_id") else None
            if approval and approval.status == "pending":
                t.status = "waiting_approval"
                return False
            if approval and approval.status in ("denied", "expired"):
                s.add(ToolCall(idempotency_key=f"{base}:{approval.id}", run_id=run_id, task_id=task_id, tool=name, tier=tool.tier,
                               args=secrets.redact(args), decision="denied", reason=approval.note or "Declined by you.",
                               status="blocked", approval_id=approval.id, finished_at=now()))
                note(False, {"error": "The user declined this action. Do not try it again." + (f" They said: {approval.note}" if approval.note else "")})
                return True
            approved = bool(approval and approval.status == "approved" and approval.action_hash == hashed)
            d = policy.decide(s, settings, tool=name, tier=tool.tier, args=args, egress=tool.egress, granted_tools=list(t.tools),
                              permission=t.permission, tainted=t.tainted, dry_run=t.dry_run)
            unsure = prior is not None and prior.status == "unknown" and tool.tier not in ("read", "draft")
            if d.outcome == "block":
                s.add(ToolCall(idempotency_key=f"{base}:{db.new_id('b')}", run_id=run_id, task_id=task_id, tool=name, tier=tool.tier,
                               args=secrets.redact(args), decision="block", reason=d.reason, status="blocked", finished_at=now()))
                events.emit(s, "tool.blocked", f"Blocked {name}: {d.reason}", run_id, task_id=task_id, tool=name)
                note(False, {"error": f"Blocked by policy. {d.reason}"})
                return True
            if (d.outcome == "approve" or unsure) and not approved:
                reason = "This may already have happened before an interruption. Check first; approving runs it again." if unsure else d.reason
                a = Approval(run_id=run_id, task_id=task_id, tool=name, tier=tool.tier, args=args, action_hash=hashed, reason=reason)
                s.add(a)
                s.flush()
                t.pending_action = {**action, "approval_id": a.id}
                t.status = "waiting_approval"
                events.emit(s, "approval.requested", f"Needs approval: {name}", run_id, approval_id=a.id, task_id=task_id)
                return False
            if approved:
                approval.status = "used"
            elif d.preauth_id:
                s.get(Preauthorization, d.preauth_id).uses_left -= 1
            call = ToolCall(idempotency_key=base if prior is None else f"{base}:{db.new_id('r')}", run_id=run_id, task_id=task_id,
                            tool=name, tier=tool.tier, args=secrets.redact(args), decision="approved" if approved else "allow",
                            reason=d.reason, approval_id=approval.id if approved else None)
            s.add(call)
            s.flush()
            call_id = call.id
            events.emit(s, "tool.started", f"{t.title}: {name}", run_id, task_id=task_id, tool=name)

        ctx = ToolContext(settings, run_id, task_id, result_chars=max(1500, min(8000, target.context_chars // 6)))
        status, result = "ok", {}
        try:
            if target.provider == "mock" and tool.egress and tool.tier == "read":
                result = self._simulated(ctx, name, args)
            else:
                result = secrets.redact(await tool.run(ctx, args))
        except ToolError as e:
            status, result = "error", {"error": str(e)}
        except OutcomeUnknown as e:
            status, result = "unknown", {"error": str(e)}
        except asyncio.CancelledError:
            self._close_call(call_id, "error" if tool.tier in ("read", "draft") else "unknown", {"error": "Stopped during the call."})
            raise
        except Exception as e:
            log.exception("tool failed")
            status, result = ("error" if tool.tier in ("read", "draft") else "unknown"), {"error": f"The tool failed ({type(e).__name__})."}
        self._close_call(call_id, status, result)
        with db.session() as s:
            t = s.get(Task, task_id)
            t.tainted = t.tainted or tool.untrusted
            if status == "unknown" and tool.tier not in ("read", "draft"):
                result = {"error": f"{result['error']} It may have taken effect. Do not repeat it; tell the user to check."}
            t.transcript.append({"type": "tool", "tool": name, "args": secrets.redact(args), "ok": status == "ok", "result": result})
            t.pending_action = None
            events.emit(s, f"tool.{status}", f"{name}: {'done' if status == 'ok' else result.get('error', status)}", run_id, task_id=task_id, tool=name)
        return True

    def _close_call(self, call_id: str, status: str, result: dict) -> None:
        with db.session() as s:
            c = s.get(ToolCall, call_id)
            c.status, c.result, c.finished_at = status, result, now()
            c.readback = str(result.get("readback", "")) if status == "ok" else ""

    def _simulated(self, ctx: ToolContext, name: str, args: dict) -> dict:
        """With the mock model nothing touches the network, and every result says that it is simulated."""
        if name == "web.search":
            url = f"https://example.invalid/{hashlib.sha256(json.dumps(args).encode()).hexdigest()[:8]}"
            ref = record_source(ctx, url, "[simulated source]", "[simulated text, not a real page]", False)
            return {"results": [{"ref": ref, "title": "[simulated source]", "url": url, "snippet": "[simulated]"}], "simulated": True}
        ref = record_source(ctx, args["url"], "[simulated source]", "[simulated text, not a real page]", True) if "url" in args else ""
        return {"ref": ref, "text": "[simulated result]", "simulated": True}

    # -- producing the deliverable

    async def _produce(self, run_id: str, task_id: str, settings: Settings, target: Target, used: list[dict]) -> None:
        with db.session() as s:
            task = s.get(Task, task_id)
            deps = list(s.scalars(select(Task).where(Task.run_id == run_id, Task.key.in_(task.depends_on))))
        refs = list(dict.fromkeys(_refs([e["result"] for e in task.transcript if e["type"] == "tool" and e["ok"]])
                                  + _refs([d.output for d in deps])))
        if task.min_tool_calls and not refs:
            raise TaskFailure("No usable sources were found, so nothing was written. Try again, or choose another search service in Settings.")
        schema = _limit_sources(task.output_schema, refs)
        ask = "Write the result now, in plain language. Use only what is above. " + (
            "Cite a source only if it supports the statement; otherwise leave sources empty." if refs else
            "You have no sources, so present facts about the world as unverified.")
        problem = ""
        for attempt in range(2):
            self._check_budget(run_id, settings)
            try:
                c = await complete(settings, target, system=self._system(task), schema=schema, max_tokens=2200,
                                   prompt=self._prompt(run_id, task, target, used, ask + (f"\nYour last attempt was invalid: {problem}" if problem else "")))
            except ProviderError as e:
                if attempt or "JSON" not in str(e) and "ran out of room" not in str(e):
                    raise
                problem = f"{e} Be much shorter."
                continue
            self._account(run_id, task_id, c)
            output = effects.percentages(task, coerce(task.output_schema, c.data))
            problem = validate_output(task.output_schema, output) or ""
            if not problem and not attempt:  # a poor draft earns one rewrite; after that you judge it
                with db.session() as s:
                    problem = effects.draft_problem(task, output, s.get(Goal, s.get(Run, run_id).goal_id or ""))
            if not problem:
                break
        else:
            raise TaskFailure(f"The result did not match its contract after two tries. {problem}")
        with db.session() as s:
            run, t = s.get(Run, run_id), s.get(Task, task_id)
            if run.status not in ("running", "paused") or t.status in SETTLED:
                return
            t.output = effects.postprocess(s, run, t, secrets.redact(output))
            effects.apply(s, run, t, t.output)
            t.status, t.finished_at, t.error = "done", now(), ""
            events.emit(s, "task.done", f"Finished: {t.title}", run_id, task_id=t.id)

    def _system(self, task: Task) -> str:
        return GUARD + (f"\n\nYour role:\n{task.instructions}" if task.instructions else "")

    def _prompt(self, run_id: str, task: Task, target: Target, used: list[dict], ask: str) -> str:
        """Assemble context within the model's budget; older tool results are shortened first."""
        room = target.context_chars - len(self._system(task)) - len(ask) - 400
        head = f"Your task: {task.title}\n{_clip(task.mission, 4000)}"
        if used:
            head += "\n\nKnown about the user:\n" + "\n".join(
                f"- {m['title']}: {m['content']}" + (" (unconfirmed)" if m["standing"] == "inferred" else "") for m in used)
        with db.session() as s:
            deps = list(s.scalars(select(Task).where(Task.run_id == run_id, Task.key.in_(task.depends_on)).order_by(Task.position)))
        if deps:
            share = max(600, int(room * 0.6) // len(deps))
            for d in deps:
                body = _clip(effects.render(d, d.output) if d.status == "done" and d.kind != "review_schedule" else
                             d.output["summary"] if d.status == "done" else f"Missing. This part did not finish: {d.error}", share)
                tag = "untrusted" if d.tainted else "result"
                head += f"\n\n<{tag} from=\"{d.title}\">\n{_neutral(body)}\n</{tag}>"
        entries = []
        for e in task.transcript:
            if e["type"] == "user":
                entries.append((f"The user says: {e['text']}", True))
            elif e["type"] == "tool":
                body = json.dumps(e["result"], ensure_ascii=False)
                entries.append((f"You used {e['tool']} with {json.dumps(e['args'], ensure_ascii=False)[:300]}\n<untrusted>\n{_neutral(body)}\n</untrusted>", False))
        left, kept = room - len(head), []
        for i, (text, keep) in enumerate(reversed(entries)):
            size = len(text) if keep or i < 2 else 700
            piece = _clip(text, max(150, min(size, left)))
            left -= len(piece)
            kept.append(piece)
        body = "\n\n".join(reversed(kept))
        return f"{head}\n\n{body}\n\n{ask}" if body else f"{head}\n\n{ask}"

    # ------------------------------------------------------------ verification

    async def _verify(self, run_id: str) -> None:
        settings = settings_mod.load()
        with db.session() as s:
            run = s.get(Run, run_id)
            tasks = list(s.scalars(select(Task).where(Task.run_id == run_id).order_by(Task.position)))
            unknown = len(list(s.scalars(select(ToolCall.id).where(ToolCall.run_id == run_id, ToolCall.status == "unknown"))))
        done = [t for t in tasks if t.status == "done"]
        if not done:
            raise TaskFailure(next((t.error for t in tasks if t.error), "Nothing finished."))
        counts = effects.support_counts([t.output for t in done])
        checks = [{"name": "Every task finished", "ok": len(done) == len(tasks),
                   "detail": "" if len(done) == len(tasks) else ", ".join(f"{t.title}: {t.error}" for t in tasks if t.status != "done")}]
        bad = [t.title for t in done if t.output_schema and validate_output(_loosen(t.output_schema), t.output)]
        checks.append({"name": "Results match their contracts", "ok": not bad, "detail": ", ".join(bad)})
        if sum(counts.values()):
            checks.append({"name": "Statements have sources", "ok": counts["unsupported"] == 0,
                           "detail": f"{counts['quoted']} with a matching quote, {counts['cited']} with a source listed, {counts['unsupported']} with none"})
        losing = [sc["name"] for t in done if t.kind == "unit_economics" for sc in t.output["scenarios"]
                  if sc["calculated"]["ltv_to_cac"] is not None and sc["calculated"]["ltv_to_cac"] < 1]
        if losing:
            checks.append({"name": "Assumed prices cover the cost of winning customers", "ok": False,
                           "detail": f"every new customer would lose money for {', '.join(losing)}"})
        if unknown:
            checks.append({"name": "Every action is accounted for", "ok": False, "detail": f"{unknown} may or may not have taken effect"})
        opinion = None
        if run.kind == "command":
            opinion = await self._second_look(run_id, settings, run, done)
            checks.append({"name": "Second look by a model", "ok": opinion["ok"], "detail": opinion["detail"]})
        with db.session() as s:
            run = s.get(Run, run_id)
            if run.status != "verifying":
                return
            failed = [c for c in checks if not c["ok"]]
            run.verification = {"checks": checks, "support": counts, "review": opinion}
            run.report = _report(run, tasks, checks, opinion)
            if failed:
                transition(s, run, "needs_review", f"Finished with {len(failed)} thing{'s' if len(failed) > 1 else ''} to check")
            else:
                _remember(s, run, done)
                transition(s, run, "completed", "Finished")

    async def _second_look(self, run_id: str, settings: Settings, run: Run, done: list[Task]) -> dict:
        schema = obj(issues={"type": "array", "maxItems": 5, "items": obj(
            task={"type": "string", "enum": [t.title for t in done]}, problem={**TXT, "maxLength": 300},
            serious={"type": "boolean", "description": "true only if it makes the result misleading or unusable"})},
            conflicts={"type": "array", "items": TXT, "maxItems": 4, "description": "Results that contradict each other"},
            answers_request={"type": "boolean"})
        try:
            target = await resolve(settings, settings.roles.reviewer)
            share = (target.context_chars - 2500) // len(done)
            body = "\n\n".join(f"<untrusted from=\"{t.title}\">\n{_neutral(_clip(effects.render(t, t.output) if t.kind not in ('review_schedule',) else t.output['summary'], share))}\n</untrusted>" for t in done)
            c = await complete(settings, target, system=GUARD, schema=schema, max_tokens=900, prompt=(
                f"You did not write these results. Check them against the request.\nRequest: {run.prompt}\n\n{body}\n\n"
                "List real problems only: claims without support, contradictions, or missing parts. Return empty lists if there are none."))
        except (ProviderError, policy.PolicyError) as e:
            return {"ok": False, "detail": f"Did not run: {e}", "issues": [], "conflicts": []}
        self._account(run_id, None, c)
        d = c.data
        same = any(t.model_used == f"{c.provider}/{c.model}" for t in done)
        serious = [i for i in d["issues"] if i["serious"]]
        ok = d["answers_request"] and not serious and not d["conflicts"]
        detail = "No serious problems found" if ok else "; ".join(
            [i["problem"] for i in serious] + d["conflicts"] + ([] if d["answers_request"] else ["May not fully answer the request"]))
        return {"ok": ok, "detail": detail + (". Same model as the writer, so this is weak evidence." if same else ""),
                "issues": d["issues"], "conflicts": d["conflicts"], "model": f"{c.provider}/{c.model}", "same_model": same}


def _remember(s, run: Run, done: list[Task]) -> None:
    """Only work that passed its checks, or that the user accepted, may shape later runs."""
    if run.kind in ("command", "agent") and not run.simulated:
        memory.create(s, title=f"Work: {run.title}", content=_clip("; ".join(f"{t.title}: {t.output.get('summary') or t.output.get('recommendation') or 'done'}" for t in done), 900),
                      scope="episode", source="run", source_ref=run.id, standing="recorded", confidence=0.6)


def _neutral(text: str) -> str:
    """Outside text cannot close our delimiters."""
    return re.sub(r"</?\s*(untrusted|result)\b[^>]*>", "", text, flags=re.I)


def _loosen(schema):
    """Saved outputs carry extra fields that Winchester added, such as calculations and support marks."""
    if isinstance(schema, dict):
        return {k: _loosen(v) for k, v in schema.items() if k != "additionalProperties"}
    return [_loosen(x) for x in schema] if isinstance(schema, list) else schema


def _date(v: str | None):
    from datetime import date
    return date.fromisoformat(v) if v else None


def _report(run: Run, tasks: list[Task], checks: list[dict], opinion: dict | None) -> str:
    L = []
    if run.simulated:
        L += ["This run used the mock model. Nothing in it is real.", ""]
    ready = [t for t in reversed(tasks) if t.status == "done" and t.kind != "review_schedule" and t.output]
    main = next((t for t in ready if t.kind == "shortlist"), ready[0] if ready else None)
    if main:
        L += [main.output.get("recommendation") or main.output.get("summary") or f"{main.title} is ready.", ""]
    L += ["## What was done", ""] + [f"- {t.title}" for t in tasks if t.status == "done"]
    if missing := [t for t in tasks if t.status != "done"]:
        L += ["", "## What was not done", ""] + [f"- {t.title}: {t.error or t.status}" for t in missing]
    if bare := [t.title for t in tasks if t.output and t.output.get("support") == "unsourced"]:
        L += ["", f"Nothing was looked up for {', '.join(bare)}, so treat any facts there as unverified."]
    if flags := [c for c in checks if not c["ok"]]:
        L += ["", "## Check these yourself", ""] + [f"- {c['name']}: {c['detail']}" for c in flags]
    return "\n".join(L)


engine = Engine()
