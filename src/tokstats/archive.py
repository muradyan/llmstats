"""Copy Claude Code transcripts into the tokstats archive.

The archive keeps a gzip copy of every transcript, for each host:

    ~/.tokstats/archive/<host>/projects/<project>/<session>.jsonl.gz
    ~/.tokstats/archive/<host>/manifest.json       sizes of the copied files
    ~/.tokstats/archive/<host>/stats-history.json  daily rows of stats-cache.json, merged
    ~/.tokstats/archive/<host>/host.json           settings and the time of the last copy

The archive only adds and updates files. When Claude Code deletes an old
transcript, the archived copy stays.
"""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import tarfile
import time
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, Optional, Tuple

from . import paths

DEFAULT_CLEANUP_DAYS = 30


# ---------------------------------------------------------------- helpers


def _archive_path(hdir: Path, rel: str) -> Path:
    return hdir / "projects" / (rel + ".gz")


def _valid_rel(rel: str) -> bool:
    p = PurePosixPath(rel)
    return (
        not p.is_absolute()
        and ".." not in p.parts
        and p.suffix == ".jsonl"
        and len(p.parts) >= 2
    )


def _write_gz_from(dest: Path, src_fh) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    copied = 0
    with gzip.open(tmp, "wb", compresslevel=6) as out:
        while True:
            chunk = src_fh.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            copied += len(chunk)
    os.replace(tmp, dest)
    return copied


def merge_stats_cache(hdir: Path, stats_cache: Optional[Dict[str, Any]]) -> int:
    """Merge the daily rows of a ``stats-cache.json`` into the host's history.

    Claude Code keeps daily totals in this file even after it deletes the
    transcripts of those days. The history keeps every day it ever saw.
    Returns the number of days in the history.
    """
    hist_path = hdir / "stats-history.json"
    hist = paths.read_json(hist_path, {"days": {}})
    days = hist.setdefault("days", {})
    if isinstance(stats_cache, dict):
        computed = str(stats_cache.get("lastComputedDate") or "")
        for row in stats_cache.get("dailyActivity") or []:
            date = row.get("date")
            if not date:
                continue
            day = days.setdefault(date, {})
            if computed >= day.get("computed", ""):
                day["activity"] = {
                    "messages": int(row.get("messageCount") or 0),
                    "sessions": int(row.get("sessionCount") or 0),
                    "tool_calls": int(row.get("toolCallCount") or 0),
                }
                day["computed"] = computed
        for row in stats_cache.get("dailyModelTokens") or []:
            date = row.get("date")
            if not date:
                continue
            day = days.setdefault(date, {})
            if computed >= day.get("tokens_computed", ""):
                day["tokens"] = {k: int(v or 0) for k, v in (row.get("tokensByModel") or {}).items()}
                day["tokens_computed"] = computed
        hist["last_computed"] = max(computed, hist.get("last_computed", ""))
    paths.write_json(hist_path, hist)
    return len(days)


def _cleanup_days(settings: Optional[Dict[str, Any]]) -> int:
    if isinstance(settings, dict) and settings.get("cleanupPeriodDays") is not None:
        try:
            return int(settings["cleanupPeriodDays"])
        except (TypeError, ValueError):
            pass
    return DEFAULT_CLEANUP_DAYS


def _write_host_meta(hdir: Path, source: str, settings: Optional[Dict[str, Any]], stats_cache) -> None:
    meta = paths.read_json(hdir / "host.json", {})
    meta.update(
        {
            "source": source,
            "last_copy": time.time(),
            "cleanup_period_days": _cleanup_days(settings),
            "stats_cache_last_computed": (stats_cache or {}).get("lastComputedDate")
            if isinstance(stats_cache, dict)
            else None,
        }
    )
    paths.write_json(hdir / "host.json", meta)


# ---------------------------------------------------------------- local host


def collect_local(host: Optional[str] = None) -> Dict[str, Any]:
    """Copy new and changed local transcripts into the archive."""
    host = paths.safe_name(host or paths.local_host_name())
    with paths.host_lock(host):
        return _collect_local(host)


def _collect_local(host: str) -> Dict[str, Any]:
    hdir = paths.host_dir(host)
    cdir = paths.claude_dir()
    src_root = cdir / "projects"
    manifest = paths.read_json(hdir / "manifest.json", {})

    copied = 0
    seen = 0
    if src_root.is_dir():
        for path in sorted(src_root.rglob("*.jsonl")):
            if not path.is_file():
                continue
            rel = path.relative_to(src_root).as_posix()
            if not _valid_rel(rel):
                continue
            seen += 1
            st = path.stat()
            old = manifest.get(rel)
            if old and old.get("size") == st.st_size and old.get("mtime") == int(st.st_mtime):
                continue
            try:
                with open(path, "rb") as fh:
                    size = _write_gz_from(_archive_path(hdir, rel), fh)
            except OSError:
                continue
            manifest[rel] = {"size": size, "mtime": int(st.st_mtime)}
            copied += 1
    paths.write_json(hdir / "manifest.json", manifest)

    stats_cache = paths.read_json(cdir / "stats-cache.json", None)
    settings = paths.read_json(cdir / "settings.json", None)
    days = merge_stats_cache(hdir, stats_cache)
    _write_host_meta(hdir, "local", settings, stats_cache)
    return {"host": host, "files": seen, "copied": copied, "archived": len(manifest), "stats_days": days}


