"""Calculate the combined statistics and write them as text, Markdown or JSON."""

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any, Dict, List, Optional

from . import paths
from .store import Dataset

LANGUAGES = {
    ".py": "Python", ".pyi": "Python", ".ipynb": "Jupyter",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".rs": "Rust", ".go": "Go", ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin",
    ".swift": "Swift", ".m": "Objective-C", ".c": "C", ".h": "C/C++", ".cc": "C++", ".cpp": "C++",
    ".hpp": "C++", ".cu": "CUDA", ".cs": "C#", ".rb": "Ruby", ".php": "PHP", ".scala": "Scala",
    ".ex": "Elixir", ".exs": "Elixir", ".erl": "Erlang", ".hs": "Haskell", ".lua": "Lua",
    ".dart": "Dart", ".r": "R", ".jl": "Julia", ".zig": "Zig", ".sol": "Solidity",
    ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell", ".ps1": "PowerShell",
    ".sql": "SQL", ".html": "HTML", ".css": "CSS", ".scss": "CSS", ".vue": "Vue", ".svelte": "Svelte",
    ".md": "Markdown", ".mdx": "Markdown", ".rst": "reStructuredText", ".txt": "Text",
    ".json": "JSON", ".yaml": "YAML", ".yml": "YAML", ".toml": "TOML", ".tf": "Terraform",
    ".hcl": "Terraform", "dockerfile": "Dockerfile", "makefile": "Makefile", ".proto": "Protobuf",
}
CONFIG_LANGUAGES = {"Markdown", "Text", "JSON", "YAML", "TOML", "reStructuredText"}


# ---------------------------------------------------------------- small helpers


def _day(ep: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ep))


def _in_range(day: str, since: Optional[str], until: Optional[str]) -> bool:
    return (since is None or day >= since) and (until is None or day <= until)


def project_name(cwd: Optional[str]) -> str:
    if not cwd:
        return "(unknown)"
    cwd = cwd.replace("\\", "/")
    cwd = re.sub(r"/\.claude/worktrees/.*$", "", cwd)
    cwd = re.sub(r"/\.worktrees/.*$", "", cwd)
    p = PurePosixPath(cwd)
    parts = p.parts
    if str(p) in ("/", "/root") or (len(parts) == 3 and parts[1] in ("Users", "home")):
        return "~"
    return re.sub(r"\.[0-9a-f]{16}$", "", p.name) or "~"


def _streaks(days: List[str]):
    """Return (longest streak, its last day, current streak)."""
    if not days:
        return 0, None, 0
    ords = sorted({date.fromisoformat(d).toordinal() for d in days})
    best = run = 1
    best_end = ords[0]
    for prev, cur in zip(ords, ords[1:]):
        run = run + 1 if cur == prev + 1 else 1
        if run > best:
            best, best_end = run, cur
    if len(ords) == 1:
        best_end = ords[0]
    today = date.today().toordinal()
    current = 0
    if ords[-1] >= today - 1:
        current = 1
        for prev, cur in zip(reversed(ords[:-1]), reversed(ords)):
            if cur == prev + 1:
                current += 1
            else:
                break
    return best, date.fromordinal(best_end).isoformat(), current


