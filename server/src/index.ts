// tokstats.dev: one Cloudflare Worker with a D1 database.

import { renderCard } from "./card";
import {
  BATCH,
  GitHubBusy,
  GitHubEnv,
  LINK_FILE,
  LinkError,
  appConfigured,
  checkGist,
  checkPrs,
  forgetInstallations,
  installUrl,
  installationAccount,
  prOwner,
} from "./github";
import { appPage, homePage, notFoundPage, privacyPage, profilePage } from "./page";
import { Profile, PrState, computeProfile } from "./profile";
import { BadRow, DayRow, MAX_ROWS, checkRow } from "./rows";

export interface Env extends GitHubEnv {
  DB: D1Database;
}

const LINK_TTL_MS = 10 * 60_000;
const RECHECK_OPEN_MS = 24 * 3600_000;
const RECHECK_UNKNOWN_MS = 7 * 24 * 3600_000;
const MAX_BODY = 4 * 1024 * 1024;
const LOGIN = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$/;
const HOST = /^[A-Za-z0-9_.@:+-]{1,64}$/;

// ---------------------------------------------------------------- helpers

function json(data: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", ...headers },
  });
}

function html(body: string, status = 200): Response {
  return new Response(body, {
    status,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": status === 200 ? "public, max-age=300" : "no-store",
      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    },
  });
}

function err(message: string, status = 400): Response {
  return json({ error: message }, status);
}

function randomToken(bytes: number): string {
  const b = crypto.getRandomValues(new Uint8Array(bytes));
  return btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function sha256(text: string): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(d)].map((x) => x.toString(16).padStart(2, "0")).join("");
}

async function readJson(req: Request): Promise<any> {
  const len = Number(req.headers.get("Content-Length") ?? "0");
  if (len > MAX_BODY) throw new BadRow("the request is too large");
  const text = await req.text();
  if (text.length > MAX_BODY) throw new BadRow("the request is too large");
  try {
    return JSON.parse(text);
  } catch {
    throw new BadRow("the body is not valid JSON");
  }
}

interface Auth {
  userId: number;
  login: string;
  public: number;
  hash: string;
}

async function auth(req: Request, env: Env): Promise<Auth | null> {
  const h = req.headers.get("Authorization") ?? "";
  const m = /^Bearer (tsk_[A-Za-z0-9_-]{20,100})$/.exec(h);
  if (!m) return null;
  const hash = await sha256(m[1]);
  const row = await env.DB.prepare(
    "SELECT u.id AS id, u.login AS login, u.public AS public FROM tokens t JOIN users u ON u.id = t.user_id WHERE t.hash = ?",
  )
    .bind(hash)
    .first<{ id: number; login: string; public: number }>();
  if (!row) return null;
  await env.DB.prepare("UPDATE tokens SET last_used = ? WHERE hash = ?").bind(Date.now(), hash).run();
  return { userId: row.id, login: row.login, public: row.public, hash };
}

// ---------------------------------------------------------------- profile and PR check

export async function recomputeProfile(env: Env, userId: number): Promise<Profile | null> {
  const user = await env.DB.prepare("SELECT login FROM users WHERE id = ?").bind(userId).first<{ login: string }>();
  if (!user) return null;
  const days = await env.DB.prepare("SELECT data FROM days WHERE user_id = ?").bind(userId).all<{ data: string }>();
  const prs = await env.DB.prepare("SELECT url, state, merged, author FROM prs WHERE user_id = ?")
    .bind(userId)
    .all<PrState>();
  const rows = days.results.map((r) => JSON.parse(r.data) as DayRow);
  const profile = computeProfile(user.login, rows, prs.results);
  await env.DB.prepare("UPDATE users SET profile = ?, profile_updated = ? WHERE id = ?")
    .bind(JSON.stringify(profile), Date.now(), userId)
    .run();
  return profile;
}

