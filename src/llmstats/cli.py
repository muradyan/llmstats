"""The ``llmstats`` command."""

from __future__ import annotations

import argparse
import sys
import time
from typing import List, Optional

from . import __version__, archive, hook, paths, report, store


def _ago(ts) -> str:
    if not ts:
        return "never"
    s = time.time() - float(ts)
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 86400 * 2:
        return "%d h ago" % (s // 3600)
    return "%d days ago" % (s // 86400)


def cmd_collect(args) -> int:
    if args.host_name:
        cfg = paths.load_config()
        cfg["host"] = paths.safe_name(args.host_name)
        paths.save_config(cfg)
    res = archive.collect_local()
    if not args.quiet:
        print("%s: %d transcripts found, %d copied, %d in the archive, %d days in the stats history"
              % (res["host"], res["files"], res["copied"], res["archived"], res["stats_days"]))
    return 0


def cmd_pull(args) -> int:
    status = 0
    for ssh_host in args.ssh_hosts:
        name = args.name if len(args.ssh_hosts) == 1 else None
        try:
            res = archive.pull_remote(ssh_host, name)
        except Exception as exc:  # noqa: BLE001 - report every host, then continue
            print("%s: %s" % (ssh_host, exc), file=sys.stderr)
            status = 1
            continue
        print("%s: %d transcripts found, %d copied, %d in the archive, %d days in the stats history"
              % (res["host"], res["files"], res["copied"], res["archived"], res["stats_days"]))
    return status


def cmd_report(args) -> int:
    ds = store.load(args.host or None)
    if not ds.hosts:
        print("The archive is empty. Run `llmstats collect` first.", file=sys.stderr)
        return 1
    since = args.since or (report.default_since(args.days) if args.days else None)
    summary = report.compute(ds, since=since, until=args.until, redact=args.redact, top_projects=args.top)
    render = {"text": report.render_text, "md": report.render_markdown, "json": report.render_json}[args.format]
    text = render(summary)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("wrote %s" % args.output)
    else:
        sys.stdout.write(text)
    return 0


def cmd_verify_prs(args) -> int:
    from . import github

    ds = store.load(args.host or None)
    urls = list(ds.prs)
    if not urls:
        print("No PR links in the archive.")
        return 0
    res = github.verify(urls, force=args.force)
    print("GitHub user %s: %d PRs known, %d checked now, %d merged with you as the author, %d not readable"
          % (res["viewer"], res["known"], res["checked_now"], res["merged_by_viewer"], res["unknown"]))
    return 0


def cmd_hook(args) -> int:
    if args.action == "install":
        print(hook.install())
    elif args.action == "uninstall":
        print(hook.uninstall())
    else:
        print("installed" if hook.installed() else "not installed")
    return 0


def cmd_status(args) -> int:
    hosts = paths.list_hosts()
    local = paths.local_host_name()
    print("llmstats %s · data in %s · this host: %s" % (__version__, paths.home(), local))
    print("SessionEnd hook on this host: %s" % ("installed" if hook.installed() else "not installed"))
    if not hosts:
        print("The archive is empty. Run `llmstats collect` first.")
        return 0
    warnings: List[str] = []
    print()
    print("  %-14s %8s %10s  %-14s %8s  %s" % ("host", "files", "size", "last copy", "cleanup", "source"))
    for host in hosts:
        meta = paths.read_json(paths.host_dir(host) / "host.json", {})
        files = len(paths.read_json(paths.host_dir(host) / "manifest.json", {}))
        size = archive.archive_size(host) / 1e6
        cleanup = meta.get("cleanup_period_days")
        print("  %-14s %8d %8.1f MB  %-14s %8s  %s"
              % (host, files, size, _ago(meta.get("last_copy")), cleanup if cleanup is not None else "-",
                 meta.get("source", "-")))
        if cleanup is not None and meta.get("last_copy"):
            age_days = (time.time() - meta["last_copy"]) / 86400
            if age_days > max(1, cleanup - 7):
                warnings.append(
                    "%s: the last copy is %d days old and Claude Code deletes transcripts after %d days. "
                    "Copy it now." % (host, age_days, cleanup)
                )
        if cleanup is not None and cleanup <= 30:
            warnings.append(
                "%s: Claude Code deletes transcripts after %d days. Copy this host at least every %d days, "
                "or set \"cleanupPeriodDays\" higher in its settings.json." % (host, cleanup, max(1, cleanup - 7))
            )
    if warnings:
        print()
        for w in warnings:
            print("warning: " + w)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="llmstats",
        description="Keep and combine your Claude Code stats from all hosts and accounts.",
    )
    p.add_argument("--version", action="version", version="llmstats " + __version__)
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("collect", help="copy the transcripts of this host into the archive")
    c.add_argument("--host-name", help="the name of this host in the reports (saved for later runs)")
    c.add_argument("--quiet", action="store_true", help="print nothing (for the SessionEnd hook)")
    c.set_defaults(func=cmd_collect)

    pl = sub.add_parser("pull", help="copy the transcripts of remote hosts through SSH")
    pl.add_argument("ssh_hosts", nargs="+", metavar="SSH_HOST", help="an SSH host, for example a name in ~/.ssh/config")
    pl.add_argument("--as", dest="name", help="the name of the host in the reports (one host only)")
    pl.set_defaults(func=cmd_pull)

    r = sub.add_parser("report", help="show the combined statistics")
    r.add_argument("--format", choices=["text", "md", "json"], default="text")
    r.add_argument("--output", "-o", help="write the report to this file")
    r.add_argument("--since", help="first day (YYYY-MM-DD)")
    r.add_argument("--until", help="last day (YYYY-MM-DD)")
    r.add_argument("--days", type=int, help="only the last N days")
    r.add_argument("--host", action="append", help="only this host (more than one is permitted)")
    r.add_argument("--redact", action="store_true", help="hide project names")
    r.add_argument("--top", type=int, default=10, help="the number of projects to show (default 10)")
    r.set_defaults(func=cmd_report)

    v = sub.add_parser("verify-prs", help="check the PRs on GitHub with the gh CLI")
    v.add_argument("--host", action="append")
    v.add_argument("--force", action="store_true", help="check all PRs again")
    v.set_defaults(func=cmd_verify_prs)

    h = sub.add_parser("hook", help="run `llmstats collect` after each Claude Code session")
    h.add_argument("action", choices=["install", "uninstall", "status"])
    h.set_defaults(func=cmd_hook)

    s = sub.add_parser("status", help="show the archive of each host and the data at risk")
    s.set_defaults(func=cmd_status)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except RuntimeError as exc:
        print("llmstats: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
