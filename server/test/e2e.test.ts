// End-to-end: run the Worker with `wrangler dev` and a local D1 database,
// against a fake GitHub API on a local port.

import { ChildProcess, execFileSync, spawn } from "node:child_process";
import { createVerify, generateKeyPairSync } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { AddressInfo } from "node:net";
import { createServer, Server } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const WRANGLER = join(__dirname, "..", "node_modules", ".bin", "wrangler");
let gh: Server;
let worker: ChildProcess;
let base = "";
let dir = "";
const gists: Record<string, any> = {};
const prs: Record<string, any> = {
  "dev/shop#7": { state: "MERGED", merged: true, mergedAt: "2026-11-20T11:00:00Z", author: { login: "dev" } },
  "dev/shop#8": { state: "OPEN", merged: false, mergedAt: null, author: { login: "dev" } },
};
// A private repository: only the App token of the installation on "x" can read it.
const privatePrs: Record<string, any> = {
  "x/y#1": { state: "MERGED", merged: true, mergedAt: "2026-11-20T12:00:00Z", author: { login: "dev" } },
};
const appKey = generateKeyPairSync("rsa", { modulusLength: 2048 });
const appPem = appKey.privateKey.export({ type: "pkcs1", format: "pem" }).toString();
const installs: { id: number; account: { login: string } }[] = [];

// The fake GitHub accepts an App call only with a JWT that the App key signed.
function validJwt(auth: string | undefined): boolean {
  const m = /^Bearer ([\w-]+)\.([\w-]+)\.([\w-]+)$/.exec(auth ?? "");
  if (!m) return false;
  const v = createVerify("RSA-SHA256");
  v.update(`${m[1]}.${m[2]}`);
  const claims = JSON.parse(Buffer.from(m[2], "base64url").toString());
  return v.verify(appKey.publicKey, Buffer.from(m[3], "base64url")) && claims.iss === "123";
}

function startGitHub(): Promise<number> {
  gh = createServer((req, res) => {
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      res.setHeader("Content-Type", "application/json");
      const m = /^\/gists\/(\w+)$/.exec(req.url ?? "");
      if (m) {
        if (!gists[m[1]]) return res.writeHead(404).end("{}");
        return res.end(JSON.stringify(gists[m[1]]));
      }
      if (req.url?.startsWith("/app/")) {
        if (!validJwt(req.headers.authorization)) return res.writeHead(401).end("{}");
        if (req.url.startsWith("/app/installations?")) return res.end(JSON.stringify(installs));
        const t = /^\/app\/installations\/(\d+)(\/access_tokens)?$/.exec(req.url);
        const inst = installs.find((i) => String(i.id) === t?.[1]);
        if (!inst) return res.writeHead(404).end("{}");
        if (t![2]) return res.writeHead(201).end(JSON.stringify({ token: `inst-${inst.id}`, expires_at: new Date(Date.now() + 3600_000).toISOString() }));
        return res.end(JSON.stringify(inst));
      }
      if (req.url === "/graphql") {
        const auth = req.headers.authorization ?? "";
        const q: string = JSON.parse(body).query;
        const data: Record<string, any> = {};
        for (const x of q.matchAll(/(p\d+): repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ pullRequest\(number: (\d+)\)/g)) {
          const key = `${x[2]}/${x[3]}#${x[4]}`;
          const inst = installs.find((i) => i.account.login === x[2]);
          const pr = prs[key] ?? (inst && auth === `Bearer inst-${inst.id}` ? privatePrs[key] : undefined);
          data[x[1]] = pr ? { pullRequest: pr } : null;
        }
        return res.end(JSON.stringify({ data }));
      }
      res.writeHead(404).end("{}");
    });
  });
  return new Promise((ok) => gh.listen(0, "127.0.0.1", () => ok((gh.address() as AddressInfo).port)));
}

