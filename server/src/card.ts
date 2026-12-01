// The SVG card. It is a port of src/tokstats/card.py, so that the server card
// and the card that `tokstats card` writes look the same.

import { Profile } from "./profile";

const W = 720;
const PAD = 24;
const CELL = 10;
const STEP = 12;
const WEEKS = 53;

type Theme = { bg: string; border: string; text: string; muted: string; levels: string[] };
const THEMES: Record<"light" | "dark", Theme> = {
  light: {
    bg: "#ffffff", border: "#d0d7de", text: "#1f2328", muted: "#59636e",
    levels: ["#ebedf0", "#f6d5c2", "#efa57c", "#dd7444", "#b84c22"],
  },
  dark: {
    bg: "#0d1117", border: "#30363d", text: "#e6edf3", muted: "#9198a1",
    levels: ["#161b22", "#4b2a1b", "#7f3f21", "#c0592a", "#ee8a55"],
  },
};

export const LANGUAGE_COLORS: Record<string, string> = {
  Python: "#3572A5", JavaScript: "#f1e05a", TypeScript: "#3178c6", Rust: "#dea584",
  Go: "#00ADD8", Java: "#b07219", Kotlin: "#A97BFF", Swift: "#F05138", C: "#555555",
  "C++": "#f34b7d", "C/C++": "#f34b7d", "C#": "#178600", Ruby: "#701516", PHP: "#4F5D95",
  HTML: "#e34c26", CSS: "#663399", Shell: "#89e051", SQL: "#e38c00", Vue: "#41b883",
  Svelte: "#ff3e00", Dart: "#00B4AB", Scala: "#c22d40", Elixir: "#6e4a7e", Lua: "#000080",
  CUDA: "#3A4E3A", Jupyter: "#DA5B0B", Terraform: "#7B42BC", Dockerfile: "#384d54",
  Haskell: "#5e5086", Zig: "#ec915c", Julia: "#a270ba", R: "#198CE7", "Objective-C": "#438eff",
};
export const OTHER_COLOR = "#8b949e";
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function esc(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

export function fmtN(n: number): string {
  return Math.trunc(n).toLocaleString("en-US");
}

export function shortTokens(n: number): string {
  for (const [size, suffix] of [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "k"]] as [number, string][]) {
    if (n >= size) {
      const v = n / size;
      // Python "%.0f" and "%.1f" round half to even; toFixed is close enough here.
      const text = v >= 10 ? v.toFixed(0) : v.toFixed(1).replace(/\.0$/, "");
      return text + suffix;
    }
  }
  return String(Math.trunc(n));
}

export function level(minutes: number | null): number {
  if (minutes === null) return 2;
  if (minutes <= 0) return 0;
  if (minutes <= 30) return 1;
  if (minutes <= 120) return 2;
  if (minutes <= 300) return 3;
  return 4;
}

function monthLabel(iso: string | null): string {
  if (!iso) return "-";
  return `${MONTHS[parseInt(iso.slice(5, 7), 10) - 1]} ${iso.slice(0, 4)}`;
}

function style(theme: "auto" | "light" | "dark"): string {
  const rules = (t: Theme) =>
    `.bg{fill:${t.bg};stroke:${t.border}}.t{fill:${t.text}}.m{fill:${t.muted}}` +
    t.levels.map((c, i) => `.l${i}{fill:${c}}`).join("");
  const base =
    "text{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif}.b{font-weight:600}";
  if (theme === "auto") return base + rules(THEMES.light) + `@media (prefers-color-scheme:dark){${rules(THEMES.dark)}}`;
  return base + rules(THEMES[theme]);
}

function isoDay(d: Date): string {
  return d.toISOString().slice(0, 10);
}

