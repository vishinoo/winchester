"""What finished tasks change inside Winchester, plus rendering. All deterministic and safe to repeat."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, db, events
from .models import Artifact, Evidence, Goal, Project, Run, Schedule, Task, WorkItem


# ---------------------------------------------------------------- provenance

def _norm(t: str) -> str:
    return re.sub(r"\W+", " ", t.lower()).strip()


def check_sources(value, ledger: dict[str, Evidence]):
    """Mark every sourced statement with how well its citation holds up. Invented references are removed."""
    if isinstance(value, list):
        return [check_sources(v, ledger) for v in value]
    if not isinstance(value, dict):
        return value
    out = {k: check_sources(v, ledger) for k, v in value.items()}
    if isinstance(value.get("sources"), list):
        refs = list(dict.fromkeys(m for x in value["sources"] for m in re.findall(r"S\d+", str(x))))
        good = [r for r in refs if r in ledger]
        out["sources"] = good
        quote = _norm(str(value.get("quote") or ""))
        if len(quote) >= 20 and any(quote in _norm(ledger[r].text) for r in good):
            out["support"] = "quoted"
        else:
            out["support"] = "cited" if good else "unsupported"
            if "quote" in out:
                out["quote"] = ""  # never show a quotation we could not find in the source
    return out


def support_counts(value) -> dict[str, int]:
    counts = {"quoted": 0, "cited": 0, "unsupported": 0}

    def walk(v):
        if isinstance(v, dict):
            if v.get("support") in counts:
                counts[v["support"]] += 1
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(value)
    return counts


# ---------------------------------------------------------------- calculation

def unit_economics(scenario: dict, target: float | None, metric: str, period: str) -> dict:
    """Customers needed and payback, from stated assumptions."""
    price, margin = scenario["price_per_month"], scenario["gross_margin_pct"] / 100
    churn, cac = scenario["monthly_churn_pct"] / 100, scenario["cost_to_win_customer"]
    gross = price * margin
    ltv = gross / churn
    out = {"annual_revenue_per_customer": round(price * 12, 2), "lifetime_gross_profit": round(ltv, 2),
           "ltv_to_cac": round(ltv / cac, 2) if cac else None, "payback_months": round(cac / gross, 1) if gross else None}
    if target:
        monthly = target / 12 if period in ("year", "total") else target
        per_customer = gross if metric == "profit" else price
        if per_customer > 0:
            need = monthly / per_customer
            out["customers_needed"] = int(-(-need // 1))
            out["new_customers_per_month_to_hold"] = int(-(-(need * churn) // 1))
    return out


def percentages(task: Task, output: dict) -> dict:
    """Small models often write 5% as 0.05. A margin of 1% or less, or churn under 0.3%, is that mistake."""
    if task.kind == "unit_economics" and isinstance(output, dict):
        for sc in output.get("scenarios") or []:
            for field, limit in (("gross_margin_pct", 1), ("monthly_churn_pct", 0.3)):
                v = sc.get(field) if isinstance(sc, dict) else None
                if isinstance(v, (int, float)) and 0 < v <= limit:
                    sc[field] = round(v * 100, 4)
    return output


def draft_problem(task: Task, output: dict, goal: Goal | None) -> str:
    """Catch drafts that talk to a customer about the user's own income target."""
    if task.kind != "assets" or not goal or not goal.target_value:
        return ""
    v = goal.target_value
    forms = [f"{v:,.0f}", f"{v:.0f}"] + ([f"{v / 1e6:g} million", f"{v / 1e6:g}m"] if v >= 1e6 else [f"{v / 1e3:g}k"] if v >= 1e3 else [])
    text = json.dumps(output).lower()
    if any(re.search(rf"\$\s?{re.escape(f)}\b", text) for f in forms):
        return "The reader is a customer. Remove the user's own income target and write about the customer's problem."
    return ""


_DAY = re.compile(r"^\s*(?:days?|weeks?)\s*\d+(?:\s*(?:-|–|to)\s*\d+)?\s*(?:[:.,]\s*|\s[-–]\s+|$)", re.I)


def item_title(title: str, detail: str) -> str:
    """The day is its own field, so a title that is only a date becomes the first sentence of the detail."""
    if text := _DAY.sub("", title).strip():
        return text
    first = re.split(r"(?<=[.!?:;])\s", detail.strip())[0].rstrip(".:;")
    return first if len(first) <= 90 else first[:90].rsplit(" ", 1)[0] + "…"


