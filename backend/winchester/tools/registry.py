"""Tool definitions. A tool declares its tier and whether it reaches the network; policy does the rest."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy import select

from .. import db, policy
from ..models import Connector
from ..settings import Settings


class ToolError(Exception):
    """The tool ran and definitely failed."""


class OutcomeUnknown(Exception):
    """The request may or may not have taken effect, so it must never be retried automatically."""


@dataclass
class ToolContext:
    settings: Settings
    run_id: str
    task_id: str
    result_chars: int = 3500


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict
    tier: str
    run: Callable[[ToolContext, dict], Awaitable[dict]] = field(compare=False)
    egress: bool = False
    untrusted: bool = False  # output comes from outside and may contain hostile instructions
    connector: str | None = None


BUILTIN: dict[str, Tool] = {}


def tool(name: str, description: str, schema: dict, tier: str, **flags):
    def wrap(fn):
        BUILTIN[name] = Tool(name, description, schema, tier, fn, **flags)
        return fn
    return wrap


def obj(required: list[str] | None = None, **props) -> dict:
    return {"type": "object", "properties": props, "required": required if required is not None else list(props),
            "additionalProperties": False}


def all_tools() -> dict[str, Tool]:
    from . import builtin  # noqa: F401  registers built-ins
    from .connectors import runner_for

    tools = dict(BUILTIN)
    with db.session() as s:
        for c in s.scalars(select(Connector).where(Connector.enabled.is_(True))):
            for t in c.tools:
                if not t.get("enabled"):
                    continue
                name = f"{c.name}.{t['name']}"
                tools[name] = Tool(name, (t.get("description") or t["name"])[:300], t.get("input_schema") or obj(),
                                   policy.effective_tier(t["name"], t.get("tier", "external"), True),
                                   runner_for(c.id, t["name"]), egress=True, untrusted=True, connector=c.name)
    return tools


def get_tool(name: str) -> Tool | None:
    return all_tools().get(name)
