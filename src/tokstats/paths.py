"""Locations of the tokstats data and the Claude Code data."""

from __future__ import annotations

import contextlib
import json
import os
import re
import socket
from pathlib import Path
from typing import Any, Dict, Iterator


def home() -> Path:
    """The tokstats data folder (default ``~/.tokstats``)."""
    return Path(os.environ.get("TOKSTATS_HOME", "~/.tokstats")).expanduser()


def claude_dir() -> Path:
    """The local Claude Code folder (default ``~/.claude``)."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()


def archive_root() -> Path:
    return home() / "archive"


def cache_root() -> Path:
    return home() / "cache"


def host_dir(host: str) -> Path:
    return archive_root() / safe_name(host)


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")
    return cleaned or "host"


def config_path() -> Path:
    return home() / "config.json"


def load_config() -> Dict[str, Any]:
    return read_json(config_path(), {})


def save_config(cfg: Dict[str, Any]) -> None:
    write_json(config_path(), cfg)


def local_host_name() -> str:
    name = load_config().get("host")
    if name:
        return safe_name(name)
    return safe_name(socket.gethostname().split(".")[0].lower())


def list_hosts() -> list:
    root = archive_root()
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())


def read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


@contextlib.contextmanager
def host_lock(host: str) -> Iterator[None]:
    """Hold an exclusive lock on the archive of one host.

    The SessionEnd hook, the daily sync and a manual run can start at the same
    time. Without the lock, two runs can write manifest.json at the same time.
    """
    hdir = host_dir(host)
    hdir.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:  # Windows: no lock
        yield
        return
    with open(hdir / ".lock", "w") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def write_json(path: Path, data: Any) -> None:
    """Write JSON through a temporary file, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"))
    os.replace(tmp, path)
