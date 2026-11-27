"""Add or remove the Claude Code SessionEnd hook that runs ``llmstats collect``."""

from __future__ import annotations

import json
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List

from . import paths

MARK = "llmstats collect"


def settings_path() -> Path:
    return paths.claude_dir() / "settings.json"


def hook_command() -> str:
    exe = shutil.which("llmstats")
    if exe:
        return "%s collect --quiet" % shlex.quote(exe)
    return "%s -m llmstats collect --quiet" % shlex.quote(sys.executable)


def _load() -> Dict[str, Any]:
    path = settings_path()
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        raise RuntimeError("%s is not valid JSON; llmstats does not change it" % path)
    if not isinstance(data, dict):
        raise RuntimeError("%s does not hold a JSON object; llmstats does not change it" % path)
    return data


def _save(data: Dict[str, Any]) -> None:
    path = settings_path()
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".llmstats-backup"))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _entries(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return []
    entries = hooks.get("SessionEnd")
    return entries if isinstance(entries, list) else []


def _is_ours(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    return any(isinstance(h, dict) and MARK in str(h.get("command", "")) for h in entry.get("hooks") or [])


def installed() -> bool:
    try:
        return any(_is_ours(e) for e in _entries(_load()))
    except RuntimeError:
        return False


def install() -> str:
    data = _load()
    if any(_is_ours(e) for e in _entries(data)):
        return "already installed"
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise RuntimeError("the \"hooks\" value in %s is not an object" % settings_path())
    entries = hooks.setdefault("SessionEnd", [])
    if not isinstance(entries, list):
        raise RuntimeError("the \"hooks.SessionEnd\" value in %s is not a list" % settings_path())
    entries.append({"hooks": [{"type": "command", "command": hook_command()}]})
    _save(data)
    return "installed: %s" % hook_command()


def uninstall() -> str:
    data = _load()
    entries = _entries(data)
    keep = [e for e in entries if not _is_ours(e)]
    if len(keep) == len(entries):
        return "not installed"
    if keep:
        data["hooks"]["SessionEnd"] = keep
    else:
        del data["hooks"]["SessionEnd"]
        if not data["hooks"]:
            del data["hooks"]
    _save(data)
    return "removed"
