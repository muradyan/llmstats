// HTML pages: the home page, the public profile, the privacy page.

import { esc, fmtN, renderCard, shortTokens } from "./card";
import { Profile } from "./profile";

const REPO = "https://github.com/muradyan/tokstats";

const CSS = `
:root{--bg:#fff;--fg:#1f2328;--muted:#59636e;--line:#d0d7de;--soft:#f6f8fa;--accent:#b84c22}
@media (prefers-color-scheme:dark){:root{--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--line:#30363d;--soft:#161b22;--accent:#ee8a55}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
main{max-width:760px;margin:0 auto;padding:32px 20px 64px}
a{color:var(--accent)}
h1{font-size:28px;margin:0 0 4px}h2{font-size:19px;margin:36px 0 8px}
p.lead{color:var(--muted);margin:0 0 24px}
code,pre{font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--soft);border-radius:6px}
code{padding:2px 5px}pre{padding:12px 14px;overflow:auto}
table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)}th{color:var(--muted);font-weight:600}
td.n,th.n{text-align:right}
.card svg{max-width:100%;height:auto}
.label{display:inline-block;font-size:12px;padding:1px 7px;border-radius:10px;border:1px solid var(--line);color:var(--muted);white-space:nowrap}
.label.v{border-color:#1a7f37;color:#1a7f37}
footer{margin-top:48px;color:var(--muted);font-size:13px}
`;

