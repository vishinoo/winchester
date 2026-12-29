"""Real progress, computed only from outcomes the user recorded. No model is involved."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import now
from .models import Approval, Goal, Outcome, Project, Run, Schedule, WorkItem

KINDS = {"conversation": "Qualified conversations", "proposal": "Offers made", "customer": "Paying customers",
         "revenue": "Revenue", "cost": "Costs", "other": "Other"}


def goal_progress(s: Session, goal: Goal, today: date | None = None) -> dict:
    today = today or now().date()
    rows = list(s.scalars(select(Outcome).where(Outcome.goal_id == goal.id)))
    totals = {k: 0.0 for k in KINDS}
    for r in rows:
        totals[r.kind] = totals.get(r.kind, 0) + r.value
    window = {"year": 365, "month": 30}.get(goal.period)
    recent = [r for r in rows if window is None or r.occurred_on > today - timedelta(days=window)]
    revenue = sum(r.value for r in recent if r.kind == "revenue")
    current = None
    if goal.metric == "revenue":
        current = revenue
    elif goal.metric == "profit":
        current = revenue - sum(r.value for r in recent if r.kind == "cost")
    conv = totals["conversation"]
    return {"totals": totals, "entries": len(rows), "current": current, "target": goal.target_value,
            "percent": round(100 * current / goal.target_value, 2) if current is not None and goal.target_value else None,
            "conversion_pct": round(100 * totals["customer"] / conv, 1) if conv else None,
            "last_recorded": max((r.occurred_on for r in rows), default=None),
            "window": {"year": "last 365 days", "month": "last 30 days"}.get(goal.period, "since the start")}


def pipeline_report(s: Session, goal: Goal | None, since: date | None = None) -> str:
    today = now().date()
    since = since or today - timedelta(days=7)
    goals = [goal] if goal else list(s.scalars(select(Goal).where(Goal.status == "active")))
    L = [f"# Pipeline review, {today:%d %B %Y}", "", "These numbers are outcomes you recorded. Agent activity is not counted.", ""]
    if not goals:
        L.append("There are no active goals.")
    for g in goals:
        p = goal_progress(s, g)
        L += [f"## {g.title}", ""]
        if p["target"] and p["current"] is not None:
            L.append(f"- {g.metric.capitalize()}, {p['window']}: ${p['current']:,.2f} of ${p['target']:,.0f} ({p['percent']:g}%)")
        for k, label in KINDS.items():
            rows = [r for r in s.scalars(select(Outcome).where(Outcome.goal_id == g.id, Outcome.kind == k)) if r.occurred_on > since]
            total = p["totals"][k]
            if total or k in ("conversation", "customer", "revenue"):
                fmt = (lambda v: f"${v:,.2f}") if k in ("revenue", "cost") else (lambda v: f"{v:g}")
                L.append(f"- {label}: {fmt(total)} in total, {fmt(sum(r.value for r in rows))} this week")
        if p["conversion_pct"] is not None:
            L.append(f"- Conversations that became customers: {p['conversion_pct']:g}%")
        if not p["entries"]:
            L.append("- Nothing recorded yet. Record your first customer conversation to start measuring.")
        overdue = list(s.scalars(select(WorkItem).join(Project).where(
            Project.goal_id == g.id, Project.status == "active", WorkItem.status != "done", WorkItem.due_date < today)))
        if overdue:
            L += ["", "Overdue:"] + [f"- {i.title}, due {i.due_date:%d %b}" for i in overdue[:10]]
        L.append("")
    return "\n".join(L)


def blockers(s: Session) -> list[dict]:
    """Everything that is waiting on the user or stuck, worst first."""
    today = now().date()
    out = []
    for a in s.scalars(select(Approval).where(Approval.status == "pending").order_by(Approval.created_at)):
        out.append({"kind": "approval", "title": f"Approve or decline: {a.tool}", "detail": a.reason, "link": "/activity"})
    for r in s.scalars(select(Run).where(Run.status.in_(["needs_input", "planned", "failed", "needs_review"]),
                                         Run.kind != "agent_test").order_by(Run.updated_at.desc()).limit(12)):
        verb = {"needs_input": "Answer a question", "planned": "Check the plan", "failed": "Failed", "needs_review": "Check the result"}
        out.append({"kind": r.status, "title": f"{verb[r.status]}: {r.title}", "detail": r.status_detail, "link": f"/runs/{r.id}"})
    for i in s.scalars(select(WorkItem).join(Project).where(Project.status == "active", WorkItem.status != "done",
                                                            WorkItem.due_date < today).order_by(WorkItem.due_date).limit(8)):
        out.append({"kind": "overdue", "title": f"Overdue: {i.title}", "detail": f"Was due {i.due_date:%d %B}", "link": f"/projects/{i.project_id}"})
    for sch in s.scalars(select(Schedule).where(Schedule.status == "active")):
        last = s.scalar(select(Run).where(Run.schedule_id == sch.id).order_by(Run.created_at.desc()).limit(1))
        if last and last.status == "failed":
            out.append({"kind": "schedule", "title": f"Schedule failing: {sch.name}", "detail": last.status_detail, "link": "/schedules"})
    return out
