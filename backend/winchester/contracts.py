"""Typed plans, agent specs and the output contracts that worker tasks must satisfy."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal

import jsonschema
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .policy import Tier


def _arr(items: dict, lo: int = 0, hi: int = 8) -> dict:
    return {"type": "array", "items": items, "minItems": lo, "maxItems": hi}


def _o(**props) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


TXT = {"type": "string", "minLength": 1}
SOURCES = {"type": "array", "items": {"type": "string"}, "maxItems": 5,
           "description": "Source references such as S1. Empty if no source supports this."}

OUTPUTS: dict[str, dict] = {
    "text": _o(summary=TXT, body=TXT, sources=SOURCES),
    "research": _o(summary=TXT,
                   findings=_arr(_o(claim=TXT, sources=SOURCES,
                                    quote={"type": "string", "description": "Exact words copied from the source, or empty"}),
                                 1, 6),
                   open_questions=_arr(TXT, 0, 5)),
    "candidates": _o(summary=TXT,
                     ideas=_arr(_o(name=TXT | {"description": "Short product or service name"},
                                   customer=TXT | {"description": "One specific kind of business or person, such as independent dental offices"},
                                   problem=TXT | {"description": "What costs that customer time or money today"},
                                   offer=TXT | {"description": "What the user could sell them within a month"},
                                   search=TXT | {"maxLength": 60, "description": "2 to 4 plain keywords about the customer's problem"}), 3, 3)),
    "unit_economics": _o(summary=TXT,
                         scenarios=_arr(_o(name=TXT,
                                           price_per_month={"type": "number", "minimum": 1, "maximum": 1_000_000},
                                           gross_margin_pct={"type": "number", "minimum": 0, "maximum": 100},
                                           monthly_churn_pct={"type": "number", "minimum": 0.1, "maximum": 100},
                                           cost_to_win_customer={"type": "number", "minimum": 0, "maximum": 10_000_000},
                                           reasoning=TXT), 1, 3)),
    "shortlist": _o(recommendation=TXT,
                    opportunities=_arr(_o(name=TXT, customer=TXT | {"description": "Who pays"},
                                          problem=TXT | {"description": "The customer's problem, never the user's own goal"},
                                          offer=TXT, biggest_risk=TXT,
                                          first_test=TXT, sources=SOURCES), 1, 3)),
    "project_plan": _o(title=TXT, summary=TXT,
                       items=_arr(_o(title=TXT | {"description": "The action itself, such as: Interview five clinic managers. Never a date or week"}, detail=TXT, owner={"enum": ["user", "agent"], "type": "string"},
                                     day={"type": "integer", "minimum": 1, "maximum": 30}), 3, 10)),
    "assets": _o(interview_guide=TXT | {"description": "Eight open questions to ask a potential customer about their problem, one per line"},
                 outreach_message=TXT | {"description": "Under 90 words, written to one potential customer, asking for a 15 minute call"},
                 one_page_offer=TXT | {"description": "Headline, their problem, what they get, price in [brackets], next step"}),
}
MODEL_KINDS = ["text", "research"]  # kinds a model may choose when it writes its own plan


class PlanTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    title: str
    mission: str
    kind: str = "text"
    agent: str | None = None
    depends_on: list[str] = []
    tools: list[str] = []
    max_steps: int = Field(6, ge=1, le=20)
    min_tool_calls: int = Field(0, ge=0, le=5)
    deadline_seconds: int = Field(900, ge=10, le=7200)
    token_budget: int = Field(60_000, ge=1000, le=1_000_000)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str
    origin: str
    tasks: list[PlanTask] = Field(min_length=1)
    repairs: list[str] = []

    @model_validator(mode="after")
    def _graph(self) -> Plan:
        keys = [t.key for t in self.tasks]
        if len(set(keys)) != len(keys):
            raise ValueError("task keys must be unique")
        order(self.tasks)
        return self


def order(tasks: list[PlanTask]) -> list[str]:
    """Topological order; raises if a dependency is missing or circular."""
    deps = {t.key: set(t.depends_on) for t in tasks}
    for k, d in deps.items():
        if missing := d - deps.keys():
            raise ValueError(f"{k} depends on unknown tasks: {', '.join(sorted(missing))}")
    out: list[str] = []
    while deps:
        ready = [k for k, d in deps.items() if d <= set(out)]
        if not ready:
            raise ValueError("the plan has a circular dependency")
        out += ready
        for k in ready:
            del deps[k]
    return out


class TestCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    __test__ = False
    name: str = "Basic run"
    input: str = Field(min_length=1)
    required_fields: list[str] = []
    must_contain: list[str] = []
    must_not_contain: list[str] = []


class AgentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    mission: str = Field(min_length=10, max_length=4000)
    skills: list[str] = []
    tools: list[str] = []
    memory_scopes: list[Literal["profile", "goal", "project", "episode", "knowledge", "agent"]] = ["knowledge", "agent"]
    output_schema: dict[str, Any]
    permission: Tier = "draft"
    model_role: Literal["worker", "planner", "reviewer"] = "worker"
    max_steps: int = Field(6, ge=1, le=20)
    deadline_seconds: int = Field(600, ge=10, le=7200)
    token_budget: int = Field(40_000, ge=1000, le=1_000_000)
    tests: list[TestCase] = []

    @field_validator("output_schema")
    @classmethod
    def _contract(cls, v: dict) -> dict:
        try:
            jsonschema.Draft202012Validator.check_schema(v)
        except jsonschema.SchemaError as e:
            raise ValueError(f"the output contract is not valid JSON Schema: {e.message}") from e
        if v.get("type") != "object" or not v.get("properties") or not v.get("required"):
            raise ValueError("the output contract must be an object with at least one required field")
        if set(v["required"]) - set(v["properties"]):
            raise ValueError("the output contract requires a field it does not define")
        return v

    @field_validator("permission")
    @classmethod
    def _permission(cls, v: str) -> str:
        if v not in ("read", "draft", "reversible_write"):
            raise ValueError("agents can read, draft or make reversible changes; anything more goes through approvals")
        return v

    def hash(self) -> str:
        return hashlib.sha256(json.dumps(self.model_dump(), sort_keys=True).encode()).hexdigest()


def fields_schema(fields: list[dict]) -> dict:
    types = {"text": {"type": "string", "minLength": 1}, "list": _arr(TXT, 1, 12), "number": {"type": "number"},
             "yes_no": {"type": "boolean"}, "sources": SOURCES}
    props = {f["name"]: types[f["type"]] | ({"description": f["description"]} if f.get("description") else {})
             for f in fields}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def slug(text: str, fallback: str = "item") -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or fallback


def validate_output(schema: dict, value: Any) -> str | None:
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(value), key=lambda e: list(e.path))
    if not errors:
        return None
    e = errors[0]
    return f"{'/'.join(map(str, e.path)) or 'output'}: {e.message}"[:300]


def coerce(schema: dict, value: Any) -> Any:
    """Undo provider-side schema simplification: a JSON string where an object belongs."""
    if schema.get("type") == "object" and isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except json.JSONDecodeError:
            return value
    if isinstance(value, dict):
        return {k: coerce(schema.get("properties", {}).get(k, {}), v) for k, v in value.items()}
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [coerce(schema["items"], v) for v in value]
    return value
