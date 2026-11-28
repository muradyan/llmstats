"""Read Claude Code session transcripts (JSONL) into small summaries.

A summary keeps only metadata: timestamps, token counts, tool names,
command kinds, file extensions and PR links. It never keeps prompts,
replies, code or file contents.

Claude Code writes one JSONL line per content block of an API response,
and each line repeats the usage of that response. The parser therefore
keys every response by ``message.id`` + ``requestId`` and keeps it once.
"""

from __future__ import annotations

import difflib
import gzip
import json
import re
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, Dict, Iterable, List, Optional

PARSER_VERSION = 6

USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}

# Command kinds found in Bash tool calls. A command can have more than one kind.
_SEP = r"(?:^|[\s;&|(`])"
COMMAND_KINDS = {
    "commit": re.compile(_SEP + r"git\s+(?:-[Cc]\s+\S+\s+)*commit\b"),
    "pr_create": re.compile(_SEP + r"gh\s+pr\s+create\b"),
    "pr_merge": re.compile(_SEP + r"gh\s+pr\s+merge\b"),
    "test": re.compile(
        _SEP
        + r"(?:pytest|py\.test|python3?\s+-m\s+(?:pytest|unittest)"
        r"|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test\b|npx\s+(?:jest|vitest)|jest|vitest"
        r"|cargo\s+(?:test|nextest)|go\s+test|mvn\b[^\n;&|]*\btest\b|\./gradlew\s+test|gradle\s+test"
        r"|rspec|phpunit|tox|make\s+test|deno\s+test|ctest|dotnet\s+test|mix\s+test)(?=$|[\s;&|)`])"
    ),
}

SESSION_BUCKET_SECONDS = 300  # active time is counted in 5-minute buckets


# The API provider, from the format of the response ID. Anthropic IDs start
# with "msg_0"; Google Vertex AI and Amazon Bedrock add a prefix.
PROVIDER_PREFIXES = (("msg_vrtx_", "vertex"), ("msg_bdrk_", "bedrock"), ("msg_", "anthropic"))

MAX_DIFF_LINES = 4000


def classify_command(cmd: str) -> List[str]:
    return [kind for kind, rx in COMMAND_KINDS.items() if rx.search(cmd)]


def provider_of(message_id: Any) -> Optional[str]:
    if not isinstance(message_id, str):
        return None
    for prefix, name in PROVIDER_PREFIXES:
        if message_id.startswith(prefix):
            return name
    return None


def line_changes(old: str, new: str) -> List[int]:
    """Return [added, removed] lines between two texts."""
    a, b = old.splitlines(), new.splitlines()
    if len(a) + len(b) > MAX_DIFF_LINES:
        return [len(b), len(a)]
    added = removed = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op in ("replace", "delete"):
            removed += i2 - i1
        if op in ("replace", "insert"):
            added += j2 - j1
    return [added, removed]


def _edit_lines(name: str, inp: Dict[str, Any], written: Dict[str, str]) -> List[int]:
    """Lines added and removed by one Edit, MultiEdit or Write tool call."""
    if name == "Edit":
        old_text = inp.get("old_string", inp.get("old_str")) or ""
        new_text = inp.get("new_string", inp.get("new_str")) or ""
        return line_changes(str(old_text), str(new_text))
    if name == "MultiEdit":
        total = [0, 0]
        for e in inp.get("edits") or []:
            if isinstance(e, dict):
                a, r = line_changes(str(e.get("old_string") or ""), str(e.get("new_string") or ""))
                total[0] += a
                total[1] += r
        return total
    if name == "Write":
        path = str(inp.get("file_path") or "")
        content = str(inp.get("content") or "")
        old = written.get(path)
        written[path] = content
        if old is not None:  # the session wrote this file before: count the difference only
            return line_changes(old, content)
        return [len(content.splitlines()), 0]
    return [0, 0]