def stats_cache_overcount(ds: Dataset):
    """Return (median overcount of stats-cache.json, the list of day ratios).

    Claude Code's stats-cache.json counts each streamed line of a response, so
    its token numbers are too high. Measure the ratio on days that both sources
    know; the median corrects the days that only stats-cache.json knows.
    """
    exact_by_host_day: Dict[str, Counter] = defaultdict(Counter)
    for ep, _model, _sid, i, o, cr, cw, host in ds.messages.values():
        exact_by_host_day[host][_day(ep)] += i + o + cr + cw
    ratios = []
    for host, days in ds.history.items():
        for d, exact in exact_by_host_day[host].items():
            cached = sum(((days.get(d) or {}).get("tokens") or {}).values())
            if cached and exact >= 1_000_000:
                ratios.append(cached / exact)
    ratios.sort()
    return (ratios[len(ratios) // 2] if ratios else None), ratios


def _pr_verification() -> Dict[str, Any]:
    return paths.read_json(paths.home() / "prs.json", {})


# ---------------------------------------------------------------- the calculation


def compute(
    ds: Dataset,
    since: Optional[str] = None,
    until: Optional[str] = None,
    redact: bool = False,
    top_projects: int = 10,
) -> Dict[str, Any]:
    ok = lambda ep: ep is not None and _in_range(_day(ep), since, until)  # noqa: E731

    # Sessions and their projects.
    session_project = {sid: project_name(s.get("cwd")) for sid, s in ds.sessions.items()}

    # Tokens, exact (one record per API response).
    models: Dict[str, Counter] = defaultdict(Counter)
    host_days: Dict[str, set] = defaultdict(set)
    host_tokens: Counter = Counter()
    month_tokens: Counter = Counter()
    project_tokens: Counter = Counter()
    project_days: Dict[str, set] = defaultdict(set)
    session_days: Dict[str, set] = defaultdict(set)
    for ep, model, sid, i, o, cr, cw, host in ds.messages.values():
        d = _day(ep)
        if not _in_range(d, since, until):
            continue
        c = models[model]
        c["input"] += i
        c["output"] += o
        c["cache_read"] += cr
        c["cache_write"] += cw
        total = i + o + cr + cw
        host_tokens[host] += total
        month_tokens[d[:7]] += total
        host_days[host].add(d)
        session_days[sid].add(d)
        proj = session_project.get(sid, "(unknown)")
        project_tokens[proj] += total
        project_days[proj].add(d)

    prompts = 0
    month_prompts: Counter = Counter()
    for ep, sid, host in ds.prompts.values():
        d = _day(ep)
        if not _in_range(d, since, until):
            continue
        prompts += 1
        month_prompts[d[:7]] += 1
        host_days[host].add(d)
        session_days[sid].add(d)
        project_days[session_project.get(sid, "(unknown)")].add(d)

    # Sessions: the main sessions with activity in the period.
    sessions_in = [sid for sid, s in ds.sessions.items() if s.get("main") and session_days.get(sid)]
    host_sessions: Counter = Counter(ds.sessions[sid]["host"] for sid in sessions_in)
    month_sessions: Counter = Counter(min(session_days[sid])[:7] for sid in sessions_in)
    project_sessions: Counter = Counter(session_project[sid] for sid in sessions_in)

    # Tool calls.
    tool_names: Counter = Counter()
    kinds: Counter = Counter()
    ext_counts: Counter = Counter()
    tool_calls = 0
    added = removed = 0
    for ep, sid, name, tkinds, ext, t_added, t_removed, host in ds.tools.values():
        if not ok(ep):
            continue
        tool_calls += 1
        added += t_added
        removed += t_removed
        tool_names[name] += 1
        for k in tkinds or []:
            kinds[k] += 1
        if ext:
            ext_counts[ext] += 1

    lang: Counter = Counter()
    for ext, n in ext_counts.items():
        lang[LANGUAGES.get(ext.lower(), "Other")] += n
    code_lang = Counter({k: v for k, v in lang.items() if k not in CONFIG_LANGUAGES and k != "Other"})
    code_total = sum(code_lang.values()) or 1
    languages = [[k, v, round(100.0 * v / code_total, 1)] for k, v in code_lang.most_common(8)]

    # PRs.
    pr_urls = [u for u, pr in ds.prs.items() if pr.get("ts") is None or ok(pr["ts"])]
    pr_repos = {(ds.prs[u].get("repo") or "").lower() for u in pr_urls if ds.prs[u].get("repo")}
    month_prs: Counter = Counter(_day(ds.prs[u]["ts"])[:7] for u in pr_urls if ds.prs[u].get("ts"))
    project_prs: Counter = Counter(session_project.get(ds.prs[u].get("sid"), "(unknown)") for u in pr_urls)
    ver = _pr_verification()
    viewer = (ver.get("viewer") or "").lower()
    vprs = ver.get("prs") or {}
    merged = [
        u for u in pr_urls
        if (vprs.get(u) or {}).get("merged") and ((vprs.get(u) or {}).get("author") or "").lower() == viewer
    ]
    checked = [u for u in pr_urls if u in vprs]
    merged_repos = {(ds.prs[u].get("repo") or "").lower() for u in merged}

    # Provider accounts.
    accounts = {ds.owners[sid] for sid in sessions_in if sid in ds.owners}
    no_account = sum(1 for sid in sessions_in if sid not in ds.owners)
    providers: Counter = Counter(ds.sessions[sid].get("provider") or "unknown" for sid in sessions_in)

    overcount, ratios = stats_cache_overcount(ds)
    divisor = overcount if overcount and overcount > 1 else 1.0

    # Days that only stats-cache.json still knows (their transcripts are gone).
    legacy_raw_tokens = 0
    legacy_tokens = 0
    legacy_sessions = 0
    legacy_days_all: set = set()
    host_legacy: Counter = Counter()
    month_legacy_tokens: Counter = Counter()
    for host, days in ds.history.items():
        for d, row in days.items():
            if not _in_range(d, since, until) or d in host_days[host]:
                continue
            raw = sum((row.get("tokens") or {}).values())
            tok = int(round(raw / divisor))
            act = row.get("activity") or {}
            if not raw and not act.get("messages"):
                continue
            legacy_raw_tokens += raw
            legacy_tokens += tok
            host_tokens[host] += tok
            legacy_sessions += act.get("sessions", 0)
            legacy_days_all.add(d)
            host_legacy[host] += 1
            month_legacy_tokens[d[:7]] += tok
            month_sessions[d[:7]] += act.get("sessions", 0)
            host_sessions[host] += act.get("sessions", 0)

    # Activity.
    bucket_days = set()
    day_minutes: Counter = Counter()
    hours = [0] * 24
    weekdays = [0] * 7
    active_buckets = 0
    for b in ds.buckets:
        ep = b * 300
        d = _day(ep)
        if not _in_range(d, since, until):
            continue
        active_buckets += 1
        bucket_days.add(d)
        day_minutes[d] += 5
        lt = time.localtime(ep)
        hours[lt.tm_hour] += 1
        weekdays[lt.tm_wday] += 1
    active_days = sorted(bucket_days | legacy_days_all)
    longest, longest_end, current = _streaks(active_days)

    # Months.
    months = sorted(set(month_tokens) | set(month_legacy_tokens) | set(month_sessions) | set(month_prs))
    month_days: Counter = Counter(d[:7] for d in active_days)
    month_rows = [
        {
            "month": m,
            "active_days": month_days[m],
            "sessions": month_sessions[m],
            "prompts": month_prompts[m],
            "prs": month_prs[m],
            "tokens": month_tokens[m] + month_legacy_tokens[m],
            "approx": month_legacy_tokens[m] > 0,
        }
        for m in months
    ]

    # Projects.
    projects = [p for p in project_days if p not in ("(unknown)",)]
    ranked = sorted(projects, key=lambda p: (-len(project_days[p]), -project_tokens[p], p))
    alias = {p: ("project-%02d" % (i + 1)) for i, p in enumerate(ranked)} if redact else {p: p for p in ranked}
    project_rows = [
        {
            "project": alias[p],
            "active_days": len(project_days[p]),
            "sessions": project_sessions[p],
            "prs": project_prs[p],
            "tokens": project_tokens[p],
        }
        for p in ranked[:top_projects]
    ]

    # Hosts.
    host_rows = []
    for host in ds.hosts:
        all_days = sorted(set(host_days[host]) | {
            d for d, row in ds.history.get(host, {}).items()
            if _in_range(d, since, until) and d not in host_days[host]
            and (sum((row.get("tokens") or {}).values()) or (row.get("activity") or {}).get("messages"))
        })
        meta = ds.host_meta.get(host, {})
        host_rows.append(
            {
                "host": host,
                "sessions": host_sessions[host],
                "active_days": len(all_days),
                "tokens": host_tokens[host],
                "first_day": all_days[0] if all_days else None,
                "last_day": all_days[-1] if all_days else None,
                "days_only_in_stats_cache": host_legacy[host],
                "cleanup_period_days": meta.get("cleanup_period_days"),
                "last_copy": meta.get("last_copy"),
            }
        )

    model_rows = []
    for model, c in sorted(models.items(), key=lambda kv: -sum(kv[1].values())):
        model_rows.append(dict(model=model, total=sum(c.values()), **c))
    totals = Counter()
    for c in models.values():
        totals.update(c)

    all_days_sorted = active_days
    detail_days = sorted({d for d in (_day(m[0]) for m in ds.messages.values()) if _in_range(d, since, until)})
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "tool": "tokstats",
        "sources": ["claude-code"],
        "redacted": redact,
        "period": {
            "from": all_days_sorted[0] if all_days_sorted else None,
            "to": all_days_sorted[-1] if all_days_sorted else None,
            "transcripts_from": detail_days[0] if detail_days else None,
        },
        "hosts": host_rows,
        "outcomes": {
            "prs_worked_on": len(pr_urls),
            "pr_repositories": len(pr_repos),
            "merged_prs_verified": len(merged) if checked else None,
            "merged_pr_repositories": len(merged_repos) if checked else None,
            "prs_checked_on_github": len(checked),
            "github_login": ver.get("viewer"),
            "pr_create_commands": kinds["pr_create"],
            "commits": kinds["commit"],
            "projects": len(projects),
            "projects_3plus_days": sum(1 for p in projects if len(project_days[p]) >= 3),
            "lines_added": added,
            "lines_removed": removed,
            "languages": languages,
        },
        "activity": {
            "active_days": len(active_days),
            "longest_streak_days": longest,
            "longest_streak_end": longest_end,
            "current_streak_days": current,
            "active_hours": round(active_buckets * 5 / 60.0, 1),
            "sessions": len(sessions_in) + legacy_sessions,
            "sessions_only_in_stats_cache": legacy_sessions,
            "prompts": prompts,
            "tool_calls": tool_calls,
            "test_runs": kinds["test"],
            "subagent_runs": sum(1 for ep, _h in ds.subagent_runs if ok(ep)),
            "hours_local": hours,
            "weekdays_local": weekdays,
            "top_tools": tool_names.most_common(8),
            # minutes with activity per day; None = a day that only stats-cache.json knows
            "daily_minutes": {d: (day_minutes[d] if d in day_minutes else None) for d in active_days},
        },
        "tokens": {
            "input": totals["input"],
            "output": totals["output"],
            "cache_read": totals["cache_read"],
            "cache_write": totals["cache_write"],
            "total": sum(totals.values()),
            "only_in_stats_cache_estimate": legacy_tokens,
            "only_in_stats_cache_raw": legacy_raw_tokens,
            "days_only_in_stats_cache": len(legacy_days_all),
            "stats_cache_overcount": round(overcount, 2) if overcount else None,
            "stats_cache_overcount_days": len(ratios),
        },
        "models": model_rows,
        "months": month_rows,
        "projects": project_rows,
        "accounts": {
            "subscription_accounts": len(accounts),
            "sessions_without_account_record": no_account,
            "providers": dict(providers.most_common()),
        },
    }


# ---------------------------------------------------------------- formatting

SPARK = " ▁▂▃▄▅▆▇█"


def fmt_n(n) -> str:
    return "{:,}".format(int(n))


def fmt_tok(n) -> str:
    n = float(n)
    for size, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "k")):
        if abs(n) >= size:
            return ("%.2f" % (n / size)).rstrip("0").rstrip(".") + suffix
    return str(int(n))