# ---------------------------------------------------------------- remote host over SSH

_REMOTE_DIR = 'cd "${CLAUDE_CONFIG_DIR:-$HOME/.claude}" || exit 3'
_MARK = "__TOKSTATS_SECTION__"


def _ssh(ssh_host: str, command: str, stdin: Optional[bytes] = None, timeout: int = 120) -> bytes:
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", ssh_host, command],
        input=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "ssh %s failed (exit %d): %s" % (ssh_host, proc.returncode, proc.stderr.decode(errors="replace").strip())
        )
    return proc.stdout


def _remote_inventory(ssh_host: str) -> Tuple[Dict[str, int], Optional[dict], Optional[dict]]:
    """Return {relative path: size}, settings.json and stats-cache.json of a remote host."""
    cmd = (
        _REMOTE_DIR
        + "; [ -d projects ] && find projects -type f -name '*.jsonl' -exec wc -c {} + ; "
        + "echo %s; cat settings.json 2>/dev/null; echo %s; cat stats-cache.json 2>/dev/null; true" % (_MARK, _MARK)
    )
    out = _ssh(ssh_host, cmd).decode("utf-8", errors="replace")
    parts = out.split(_MARK + "\n")
    listing = parts[0] if parts else ""
    sizes: Dict[str, int] = {}
    for line in listing.splitlines():
        line = line.strip()
        if not line:
            continue
        num, _, name = line.partition(" ")
        name = name.strip()
        if not num.isdigit() or not name.startswith("projects/"):
            continue  # also drops the "total" lines of wc
        rel = name[len("projects/"):]
        if _valid_rel(rel):
            sizes[rel] = int(num)

    def _json(text: str):
        try:
            return json.loads(text)
        except ValueError:
            return None

    settings = _json(parts[1]) if len(parts) > 1 else None
    stats_cache = _json(parts[2]) if len(parts) > 2 else None
    return sizes, settings, stats_cache


def _fetch_files(ssh_host: str, rels: Iterable[str], hdir: Path, manifest: Dict[str, Any]) -> int:
    rels = list(rels)
    if not rels:
        return 0
    names = "".join("projects/%s\n" % r for r in rels).encode()
    proc = subprocess.Popen(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", ssh_host, _REMOTE_DIR + "; tar -czf - -T -"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin and proc.stdout
    proc.stdin.write(names)
    proc.stdin.close()
    copied = 0
    wanted = set(rels)
    with tarfile.open(fileobj=proc.stdout, mode="r|gz") as tar:
        for member in tar:
            if not member.isfile() or not member.name.startswith("projects/"):
                continue
            rel = member.name[len("projects/"):]
            if rel not in wanted or not _valid_rel(rel):
                continue
            fh = tar.extractfile(member)
            if fh is None:
                continue
            size = _write_gz_from(_archive_path(hdir, rel), fh)
            manifest[rel] = {"size": size, "mtime": int(member.mtime)}
            copied += 1
    err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
    if proc.wait() != 0 and copied == 0:
        raise RuntimeError("could not copy files from %s: %s" % (ssh_host, err.strip()))
    return copied


def pull_remote(ssh_host: str, name: Optional[str] = None) -> Dict[str, Any]:
    """Copy new and changed transcripts of a remote host through SSH."""
    host = paths.safe_name(name or ssh_host)
    if host == paths.local_host_name():
        raise RuntimeError("the name %r is the name of this host; use --as to give the remote host a different name" % host)
    with paths.host_lock(host):
        return _pull_remote(ssh_host, host)


def _pull_remote(ssh_host: str, host: str) -> Dict[str, Any]:
    hdir = paths.host_dir(host)
    manifest = paths.read_json(hdir / "manifest.json", {})
    sizes, settings, stats_cache = _remote_inventory(ssh_host)
    changed = [rel for rel, size in sorted(sizes.items()) if (manifest.get(rel) or {}).get("size") != size]
    copied = 0
    batch = 200
    for i in range(0, len(changed), batch):
        copied += _fetch_files(ssh_host, changed[i : i + batch], hdir, manifest)
        paths.write_json(hdir / "manifest.json", manifest)
    paths.write_json(hdir / "manifest.json", manifest)
    days = merge_stats_cache(hdir, stats_cache)
    _write_host_meta(hdir, "ssh:" + ssh_host, settings, stats_cache)
    meta = paths.read_json(hdir / "host.json", {})
    meta["ssh"] = ssh_host
    paths.write_json(hdir / "host.json", meta)
    return {"host": host, "files": len(sizes), "copied": copied, "archived": len(manifest), "stats_days": days}


def archived_files(host: str):
    """Yield (relative path, archive path) for every archived transcript of a host."""
    root = paths.host_dir(host) / "projects"
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*.jsonl.gz")):
        yield path.relative_to(root).as_posix()[: -len(".gz")], path


def archive_size(host: str) -> int:
    root = paths.host_dir(host)
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) if root.is_dir() else 0
