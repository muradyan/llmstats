// The day rows that the CLI uploads, and the checks on them.

export interface DayRow {
  host: string;
  date: string; // YYYY-MM-DD, local time of the host
  tokens: Record<string, [number, number, number, number]>; // model -> input, output, cache read, cache write
  approx_tokens: number; // estimate for a day that only stats-cache.json knows
  legacy: boolean; // true = no transcript for this day, only stats-cache.json
  slots: string | null; // base64 of 36 bytes: one bit for each active 5-minute slot of the day
  sessions: number;
  prompts: number;
  tool_calls: number;
  commits: number;
  tests: number;
  lines_added: number;
  lines_removed: number;
  languages: Record<string, number>;
  prs: string[];
}

export const MAX_ROWS = 400;
export const PR_URL = /^https:\/\/github\.com\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/pull\/(\d+)$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const NAME = /^[A-Za-z0-9_.@:+-]{1,64}$/;
const MODEL = /^[A-Za-z0-9_.:@\/[\]-]{1,100}$/;
const LANGUAGE = /^[A-Za-z0-9 +#\/.-]{1,40}$/;
const SLOTS = /^[A-Za-z0-9+/]{48}$/;

// Limits for one host and one day. A row over a limit is not possible with
// real use, so the server refuses it.
const MAX_INT = 1e15;
const MAX_OUTPUT_TOKENS_DAY = 200_000_000;
const MAX_COUNT_DAY = 1_000_000;

export class BadRow extends Error {}

function int(v: unknown, what: string, max = MAX_INT): number {
  if (typeof v !== "number" || !Number.isInteger(v) || v < 0 || v > max) {
    throw new BadRow(`${what} must be an integer from 0 to ${max}`);
  }
  return v;
}

export function checkRow(raw: unknown): DayRow {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new BadRow("a row must be an object");
  const r = raw as Record<string, unknown>;
  const host = r.host;
  const date = r.date;
  if (typeof host !== "string" || !NAME.test(host)) throw new BadRow("host is not a valid name");
  if (typeof date !== "string" || !DATE.test(date) || isNaN(Date.parse(date + "T00:00:00Z"))) {
    throw new BadRow("date must be YYYY-MM-DD");
  }
  const where = `${host} ${date}`;
  if (date < "2023-01-01" || Date.parse(date + "T00:00:00Z") > Date.now() + 2 * 86400_000) {
    throw new BadRow(`${where}: the date is outside the possible range`);
  }

  const tokens: DayRow["tokens"] = {};
  const t = r.tokens ?? {};
  if (typeof t !== "object" || Array.isArray(t)) throw new BadRow(`${where}: tokens must be an object`);
  const models = Object.entries(t as Record<string, unknown>);
  if (models.length > 30) throw new BadRow(`${where}: too many models`);
  let output = 0;
  for (const [model, v] of models) {
    if (!MODEL.test(model)) throw new BadRow(`${where}: the model name is not valid`);
    if (!Array.isArray(v) || v.length !== 4) throw new BadRow(`${where}: tokens of ${model} must be 4 numbers`);
    tokens[model] = [int(v[0], "input"), int(v[1], "output"), int(v[2], "cache read"), int(v[3], "cache write")];
    output += tokens[model][1];
  }
  if (output > MAX_OUTPUT_TOKENS_DAY) throw new BadRow(`${where}: more output tokens than one host can make in a day`);

  const slots = r.slots ?? null;
  if (slots !== null && (typeof slots !== "string" || !SLOTS.test(slots))) {
    throw new BadRow(`${where}: slots must be 36 bytes in base64`);
  }

  const languages: Record<string, number> = {};
  const l = r.languages ?? {};
  if (typeof l !== "object" || Array.isArray(l)) throw new BadRow(`${where}: languages must be an object`);
  const langs = Object.entries(l as Record<string, unknown>);
  if (langs.length > 60) throw new BadRow(`${where}: too many languages`);
  for (const [name, n] of langs) {
    if (!LANGUAGE.test(name)) throw new BadRow(`${where}: the language name is not valid`);
    languages[name] = int(n, "a language count", MAX_COUNT_DAY);
  }

  const prs = r.prs ?? [];
  if (!Array.isArray(prs) || prs.length > 500) throw new BadRow(`${where}: prs must be a list of 500 URLs or less`);
  for (const u of prs) {
    if (typeof u !== "string" || !PR_URL.test(u)) throw new BadRow(`${where}: a PR URL is not valid`);
  }

  return {
    host,
    date,
    tokens,
    approx_tokens: int(r.approx_tokens ?? 0, "approx_tokens"),
    legacy: r.legacy === true,
    slots: slots as string | null,
    sessions: int(r.sessions ?? 0, "sessions", MAX_COUNT_DAY),
    prompts: int(r.prompts ?? 0, "prompts", MAX_COUNT_DAY),
    tool_calls: int(r.tool_calls ?? 0, "tool_calls", MAX_COUNT_DAY),
    commits: int(r.commits ?? 0, "commits", MAX_COUNT_DAY),
    tests: int(r.tests ?? 0, "tests", MAX_COUNT_DAY),
    lines_added: int(r.lines_added ?? 0, "lines_added", 1e9),
    lines_removed: int(r.lines_removed ?? 0, "lines_removed", 1e9),
    languages,
    prs: [...new Set(prs as string[])],
  };
}

export function decodeSlots(slots: string | null): Uint8Array | null {
  if (!slots) return null;
  const bin = atob(slots);
  const out = new Uint8Array(36);
  for (let i = 0; i < 36 && i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export function popcount(bytes: Uint8Array): number {
  let n = 0;
  for (const b of bytes) {
    let x = b;
    while (x) {
      n += x & 1;
      x >>= 1;
    }
  }
  return n;
}