// Check PRs on GitHub: never checked ones first, then OPEN ones after 24 hours,
// then UNKNOWN ones after 7 days. Returns the ids of the users with changes.
export async function verifyPrs(env: Env, limit: number, userId?: number): Promise<Set<number>> {
  const changed = new Set<number>();
  if (!env.GITHUB_TOKEN && !appConfigured(env)) return changed;
  const now = Date.now();
  const where = userId === undefined ? "" : " AND user_id = ?";
  const q = `SELECT user_id, url FROM prs WHERE (state IS NULL OR (state = 'OPEN' AND checked < ?) OR (state = 'UNKNOWN' AND checked < ?))${where} ORDER BY state IS NOT NULL, checked LIMIT ?`;
  const stmt = env.DB.prepare(q);
  const due = await (userId === undefined
    ? stmt.bind(now - RECHECK_OPEN_MS, now - RECHECK_UNKNOWN_MS, limit)
    : stmt.bind(now - RECHECK_OPEN_MS, now - RECHECK_UNKNOWN_MS, userId, limit)
  ).all<{ user_id: number; url: string }>();
  const rows = due.results;
  const urls = [...new Set(rows.map((r) => r.url))];
  for (let i = 0; i < urls.length; i += BATCH) {
    const results = await checkPrs(env, urls.slice(i, i + BATCH));
    const updates = results.map((r) =>
      env.DB.prepare("UPDATE prs SET state = ?, merged = ?, author = ?, merged_at = ?, checked = ? WHERE url = ?").bind(
        r.state,
        r.merged ? 1 : 0,
        r.author,
        r.merged_at,
        now,
        r.url,
      ),
    );
    if (updates.length) await env.DB.batch(updates);
  }
  for (const r of rows) changed.add(r.user_id);
  return changed;
}

// ---------------------------------------------------------------- API

async function linkStart(req: Request, env: Env): Promise<Response> {
  const body = await readJson(req);
  const login = String(body?.login ?? "");
  const host = String(body?.host ?? "");
  if (!LOGIN.test(login)) return err("login is not a valid GitHub login");
  if (!HOST.test(host)) return err("host is not a valid name");
  const now = Date.now();
  await env.DB.prepare("DELETE FROM link_codes WHERE expires < ?").bind(now).run();
  const id = randomToken(16);
  const code = "tokstats-link-" + randomToken(24);
  await env.DB.prepare("INSERT INTO link_codes (id, code, login, host, expires) VALUES (?, ?, ?, ?, ?)")
    .bind(id, code, login, host, now + LINK_TTL_MS)
    .run();
  return json({ id, code, file: LINK_FILE, expires_in: LINK_TTL_MS / 1000 });
}

async function linkFinish(req: Request, env: Env, origin: string): Promise<Response> {
  const body = await readJson(req);
  const id = String(body?.id ?? "");
  const gistId = String(body?.gist_id ?? "");
  const link = await env.DB.prepare("SELECT code, login, host, expires FROM link_codes WHERE id = ?")
    .bind(id)
    .first<{ code: string; login: string; host: string; expires: number }>();
  if (!link || link.expires < Date.now()) return err("the link code is not known or is too old; run `tokstats link` again");
  // One try for each code.
  await env.DB.prepare("DELETE FROM link_codes WHERE id = ?").bind(id).run();
  let gh: { id: number; login: string };
  try {
    gh = await checkGist(env, gistId, link.login, link.code, link.expires - LINK_TTL_MS);
  } catch (e) {
    if (e instanceof LinkError) return err(e.message, 403);
    if (e instanceof GitHubBusy) return err(e.message, 503);
    throw e;
  }
  const now = Date.now();
  // A login that GitHub gave to a new account: the old account keeps its rows
  // under a changed login until it links again.
  await env.DB.prepare("UPDATE users SET login = login || '~' || github_id WHERE login = ? AND github_id != ?")
    .bind(gh.login, gh.id)
    .run();
  await env.DB.prepare(
    "INSERT INTO users (github_id, login, created) VALUES (?, ?, ?) ON CONFLICT(github_id) DO UPDATE SET login = excluded.login",
  )
    .bind(gh.id, gh.login, now)
    .run();
  const user = await env.DB.prepare("SELECT id, public FROM users WHERE github_id = ?")
    .bind(gh.id)
    .first<{ id: number; public: number }>();
  const token = "tsk_" + randomToken(32);
  await env.DB.prepare("INSERT INTO tokens (hash, user_id, name, created) VALUES (?, ?, ?, ?)")
    .bind(await sha256(token), user!.id, link.host, now)
    .run();
  return json({ token, login: gh.login, public: !!user!.public, url: `${origin}/u/${gh.login}` });
}

