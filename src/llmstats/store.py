"""Load the parsed summaries of all archived transcripts, with a parse cache."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from . import archive, paths
from .parse import PARSER_VERSION, parse_archived_file


def load_host(host: str):
    """Yield (relative path, summary) for each archived transcript of a host."""
    cache_dir = paths.cache_root() / host
    for rel, path in archive.archived_files(host):
        st = path.stat()
        cpath = cache_dir / (rel + ".json")
        cached = paths.read_json(cpath, None)
        if (
            isinstance(cached, dict)
            and cached.get("size") == st.st_size
            and cached.get("mtime_ns") == st.st_mtime_ns
            and (cached.get("data") or {}).get("parser") == PARSER_VERSION
        ):
            yield rel, cached["data"]
            continue
        data = parse_archived_file(path, rel)
        paths.write_json(cpath, {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "data": data})
        yield rel, data


class Dataset:
    """All hosts merged. Each item is kept once, also when two hosts have a copy."""

    def __init__(self) -> None:
        self.messages: Dict[str, list] = {}  # key -> [ep, model, sid, in, out, cr, cw, host]
        self.tools: Dict[str, list] = {}  # id -> [ep, sid, name, kinds, ext, host]
        self.prompts: Dict[str, list] = {}  # uuid -> [ep, sid, host]
        self.prs: Dict[str, dict] = {}
        self.lines: Dict[str, list] = {}
        self.owners: Dict[str, str] = {}
        self.sessions: Dict[str, dict] = {}
        self.buckets: set = set()
        self.subagent_runs: List[list] = []  # [first ep, host]
        self.history: Dict[str, dict] = {}  # host -> stats-history days
        self.host_meta: Dict[str, dict] = {}
        self.hosts: List[str] = []

    def add(self, host: str, data: Dict[str, Any]) -> None:
        for key, m in data["messages"].items():
            cur = self.messages.get(key)
            if cur is None:
                self.messages[key] = list(m) + [host]
            else:
                for i in range(3, 7):
                    cur[i] = max(cur[i], m[i])
        for key, t in data["tools"].items():
            if key not in self.tools:
                self.tools[key] = list(t) + [host]
        for key, p in data["prompts"].items():
            if key not in self.prompts:
                self.prompts[key] = list(p) + [host]
        for url, pr in data["prs"].items():
            old = self.prs.get(url)
            if old is None or (pr.get("ts") is not None and (old.get("ts") is None or pr["ts"] < old["ts"])):
                self.prs[url] = dict(pr, host=host)
        for sid, (a, r) in data["lines"].items():
            cur = self.lines.get(sid, [0, 0])
            self.lines[sid] = [max(cur[0], a), max(cur[1], r)]
        self.owners.update(data["owners"])
        for sid, s in data["sessions"].items():
            cur = self.sessions.get(sid)
            if cur is None:
                cur = self.sessions[sid] = dict(s, host=host, main=False)
            else:
                cur["first"] = min(cur["first"], s["first"])
                cur["last"] = max(cur["last"], s["last"])
                for f in ("cwd", "version", "entrypoint"):
                    cur[f] = cur.get(f) or s.get(f)
            if not data["subagent"]:
                cur["main"] = True
                if s.get("cwd"):
                    cur["cwd"] = cur.get("main_cwd") or s["cwd"]
                    cur["main_cwd"] = cur["cwd"]
        self.buckets.update(data["buckets"])
        if data["subagent"] and data["sessions"]:
            first = min(s["first"] for s in data["sessions"].values())
            self.subagent_runs.append([first, host])


def load(hosts: Optional[Iterable[str]] = None) -> Dataset:
    ds = Dataset()
    wanted = set(hosts) if hosts else None
    for host in paths.list_hosts():
        if wanted is not None and host not in wanted:
            continue
        ds.hosts.append(host)
        for _rel, data in load_host(host):
            ds.add(host, data)
        hdir = paths.host_dir(host)
        ds.history[host] = paths.read_json(hdir / "stats-history.json", {}).get("days", {})
        ds.host_meta[host] = paths.read_json(hdir / "host.json", {})
    return ds
