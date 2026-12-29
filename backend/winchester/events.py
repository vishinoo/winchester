"""Persisted event stream. Events commit with the change they describe, then wake live subscribers."""
from __future__ import annotations

import asyncio

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import db
from .models import Event


def emit(s: Session, type: str, summary: str, run_id: str | None = None, **data) -> Event:
    row = Event(type=type, summary=summary, run_id=run_id, data=data)
    s.add(row)
    s.info["events"] = True
    return row


def serialize(e: Event) -> dict:
    return {"id": e.id, "at": e.at.isoformat(), "type": e.type, "summary": e.summary, "run_id": e.run_id,
            "data": dict(e.data)}


def after(last_id: int, limit: int = 200, run_id: str | None = None) -> list[dict]:
    with db.session() as s:
        q = select(Event).where(Event.id > last_id).order_by(Event.id).limit(limit)
        if run_id:
            q = q.where(Event.run_id == run_id)
        return [serialize(e) for e in s.scalars(q)]


class Bus:
    """Wake-up signal only: subscribers always read the events themselves from SQLite."""

    def __init__(self) -> None:
        self._waiters: set[asyncio.Event] = set()

    def notify(self) -> None:
        for w in list(self._waiters):
            w.set()

    def subscribe(self) -> asyncio.Event:
        w = asyncio.Event()
        self._waiters.add(w)
        return w

    def unsubscribe(self, w: asyncio.Event) -> None:
        self._waiters.discard(w)


bus = Bus()
db.on_events_committed(bus.notify)