def _epoch(ts: Any) -> Optional[float]:
    if not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _is_prompt(record: Dict[str, Any]) -> bool:
    if record.get("isMeta") or record.get("isCompactSummary") or record.get("isSidechain"):
        return False
    if record.get("toolUseResult") is not None:
        return False
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        text = content.strip()
        return bool(text) and not text.startswith(("<local-command", "<command-", "<task-notification"))
    if isinstance(content, list):
        kinds = {c.get("type") for c in content if isinstance(c, dict)}
        if "tool_result" in kinds or "text" not in kinds:
            return False
        first = next((c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"), "")
        return not str(first).lstrip().startswith(("<local-command", "<command-", "<task-notification"))
    return False


def parse_lines(lines: Iterable[str], is_subagent: bool = False) -> Dict[str, Any]:
    """Return the summary of one transcript file."""
    messages: Dict[str, list] = {}  # key -> [epoch, model, sid, in, out, cache_read, cache_write]
    tools: Dict[str, list] = {}  # tool_use id -> [epoch, sid, name, kinds, ext, added, removed]
    written: Dict[str, str] = {}  # file path -> the last content that a Write tool call wrote
    prompts: Dict[str, list] = {}  # record uuid -> [epoch, sid]
    prs: Dict[str, dict] = {}  # url -> {repo, number, ts, sid}
    owners: Dict[str, str] = {}  # sid -> account uuid
    sessions: Dict[str, dict] = {}
    buckets = set()

    for raw in lines:
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        kind = rec.get("type")
        sid = rec.get("sessionId")
        ep = _epoch(rec.get("timestamp"))

        if kind in ("user", "assistant") and sid and ep is not None:
            s = sessions.get(sid)
            if s is None:
                s = sessions[sid] = {"first": ep, "last": ep, "cwd": None, "version": None, "entrypoint": None}
            s["first"] = min(s["first"], ep)
            s["last"] = max(s["last"], ep)
            for field in ("cwd", "version", "entrypoint"):
                if rec.get(field) and not s[field]:
                    s[field] = rec[field]
            buckets.add(int(ep // SESSION_BUCKET_SECONDS))

        if kind == "assistant" and ep is not None:
            msg = rec.get("message") or {}
            model = msg.get("model")
            usage = msg.get("usage") or {}
            prov = provider_of(msg.get("id"))
            if prov and sid and sid in sessions and not sessions[sid].get("provider"):
                sessions[sid]["provider"] = prov
            if model and model != "<synthetic>" and usage:
                key = "%s|%s" % (msg.get("id"), rec.get("requestId"))
                vals = [int(usage.get(f) or 0) for f in USAGE_FIELDS]
                cur = messages.get(key)
                if cur is None:
                    messages[key] = [ep, model, sid] + vals
                else:
                    for i, v in enumerate(vals):
                        cur[3 + i] = max(cur[3 + i], v)
            for block in msg.get("content") or []:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                name = block.get("name") or "?"
                inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                kinds: List[str] = []
                ext = None
                changed = [0, 0]
                tid = block.get("id") or "%s|%s|%d" % (rec.get("uuid"), name, len(tools))
                if tid in tools:
                    continue
                if name == "Bash":
                    kinds = classify_command(str(inp.get("command") or ""))
                elif name in EDIT_TOOLS:
                    path = inp.get("file_path") or inp.get("notebook_path")
                    if isinstance(path, str):
                        ext = PurePosixPath(path).suffix.lower() or PurePosixPath(path).name.lower()
                    changed = _edit_lines(name, inp, written)
                tools[tid] = [ep, sid, name, kinds, ext] + changed

        elif kind == "user" and ep is not None and not is_subagent and _is_prompt(rec):
            prompts[rec.get("uuid") or "%s|%s" % (sid, ep)] = [ep, sid]

        elif kind == "pr-link":
            url = rec.get("prUrl")
            if isinstance(url, str) and url:
                old = prs.get(url)
                if old is None or (ep is not None and (old["ts"] is None or ep < old["ts"])):
                    prs[url] = {
                        "repo": rec.get("prRepository"),
                        "number": rec.get("prNumber"),
                        "ts": ep,
                        "sid": sid,
                    }

        elif kind == "session-owner" and sid and rec.get("accountUuid"):
            owners[sid] = rec["accountUuid"]

    return {
        "parser": PARSER_VERSION,
        "subagent": is_subagent,
        "messages": messages,
        "tools": tools,
        "prompts": prompts,
        "prs": prs,
        "owners": owners,
        "sessions": sessions,
        "buckets": sorted(buckets),
    }


def parse_archived_file(path, rel: str) -> Dict[str, Any]:
    """Parse one archived transcript (``.jsonl.gz``)."""
    is_subagent = "/subagents/" in "/" + rel
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
        return parse_lines(fh, is_subagent=is_subagent)