def postprocess(s: Session, run: Run, task: Task, output: dict) -> dict:
    ledger = {e.ref: e for e in s.scalars(select(Evidence).where(Evidence.run_id == run.id))}
    refs = re.findall(r'"S\d+"', json.dumps([e.get("result") for e in task.transcript]
                                            + [d.output for d in s.scalars(select(Task).where(Task.run_id == run.id, Task.key.in_(task.depends_on)))]))
    output = check_sources(output, ledger)
    if not refs and output.get("support") == "unsupported":
        output["support"] = "unsourced"  # nothing was looked up, which the report says plainly
    if task.kind == "assets":
        output["assets"] = [{"title": _label(k), "body": re.sub(r"<br\s*/?>", "\n", output[k], flags=re.I).strip()}
                            for k in ("interview_guide", "outreach_message", "one_page_offer")]
    if task.kind == "project_plan":
        for i in output["items"]:
            i["title"] = item_title(i["title"], i["detail"])
    if task.kind == "unit_economics":
        goal = s.get(Goal, run.goal_id) if run.goal_id else None
        for sc in output["scenarios"]:
            sc["calculated"] = unit_economics(sc, goal.target_value if goal else None,
                                              goal.metric if goal else "", goal.period if goal else "total")
    return output


# ---------------------------------------------------------------- rendering

def _line(item: dict) -> str:
    note = {"cited": "", "quoted": "", "unsupported": " (no source)"}.get(item.get("support", ""), "")
    refs = f" [{', '.join(item['sources'])}]" if item.get("sources") else ""
    return refs + note


def _label(k: str) -> str:
    return k.replace("_", " ").capitalize()


def render(task: Task, o: dict) -> str:
    L = [f"# {task.title}", ""]
    if task.kind == "research":
        L += [o["summary"], "", "## Findings", ""]
        for f in o["findings"]:
            L.append(f"- {f['claim']}{_line(f)}")
            if f.get("quote"):
                L.append(f"  > {f['quote']}")
        if o["open_questions"]:
            L += ["", "## Still unknown", ""] + [f"- {q}" for q in o["open_questions"]]
    elif task.kind == "candidates":
        L += [o["summary"], "", "These are guesses to research, not findings.", ""]
        for x in o["ideas"]:
            L += [f"## {x['name']}", "", f"- Customer: {x['customer']}", f"- Problem: {x['problem']}", f"- Offer: {x['offer']}",
                  f"- Search for: {x['search']}", ""]
    elif task.kind == "unit_economics":
        L += [o["summary"], "", "Prices, margins, churn and costs below are assumptions, not data. The results are calculated from them.", ""]
        for sc in o["scenarios"]:
            c = sc["calculated"]
            L += [f"## {sc['name']}", "", sc["reasoning"], "",
                  f"- Assumed: ${sc['price_per_month']:,.2f} a month, {sc['gross_margin_pct']:g}% margin, {sc['monthly_churn_pct']:g}% leave each month, ${sc['cost_to_win_customer']:,.2f} to win a customer"]
            if "customers_needed" in c:
                L.append(f"- Customers needed at the target: {c['customers_needed']:,}")
                L.append(f"- New customers a month just to stay level: {c['new_customers_per_month_to_hold']:,}")
            L.append(f"- Lifetime gross profit per customer: ${c['lifetime_gross_profit']:,.2f}")
            if c["ltv_to_cac"] is not None:
                L.append(f"- Lifetime profit is {c['ltv_to_cac']:g} times the cost to win a customer")
                if c["ltv_to_cac"] < 1:
                    L.append("- **At these numbers every new customer loses money.**")
            if c["payback_months"] is not None:
                L.append(f"- Each customer repays the cost of winning them after {c['payback_months']:g} months")
            L.append("")
    elif task.kind == "shortlist":
        L += [o["recommendation"], ""]
        for x in o["opportunities"]:
            L += [f"## {x['name']}{_line(x)}", "", f"- Customer: {x['customer']}", f"- Problem: {x['problem']}",
                  f"- Offer: {x['offer']}", f"- Biggest risk: {x['biggest_risk']}", f"- First test: {x['first_test']}", ""]
    elif task.kind == "project_plan":
        L += [o["summary"], ""] + [f"- Day {i['day']}: {i['title']} ({'you' if i['owner'] == 'user' else 'agent'}). {i['detail']}"
                                   for i in sorted(o["items"], key=lambda i: i["day"])]
    elif task.kind == "assets":
        for a in o["assets"]:
            L += [f"## {a['title']}", "", a["body"], ""]
    elif task.kind == "text" and "body" in o:
        L += [o["body"]] + ([f"\nSources: {', '.join(o['sources'])}"] if o.get("sources") else [])
    else:
        for k, v in o.items():
            if k == "support":
                continue
            L += [f"## {_label(k)}", ""]
            L += [f"- {x}" for x in v] if isinstance(v, list) else [str(v)]
            L.append("")
    return "\n".join(L).strip() + "\n"


