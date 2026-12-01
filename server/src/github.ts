// GitHub calls of the server: the gist check for `tokstats link`, and the PR check.
//
// The PR check uses two kinds of access:
// - the tokstats.dev GitHub App, for the accounts and organizations that installed
//   it (this includes their private repositories);
// - a fine-grained token with read access to public repositories, for all other PRs.

import { PR_URL } from "./rows";

export interface GitHubEnv {
  GITHUB_API: string; // https://api.github.com (a test sets a local mock)
  GITHUB_TOKEN?: string; // fine-grained token, read-only access to public repositories
  GITHUB_APP_ID?: string; // the tokstats.dev GitHub App
  GITHUB_APP_KEY?: string; // its private key, PEM (PKCS#1 or PKCS#8)
  GITHUB_APP_SLUG?: string; // github.com/apps/<slug>
}

export const LINK_FILE = "tokstats-link.txt";
export const BATCH = 40;

function headers(env: GitHubEnv, token = env.GITHUB_TOKEN): Record<string, string> {
  const h: Record<string, string> = {
    "User-Agent": "tokstats-server",
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
  };
  if (token) h.Authorization = `Bearer ${token}`;
  return h;
}

export class LinkError extends Error {}
export class GitHubBusy extends Error {}

// The CLI made a secret gist with the one-time code, as the GitHub user that
// it says it is. Only that user can make a gist that GitHub lists as theirs,
// so the gist proves the account. Returns the GitHub user id and login.
export async function checkGist(
  env: GitHubEnv,
  gistId: string,
  login: string,
  code: string,
  notBefore: number,
): Promise<{ id: number; login: string }> {
  if (!/^[0-9a-f]{20,40}$/i.test(gistId)) throw new LinkError("the gist id is not valid");
  const res = await fetch(`${env.GITHUB_API}/gists/${gistId}`, { headers: headers(env) });
  if (res.status === 404) throw new LinkError("GitHub does not know this gist");
  if (res.status === 403 || res.status === 429) {
    throw new GitHubBusy("GitHub refused the check for now (rate limit); try again in a few minutes");
  }
  if (!res.ok) throw new Error(`GitHub answered ${res.status} for the gist`);
  const g = (await res.json()) as {
    owner?: { id: number; login: string };
    files?: Record<string, { content?: string; truncated?: boolean }>;
    created_at?: string;
  };
  if (!g.owner || g.owner.login.toLowerCase() !== login.toLowerCase()) {
    throw new LinkError("the gist does not belong to " + login);
  }
  const f = g.files?.[LINK_FILE];
  if (!f || (f.content ?? "").trim() !== code) throw new LinkError("the gist does not hold the link code");
  if (g.created_at && Date.parse(g.created_at) < notBefore - 60_000) {
    throw new LinkError("the gist is older than the link code");
  }
  return { id: g.owner.id, login: g.owner.login };
}

// ---------------------------------------------------------------- GitHub App

export function appConfigured(env: GitHubEnv): boolean {
  return !!(env.GITHUB_APP_ID && env.GITHUB_APP_KEY);
}

export function installUrl(env: GitHubEnv): string | null {
  return env.GITHUB_APP_SLUG ? `https://github.com/apps/${env.GITHUB_APP_SLUG}/installations/new` : null;
}

