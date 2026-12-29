"""Paths and process-level configuration. Everything mutable lives under WINCHESTER_HOME."""
from __future__ import annotations

import os
from pathlib import Path

HOST = "127.0.0.1"  # Deliberately not configurable: Winchester only listens on loopback.
PORT = int(os.environ.get("WINCHESTER_PORT", "8420"))


def home() -> Path:
    path = Path(os.environ.get("WINCHESTER_HOME", "~/.winchester")).expanduser()
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def db_path() -> Path:
    return home() / "winchester.db"


def artifacts_dir() -> Path:
    path = home() / "artifacts"
    path.mkdir(exist_ok=True, mode=0o700)
    return path


def default_workspace() -> Path:
    path = home() / "workspace"
    path.mkdir(exist_ok=True, mode=0o700)
    return path


def ui_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "frontend" / "dist"