async function waitFor(url: string, ms = 60_000): Promise<void> {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try {
      const r = await fetch(url);
      if (r.status) return;
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  throw new Error("wrangler dev did not start");
}

beforeAll(async () => {
  const ghPort = await startGitHub();
  dir = mkdtempSync(join(tmpdir(), "tokstats-e2e-"));
  const cwd = join(__dirname, "..");
  execFileSync(WRANGLER, ["d1", "execute", "tokstats", "--local", "--persist-to", dir, "--file", "schema.sql"], {
    cwd,
    stdio: "ignore",
  });
  const port = 8700 + Math.floor(Math.random() * 200);
  worker = spawn(
    WRANGLER,
    [
      "dev", "--local", "--port", String(port), "--persist-to", dir, "--test-scheduled",
      "--var", `GITHUB_API:http://127.0.0.1:${ghPort}`, "--var", "GITHUB_TOKEN:test-token",
      "--var", "GITHUB_APP_ID:123", "--var", `GITHUB_APP_KEY:${appPem.replace(/\n/g, "")}`, "--var", "GITHUB_APP_SLUG:tokstats-test",
    ],
    { cwd, stdio: "ignore" },
  );
  base = `http://127.0.0.1:${port}`;
  await waitFor(base + "/");
}, 90_000);

afterAll(() => {
  worker?.kill();
  gh?.close();
  if (dir) rmSync(dir, { recursive: true, force: true });
});

async function api(method: string, path: string, body?: unknown, token?: string): Promise<{ status: number; body: any }> {
  const r = await fetch(base + path, {
    method,
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return { status: r.status, body: r.headers.get("Content-Type")?.includes("json") ? await r.json() : await r.text() };
}

async function link(login: string, owner: string, gistId: string): Promise<{ status: number; body: any }> {
  const start = await api("POST", "/api/link/start", { login, host: "laptop" });
  expect(start.status).toBe(200);
  gists[gistId] = {
    owner: { id: owner === "dev" ? 42 : 99, login: owner },
    files: { [start.body.file]: { content: start.body.code + "\n" } },
    created_at: new Date().toISOString(),
  };
  return api("POST", "/api/link/finish", { id: start.body.id, gist_id: gistId });
}

const row = {
  host: "laptop",
  date: "2026-11-20",
  tokens: { "claude-opus-5-5": [10, 500, 1000, 100] },
  slots: btoa(String.fromCharCode(...new Uint8Array(36).fill(0).map((_, i) => (i === 12 ? 7 : 0)))),
  sessions: 1,
  prompts: 3,
  languages: { Python: 4 },
  prs: ["https://github.com/dev/shop/pull/7", "https://github.com/dev/shop/pull/8", "https://github.com/x/y/pull/1"],
};

describe("tokstats.dev", () => {
  let token = "";

  it("serves the home page", async () => {
    const r = await api("GET", "/");
    expect(r.status).toBe(200);
    expect(r.body).toContain("tokstats link");
  });

  it("refuses a gist of a different GitHub user", async () => {
    const r = await link("dev", "mallory", "aaaaaaaaaaaaaaaaaaaa01");
    expect(r.status).toBe(403);
  });

  it("links a host with a gist that proves the account", async () => {
    const r = await link("dev", "dev", "aaaaaaaaaaaaaaaaaaaa02");
    expect(r.status).toBe(200);
    expect(r.body.login).toBe("dev");
    expect(r.body.token).toMatch(/^tsk_/);
    token = r.body.token;
  });

  it("refuses an upload without a token, and a bad row", async () => {
    expect((await api("PUT", "/api/days", { days: [row] })).status).toBe(401);
    const bad = await api("PUT", "/api/days", { days: [{ ...row, date: "x" }] }, token);
    expect(bad.status).toBe(400);
    expect(bad.body.error).toContain("row 0");
  });

  it("stores days, checks PRs and keeps the page private until publish", async () => {
    const up = await api("PUT", "/api/days", { days: [row] }, token);
    expect(up.status).toBe(200);
    expect(up.body.written).toBe(1);
    // the same day again replaces the row
    expect((await api("PUT", "/api/days", { days: [row] }, token)).status).toBe(200);
    await new Promise((r) => setTimeout(r, 1000));
    expect((await api("GET", "/u/dev")).status).toBe(404);
    const me = await api("GET", "/api/me", undefined, token);
    expect(me.body.hosts).toHaveLength(1);
    expect(me.body.hosts[0].days).toBe(1);
    expect(me.body.prs.checked).toBe(3);
    expect(me.body.prs.merged).toBe(1);
    expect(me.body.prs.not_readable).toBe(1);
    expect(me.body.prs.not_readable_owners).toEqual(["x"]);
    expect(me.body.prs.install_url).toBe("https://github.com/apps/tokstats-test/installations/new");
  });

  it("shows the public page, card and JSON after publish", async () => {
    expect((await api("POST", "/api/me/visibility", { public: true }, token)).status).toBe(200);
    const page = await api("GET", "/u/dev");
    expect(page.status).toBe(200);
    expect(page.body).toContain("verified on GitHub");
    const j = await api("GET", "/u/dev.json");
    expect(j.body.outcomes.merged_prs_verified).toBe(1);
    expect(j.body.outcomes.prs_not_readable).toBe(1);
    expect(j.body.activity.daily_minutes["2026-11-20"]).toBe(15);
    const card = await fetch(base + "/u/dev/card.svg");
    expect(card.headers.get("Content-Type")).toContain("image/svg+xml");
    expect(await card.text()).toContain("merged PRs, verified");
  });

  it("checks open PRs again in the scheduled run", async () => {
    prs["dev/shop#8"] = { state: "MERGED", merged: true, mergedAt: "2026-11-21T09:00:00Z", author: { login: "dev" } };
    // An OPEN PR is checked again only after 24 hours, so the run changes nothing now.
    const r = await fetch(base + "/__scheduled?cron=17+*+*+*+*");
    expect(r.status).toBe(200);
    const j = await api("GET", "/u/dev.json");
    expect(j.body.outcomes.merged_prs_verified).toBe(1);
  });

  it("reads private PRs after the owner installs the GitHub App", async () => {
    expect((await api("GET", "/github/installed?installation_id=5&setup_action=install")).status).toBe(404);
    installs.push({ id: 5, account: { login: "x" } });
    const page = await api("GET", "/github/installed?installation_id=5&setup_action=install");
    expect(page.status).toBe(200);
    expect(page.body).toContain("<b>x</b>");
    let j: any = null;
    for (let i = 0; i < 20; i++) {
      await new Promise((r) => setTimeout(r, 300));
      j = (await api("GET", "/u/dev.json")).body;
      if (j.outcomes.merged_prs_verified === 2) break;
    }
    expect(j.outcomes.merged_prs_verified).toBe(2);
    expect(j.outcomes.prs_not_readable).toBe(0);
    expect(j.outcomes.merged_pr_repositories).toBe(2);
  });

  it("deletes all data of the person", async () => {
    expect((await api("DELETE", "/api/me", undefined, token)).status).toBe(200);
    expect((await api("GET", "/u/dev")).status).toBe(404);
    expect((await api("GET", "/api/me", undefined, token)).status).toBe(401);
  });
});
