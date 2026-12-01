// GitHub calls of the server: the gist check for `tokstats link`, and the PR check.

import { PR_URL } from "./rows";

export interface GitHubEnv {
  GITHUB_API: string; // https://api.github.com (a test sets a local mock)
  GITHUB_TOKEN?: string; // fine-grained token, read-only access to public repositories
}

export const LINK_FILE = "tokstats-link.txt";
export const BATCH = 40;

function headers(env: GitHubEnv): Record<string, string> {
  const h: Record<string, string> = {
    "User-Agent": "tokstats-server",
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
  };
  if (env.GITHUB_TOKEN) h.Authorization = `Bearer ${env.GITHUB_TOKEN}`;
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

export interface PrResult {
  url: string;
  state: "OPEN" | "MERGED" | "CLOSED" | "UNKNOWN";
  merged: boolean;
  author: string | null;
  merged_at: string | null;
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

// Check up to BATCH PRs in one GraphQL query. A PR that the token cannot read
// (a private repository, or a deleted one) comes back as UNKNOWN.
export async function checkPrs(env: GitHubEnv, urls: string[]): Promise<PrResult[]> {
  if (!env.GITHUB_TOKEN) throw new Error("GITHUB_TOKEN is not set");
  if (!urls.length) return [];
  const res = await fetch(`${env.GITHUB_API}/graphql`, {
    method: "POST",
    headers: { ...headers(env), "Content-Type": "application/json" },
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
