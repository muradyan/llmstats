"""Draw an SVG card with the main numbers, for a GitHub profile README or a CV."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape

from .report import fmt_n

W = 720
PAD = 24
CELL = 10
STEP = 12
WEEKS = 53

THEMES = {
    "light": {
        "bg": "#ffffff", "border": "#d0d7de", "text": "#1f2328", "muted": "#59636e",
        "levels": ["#ebedf0", "#f6d5c2", "#efa57c", "#dd7444", "#b84c22"],
    },
    "dark": {
        "bg": "#0d1117", "border": "#30363d", "text": "#e6edf3", "muted": "#9198a1",
        "levels": ["#161b22", "#4b2a1b", "#7f3f21", "#c0592a", "#ee8a55"],
    },
}

LANGUAGE_COLORS = {
    "Python": "#3572A5", "JavaScript": "#f1e05a", "TypeScript": "#3178c6", "Rust": "#dea584",
    "Go": "#00ADD8", "Java": "#b07219", "Kotlin": "#A97BFF", "Swift": "#F05138", "C": "#555555",
    "C++": "#f34b7d", "C/C++": "#f34b7d", "C#": "#178600", "Ruby": "#701516", "PHP": "#4F5D95",
    "HTML": "#e34c26", "CSS": "#663399", "Shell": "#89e051", "SQL": "#e38c00", "Vue": "#41b883",
    "Svelte": "#ff3e00", "Dart": "#00B4AB", "Scala": "#c22d40", "Elixir": "#6e4a7e", "Lua": "#000080",
    "CUDA": "#3A4E3A", "Jupyter": "#DA5B0B", "Terraform": "#7B42BC", "Dockerfile": "#384d54",
    "Haskell": "#5e5086", "Zig": "#ec915c", "Julia": "#a270ba", "R": "#198CE7", "Objective-C": "#438eff",
}
OTHER_COLOR = "#8b949e"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _short_tokens(n: float) -> str:
    """Three significant digits at most: 19.02B -> 19B, 4.56M -> 4.56M, 345.6k -> 346k."""
    for size, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "k")):
        if n >= size:
            v = n / size
            text = "%.0f" % v if v >= 10 else ("%.1f" % v).rstrip("0").rstrip(".")
            return text + suffix
    return str(int(n))


def _level(minutes: Optional[int]) -> int:
    if minutes is None:
        return 2  # active, but only stats-cache.json knows the day: no minutes
    if minutes <= 0:
        return 0
    if minutes <= 30:
        return 1
    if minutes <= 120:
        return 2
    if minutes <= 300:
        return 3
    return 4


def _month_label(iso: Optional[str]) -> str:
    if not iso:
        return "-"
    return "%s %s" % (MONTHS[int(iso[5:7]) - 1], iso[:4])


def _style(theme: str) -> str:
    def rules(t: Dict[str, Any]) -> str:
        lv = "".join(".l%d{fill:%s}" % (i, c) for i, c in enumerate(t["levels"]))
        return (".bg{fill:%s;stroke:%s}.t{fill:%s}.m{fill:%s}%s"
                % (t["bg"], t["border"], t["text"], t["muted"], lv))
    base = ("text{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif}"
            ".b{font-weight:600}")
    if theme == "auto":
        return base + rules(THEMES["light"]) + "@media (prefers-color-scheme:dark){%s}" % rules(THEMES["dark"])
    return base + rules(THEMES[theme])


def render_card(s: Dict[str, Any], theme: str = "auto", title: Optional[str] = None,
                today: Optional[date] = None) -> str:
    if theme not in ("auto", "light", "dark"):
        raise ValueError("theme must be auto, light or dark")
    o, a, t = s["outcomes"], s["activity"], s["tokens"]
    today = today or date.today()
    login = o.get("github_login")
    title = title or ("%s · AI coding with Claude Code" % login if login else "AI coding with Claude Code")
    period = "%s – %s" % (_month_label(s["period"]["from"]), _month_label(s["period"]["to"]))

    if o.get("merged_prs_verified") is not None:
        pr_value, pr_label = fmt_n(o["merged_prs_verified"]), "merged PRs, verified"
    else:
        pr_value, pr_label = fmt_n(o["prs_worked_on"]), "PRs"
    total_tokens = t["total"] + t.get("only_in_stats_cache_estimate", 0)
    approx = "~" if t.get("only_in_stats_cache_estimate") else ""
    stats = [
        (pr_value, pr_label),
        (fmt_n(a["active_days"]), "active days"),
        ("%d days" % a["longest_streak_days"], "longest streak"),
        (approx + _short_tokens(total_tokens), "tokens"),
    ]

    out: List[str] = []
    add = out.append

    # Heatmap: 53 weeks that end with the week of today, Sunday first.
    end = today
    start = end - timedelta(days=(end.weekday() + 1) % 7 + 7 * (WEEKS - 1))
    daily = a.get("daily_minutes") or {}
    hx = PAD + (W - 2 * PAD - WEEKS * STEP + (STEP - CELL)) // 2
    hy = 160
    cells = []
    month_labels = []
    last_month = None
    year_days = 0
    for week in range(WEEKS):
        for wd in range(7):
            d = start + timedelta(days=week * 7 + wd)
            if d > end:
                break
            iso = d.isoformat()
            lvl = _level(daily[iso]) if iso in daily else 0
            if lvl:
                year_days += 1
            cells.append('<rect x="%d" y="%d" width="%d" height="%d" rx="2" class="l%d"><title>%s%s</title></rect>'
                         % (hx + week * STEP, hy + wd * STEP, CELL, CELL, lvl, iso,
                            "" if iso not in daily else (": active" if daily[iso] is None
                                                         else ": %d min" % daily[iso])))
            if wd == 0 and d.month != last_month and d.day <= 7:
                if week < WEEKS - 2:
                    month_labels.append('<text x="%d" y="%d" font-size="10" class="m">%s</text>'
                                        % (hx + week * STEP, hy - 6, MONTHS[d.month - 1]))
                last_month = d.month

    # Languages.
    langs = o.get("languages") or []
    shown = langs[:5]
    other = max(0.0, 100.0 - sum(p for _n, _c, p in shown))
    segments = [(n, p, LANGUAGE_COLORS.get(n, OTHER_COLOR)) for n, _c, p in shown]
    if other >= 1:
        segments.append(("Other", other, OTHER_COLOR))

    height = 352 if segments else 300
    add('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
        'role="img" aria-label="%s">' % (W, height, W, height, escape(title, {'"': "&quot;"})))
    add("<title>%s</title>" % escape(title))
    add("<style>%s</style>" % _style(theme))
    add('<rect x="0.5" y="0.5" width="%d" height="%d" rx="10" class="bg"/>' % (W - 1, height - 1))
    add('<text x="%d" y="40" font-size="17" class="t b">%s</text>' % (PAD, escape(title)))
    add('<text x="%d" y="40" font-size="12" text-anchor="end" class="m">%s</text>' % (W - PAD, escape(period)))

    col = (W - 2 * PAD) / 4.0
    for i, (value, label) in enumerate(stats):
        x = PAD + i * col
        add('<text x="%d" y="94" font-size="30" class="t b">%s</text>' % (x, escape(value)))
        add('<text x="%d" y="116" font-size="12" class="m">%s</text>' % (x, escape(label)))

    out.extend(month_labels)
    out.extend(cells)
    ly = hy + 7 * STEP + 16
    add('<text x="%d" y="%d" font-size="11" class="m">%s active days in the last 12 months</text>'
        % (hx, ly, fmt_n(year_days)))
    lx = hx + WEEKS * STEP - (STEP - CELL) - 5 * STEP - 34
    add('<text x="%d" y="%d" font-size="11" text-anchor="end" class="m">Less</text>' % (lx - 6, ly))
    for i in range(5):
        add('<rect x="%d" y="%d" width="%d" height="%d" rx="2" class="l%d"/>' % (lx + i * STEP, ly - 9, CELL, CELL, i))
    add('<text x="%d" y="%d" font-size="11" class="m">More</text>' % (lx + 5 * STEP + 4, ly))

    if segments:
        by = ly + 28
        bw = W - 2 * PAD
        add('<clipPath id="lang"><rect x="%d" y="%d" width="%d" height="8" rx="4"/></clipPath>' % (PAD, by, bw))
        x = float(PAD)
        add('<g clip-path="url(#lang)">')
        total = sum(p for _n, p, _c in segments) or 1
        for _n, p, c in segments:
            w = bw * p / total
            add('<rect x="%.1f" y="%d" width="%.1f" height="8" fill="%s"/>' % (x, by, w + 0.5, c))
            x += w
        add("</g>")
        x = float(PAD)
        for n, p, c in segments:
            label = "%s %d%%" % (n, round(p))
            add('<circle cx="%.1f" cy="%d" r="4" fill="%s"/>' % (x + 4, by + 25, c))
            add('<text x="%.1f" y="%d" font-size="12" class="t">%s</text>' % (x + 13, by + 29, escape(label)))
            x += 13 + 7.2 * len(label) + 18

    add('<text x="%d" y="%d" font-size="10" class="m">tokstats · tokens counted once per API response'
        '%s · github.com/muradyan/tokstats</text>'
        % (PAD, height - 14, " · PRs verified on GitHub" if o.get("merged_prs_verified") is not None else ""))
    add("</svg>")
    return "\n".join(out) + "\n"
