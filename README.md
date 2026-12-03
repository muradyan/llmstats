# tokstats

[![PyPI](https://img.shields.io/pypi/v/tokstats)](https://pypi.org/project/tokstats/)
[![tests](https://github.com/muradyan/tokstats/actions/workflows/test.yml/badge.svg)](https://github.com/muradyan/tokstats/actions/workflows/test.yml)

Keep and combine your Claude Code stats from all your computers and accounts.

Claude Code keeps its usage stats on each computer only, and it deletes session
transcripts after 30 days. If you use a laptop, a desktop and a server, or you
change from one account to another, your history is split and slowly lost.
tokstats copies the transcripts into one archive, combines all hosts, and shows
what you delivered: merged PRs, commits, projects, active days, and tokens.

- **Nothing is lost.** A `SessionEnd` hook copies each session into the archive
  as it ends. Claude Code's 30-day cleanup cannot delete it after that.
- **All hosts in one report.** `tokstats pull <ssh-host>` copies other computers
  through SSH. Each session counts once, also when two hosts have a copy.
- **Outcomes first.** PRs, commits, projects and languages come from the
  transcripts. `tokstats verify-prs` checks the PRs on GitHub.
- **A card for your profile or CV.** `tokstats card` writes an SVG with your
  merged PRs, active days, streak, languages and a 12-month activity graph.
- **Tokens counted once.** Claude Code's `/usage` counts each streamed line of a
  response, about 2x the real number. tokstats counts each response once (see
  [Why the numbers differ from /usage](#why-the-numbers-differ-from-usage)).
- **Local by default.** Everything works on your computer with no server.
  tokstats sends nothing anywhere unless you ask: PR URLs to GitHub when you run
  `verify-prs`, and daily totals to tokstats.dev only after you run
  `tokstats link` (see [Your page on tokstats.dev](#your-page-on-tokstatsdev-optional)).
- **No dependencies.** Python 3.9+ standard library.

## Example

The card of the author (`tokstats card`), from a laptop and a Mac mini:

<img src="docs/card.svg" alt="tokstats card: merged PRs, active days, longest streak, tokens, activity graph and languages" width="720">

The full report (`tokstats report --redact`, which hides the project names):

```text
tokstats · 2 hosts (laptop, macmini) · 2026-02-13 to 2026-11-27

OUTCOMES
  Merged PRs (verified)  510 in 20 repositories (GitHub: author muradyan, 517 of 517 PRs checked)
  PRs worked on          517 in 20 repositories
  Commits                517
  Projects               17 (9 with 3+ active days)
  Lines changed          +65,115 / -495 (Edit and Write tool calls)
  Languages              Python 34%, JavaScript 21%, Rust 15%, HTML 12%, TypeScript 9%, Shell 7%

ACTIVITY
  Active days    209 (longest streak 72 days, current 72)
  Active time    204 hours (5-minute buckets with activity)
  Sessions       510 (1,303 prompts, 159 subagent runs)
  Tool calls     29,018 (606 test runs)
  Hours (local)  ▁▁▁▁▁▁▁▂▂▆▇▇▇▇█▇▅▄▂▂▄▅▄▂
                 0     6     12    18   23

TOKENS BY MODEL
  model                   input   output  cache read  cache write    total
  claude-opus-5-5        59.49k   19.48M       5.18B      100.98M     5.3B
  claude-fable-5-2        1.44k  674.15k     136.37M        3.07M  140.11M
  claude-fable-5-1        3.85k  145.46k      14.94M      545.85k   15.63M
  claude-haiku-5-5          226  294.55k       2.14M        1.76M     4.2M
  total, transcripts        65k    20.6M       5.33B      106.35M    5.46B
  older days (estimate)                                            ~13.57B
  total                                                            ~19.02B

HOSTS
  host     sessions  active days   tokens  first day   last day    cleanup days
  laptop        456          206  ~13.59B  2026-02-13  2026-11-27          3650
  macmini        54           70   ~5.43B  2026-08-18  2026-11-27          3650

MONTHS
  month    days  sessions  PRs  tokens
  2026-02     1        11    0       -
  2026-03     4         4    0       -
  2026-04    23        54    0       -
  2026-05    21        69    0       -
  2026-06    24        63    0  ~7.24M  █
  2026-07    29        55    0   ~2.7B  ████████████
  2026-08    26       103    0  ~4.14B  ███████████████████
  2026-09    23        37    0  ~4.36B  ████████████████████
  2026-10    31        30  200  ~4.17B  ███████████████████
  2026-11    27        84  317   3.64B  █████████████████

TOP PROJECTS
  project     active days  sessions  PRs   tokens
  project-01           45        33  164    2.32B
  project-02           35        35  315    2.12B
  project-03           15         7   29  234.11M
  project-04           10         3    0   80.29M
  project-05            9         1    9  123.38M
  project-06            6         1    0  479.25M
  project-07            5         1    0    8.75M
  project-08            4         1    0   50.91M

Note: ~ = estimate. Claude Code already deleted the transcripts of 164 days. For these days only the daily totals in stats-cache.json remain: ~13.57B tokens (stats-cache.json counts each streamed line of a response; on 48 days that both sources know, it shows 2.14x the real tokens (median), so tokstats divides by 2.14).
Note: Outcomes, projects, prompts, tool calls and active time come from the archived transcripts only (from 2026-10-03).
Note: API providers by session: Anthropic 97, unknown 3. Accounts: 1 Claude account(s); 22 sessions have no account record (older Claude Code versions and some providers do not write it).
```

Other formats: `--format md` (Markdown, for a CV or a GitHub profile) and
`--format json`.

## Install

```sh
pipx install tokstats
# or
uv tool install tokstats
# or
pip install --user tokstats
```

To install the latest code from GitHub, use `pipx install git+https://github.com/muradyan/tokstats`.

## Quick start

On each computer where you use Claude Code:

```sh
tokstats collect --host-name laptop   # copy this computer's transcripts (the name is saved)
tokstats hook install                 # copy each session again when it ends
```

The hook runs `tokstats collect --background`. Claude Code stops a `SessionEnd`
hook after about 1.5 seconds, so the hook only starts the copy and returns at once.
If you installed the hook with tokstats 0.2.0, run `tokstats hook install` again
to update it.

On the computer where you want the combined report:

```sh
tokstats pull macmini gpu-server      # copy other computers through SSH (names from ~/.ssh/config)
tokstats verify-prs                   # optional: check the PRs on GitHub with the gh CLI
tokstats report                       # the combined report
tokstats card -o card.svg             # the SVG card
tokstats schedule install             # every day: collect, pull all remote hosts, check new PRs
tokstats status                       # the archive of each host, and the data at risk
```

To show the card on your GitHub profile and keep it current:

```sh
tokstats card --push                  # writes tokstats-card.svg to your profile repo <user>/<user>
```

The command uses the `gh` CLI and prints the line to add to the README of your
profile repository. After that, `tokstats sync` (and the daily schedule) pushes
a new card when the numbers change. `tokstats card --push-stop` stops it.
The card follows the light or dark setting of the viewer.

`pull` needs only SSH access (key-based) and `tar` on the remote computer.
tokstats does not have to be installed there. Run `pull` at least every 3 weeks,
or set `"cleanupPeriodDays"` higher in `~/.claude/settings.json` on that
computer. `tokstats status` warns you when a host is close to the cleanup.

## Your page on tokstats.dev (optional)

[tokstats.dev](https://tokstats.dev) gives you a public page and a card URL for
a CV or a profile. It is optional; everything above works with no server.

```sh
tokstats link             # prove your GitHub account with gh, then upload the day rows
tokstats publish          # make https://tokstats.dev/u/<login> public
```

- `link` uses the `gh` CLI. It makes a secret gist with a one-time code, the
  server checks that the gist is yours, and tokstats deletes the gist.
- Link one computer: the one that runs `sync`. It uploads the rows of all hosts
  in its archive. `sync` uploads the changed days after each run.
- The upload is one row for each host and day: token counts per model, active
  5-minute slots, counts, languages and PR URLs. Never prompts, code, file paths
  or project names. `tokstats upload --dry-run` prints the exact rows.
- The server checks each PR on GitHub with its own token. A PR counts as merged
  only when it is merged and you are the author. All other numbers are
  self-reported, and the page says so.
- PRs in private repositories: the owner of the account or organization
  installs the [tokstats.dev GitHub App](https://github.com/apps/tokstats-dev/installations/new).
  The App can only read pull requests, and the server reads only the state, the
  author and the merge date of the PRs that you upload. Until the owner installs
  it, the page shows these PRs as "not readable", and they do not count as
  merged. `tokstats account` lists the owners of these PRs.
- The PR URLs include repository names, also private ones. The server keeps
  them to check the PRs. The page shows only counts.
- `tokstats unlink --delete` deletes all your data on the server.

## Commands

| Command | What it does |
| --- | --- |
| `tokstats collect [--host-name NAME] [--quiet]` | Copy new and changed local transcripts into the archive. |
| `tokstats pull SSH_HOST... [--as NAME]` | Copy new and changed transcripts of remote hosts through SSH, and remember the hosts for `sync`. |
| `tokstats sync [--no-verify]` | `collect`, then `pull` all remembered hosts, then check new PRs on GitHub. |
| `tokstats schedule install\|uninstall\|status [--at HH:MM]` | Run `sync` every day: `launchd` on macOS, `cron` on Linux. The log is `~/.tokstats/sync.log`. |
| `tokstats remote list\|remove [SSH_HOST]` | Show or forget the remote hosts of `sync`. The archive of a forgotten host stays. |
| `tokstats card [-o FILE] [--theme auto\|light\|dark] [--title TEXT]` | Write the SVG card. |
| `tokstats card --push [OWNER/REPO] [--push-path FILE]` | Write the card to a GitHub repository (default: your profile repo), and let `sync` update it. `--push-stop` stops it. |
| `tokstats report [--format text\|md\|json] [--days N] [--since D] [--until D] [--host H] [--redact] [-o FILE]` | Show the combined report. |
| `tokstats verify-prs [--force]` | Check each PR on GitHub: merged or not, and the author. Needs `gh auth login`. |
| `tokstats hook install\|uninstall\|status` | Add or remove the `SessionEnd` hook in `~/.claude/settings.json` (a backup is kept). |
| `tokstats status` | Show the archive size, the last copy and the cleanup period of each host. |
| `tokstats link [--host-name NAME]` | Link this computer to your page on tokstats.dev, and upload all day rows. Needs `gh`. |
| `tokstats upload [--dry-run] [--all]` | Send the changed day rows to tokstats.dev (`sync` does this). `--dry-run` prints them. |
| `tokstats publish [--private]` | Make your page public (or private again). |
| `tokstats account` | Show what tokstats.dev has for you: hosts, days, PR checks. |
| `tokstats unlink [--delete]` | Remove the link of this computer; `--delete` also deletes all your data on the server. |

## What the report counts

| Metric | Source |
| --- | --- |
| Merged PRs (verified) | PR links in the transcripts, then GitHub: the PR is merged and you are the author. |
| PRs worked on | The `pr-link` records that Claude Code writes for the PR of a session. |
| Commits | Bash tool calls with `git commit`. |
| Test runs | Bash tool calls with `pytest`, `npm test`, `cargo test`, `go test` and similar. |
| Projects | The working folder of each session (worktrees count as their main folder). |
| Languages | The file extensions of `Edit` and `Write` tool calls; config and text files are not counted. |
| Lines changed | A line diff of each `Edit` and `MultiEdit` call; the lines of each `Write` call (a second `Write` of the same file counts the difference only). Changes made through Bash commands (scripts, `sed`) are not counted. |
| API provider | The format of the response ID: Anthropic, Google Vertex AI (`msg_vrtx_`) or Amazon Bedrock (`msg_bdrk_`). |
| Active days, active time | Days and 5-minute periods with at least one prompt or response. |
| Sessions, prompts, tool calls, subagent runs | Records in the transcripts. A prompt is a message that you typed, not a tool result. |
| Tokens | `message.usage` of each API response, counted once: input, output, cache read, cache write. |

## Why the numbers differ from /usage

Claude Code streams each API response and writes one JSONL line for each content
block (text, thinking, each tool call). Each of these lines repeats the usage of
the full response. Claude Code's own `stats-cache.json` (which `/usage` shows)
counts every line. On the author's data, it shows a median of 2.14x the real
tokens, on 48 days where both sources exist.

tokstats keys each response by `message.id` and `requestId` and counts it once.
For old days whose transcripts Claude Code already deleted, only the daily totals
in `stats-cache.json` remain. tokstats keeps these totals, divides them by the
measured ratio, and marks them with `~` as an estimate.

## Where the data is

```text
~/.tokstats/
  config.json                                  the name of this host
  archive/<host>/projects/<project>/<session>.jsonl.gz   gzip copies of the transcripts
  archive/<host>/stats-history.json            every daily row of stats-cache.json ever seen
  archive/<host>/manifest.json, host.json      file sizes, cleanup period, last copy
  cache/                                       parsed summaries (safe to delete)
  prs.json                                     results of verify-prs
```

The archive only adds and updates files. It holds your full transcripts
(prompts, code, outputs), so keep it as private as `~/.claude`. Set
`TOKSTATS_HOME` to use a different folder, and `CLAUDE_CONFIG_DIR` if your
Claude Code folder is not `~/.claude`.

## Privacy

- tokstats reads your local files and the files that you pull through SSH.
- It sends nothing to any server unless you run `tokstats link`. Then it sends
  the day rows described above to tokstats.dev. `verify-prs` sends only PR
  numbers and repository names to GitHub, through your own `gh` login.
- The report shows no prompts, no code and no file paths. `--redact` also hides
  the project names. The report shows the GitHub login of verified PRs.

## Limits

- Claude Code only, for now. Anthropic does not document the transcript format,
  so a new Claude Code version can change it. The archive keeps the raw
  transcripts, so a fixed parser can read them again.
- Days that only `stats-cache.json` knows have no projects, PRs or active time.
- Older Claude Code versions do not write the account record of a session. The
  report counts these sessions, but cannot name the account.

## Related tools

Other tools cover parts of this. Use the one that fits:

- [ccusage](https://github.com/ccusage/ccusage): detailed local token and cost
  reports for many AI tools. It also counts each response once.
- [CodeBurn](https://github.com/getagentseal/codeburn): cost by project and
  task, commits, many AI tools, and device pairing on a local network.
- [tokscale](https://github.com/junhoyeo/tokscale) and
  [viberank](https://github.com/sculptdotfun/viberank): public leaderboards,
  profiles and badges, based on tokens and cost.

What tokstats adds: an archive of the raw transcripts that the 30-day cleanup
cannot delete, hosts combined through plain SSH, merged PRs verified on GitHub,
and a card that shows outcomes, not only tokens. The CLI needs no server and no
dependencies.

## Roadmap

1. **v0:** a local CLI. It combines hosts through SSH, keeps an archive, writes
   the report and the card, and syncs every day.
2. **v1 (this version, first release):** tokstats.dev, an optional server with
   a public page, a card URL and PRs verified by the server, also in private
   repositories through the GitHub App. Next: a web settings page.
3. **v2:** more AI tools: Codex CLI, Gemini CLI, Cursor and other editors.

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -e . pytest
.venv/bin/pytest -q
```

The server is in `server/` (TypeScript, Cloudflare Workers and D1, Node.js 22 or later):

```sh
cd server && npm install
npm test                  # unit tests and an end-to-end test with wrangler dev and a fake GitHub API
```

Secrets of the Worker (`wrangler secret put NAME`): `GITHUB_TOKEN` (a
fine-grained token with read access to public repositories), `GITHUB_APP_ID`
and `GITHUB_APP_KEY` (the GitHub App and its private key). To make your own
GitHub App, run `python3 server/scripts/create-github-app.py <name>` and set
`GITHUB_APP_SLUG` in `wrangler.toml`.

## License

MIT