def save_artifact(s: Session, run: Run, task_id: str | None, title: str, body: str, kind: str = "document") -> Artifact:
    """Content-addressed by task and title, so repeating an effect never duplicates it."""
    existing = s.scalar(select(Artifact).where(Artifact.run_id == run.id, Artifact.task_id == task_id, Artifact.title == title))
    if existing:
        s.delete(existing)
        s.flush()
    data = body.encode()
    a = Artifact(run_id=run.id, task_id=task_id, goal_id=run.goal_id, project_id=run.project_id, title=title, kind=kind,
                 path="", sha256=hashlib.sha256(data).hexdigest(), size=len(data), simulated=run.simulated)
    s.add(a)
    s.flush()
    a.path = f"{a.id}.md"
    path = config.artifacts_dir() / a.path
    path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest() != a.sha256:
        raise OSError("artifact did not read back correctly")
    events.emit(s, "artifact.created", f"Saved: {title}", run.id, artifact_id=a.id)
    return a


def read_artifact(a: Artifact) -> str:
    path = config.artifacts_dir() / Path(a.path).name
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != a.sha256:
        raise ValueError("This file changed on disk since it was saved.")
    return data.decode()


def apply(s: Session, run: Run, task: Task, o: dict) -> None:
    """Side effects inside Winchester only. Keyed by task, so a crash and retry cannot double them."""
    if run.kind == "agent_test":
        return
    if task.kind == "project_plan":
        project = s.scalar(select(Project).where(Project.source_task_id == task.id))
        if project is None:
            start = db.now().date()
            last = max(i["day"] for i in o["items"])
            project = Project(goal_id=run.goal_id, title=o["title"], summary=o["summary"], start_date=start,
                              due_date=start + timedelta(days=max(last, 30) - 1), source_task_id=task.id)
            s.add(project)
            s.flush()
            for n, i in enumerate(sorted(o["items"], key=lambda i: i["day"])):
                s.add(WorkItem(project_id=project.id, title=i["title"], detail=i["detail"], owner=i["owner"],
                               due_date=start + timedelta(days=i["day"] - 1), position=n))
            run.project_id = project.id
            events.emit(s, "project.created", f"Project created: {project.title}", run.id, project_id=project.id)
    elif task.kind == "assets":
        for a in o["assets"]:
            save_artifact(s, run, task.id, a["title"], f"# {a['title']}\n\n{a['body']}\n", "draft")
        return
    if task.kind != "review_schedule":
        save_artifact(s, run, task.id, task.title, render(task, o))


def ensure_review_schedule(s: Session, run: Run, task: Task, timezone: str) -> Schedule:
    from .scheduler import next_time

    existing = s.scalar(select(Schedule).where(
        (Schedule.source_task_id == task.id) | ((Schedule.action == "review") & (Schedule.goal_id == run.goal_id)
                                                & (Schedule.status != "done"))))
    if existing:
        return existing
    sch = Schedule(name="Weekly pipeline review", kind="cron", expr="0 9 * * 1", timezone=timezone, action="review",
                   goal_id=run.goal_id, source_task_id=task.id)
    sch.next_run_at = next_time(sch.kind, sch.expr, timezone, db.now())
    s.add(sch)
    s.flush()
    events.emit(s, "schedule.created", "Weekly pipeline review scheduled for Mondays at 9:00", run.id, schedule_id=sch.id)
    return sch