def spark(values: List[int]) -> str:
    top = max(values) if values else 0
    if top <= 0:
        return " " * len(values)
    return "".join(SPARK[0 if v <= 0 else max(1, round(v / top * 8))] for v in values)


def bar(value: float, top: float, width: int = 20) -> str:
    if top <= 0 or value <= 0:
        return ""
    return "█" * max(1, int(round(value / top * width)))


def _table(headers: List[str], rows: List[List[str]], right: set) -> List[str]:
    widths = [len(h) for h in headers]
    for r in rows:
        for i, cell in enumerate(r):
            widths[i] = max(widths[i], len(cell))
    def line(cells):
        out = []
        for i, cell in enumerate(cells):
            out.append(cell.rjust(widths[i]) if i in right else cell.ljust(widths[i]))
        return "  " + "  ".join(out).rstrip()
    return [line(headers)] + [line(r) for r in rows]


def _md_table(headers: List[str], rows: List[List[str]], right: set) -> List[str]:
    out = ["| " + " | ".join(headers) + " |"]
    out.append("|" + "|".join((" ---: " if i in right else " --- ") for i in range(len(headers))) + "|")
    for r in rows:
        out.append("| " + " | ".join(r) + " |")
    return out


def _outcome_lines(s: Dict[str, Any]) -> List[List[str]]:
    o = s["outcomes"]
    rows = []
    if o["merged_prs_verified"] is not None:
        rows.append([
            "Merged PRs (verified)",
            "%s in %s repositories (GitHub: author %s, %s of %s PRs checked)"
            % (fmt_n(o["merged_prs_verified"]), fmt_n(o["merged_pr_repositories"]), o["github_login"],
               fmt_n(o["prs_checked_on_github"]), fmt_n(o["prs_worked_on"])),
        ])
    rows.append(["PRs worked on", "%s in %s repositories" % (fmt_n(o["prs_worked_on"]), fmt_n(o["pr_repositories"]))])
    rows.append(["Commits", fmt_n(o["commits"])])
    rows.append(["Projects", "%s (%s with 3+ active days)" % (fmt_n(o["projects"]), fmt_n(o["projects_3plus_days"]))])
    if o["lines_added"] or o["lines_removed"]:
        rows.append(["Lines changed", "+%s / -%s (Edit and Write tool calls)"
                     % (fmt_n(o["lines_added"]), fmt_n(o["lines_removed"]))])
    if o["languages"]:
        rows.append(["Languages", ", ".join("%s %d%%" % (k, round(p)) for k, _n, p in o["languages"][:6])])
    return rows