async function putDays(req: Request, env: Env, a: Auth, ctx: ExecutionContext): Promise<Response> {
  const body = await readJson(req);
  const raw = body?.days;
  if (!Array.isArray(raw)) return err("days must be a list");
  if (raw.length > MAX_ROWS) return err(`send ${MAX_ROWS} days or less in one request`);
  const rows: DayRow[] = [];
  for (let i = 0; i < raw.length; i++) {
    try {
      rows.push(checkRow(raw[i]));
    } catch (e) {
      if (e instanceof BadRow) return err(`row ${i}: ${e.message}`);
      throw e;
    }
  }
  const now = Date.now();
  const stmts: D1PreparedStatement[] = [];
  const urls = new Set<string>();
  for (const r of rows) {
    stmts.push(
      env.DB.prepare(
        "INSERT INTO days (user_id, host, date, data, received) VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, host, date) DO UPDATE SET data = excluded.data, received = excluded.received",
      ).bind(a.userId, r.host, r.date, JSON.stringify(r), now),
    );
    for (const u of r.prs) urls.add(u);
  }
  for (const u of urls) {
    stmts.push(env.DB.prepare("INSERT OR IGNORE INTO prs (user_id, url) VALUES (?, ?)").bind(a.userId, u));
  }
  for (let i = 0; i < stmts.length; i += 200) await env.DB.batch(stmts.slice(i, i + 200));
  const pending = await env.DB.prepare("SELECT COUNT(*) AS n FROM prs WHERE user_id = ? AND state IS NULL")
    .bind(a.userId)
    .first<{ n: number }>();
  ctx.waitUntil(
    (async () => {
      try {
        await verifyPrs(env, 400, a.userId);
      } finally {
        await recomputeProfile(env, a.userId);
      }
    })(),
  );
  return json({ written: rows.length, prs_to_check: pending?.n ?? 0, ...(await unreadable(env, a.userId)) });
}

async function me(env: Env, a: Auth, origin: string): Promise<Response> {
  const hosts = await env.DB.prepare(
    "SELECT host, COUNT(*) AS days, MAX(date) AS last_day, MAX(received) AS received FROM days WHERE user_id = ? GROUP BY host ORDER BY host",
  )
    .bind(a.userId)
    .all();
  const prs = await env.DB.prepare(
    "SELECT COUNT(*) AS total, SUM(state IS NOT NULL) AS checked, SUM(merged = 1 AND lower(author) = lower(?)) AS merged FROM prs WHERE user_id = ?",
  )
    .bind(a.login, a.userId)
    .first();
  const tokens = await env.DB.prepare("SELECT name, created, last_used FROM tokens WHERE user_id = ? ORDER BY created")
    .bind(a.userId)
    .all();
  return json({
    login: a.login,
    public: !!a.public,
    url: `${origin}/u/${a.login}`,
    hosts: hosts.results,
    prs: { ...(prs as object), ...(await unreadable(env, a.userId)) },
    tokens: tokens.results,
  });
}

// PRs that the server cannot read, by owner, and the link to the GitHub App.
async function unreadable(env: Env, userId: number): Promise<{ not_readable: number; not_readable_owners: string[]; install_url: string | null }> {
  const r = await env.DB.prepare("SELECT url FROM prs WHERE user_id = ? AND state = 'UNKNOWN'").bind(userId).all<{ url: string }>();
  const owners = new Map<string, string>();
  for (const { url } of r.results) {
    const o = prOwner(url);
    if (o && !owners.has(o)) owners.set(o, url.split("/")[3]);
  }
  return { not_readable: r.results.length, not_readable_owners: [...owners.values()].sort(), install_url: installUrl(env) };
}

async function setVisibility(req: Request, env: Env, a: Auth, origin: string): Promise<Response> {
  const body = await readJson(req);
  if (typeof body?.public !== "boolean") return err("public must be true or false");
  await env.DB.prepare("UPDATE users SET public = ? WHERE id = ?").bind(body.public ? 1 : 0, a.userId).run();
  return json({ public: body.public, url: `${origin}/u/${a.login}` });
}

async function deleteMe(env: Env, a: Auth): Promise<Response> {
  await env.DB.batch([
    env.DB.prepare("DELETE FROM days WHERE user_id = ?").bind(a.userId),
    env.DB.prepare("DELETE FROM prs WHERE user_id = ?").bind(a.userId),
    env.DB.prepare("DELETE FROM tokens WHERE user_id = ?").bind(a.userId),
    env.DB.prepare("DELETE FROM users WHERE id = ?").bind(a.userId),
  ]);
  return json({ deleted: true });
}

async function deleteToken(env: Env, a: Auth): Promise<Response> {
  await env.DB.prepare("DELETE FROM tokens WHERE hash = ?").bind(a.hash).run();
  return json({ revoked: true });
}

