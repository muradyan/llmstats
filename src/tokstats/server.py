"""Link this host to tokstats.dev and upload daily totals.

The upload holds one row for each archive host and day. A row has no prompts,
no code, no file paths and no project names; `tokstats upload --dry-run`
prints the exact rows.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

from . import __version__, github, paths, report, store

DEFAULT_SERVER = "https://tokstats.dev"
BATCH = 400


# ---------------------------------------------------------------- configuration


def link_config() -> Dict[str, Any]:
    link = paths.load_config().get("link")
    return link if isinstance(link, dict) else {}


def server_url(override: Optional[str] = None) -> str:
    return (override or os.environ.get("TOKSTATS_SERVER") or link_config().get("server") or DEFAULT_SERVER).rstrip("/")


def _save_link(link: Optional[Dict[str, Any]]) -> None:
    cfg = paths.load_config()
    if link:
        cfg["link"] = link
    else:
        cfg.pop("link", None)
    paths.save_config(cfg)
    try:
        os.chmod(paths.config_path(), 0o600)  # the file holds the host token
    except OSError:
        pass


# ---------------------------------------------------------------- HTTP


def _request(method: str, url: str, body: Any = None, token: Optional[str] = None, timeout: int = 60) -> Any:
    data = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", "tokstats/%s" % __version__)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        try:
            msg = json.loads(exc.read().decode("utf-8")).get("error")
        except Exception:  # noqa: BLE001 - any body
            msg = None
        raise RuntimeError("%s %s: %s" % (method, url, msg or "HTTP %d" % exc.code))
    except urllib.error.URLError as exc:
        raise RuntimeError("cannot reach %s: %s" % (url, exc.reason))
    return json.loads(text) if text else {}


def _api(method: str, path: str, body: Any = None, auth: bool = True) -> Any:
    link = link_config()
    token = None
    if auth:
        token = link.get("token")
        if not token:
            raise RuntimeError("this host is not linked; run `tokstats link` first")
    return _request(method, server_url() + path, body, token)


# ---------------------------------------------------------------- day rows


def _slots(buckets) -> Optional[str]:
    """36 bytes, one bit for each 5-minute slot of the local day, in base64."""
    b = bytearray(36)
    for ep in buckets:
        lt = time.localtime(ep)
        i = (lt.tm_hour * 60 + lt.tm_min) // 5
        b[i >> 3] |= 1 << (i & 7)
    return base64.b64encode(bytes(b)).decode("ascii")


def _blank(host: str, day: str) -> Dict[str, Any]:
    return {
        "host": host, "date": day, "tokens": {}, "approx_tokens": 0, "legacy": False, "slots": None,
        "sessions": 0, "prompts": 0, "tool_calls": 0, "commits": 0, "tests": 0,
        "lines_added": 0, "lines_removed": 0, "languages": {}, "prs": [],
    }


def day_rows(ds: store.Dataset) -> List[Dict[str, Any]]:
    """One row for each archive host and local day, with the same rules as the report."""
    day = report._day
    rows: Dict[tuple, Dict[str, Any]] = {}

    def row(host: str, d: str) -> Dict[str, Any]:
        key = (host, d)
        if key not in rows:
            rows[key] = _blank(host, d)
        return rows[key]

    tokens: Dict[tuple, Dict[str, List[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))
    exact_days: Dict[str, set] = defaultdict(set)
    session_first: Dict[str, str] = {}
    for ep, model, sid, i, o, cr, cw, host in ds.messages.values():
        d = day(ep)
        t = tokens[(host, d)][model]
        t[0] += i
        t[1] += o
        t[2] += cr
        t[3] += cw
        row(host, d)
        exact_days[host].add(d)
        if sid not in session_first or d < session_first[sid]:
            session_first[sid] = d
    for key, models in tokens.items():
        rows[key]["tokens"] = {m: v for m, v in models.items()}

    for ep, sid, host in ds.prompts.values():
        d = day(ep)
        row(host, d)["prompts"] += 1
        exact_days[host].add(d)
        if sid not in session_first or d < session_first[sid]:
            session_first[sid] = d

    for sid, s in ds.sessions.items():
        if s.get("main") and sid in session_first:
            row(s["host"], session_first[sid])["sessions"] += 1

    langs: Dict[tuple, Counter] = defaultdict(Counter)
    for ep, _sid, _name, kinds, ext, added, removed, host in ds.tools.values():
        if ep is None:
            continue
        r = row(host, day(ep))
        r["tool_calls"] += 1
        r["lines_added"] += added
        r["lines_removed"] += removed
        kinds = kinds or []
        r["commits"] += kinds.count("commit")
        r["tests"] += kinds.count("test")
        if ext:
            lang = report.LANGUAGES.get(ext.lower())
            if lang and lang not in report.CONFIG_LANGUAGES:
                langs[(host, r["date"])][lang] += 1
    for key, c in langs.items():
        rows[key]["languages"] = dict(c)

    for url, pr in ds.prs.items():
        if pr.get("ts") is not None and github.parse_url(url):
            row(pr.get("host") or ds.hosts[0], day(pr["ts"]))["prs"].append(url)

    for host, buckets in ds.host_buckets.items():
        by_day: Dict[str, list] = defaultdict(list)
        for b in buckets:
            by_day[day(b * 300)].append(b * 300)
        for d, eps in by_day.items():
            row(host, d)["slots"] = _slots(eps)

    # Old days that only stats-cache.json still knows: an estimate, marked as legacy.
    overcount, _ratios = report.stats_cache_overcount(ds)
    divisor = overcount if overcount and overcount > 1 else 1.0
    for host, days in ds.history.items():
        for d, h in days.items():
            if d in exact_days[host]:
                continue
            raw = sum((h.get("tokens") or {}).values())
            act = h.get("activity") or {}
            if not raw and not act.get("messages"):
                continue
            r = row(host, d)
            r["legacy"] = True
            r["approx_tokens"] = int(round(raw / divisor))
            r["sessions"] = max(r["sessions"], int(act.get("sessions") or 0))

    out = []
    for (host, d), r in sorted(rows.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        r["prs"] = sorted(set(r["prs"]))
        out.append(r)
    return out


def _row_hash(r: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(r, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def _state_path():
    return paths.home() / "uploaded.json"


# ---------------------------------------------------------------- commands


def link(host_name: Optional[str] = None, server: Optional[str] = None) -> Dict[str, Any]:
    """Prove the GitHub account with a secret gist, and get a host token."""
    base = server_url(server)
    login = github.viewer_login()
    host = paths.safe_name(host_name or paths.local_host_name())
    start = _request("POST", base + "/api/link/start", {"login": login, "host": host})
    gist_id = github.create_secret_gist(
        start["file"], start["code"] + "\n", "tokstats link code for tokstats.dev (tokstats deletes this gist)"
    )
    try:
        res = _request("POST", base + "/api/link/finish", {"id": start["id"], "gist_id": gist_id})
    finally:
        github.delete_gist(gist_id)
    _save_link({"server": base, "login": res["login"], "token": res["token"], "linked": int(time.time())})
    try:
        os.remove(_state_path())  # a new link uploads all days again
    except OSError:
        pass
    return res


def upload(dry_run: bool = False, everything: bool = False) -> Dict[str, Any]:
    ds = store.load()
    rows = day_rows(ds)
    state = {} if everything else paths.read_json(_state_path(), {})
    changed = [r for r in rows if state.get("%s|%s" % (r["host"], r["date"])) != _row_hash(r)]
    if dry_run:
        return {"rows": changed, "total": len(rows)}
    out: Dict[str, Any] = {"sent": 0, "total": len(rows)}
    for i in range(0, len(changed), BATCH):
        part = changed[i : i + BATCH]
        res = _api("PUT", "/api/days", {"days": part})
        out["sent"] += res.get("written", 0)
        for key in ("prs_to_check", "not_readable", "not_readable_owners", "install_url"):
            if key in res:
                out[key] = res[key]
        for r in part:
            state["%s|%s" % (r["host"], r["date"])] = _row_hash(r)
        paths.write_json(_state_path(), state)
    return out


def unreadable_hint(info: Dict[str, Any]) -> Optional[str]:
    """A line about the PRs that the server cannot read, or None."""
    n = info.get("not_readable") or 0
    if not n:
        return None
    owners = ", ".join(info.get("not_readable_owners") or [])
    line = "%d PRs are in repositories that %s cannot read (%s)." % (n, server_url(), owners or "private or deleted")
    if info.get("install_url"):
        line += " To count them, install the GitHub App on those accounts: %s" % info["install_url"]
    return line


def me() -> Dict[str, Any]:
    return _api("GET", "/api/me")


def publish(public: bool = True) -> Dict[str, Any]:
    return _api("POST", "/api/me/visibility", {"public": public})


def unlink(delete: bool = False) -> str:
    if not link_config().get("token"):
        return "this host is not linked"
    if delete:
        _api("DELETE", "/api/me")
        msg = "deleted all your data on %s; the local archive stays" % server_url()
    else:
        _api("DELETE", "/api/token")
        msg = "unlinked this host; the data on %s stays (use --delete to delete it)" % server_url()
    _save_link(None)
    try:
        os.remove(_state_path())
    except OSError:
        pass
    return msg
