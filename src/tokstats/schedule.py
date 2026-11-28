"""Run ``tokstats sync`` once a day: launchd on macOS, cron on Linux."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

from . import paths

LABEL = "io.github.tokstats.sync"
CRON_MARK = "# tokstats sync"


def sync_command() -> List[str]:
    exe = shutil.which("tokstats")
    if exe:
        return [exe, "sync"]
    return [sys.executable, "-m", "tokstats", "sync"]


def log_path() -> Path:
    return paths.home() / "sync.log"


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")


def _parse_time(at: str) -> Tuple[int, int]:
    try:
        hour, minute = (int(x) for x in at.split(":"))
    except ValueError:
        raise RuntimeError("use HH:MM for the time, for example 09:30")
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise RuntimeError("use HH:MM for the time, for example 09:30")
    return hour, minute


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl"] + list(args), capture_output=True, text=True)


def install(at: str = "12:00") -> str:
    hour, minute = _parse_time(at)
    paths.home().mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        plist = {
            "Label": LABEL,
            "ProgramArguments": sync_command(),
            "StartCalendarInterval": {"Hour": hour, "Minute": minute},
            "StandardOutPath": str(log_path()),
            "StandardErrorPath": str(log_path()),
            # ssh and gh must be found as in the shell of the user
            "EnvironmentVariables": {"PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")},
            "ProcessType": "Background",
        }
        path = _plist_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        domain = "gui/%d" % os.getuid()
        _launchctl("bootout", "%s/%s" % (domain, LABEL))
        with open(path, "wb") as fh:
            plistlib.dump(plist, fh)
        res = _launchctl("bootstrap", domain, str(path))
        if res.returncode != 0:
            raise RuntimeError("launchctl bootstrap failed: %s" % (res.stderr.strip() or res.stdout.strip()))
        return "installed: launchd runs `%s` every day at %02d:%02d (log: %s)" % (
            " ".join(sync_command()), hour, minute, log_path())
    line = "%d %d * * * %s >> %s 2>&1 %s" % (
        minute, hour, " ".join(_quote(a) for a in sync_command()), _quote(str(log_path())), CRON_MARK)
    _write_crontab([l for l in _read_crontab() if CRON_MARK not in l] + [line])
    return "installed: cron runs `%s` every day at %02d:%02d (log: %s)" % (
        " ".join(sync_command()), hour, minute, log_path())


def uninstall() -> str:
    if sys.platform == "darwin":
        path = _plist_path()
        _launchctl("bootout", "gui/%d/%s" % (os.getuid(), LABEL))
        if path.exists():
            path.unlink()
            return "removed"
        return "not installed"
    lines = _read_crontab()
    keep = [l for l in lines if CRON_MARK not in l]
    if len(keep) == len(lines):
        return "not installed"
    _write_crontab(keep)
    return "removed"


def status() -> str:
    if sys.platform == "darwin":
        if not _plist_path().exists():
            return "not installed"
        with open(_plist_path(), "rb") as fh:
            plist = plistlib.load(fh)
        t = plist.get("StartCalendarInterval", {})
        loaded = _launchctl("print", "gui/%d/%s" % (os.getuid(), LABEL)).returncode == 0
        return "installed: every day at %02d:%02d (launchd, %s)" % (
            t.get("Hour", 0), t.get("Minute", 0), "loaded" if loaded else "NOT loaded")
    for line in _read_crontab():
        if CRON_MARK in line:
            m, h = line.split()[:2]
            return "installed: every day at %02d:%02d (cron)" % (int(h), int(m))
    return "not installed"


def _quote(s: str) -> str:
    import shlex

    return shlex.quote(s)


def _read_crontab() -> List[str]:
    if not shutil.which("crontab"):
        raise RuntimeError("crontab is not installed")
    res = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return res.stdout.splitlines() if res.returncode == 0 else []


def _write_crontab(lines: List[str]) -> None:
    text = "\n".join(lines) + ("\n" if lines else "")
    res = subprocess.run(["crontab", "-"], input=text, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError("crontab failed: %s" % res.stderr.strip())