export function renderCard(p: Profile, theme: "auto" | "light" | "dark" = "auto", today = new Date()): string {
  const o = p.outcomes;
  const a = p.activity;
  const title = `${p.login} · AI coding with Claude Code`;
  const period = `${monthLabel(p.period.from)} – ${monthLabel(p.period.to)}`;
  const stats: [string, string][] = [
    [fmtN(o.merged_prs_verified), "merged PRs, verified"],
    [fmtN(a.active_days), "active days"],
    [`${a.longest_streak_days} days`, "longest streak"],
    [(p.tokens.approx ? "~" : "") + shortTokens(p.tokens.total), "tokens"],
  ];

  const out: string[] = [];
  const add = (s: string) => out.push(s);

  // Heatmap: 53 weeks that end with the week of today, Sunday first (UTC days).
  const end = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate()));
  const back = end.getUTCDay() + 7 * (WEEKS - 1); // getUTCDay: Sunday = 0
  const start = new Date(end.getTime() - back * 86400_000);
  const daily = a.daily_minutes;
  const hx = PAD + Math.floor((W - 2 * PAD - WEEKS * STEP + (STEP - CELL)) / 2);
  const hy = 160;
  const cells: string[] = [];
  const monthLabels: string[] = [];
  let lastMonth = -1;
  let yearDays = 0;
  for (let week = 0; week < WEEKS; week++) {
    for (let wd = 0; wd < 7; wd++) {
      const d = new Date(start.getTime() + (week * 7 + wd) * 86400_000);
      if (d > end) break;
      const iso = isoDay(d);
      const has = iso in daily;
      const lvl = has ? level(daily[iso]) : 0;
      if (lvl) yearDays++;
      const tip = !has ? "" : daily[iso] === null ? ": active" : `: ${daily[iso]} min`;
      cells.push(
        `<rect x="${hx + week * STEP}" y="${hy + wd * STEP}" width="${CELL}" height="${CELL}" rx="2" class="l${lvl}"><title>${iso}${tip}</title></rect>`,
      );
      if (wd === 0 && d.getUTCMonth() !== lastMonth && d.getUTCDate() <= 7) {
        if (week < WEEKS - 2) {
          monthLabels.push(`<text x="${hx + week * STEP}" y="${hy - 6}" font-size="10" class="m">${MONTHS[d.getUTCMonth()]}</text>`);
        }
        lastMonth = d.getUTCMonth();
      }
    }
  }

  const shown = o.languages.slice(0, 5);
  const other = Math.max(0, 100 - shown.reduce((s, [, , pct]) => s + pct, 0));
  const segments: [string, number, string][] = shown.map(([n, , pct]) => [n, pct, LANGUAGE_COLORS[n] ?? OTHER_COLOR]);
  if (other >= 1) segments.push(["Other", other, OTHER_COLOR]);

  const height = segments.length ? 352 : 300;
  add(`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${height}" viewBox="0 0 ${W} ${height}" role="img" aria-label="${esc(title)}">`);
  add(`<title>${esc(title)}</title>`);
  add(`<style>${style(theme)}</style>`);
  add(`<rect x="0.5" y="0.5" width="${W - 1}" height="${height - 1}" rx="10" class="bg"/>`);
  add(`<text x="${PAD}" y="40" font-size="17" class="t b">${esc(title)}</text>`);
  add(`<text x="${W - PAD}" y="40" font-size="12" text-anchor="end" class="m">${esc(period)}</text>`);
  const col = (W - 2 * PAD) / 4;
  stats.forEach(([value, label], i) => {
    const x = Math.trunc(PAD + i * col);
    add(`<text x="${x}" y="94" font-size="30" class="t b">${esc(value)}</text>`);
    add(`<text x="${x}" y="116" font-size="12" class="m">${esc(label)}</text>`);
  });
  out.push(...monthLabels, ...cells);
  const ly = hy + 7 * STEP + 16;
  add(`<text x="${hx}" y="${ly}" font-size="11" class="m">${fmtN(yearDays)} active days in the last 12 months</text>`);
  const lx = hx + WEEKS * STEP - (STEP - CELL) - 5 * STEP - 34;
  add(`<text x="${lx - 6}" y="${ly}" font-size="11" text-anchor="end" class="m">Less</text>`);
  for (let i = 0; i < 5; i++) {
    add(`<rect x="${lx + i * STEP}" y="${ly - 9}" width="${CELL}" height="${CELL}" rx="2" class="l${i}"/>`);
  }
  add(`<text x="${lx + 5 * STEP + 4}" y="${ly}" font-size="11" class="m">More</text>`);

  if (segments.length) {
    const by = ly + 28;
    const bw = W - 2 * PAD;
    add(`<clipPath id="lang"><rect x="${PAD}" y="${by}" width="${bw}" height="8" rx="4"/></clipPath>`);
    add(`<g clip-path="url(#lang)">`);
    const total = segments.reduce((s, [, pct]) => s + pct, 0) || 1;
    let x = PAD;
    for (const [, pct, c] of segments) {
      const w = (bw * pct) / total;
      add(`<rect x="${x.toFixed(1)}" y="${by}" width="${(w + 0.5).toFixed(1)}" height="8" fill="${c}"/>`);
      x += w;
    }
    add("</g>");
    x = PAD;
    for (const [n, pct, c] of segments) {
      const label = `${n} ${Math.round(pct)}%`;
      add(`<circle cx="${(x + 4).toFixed(1)}" cy="${by + 25}" r="4" fill="${c}"/>`);
      add(`<text x="${(x + 13).toFixed(1)}" y="${by + 29}" font-size="12" class="t">${esc(label)}</text>`);
      x += 13 + 7.2 * label.length + 18;
    }
  }
  add(`<text x="${PAD}" y="${height - 14}" font-size="10" class="m">tokstats.dev/u/${esc(p.login)} · PRs verified on GitHub by tokstats.dev · tokens self-reported</text>`);
  add("</svg>");
  return out.join("\n") + "\n";
}