function layout(title: string, body: string, opts: { description?: string; image?: string } = {}): string {
  const meta = [
    `<meta name="description" content="${esc(opts.description ?? "Your AI coding record: merged PRs verified on GitHub, and your Claude Code usage from all hosts and accounts.")}">`,
    `<meta property="og:title" content="${esc(title)}">`,
  ];
  if (opts.image) meta.push(`<meta property="og:image" content="${esc(opts.image)}">`);
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${esc(title)}</title>${meta.join("")}
<style>${CSS}</style></head>
<body><main>${body}
<footer><a href="/">tokstats.dev</a> · <a href="${REPO}">source on GitHub</a> · <a href="/privacy">privacy</a></footer>
</main></body></html>`;
}

export function homePage(appUrl: string | null = null): string {
  return layout(
    "tokstats · your AI coding record",
    `<h1>tokstats</h1>
<p class="lead">Your AI coding record: merged PRs verified on GitHub, and your Claude Code usage from all hosts and accounts.</p>
<h2>Start</h2>
<pre>pipx install tokstats
tokstats collect          # copy this computer's transcripts into ~/.tokstats
tokstats hook install     # copy each session when it ends
tokstats link             # link this computer to your page on tokstats.dev
tokstats publish          # make your page public</pre>
<p><code>tokstats link</code> uses the GitHub CLI (<code>gh</code>) to prove your GitHub account. Your page is private until you run <code>tokstats publish</code>.</p>
<h2>What goes to the server</h2>
<p>One row for each host and day: token counts per model, active 5-minute slots, counts of sessions, prompts, commits and lines, languages, and the URLs of your PRs. Never prompts, code, file paths or project names. <code>tokstats upload --dry-run</code> shows the exact rows.</p>
<h2>What the page shows</h2>
<p>Merged PRs count only when tokstats.dev itself checks them on GitHub and you are the author. All other numbers are self-reported, and the page says so.</p>
<h2>PRs in private repositories</h2>
<p>tokstats.dev can read PRs in public repositories. For PRs in private repositories, the owner of the account or organization installs the tokstats.dev GitHub App${appUrl ? ` (<a href="${esc(appUrl)}">install</a>)` : ""}. The App can only read pull requests. The server reads only the state, the author and the merge date of the PRs that you upload, and your page shows counts, not repository names.</p>`,
  );
}

export function privacyPage(): string {
  return layout(
    "tokstats · privacy",
    `<h1>Privacy</h1>
<p class="lead">Draft, December 2026. tokstats.dev is a small open-source service run by one person.</p>
<h2>What the service keeps</h2>
<ul>
<li>Your GitHub user id and login, from the link check.</li>
<li>The day rows that your CLI uploads (see the home page). No prompts, code, file paths or project names.</li>
<li>The URLs of your PRs and their state on GitHub (open, merged, closed, author). The URLs include the names of the repositories, also private ones. Your page shows only counts.</li>
<li>A hash of each host token. The server cannot read the token itself.</li>
</ul>
<h2>Who can see it</h2>
<p>Nobody, until you run <code>tokstats publish</code>. Then your page, your card and your profile JSON are public. <code>tokstats publish --private</code> makes them private again.</p>
<h2>Delete</h2>
<p><code>tokstats unlink --delete</code> deletes your user, your tokens, your day rows and your PRs from the server at once. Your local archive on your computer stays.</p>
<h2>Third parties</h2>
<p>The service runs on Cloudflare Workers and Cloudflare D1. It calls the GitHub API to check gists and PRs. It has no ads, no trackers and no analytics.</p>
<h2>The GitHub App</h2>
<p>The tokstats.dev GitHub App has one permission: read access to pull requests. When an account or organization installs it, the server uses it only to read the state, the author and the merge date of the PRs that users of tokstats upload. Uninstall it on GitHub at any time.</p>
<h2>Contact</h2>
<p>Open an issue on <a href="${REPO}/issues">GitHub</a>.</p>`,
  );
}

export function appPage(kind: "installed" | "requested" | "unknown", account: string | null, appUrl: string | null): string {
  const body =
    kind === "installed"
      ? `<h1>GitHub App installed</h1>
<p class="lead">tokstats.dev can now read the pull requests of <b>${esc(account ?? "")}</b>. The server checks your PRs there again in the next minutes, and your page then counts the merged ones.</p>
<p>Install the App on more accounts or organizations${appUrl ? ` <a href="${esc(appUrl)}">here</a>` : ""}. <code>tokstats account</code> shows the PRs that the server still cannot read.</p>`
      : kind === "requested"
        ? `<h1>Request sent</h1>
<p class="lead">An owner of the organization must approve the tokstats.dev GitHub App. GitHub tells the owners about your request.</p>`
        : `<h1>Unknown installation</h1>
<p class="lead">tokstats.dev does not know this installation of its GitHub App.</p>`;
  return layout("tokstats · GitHub App", body);
}

export function notFoundPage(): string {
  return layout("tokstats · not found", `<h1>Not found</h1><p class="lead">There is no public page here.</p>`);
}

export function profilePage(p: Profile, origin: string): string {
  const o = p.outcomes;
  const a = p.activity;
  const t = p.tokens;
  const v = `<span class="label v">verified on GitHub</span>`;
  const s = `<span class="label">self-reported</span>`;
  const rows: [string, string, string][] = [
    ["Merged PRs", fmtN(o.merged_prs_verified), v],
    ["Repositories with a merged PR", fmtN(o.merged_pr_repositories), v],
    ["PRs worked on", fmtN(o.prs), s],
    ["Commits", fmtN(o.commits), s],
    ["Lines added / removed (edit tools)", `${fmtN(o.lines_added)} / ${fmtN(o.lines_removed)}`, s],
    ["Active days", fmtN(a.active_days), s],
    ["Longest streak", `${a.longest_streak_days} days`, s],
    ["Active hours", fmtN(a.active_hours), s],
    ["Sessions", fmtN(a.sessions), s],
    ["Prompts", fmtN(a.prompts), s],
    ["Tokens", (t.approx ? "~" : "") + shortTokens(t.total), s],
  ];
  const months = [...p.months].reverse().slice(0, 12);
  const card = `${origin}/u/${encodeURIComponent(p.login)}/card.svg`;
  const page = `${origin}/u/${encodeURIComponent(p.login)}`;
  return layout(
    `${p.login} · tokstats`,
    `<h1>${esc(p.login)}</h1>
<p class="lead">AI coding with Claude Code · <a href="https://github.com/${esc(p.login)}">github.com/${esc(p.login)}</a> · updated ${esc(p.updated.slice(0, 10))}</p>
<div class="card">${renderCard(p)}</div>
<h2>Outcomes and activity</h2>
<table><tr><th>Metric</th><th class="n">Value</th><th>Source</th></tr>
${rows.map(([k, val, lab]) => `<tr><td>${esc(k)}</td><td class="n">${val}</td><td>${lab}</td></tr>`).join("\n")}
</table>
${o.prs_not_readable ? `<p class="lead">${fmtN(o.prs_not_readable)} PRs are in repositories that tokstats.dev cannot read (private or deleted), so they do not count as merged. The owner of a private repository can install the tokstats.dev GitHub App to let the server read them.</p>` : ""}
<h2>Last 12 months</h2>
<table><tr><th>Month</th><th class="n">Active days</th><th class="n">Merged PRs</th><th class="n">Tokens</th></tr>
${months.map((m) => `<tr><td>${esc(m.month)}</td><td class="n">${m.active_days}</td><td class="n">${m.merged_prs}</td><td class="n">${shortTokens(m.tokens)}</td></tr>`).join("\n")}
</table>
<h2>Models</h2>
<table><tr><th>Model</th><th class="n">Tokens</th></tr>
${p.models.slice(0, 8).map(([m, n]) => `<tr><td><code>${esc(m)}</code></td><td class="n">${shortTokens(n)}</td></tr>`).join("\n")}
</table>
<h2>Put this card on your profile or CV</h2>
<pre>[![tokstats](${esc(card)})](${esc(page)})</pre>
<p class="lead">Tokens are counted once per API response. A "~" marks an estimate for old days that only Claude Code's stats cache still knows.</p>`,
    { description: `${p.login}: ${fmtN(o.merged_prs_verified)} merged PRs verified on GitHub, ${fmtN(a.active_days)} active days.`, image: card },
  );
}
