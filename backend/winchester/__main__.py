"""python -m winchester [serve|backup|restore FILE]"""
from __future__ import annotations

import argparse
import fcntl
import os
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from . import config


def lock():
    """Hold an exclusive lock so two servers can never share one database."""
    f = open(config.home() / "winchester.lock", "w")  # noqa: SIM115  held for the life of the process
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("Winchester is already running with this data folder.")
    return f


def backup(folder: Path | None = None) -> Path:
    """Consistent copy of the database plus artifacts. Secrets stay in the Keychain and are not included."""
    folder = folder or config.home() / "backups"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    out = folder / f"winchester-{datetime.now():%Y%m%d-%H%M%S-%f}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "winchester.db"
        src, dst = sqlite3.connect(config.db_path()), sqlite3.connect(copy)
        with dst:
            src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        src.close()
        dst.close()
        if ok != "ok":
            sys.exit(f"The database failed its integrity check: {ok}")
        with tarfile.open(out, "w:gz") as tar:
            tar.add(copy, "winchester.db")
            tar.add(config.artifacts_dir(), "artifacts")
    os.chmod(out, 0o600)
    return out


def restore(file: Path) -> Path:
    """Replace current data with a backup, after backing up what is there now."""
    held = lock()
    with tempfile.TemporaryDirectory(dir=config.home()) as tmp:
        with tarfile.open(file) as tar:
            tar.extractall(tmp, filter="data")
        new = Path(tmp) / "winchester.db"
        if not new.is_file() or sqlite3.connect(new).execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            sys.exit("That file is not a valid Winchester backup.")
        safety = backup() if config.db_path().exists() else None
        for suffix in ("-wal", "-shm"):
            Path(f"{config.db_path()}{suffix}").unlink(missing_ok=True)
        os.replace(new, config.db_path())
        for f in (Path(tmp) / "artifacts").glob("*.md"):
            os.replace(f, config.artifacts_dir() / f.name)
    held.close()
    return safety


def main() -> None:
    p = argparse.ArgumentParser(prog="winchester")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("serve")
    sub.add_parser("backup")
    sub.add_parser("restore").add_argument("file", type=Path)
    a = p.parse_args()
    if a.cmd == "backup":
        print(f"Backed up to {backup()}")
    elif a.cmd == "restore":
        safety = restore(a.file)
        print("Restored." + (f" Your previous data is in {safety}" if safety else ""))
    else:
        import uvicorn

        from .app import create_app

        held = lock()  # noqa: F841
        print(f"Winchester is at http://{config.HOST}:{config.PORT}")
        uvicorn.run(create_app(), host=config.HOST, port=config.PORT, log_level="warning", timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
