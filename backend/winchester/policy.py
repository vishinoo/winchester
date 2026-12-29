"""The policy authority. Plain code decides what may run; no model, skill, web page or gateway can."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import now
from .models import Preauthorization
from .settings import Settings

TIERS = ["read", "draft", "reversible_write", "external", "high_impact"]
Tier = Literal["read", "draft", "reversible_write", "external", "high_impact"]

# Connector tools whose names suggest money, trading or contracts are blocked whatever tier they claim.
HIGH_IMPACT = re.compile(
    r"(?i)(purchase|checkout|payment|(^|[._\-])(pay|buy|sell|trade|wire|withdraw|sign)([._\-]|$)|transfer[_\-]?(funds|money)"
    r"|place[_\-]?order|payout|refund|contract|prescri)"
)


@dataclass(frozen=True)
class Decision:
    outcome: Literal["allow", "approve", "block"]
    reason: str
    preauth_id: str | None = None


def rank(tier: str) -> int:
    return TIERS.index(tier) if tier in TIERS else len(TIERS)


def effective_tier(tool: str, declared: str, connector: bool) -> str:
    if connector and HIGH_IMPACT.search(re.sub(r"([a-z])([A-Z])", r"\1_\2", tool)):
        return "high_impact"
    return declared if declared in TIERS else "external"


def action_hash(tool: str, args: dict) -> str:
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True).encode()).hexdigest()


def decide(s: Session, settings: Settings, *, tool: str, tier: str, args: dict, egress: bool,
           granted_tools: list[str], permission: str, tainted: bool, dry_run: bool = False) -> Decision:
    """Decide one tool call. Order matters: hard blocks first, then approvals, then allowances."""
    if tool not in granted_tools:
        return Decision("block", "This agent was not given this tool.")
    if rank(tier) >= rank("high_impact"):
        return Decision("block", "High-impact actions (money, trading, contracts, legal or medical) are not supported.")
    if egress and tier == "read" and not settings.web_access:
        return Decision("block", "Web access is turned off in Settings.")
    if dry_run and rank(tier) >= rank("reversible_write"):
        return Decision("block", "Agent tests never change anything outside Winchester.")
    if tier in ("read", "draft"):
        return Decision("allow", "Reading and local drafts are allowed.")
    if tier == "reversible_write":
        if tainted:
            return Decision("approve", "This agent has read outside content, so changes need your approval.")
        if rank(permission) >= rank("reversible_write"):
            return Decision("allow", "This agent may make reversible changes in the workspace.")
        return Decision("approve", "This agent may only draft, so changes need your approval.")
    # external
    if not tainted:
        for p in s.scalars(select(Preauthorization).where(Preauthorization.tool == tool,
                                                          Preauthorization.uses_left > 0,
                                                          Preauthorization.expires_at > now())):
            if p.match and all(args.get(k) == v for k, v in p.match.items()):
                return Decision("allow", "Covered by a preauthorization you created.", p.id)
    return Decision("approve", "This sends something outside Winchester.")


class PolicyError(Exception):
    """Raised when policy forbids something before it happens."""


def check_model(settings: Settings, *, is_local: bool, label: str) -> None:
    if settings.local_only and not is_local:
        raise PolicyError(f"Local-only mode is on, so {label} was not contacted. Change this in Settings.")


def memory_allowed(settings: Settings, sensitivity: str, *, model_is_local: bool, has_egress: bool) -> str | None:
    """Return why a memory must be withheld, or None if it may be used."""
    if sensitivity == "sensitive":
        if not model_is_local:
            return "Sensitive memories never leave this Mac."
        if has_egress:
            return "Sensitive memories are kept away from agents that can use the web or connectors."
    if sensitivity == "personal" and not model_is_local and not settings.cloud_share_personal:
        return "Personal memories are not shared with cloud models."
    return None