def _activity_lines(s: Dict[str, Any]) -> List[List[str]]:
    a = s["activity"]
    streak = "longest streak %d days" % a["longest_streak_days"]
    if a["current_streak_days"] > 1:
        streak += ", current %d" % a["current_streak_days"]
    return [
        ["Active days", "%s (%s)" % (fmt_n(a["active_days"]), streak)],
        ["Active time", "%s hours (5-minute buckets with activity)" % fmt_n(a["active_hours"])],
        ["Sessions", "%s (%s prompts, %s subagent runs)" % (fmt_n(a["sessions"]), fmt_n(a["prompts"]), fmt_n(a["subagent_runs"]))],
        ["Tool calls", "%s (%s test runs)" % (fmt_n(a["tool_calls"]), fmt_n(a["test_runs"]))],
    ]


def _header(s: Dict[str, Any]) -> str:
    hosts = [h["host"] for h in s["hosts"]]
    p = s["period"]
    return "%d host%s (%s) · %s to %s" % (
        len(hosts), "" if len(hosts) == 1 else "s", ", ".join(hosts), p["from"] or "-", p["to"] or "-",
    )


def _model_rows(s):
    rows = [[m["model"], fmt_tok(m["input"]), fmt_tok(m["output"]), fmt_tok(m["cache_read"]),
             fmt_tok(m["cache_write"]), fmt_tok(m["total"])] for m in s["models"]]
    t = s["tokens"]
    if t["days_only_in_stats_cache"]:
        rows.append(["total, transcripts", fmt_tok(t["input"]), fmt_tok(t["output"]), fmt_tok(t["cache_read"]),
                     fmt_tok(t["cache_write"]), fmt_tok(t["total"])])
        rows.append(["older days (estimate)", "", "", "", "", "~" + fmt_tok(t["only_in_stats_cache_estimate"])])
        rows.append(["total", "", "", "", "", "~" + fmt_tok(t["total"] + t["only_in_stats_cache_estimate"])])
    else:
        rows.append(["total", fmt_tok(t["input"]), fmt_tok(t["output"]), fmt_tok(t["cache_read"]),
                     fmt_tok(t["cache_write"]), fmt_tok(t["total"])])
    return rows