function b64url(bytes: Uint8Array | string): string {
  const s = typeof bytes === "string" ? bytes : String.fromCharCode(...bytes);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function derLength(n: number): number[] {
  if (n < 0x80) return [n];
  const out: number[] = [];
  while (n > 0) {
    out.unshift(n & 0xff);
    n >>= 8;
  }
  return [0x80 | out.length, ...out];
}

// GitHub gives the App key as PKCS#1 ("BEGIN RSA PRIVATE KEY"). WebCrypto reads
// only PKCS#8, so wrap the PKCS#1 key in a PKCS#8 structure.
export function pemToPkcs8(pem: string): Uint8Array {
  const body = pem.replace(/-----[A-Z ]+-----/g, "").replace(/\s+/g, "");
  const der = Uint8Array.from(atob(body), (c) => c.charCodeAt(0));
  if (!/BEGIN RSA PRIVATE KEY/.test(pem)) return der;
  const algo = [0x30, 0x0d, 0x06, 0x09, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x01, 0x05, 0x00];
  const octet = [0x04, ...derLength(der.length)];
  const inner = [0x02, 0x01, 0x00, ...algo, ...octet];
  const total = inner.length + der.length;
  const out = new Uint8Array(1 + derLength(total).length + total);
  out.set([0x30, ...derLength(total), ...inner]);
  out.set(der, out.length - der.length);
  return out;
}

let keyCache: { pem: string; key: CryptoKey } | null = null;

export async function appJwt(env: GitHubEnv, now = Date.now()): Promise<string> {
  if (!appConfigured(env)) throw new Error("the GitHub App is not configured");
  if (!keyCache || keyCache.pem !== env.GITHUB_APP_KEY) {
    const key = await crypto.subtle.importKey(
      "pkcs8",
      pemToPkcs8(env.GITHUB_APP_KEY!),
      { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" },
      false,
      ["sign"],
    );
    keyCache = { pem: env.GITHUB_APP_KEY!, key };
  }
  const iat = Math.floor(now / 1000) - 60;
  const head = b64url(JSON.stringify({ alg: "RS256", typ: "JWT" }));
  const claims = b64url(JSON.stringify({ iat, exp: iat + 540, iss: env.GITHUB_APP_ID }));
  const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", keyCache.key, new TextEncoder().encode(`${head}.${claims}`));
  return `${head}.${claims}.${b64url(new Uint8Array(sig))}`;
}

async function appFetch(env: GitHubEnv, path: string, init: RequestInit = {}): Promise<Response> {
  const jwt = await appJwt(env);
  return fetch(`${env.GITHUB_API}${path}`, { ...init, headers: { ...headers(env, jwt), ...(init.headers ?? {}) } });
}

// Owner login (lower case) -> installation id. Kept for 10 minutes in the isolate.
let installCache: { at: number; map: Map<string, number> } | null = null;
const tokenCache = new Map<number, { token: string; expires: number }>();

export function forgetInstallations(): void {
  installCache = null;
}

export async function installations(env: GitHubEnv): Promise<Map<string, number>> {
  if (!appConfigured(env)) return new Map();
  if (installCache && Date.now() - installCache.at < 10 * 60_000) return installCache.map;
  const map = new Map<string, number>();
  for (let page = 1; page <= 20; page++) {
    const res = await appFetch(env, `/app/installations?per_page=100&page=${page}`);
    if (!res.ok) throw new Error(`GitHub answered ${res.status} for the App installations`);
    const list = (await res.json()) as { id: number; account?: { login?: string }; suspended_at?: string | null }[];
    for (const i of list) {
      if (i.account?.login && !i.suspended_at) map.set(i.account.login.toLowerCase(), i.id);
    }
    if (list.length < 100) break;
  }
  installCache = { at: Date.now(), map };
  return map;
}

// The account (user or organization) of one installation, or null.
export async function installationAccount(env: GitHubEnv, id: number): Promise<string | null> {
  if (!appConfigured(env)) return null;
  const res = await appFetch(env, `/app/installations/${id}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`GitHub answered ${res.status} for the App installation`);
  const i = (await res.json()) as { account?: { login?: string } };
  return i.account?.login ?? null;
}

async function installationToken(env: GitHubEnv, id: number): Promise<string> {
  const c = tokenCache.get(id);
  if (c && c.expires - Date.now() > 5 * 60_000) return c.token;
  const res = await appFetch(env, `/app/installations/${id}/access_tokens`, { method: "POST" });
  if (!res.ok) throw new Error(`GitHub answered ${res.status} for an installation token`);
  const t = (await res.json()) as { token: string; expires_at: string };
  tokenCache.set(id, { token: t.token, expires: Date.parse(t.expires_at) });
  return t.token;
}

// ---------------------------------------------------------------- PR check

export interface PrResult {
  url: string;
  state: "OPEN" | "MERGED" | "CLOSED" | "UNKNOWN";
  merged: boolean;
  author: string | null;
  merged_at: string | null;
}

export function prOwner(url: string): string | null {
  const m = PR_URL.exec(url);
  return m ? m[1].toLowerCase() : null;
}

export function prQuery(urls: string[]): string {
  const parts = urls.map((u, i) => {
    const m = PR_URL.exec(u);
    if (!m) throw new Error("not a PR URL: " + u);
    const [, owner, name, num] = m;
    return `p${i}: repository(owner: ${JSON.stringify(owner)}, name: ${JSON.stringify(name)}) { pullRequest(number: ${parseInt(num, 10)}) { state merged mergedAt author { login } } }`;
  });
  return `query { ${parts.join(" ")} }`;
}

// Check up to BATCH PRs in one GraphQL query with one token. A PR that the
// token cannot read (a private repository, or a deleted one) comes back as UNKNOWN.
async function checkBatch(env: GitHubEnv, token: string, urls: string[]): Promise<PrResult[]> {
  const res = await fetch(`${env.GITHUB_API}/graphql`, {
    method: "POST",
    headers: { ...headers(env, token), "Content-Type": "application/json" },
    body: JSON.stringify({ query: prQuery(urls) }),
  });
  if (!res.ok) throw new Error(`GitHub GraphQL answered ${res.status}`);
  const body = (await res.json()) as { data?: Record<string, any> };
  const data = body.data ?? {};
  return urls.map((url, i) => {
    const pr = data[`p${i}`]?.pullRequest;
    if (!pr) return { url, state: "UNKNOWN", merged: false, author: null, merged_at: null };
    return {
      url,
      state: pr.state,
      merged: !!pr.merged,
      author: pr.author?.login ?? null,
      merged_at: pr.mergedAt ?? null,
    };
  });
}

// Check PRs: with the App token of the owner when the owner installed the App,
// else with the public token. The results keep the order of `urls`.
export async function checkPrs(env: GitHubEnv, urls: string[]): Promise<PrResult[]> {
  if (!urls.length) return [];
  if (!env.GITHUB_TOKEN && !appConfigured(env)) throw new Error("no GitHub access is configured");
  const inst = await installations(env);
  const groups = new Map<number, string[]>(); // installation id (0 = public token) -> urls
  for (const u of urls) {
    const id = inst.get(prOwner(u) ?? "") ?? 0;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id)!.push(u);
  }
  const byUrl = new Map<string, PrResult>();
  for (const [id, list] of groups) {
    const token = id ? await installationToken(env, id) : env.GITHUB_TOKEN;
    for (let i = 0; i < list.length; i += BATCH) {
      const part = list.slice(i, i + BATCH);
      const results = token
        ? await checkBatch(env, token, part)
        : part.map((url): PrResult => ({ url, state: "UNKNOWN", merged: false, author: null, merged_at: null }));
      for (const r of results) byUrl.set(r.url, r);
    }
  }
  return urls.map((u) => byUrl.get(u)!);
}
