// Combine the day rows of all hosts of a person into one profile.

import { DayRow, PR_URL, decodeSlots, popcount } from "./rows";

export interface PrState {
  url: string;
  state: string | null;
  merged: number;
  author: string | null;
}

export interface Profile {
  login: string;
  updated: string;
  period: { from: string | null; to: string | null };
  hosts: number;
  outcomes: {
    merged_prs_verified: number;
    prs: number;
    prs_checked: number;
    prs_not_readable: number;
    merged_pr_repositories: number;
    commits: number;
    lines_added: number;
    lines_removed: number;
    languages: [string, number, number][]; // name, count, percent
  };
  activity: {
    active_days: number;
    longest_streak_days: number;
    current_streak_days: number;
    active_hours: number;
    sessions: number;
    prompts: number;
    tool_calls: number;
    tests: number;
    daily_minutes: Record<string, number | null>; // null = active, but no minutes known
  };
  tokens: {
    total: number;
    approx: number; // the part that is an estimate from stats-cache.json
    input: number;
    output: number;
    cache_read: number;
    cache_write: number;
  };
  models: [string, number][];
  months: { month: string; active_days: number; tokens: number; merged_prs: number }[];
}

const DAY_MS = 86400_000;

function ordinal(iso: string): number {
  return Math.round(Date.parse(iso + "T00:00:00Z") / DAY_MS);
}

export function streaks(days: string[], today: string): { longest: number; current: number } {
  const ords = [...new Set(days.map(ordinal))].sort((a, b) => a - b);
  if (!ords.length) return { longest: 0, current: 0 };
  let best = 1;
  let run = 1;
  for (let i = 1; i < ords.length; i++) {
    run = ords[i] === ords[i - 1] + 1 ? run + 1 : 1;
    if (run > best) best = run;
  }
  let current = 0;
  const t = ordinal(today);
  // The days are in the local time of each host, so "today" can be one day
  // ahead of or behind the server (UTC).
  if (ords[ords.length - 1] >= t - 1) {
    current = 1;
    for (let i = ords.length - 1; i > 0 && ords[i] === ords[i - 1] + 1; i--) current++;
  }
  return { longest: best, current };
}

export function computeProfile(login: string, rows: DayRow[], prs: PrState[], now = new Date()): Profile {
  const byDate = new Map<string, DayRow[]>();
  for (const r of rows) {
    const list = byDate.get(r.date);
    if (list) list.push(r);
    else byDate.set(r.date, [r]);
  }

  const daily: Record<string, number | null> = {};
  const models = new Map<string, number>();
  const languages = new Map<string, number>();
  const months = new Map<string, { active_days: number; tokens: number; merged_prs: number }>();
  const month = (m: string) => {
    let v = months.get(m);
    if (!v) months.set(m, (v = { active_days: 0, tokens: 0, merged_prs: 0 }));
    return v;
  };
  const tok = { total: 0, approx: 0, input: 0, output: 0, cache_read: 0, cache_write: 0 };
  let sessions = 0, prompts = 0, toolCalls = 0, tests = 0, commits = 0, added = 0, removed = 0;
  let slotsTotal = 0;
  const hosts = new Set<string>();
  const prDay = new Map<string, string>();

  for (const [date, list] of [...byDate.entries()].sort(([a], [b]) => (a < b ? -1 : 1))) {
    const union = new Uint8Array(36);
    let anySlots = false;
    let active = false;
    let dayTokens = 0;
    for (const r of list) {
      hosts.add(r.host);
      const s = decodeSlots(r.slots);
      if (s) {
        anySlots = true;
        for (let i = 0; i < 36; i++) union[i] |= s[i];
      }
      for (const [model, [i, o, cr, cw]] of Object.entries(r.tokens)) {
        const t = i + o + cr + cw;
        models.set(model, (models.get(model) ?? 0) + t);
        tok.input += i;
        tok.output += o;
        tok.cache_read += cr;
        tok.cache_write += cw;
        dayTokens += t;
      }
      dayTokens += r.approx_tokens;
      tok.approx += r.approx_tokens;
      sessions += r.sessions;
      prompts += r.prompts;
      toolCalls += r.tool_calls;
      tests += r.tests;
      commits += r.commits;
      added += r.lines_added;
      removed += r.lines_removed;
      for (const [k, n] of Object.entries(r.languages)) languages.set(k, (languages.get(k) ?? 0) + n);
      for (const u of r.prs) {
        const old = prDay.get(u);
        if (!old || date < old) prDay.set(u, date);
      }
      if (dayTokens > 0 || r.prompts > 0 || r.sessions > 0 || (s && popcount(s) > 0)) active = true;
    }
    tok.total += dayTokens;
    if (!active) continue;
    const minutes = anySlots ? popcount(union) * 5 : null;
    if (minutes !== null) slotsTotal += minutes;
    // An active day with no known minutes (only stats-cache.json knows it) is null.
    daily[date] = minutes !== null && minutes > 0 ? minutes : null;
    const m = month(date.slice(0, 7));
    m.active_days += 1;
    m.tokens += dayTokens;
  }

  // PRs: only the server's own GitHub check counts.
  const lower = login.toLowerCase();
  const prMap = new Map(prs.map((p) => [p.url, p]));
  let merged = 0, checked = 0, notReadable = 0;
  const mergedRepos = new Set<string>();
  for (const [url, date] of prDay) {
    const p = prMap.get(url);
    if (!p || p.state === null) continue;
    checked += 1;
    if (p.state === "UNKNOWN") notReadable += 1;
    if (p.merged && (p.author ?? "").toLowerCase() === lower) {
      merged += 1;
      const m = PR_URL.exec(url);
      if (m) mergedRepos.add(`${m[1]}/${m[2]}`.toLowerCase());
      month(date.slice(0, 7)).merged_prs += 1;
    }
  }

  const activeDays = Object.keys(daily).sort();
  const today = now.toISOString().slice(0, 10);
  const { longest, current } = streaks(activeDays, today);
  const langTotal = [...languages.values()].reduce((a, b) => a + b, 0) || 1;
  const langList = [...languages.entries()]
    .sort((a, b) => b[1] - a[1])
    .slice(0, 8)
    .map(([k, n]) => [k, n, Math.round((1000 * n) / langTotal) / 10] as [string, number, number]);

  return {
    login,
    updated: now.toISOString(),
    period: { from: activeDays[0] ?? null, to: activeDays[activeDays.length - 1] ?? null },
    hosts: hosts.size,
    outcomes: {
      merged_prs_verified: merged,
      prs: prDay.size,
      prs_checked: checked,
      prs_not_readable: notReadable,
      merged_pr_repositories: mergedRepos.size,
      commits,
      lines_added: added,
      lines_removed: removed,
      languages: langList,
    },
    activity: {
      active_days: activeDays.length,
      longest_streak_days: longest,
      current_streak_days: current,
      active_hours: Math.round(slotsTotal / 6) / 10,
      sessions,
      prompts,
      tool_calls: toolCalls,
      tests,
      daily_minutes: daily,
    },
    tokens: tok,
    models: [...models.entries()].sort((a, b) => b[1] - a[1]),
    months: [...months.entries()]
      .sort(([a], [b]) => (a < b ? -1 : 1))
      .map(([m, v]) => ({ month: m, ...v })),
  };
}
