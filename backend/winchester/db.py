"""SQLite access. One engine per process; sessions are short and never held across an await."""
from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator


class Base(DeclarativeBase):
    pass


class UTCDateTime(TypeDecorator):
    """Aware datetimes in Python, naive UTC in SQLite."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime passed to the database")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value is not None else None


def now() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None
_listeners: list[Callable[[], None]] = []


def on_events_committed(callback: Callable[[], None]) -> None:
    _listeners.append(callback)


def make_engine(path: Path | str) -> Engine:
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False, "timeout": 15})

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _):
        cur = conn.cursor()
        for pragma in ("journal_mode=WAL", "foreign_keys=ON", "busy_timeout=15000", "synchronous=NORMAL",
                       "secure_delete=ON"):
            cur.execute(f"PRAGMA {pragma}")
        cur.close()

    return engine


def init_db(path: Path | str) -> Engine:
    """Open the database and bring its schema up to date."""
    global _engine, _factory
    from alembic import command
    from alembic.config import Config

    if _engine is not None:
        _engine.dispose()
    _engine = make_engine(path)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    with _engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    if path != ":memory:":
        Path(path).chmod(0o600)
    _factory = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def dispose() -> None:
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = _factory = None


@contextmanager
def session() -> Iterator[Session]:
    if _factory is None:
        raise RuntimeError("database is not initialised")
    s = _factory()
    try:
        yield s
        s.commit()
        if s.info.pop("events", False):
            for cb in list(_listeners):
                cb()
    except BaseException:
        s.rollback()
        raise
    finally:
        s.close()