def _host_rows(s):
    rows = []
    for h in s["hosts"]:
        rows.append([
            h["host"], fmt_n(h["sessions"]), fmt_n(h["active_days"]),
            ("~" if h["days_only_in_stats_cache"] else "") + fmt_tok(h["tokens"]),
            h["first_day"] or "-", h["last_day"] or "-",
            str(h["cleanup_period_days"]) if h["cleanup_period_days"] is not None else "-",
        ])
    return rows


def _month_rows(s, with_bar=True):
    top = max([m["tokens"] for m in s["months"]] or [0])
    rows = []
    for m in s["months"]:
        tok = ("~" if m["approx"] else "") + fmt_tok(m["tokens"]) if m["tokens"] else "-"
        row = [m["month"], fmt_n(m["active_days"]), fmt_n(m["sessions"]), fmt_n(m["prs"]), tok]
        if with_bar:
            row.append(bar(m["tokens"], top))
        rows.append(row)
    return rows


def _project_rows(s):
    return [[p["project"], fmt_n(p["active_days"]), fmt_n(p["sessions"]), fmt_n(p["prs"]), fmt_tok(p["tokens"])]
            for p in s["projects"]]


def _notes(s) -> List[str]:
    notes = []
    t = s["tokens"]
    p = s["period"]
    if t["days_only_in_stats_cache"]:
        if t["stats_cache_overcount"]:
            how = ("stats-cache.json counts each streamed line of a response; on %d days that both sources know, "
                   "it shows %.2fx the real tokens (median), so tokstats divides by %.2f"
                   % (t["stats_cache_overcount_days"], t["stats_cache_overcount"], t["stats_cache_overcount"]))
        else:
            how = "stats-cache.json counts each streamed line of a response, so this number is too high"
        notes.append(
            "~ = estimate. Claude Code already deleted the transcripts of %d days. For these days only the daily "
            "totals in stats-cache.json remain: ~%s tokens (%s)."
            % (t["days_only_in_stats_cache"], fmt_tok(t["only_in_stats_cache_estimate"]), how)
        )
        notes.append(
            "Outcomes, projects, prompts, tool calls and active time come from the archived transcripts only "
            "(from %s)." % (p.get("transcripts_from") or "-")
        )
    acc = s["accounts"]
    prov = acc.get("providers") or {}
    names = {"anthropic": "Anthropic", "vertex": "Google Vertex AI", "bedrock": "Amazon Bedrock", "unknown": "unknown"}
    notes.append(
        "API providers by session: %s. Accounts: %d Claude account(s); %s sessions have no account record "
        "(older Claude Code versions and some providers do not write it)."
        % (", ".join("%s %s" % (names.get(k, k), fmt_n(v)) for k, v in prov.items()) or "-",
           acc["subscription_accounts"], fmt_n(acc["sessions_without_account_record"]))
    )
    return notes


