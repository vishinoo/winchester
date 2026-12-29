"""User settings with typed validation. Defaults are private-by-default: local models only."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import config, db
from .models import Setting

ProviderName = Literal["ollama", "openai", "anthropic", "mock"]


def system_timezone() -> str:
    try:
        target = os.path.realpath("/etc/localtime")
        name = target.split("zoneinfo/", 1)[1]
        ZoneInfo(name)
        return name
    except (IndexError, KeyError, ValueError, OSError):
        return "UTC"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RoleModel(Strict):
    provider: ProviderName = "ollama"
    model: str = ""  # empty: first installed local model


class Roles(Strict):
    planner: RoleModel = RoleModel()
    worker: RoleModel = RoleModel()
    reviewer: RoleModel = RoleModel()


def is_loopback(url: str) -> bool:
    return (urlparse(url).hostname or "") in {"127.0.0.1", "localhost", "::1"}


class Settings(Strict):
    local_only: bool = True
    web_access: bool = True
    cloud_share_personal: bool = False
    auto_start: bool = False
    max_parallel: int = Field(2, ge=1, le=6)
    max_tasks: int = Field(8, ge=1, le=20)
    run_token_budget: int = Field(250_000, ge=5_000, le=5_000_000)
    run_cost_limit_usd: float = Field(2.0, ge=0, le=100)
    timezone: str = Field(default_factory=system_timezone)
    workspace_dir: str = Field(default_factory=lambda: str(config.default_workspace()))
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_context: int = Field(8192, ge=2048, le=131072)
    openai_url: str = "http://127.0.0.1:1234/v1"
    search_backend: Literal["open", "searxng", "brave"] = "open"
    searxng_url: str = "http://127.0.0.1:8888"
    roles: Roles = Roles()

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (KeyError, ValueError) as e:
            raise ValueError("not an IANA timezone, for example America/New_York") from e
        return v

    @field_validator("ollama_url", "openai_url", "searxng_url")
    @classmethod
    def _url(cls, v: str) -> str:
        p = urlparse(v)
        if p.scheme not in {"http", "https"} or not p.hostname:
            raise ValueError("must be an http(s) URL")
        if p.scheme == "http" and not is_loopback(v):
            raise ValueError("use https for anything that is not on this Mac")
        return v.rstrip("/")

    @field_validator("workspace_dir")
    @classmethod
    def _workspace(cls, v: str) -> str:
        path = Path(v).expanduser().resolve()
        if path == Path(path.anchor) or path == Path.home().resolve():
            raise ValueError("choose a dedicated folder, not your home folder or the disk root")
        return str(path)


def load() -> Settings:
    with db.session() as s:
        row = s.get(Setting, "settings")
        return Settings.model_validate(row.value if row else {})


def save(new: Settings) -> Settings:
    with db.session() as s:
        row = s.get(Setting, "settings")
        if row:
            row.value = new.model_dump()
        else:
            s.add(Setting(key="settings", value=new.model_dump()))
    Path(new.workspace_dir).mkdir(parents=True, exist_ok=True)
    return new