// ---------------------------------------------------------------- GitHub App

// GitHub sends the browser here after an install or a change of the App.
// Check the PRs of that account again, now with the App token.
async function appInstalled(url: URL, env: Env, ctx: ExecutionContext): Promise<Response> {
  const link = installUrl(env);
  if (url.searchParams.get("setup_action") === "request") return html(appPage("requested", null, link));
  const id = Number(url.searchParams.get("installation_id") ?? "");
  if (!Number.isSafeInteger(id) || id <= 0 || !appConfigured(env)) return html(appPage("unknown", null, link), 404);
  const account = await installationAccount(env, id);
  if (!account) return html(appPage("unknown", null, link), 404);
  forgetInstallations();
  const prefix = `https://github.com/${account}/`;
  await env.DB.prepare("UPDATE prs SET checked = 0 WHERE state = 'UNKNOWN' AND lower(substr(url, 1, ?)) = lower(?)")
    .bind(prefix.length, prefix)
    .run();
  ctx.waitUntil(checkAndRecompute(env, 2000));
  return html(appPage("installed", account, link));
}

async function checkAndRecompute(env: Env, limit: number): Promise<void> {
  const changed = await verifyPrs(env, limit);
  for (const id of changed) await recomputeProfile(env, id);
}

// ---------------------------------------------------------------- public pages

async function publicProfile(env: Env, login: string): Promise<Profile | null> {
  if (!LOGIN.test(login)) return null;
  const u = await env.DB.prepare("SELECT id, profile FROM users WHERE login = ? AND public = 1")
    .bind(login)
    .first<{ id: number; profile: string | null }>();
  if (!u) return null;
  return u.profile ? (JSON.parse(u.profile) as Profile) : await recomputeProfile(env, u.id);
}

async function route(req: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
  const url = new URL(req.url);
  const origin = url.origin;
  const path = url.pathname.replace(/\/+$/, "") || "/";
  const method = req.method;

  if (path.startsWith("/api/")) {
    if (method === "POST" && path === "/api/link/start") return linkStart(req, env);
    if (method === "POST" && path === "/api/link/finish") return linkFinish(req, env, origin);
    const a = await auth(req, env);
    if (!a) return err("a valid host token is needed; run `tokstats link`", 401);
    if (method === "PUT" && path === "/api/days") return putDays(req, env, a, ctx);
    if (method === "GET" && path === "/api/me") return me(env, a, origin);
    if (method === "POST" && path === "/api/me/visibility") return setVisibility(req, env, a, origin);
    if (method === "DELETE" && path === "/api/me") return deleteMe(env, a);
    if (method === "DELETE" && path === "/api/token") return deleteToken(env, a);
    return err("not found", 404);
  }

  if (method !== "GET" && method !== "HEAD") return err("method not allowed", 405);
  if (path === "/") return html(homePage(installUrl(env)));
  if (path === "/github/installed") return appInstalled(url, env, ctx);
  if (path === "/privacy") return html(privacyPage());
  if (path === "/robots.txt") return new Response("User-agent: *\nAllow: /\n", { headers: { "Content-Type": "text/plain" } });

  const m = /^\/u\/([^/]+?)(\.json|\/card\.svg)?$/.exec(path);
  if (m) {
    const p = await publicProfile(env, decodeURIComponent(m[1]));
    if (!p) return m[2] ? err("not found", 404) : html(notFoundPage(), 404);
    if (m[2] === ".json") return json(p, 200, { "Cache-Control": "public, max-age=300", "Access-Control-Allow-Origin": "*" });
    if (m[2] === "/card.svg") {
      const theme = url.searchParams.get("theme");
      const t = theme === "light" || theme === "dark" ? theme : "auto";
      return new Response(renderCard(p, t), {
        headers: { "Content-Type": "image/svg+xml; charset=utf-8", "Cache-Control": "public, max-age=3600" },
      });
    }
    return html(profilePage(p, origin));
  }
  return html(notFoundPage(), 404);
}

export default {
  async fetch(req: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    try {
      return await route(req, env, ctx);
    } catch (e) {
      if (e instanceof BadRow) return err(e.message);
      console.error(e);
      return err("server error", 500);
    }
  },

  // Each hour: check new and open PRs, then update the profiles with changes.
  async scheduled(_event: ScheduledController, env: Env, _ctx: ExecutionContext): Promise<void> {
    await checkAndRecompute(env, 2000);
  },
};