HOURS_AXIS = "0     6     12    18   23"


def render_text(s: Dict[str, Any]) -> str:
    out = ["tokstats · " + _header(s), ""]
    out.append("OUTCOMES")
    out += _table(["", ""], _outcome_lines(s), set())[1:]
    out += ["", "ACTIVITY"]
    rows = _activity_lines(s) + [["Hours (local)", spark(s["activity"]["hours_local"])]]
    out += _table(["", ""], rows, set())[1:]
    out.append("  " + " " * max(len(r[0]) for r in rows) + "  " + HOURS_AXIS)
    out += ["", "TOKENS BY MODEL"]
    out += _table(["model", "input", "output", "cache read", "cache write", "total"], _model_rows(s), {1, 2, 3, 4, 5})
    out += ["", "HOSTS"]
    out += _table(["host", "sessions", "active days", "tokens", "first day", "last day", "cleanup days"],
                  _host_rows(s), {1, 2, 3, 6})
    out += ["", "MONTHS"]
    out += _table(["month", "days", "sessions", "PRs", "tokens", ""], _month_rows(s), {1, 2, 3, 4})
    if s["projects"]:
        out += ["", "TOP PROJECTS"]
        out += _table(["project", "active days", "sessions", "PRs", "tokens"], _project_rows(s), {1, 2, 3, 4})
    out += [""] + ["Note: " + n for n in _notes(s)]
    return "\n".join(out) + "\n"


def render_markdown(s: Dict[str, Any]) -> str:
    out = ["## tokstats report", "", _header(s), "", "### Outcomes", ""]
    out += _md_table(["", ""], _outcome_lines(s), set())
    out += ["", "### Activity", ""]
    out += _md_table(["", ""], _activity_lines(s), set())
    out += ["", "Activity by hour of the day (local time):", "", "```",
            spark(s["activity"]["hours_local"]), HOURS_AXIS, "```", "", "### Tokens by model", ""]
    out += _md_table(["model", "input", "output", "cache read", "cache write", "total"], _model_rows(s), {1, 2, 3, 4, 5})
    out += ["", "### Hosts", ""]
    out += _md_table(["host", "sessions", "active days", "tokens", "first day", "last day", "cleanup days"],
                     _host_rows(s), {1, 2, 3, 6})
    out += ["", "### Months", ""]
    out += _md_table(["month", "days", "sessions", "PRs", "tokens", ""],
                     [r[:-1] + ["`" + r[-1] + "`" if r[-1] else ""] for r in _month_rows(s)], {1, 2, 3, 4})
    if s["projects"]:
        out += ["", "### Top projects", ""]
        out += _md_table(["project", "active days", "sessions", "PRs", "tokens"], _project_rows(s), {1, 2, 3, 4})
    out += [""] + ["> " + n + "\n>" for n in _notes(s)]
    if out[-1].endswith("\n>"):
        out[-1] = out[-1][: -len("\n>")]
    return "\n".join(out) + "\n"


def render_json(s: Dict[str, Any]) -> str:
    return json.dumps(s, indent=2) + "\n"


def default_since(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()
