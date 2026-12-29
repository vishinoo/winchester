"""Local memory. Structured rows are canonical; FTS5 is only an index over them."""
from __future__ import annotations

import re

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import events, policy
from .models import Memory, MemoryVersion, Task
from .settings import Settings

SCOPES = ["profile", "goal", "project", "episode", "knowledge", "agent"]
FIELDS = ["scope", "scope_ref", "title", "content", "source", "source_ref", "standing", "confidence", "sensitivity",
          "pinned"]


def serialize(m: Memory) -> dict:
    return {"id": m.id, **{f: getattr(m, f) for f in FIELDS}, "version": m.version,
            "created_at": m.created_at.isoformat(), "updated_at": m.updated_at.isoformat()}


def create(s: Session, **fields) -> Memory:
    m = Memory(**fields)
    s.add(m)
    s.flush()
    events.emit(s, "memory.created", f"Remembered: {m.title}" if m.standing != "inferred"
                else f"Suggested memory: {m.title}", memory_id=m.id, standing=m.standing)
    return m


def snapshot(s: Session, m: Memory) -> None:
    s.add(MemoryVersion(memory_id=m.id, version=m.version, snapshot={f: getattr(m, f) for f in FIELDS}))


def update(s: Session, m: Memory, changes: dict) -> Memory:
    snapshot(s, m)
    for k, v in changes.items():
        setattr(m, k, v)
    m.version += 1
    events.emit(s, "memory.updated", f"Memory updated: {m.title}", memory_id=m.id, fields=sorted(changes))
    return m


def merge(s: Session, keep: Memory, other: Memory) -> Memory:
    """Fold one memory into another. The result is only as trusted and as shareable as its weakest part."""
    order = ["inferred", "recorded", "confirmed"]
    levels = ["public", "personal", "sensitive"]
    snapshot(s, keep)
    if other.content not in keep.content:
        keep.content = f"{keep.content}\n{other.content}"
    keep.standing = min(keep.standing, other.standing, key=order.index)
    keep.sensitivity = max(keep.sensitivity, other.sensitivity, key=levels.index)
    keep.confidence = min(keep.confidence, other.confidence)
    keep.pinned = keep.pinned or other.pinned
    keep.source_ref = ", ".join(x for x in dict.fromkeys([keep.source_ref, other.source_ref or other.id]) if x)
    keep.version += 1
    s.delete(other)
    events.emit(s, "memory.merged", f"Memories merged into: {keep.title}", memory_id=keep.id)
    return keep


def _fts_query(q: str) -> str:
    words = re.findall(r"\w+", q.lower())[:24]
    return " OR ".join(f'"{w}"*' for w in words if len(w) > 1)


def search(s: Session, q: str, limit: int = 50) -> list[Memory]:
    match = _fts_query(q)
    if not match:
        return []
    ids = [r[0] for r in s.execute(text(
        "SELECT memory_id FROM memory_fts WHERE memory_fts MATCH :q ORDER BY rank LIMIT :n"), {"q": match, "n": limit})]
    rows = {m.id: m for m in s.scalars(select(Memory).where(Memory.id.in_(ids)))}
    return [rows[i] for i in ids if i in rows]


def _in_scope(m: Memory, task: Task | None, goal_id: str | None, project_id: str | None) -> bool:
    if m.scope == "agent":
        return bool(task and task.agent_id and m.scope_ref == task.agent_id)
    if task is not None and task.memory_scopes and m.scope not in task.memory_scopes:
        return False
    if m.scope == "goal" and m.scope_ref:
        return m.scope_ref == goal_id
    if m.scope == "project" and m.scope_ref:
        return m.scope_ref == project_id
    return True


def select_context(s: Session, settings: Settings, query: str, task: Task | None, *, model_is_local: bool | None = None,
                   goal_id: str | None = None, project_id: str | None = None, has_egress: bool | None = None,
                   limit: int = 6) -> tuple[list[dict], list[dict]]:
    """Pick the few memories worth sending, and report exactly what was used and what was held back."""
    from .models import Run
    from .tools import all_tools

    if task is not None:
        run = s.get(Run, task.run_id)
        goal_id, project_id = run.goal_id, run.project_id
        if has_egress is None:
            tools = all_tools()
            has_egress = any(tools[t].egress for t in task.tools if t in tools)
        if model_is_local is None:
            model_is_local = task.context_manifest.get("model_is_local", False)
    pinned = list(s.scalars(select(Memory).where(Memory.pinned.is_(True))))
    seen: set[str] = set()
    used, withheld = [], []
    for m in pinned + search(s, query, 30):
        if m.id in seen or not _in_scope(m, task, goal_id, project_id):
            continue
        seen.add(m.id)
        why = policy.memory_allowed(settings, m.sensitivity, model_is_local=bool(model_is_local),
                                    has_egress=bool(has_egress))
        if why:
            withheld.append({"id": m.id, "reason": why})
        elif len(used) < limit:
            used.append({"id": m.id, "title": m.title, "content": m.content[:600], "standing": m.standing})
    return used, withheld
