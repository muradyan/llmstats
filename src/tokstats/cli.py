"""The ``tokstats`` command."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from typing import List, Optional

from . import __version__, archive, hook, paths, report, schedule, store


def _ago(ts) -> str:
    if not ts:
        return "never"
    s = time.time() - float(ts)
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 86400 * 2:
        return "%d h ago" % (s // 3600)
    return "%d days ago" % (s // 86400)


def _collect_in_background() -> int:
    """Start `tokstats collect --quiet` as a separate process and return at once.

    Claude Code gives a SessionEnd hook about 1.5 seconds, then stops it. A copy
    of a large archive can take longer, so the hook only starts the copy.
    """
    log = paths.home() / "collect.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as out:
        subprocess.Popen(
            [sys.executable, "-m", "tokstats", "collect", "--quiet"],
            stdin=subprocess.DEVNULL, stdout=out, stderr=out,
            start_new_session=True, close_fds=True,
        )
    return 0


def cmd_collect(args) -> int:
    if args.background:
        return _collect_in_background()
    if args.host_name:
        cfg = paths.load_config()
        cfg["host"] = paths.safe_name(args.host_name)
        paths.save_config(cfg)
    res = archive.collect_local()
    if not args.quiet:
        print("%s: %d transcripts found, %d copied, %d in the archive, %d days in the stats history"
              % (res["host"], res["files"], res["copied"], res["archived"], res["stats_days"]))
    return 0


def _remotes() -> List[dict]:
    return [r for r in paths.load_config().get("remotes", []) if isinstance(r, dict) and r.get("ssh")]


def _remember_remote(ssh_host: str, name: Optional[str]) -> None:
    cfg = paths.load_config()
    remotes = [r for r in cfg.get("remotes", []) if isinstance(r, dict) and r.get("ssh") != ssh_host]
    remotes.append({"ssh": ssh_host, "name": paths.safe_name(name or ssh_host)})
    cfg["remotes"] = remotes
    paths.save_config(cfg)


def _pull(pairs, stamp: bool = False) -> int:
    status = 0
    prefix = time.strftime("%Y-%m-%d %H:%M ") if stamp else ""
    for ssh_host, name in pairs:
        try:
            res = archive.pull_remote(ssh_host, name)
        except Exception as exc:  # noqa: BLE001 - report every host, then continue
            print("%s%s: %s" % (prefix, ssh_host, exc), file=sys.stderr)
            status = 1
            continue
        print("%s%s: %d transcripts found, %d copied, %d in the archive, %d days in the stats history"
              % (prefix, res["host"], res["files"], res["copied"], res["archived"], res["stats_days"]))
    return status


def cmd_pull(args) -> int:
    pairs = [(h, args.name if len(args.ssh_hosts) == 1 else None) for h in args.ssh_hosts]
    status = _pull(pairs)
    for ssh_host, name in pairs:
        if paths.host_dir(name or ssh_host).is_dir():
            _remember_remote(ssh_host, name)
    return status


def cmd_sync(args) -> int:
    stamp = time.strftime("%Y-%m-%d %H:%M ")
    res = archive.collect_local()
    print("%s%s: %d transcripts found, %d copied" % (stamp, res["host"], res["files"], res["copied"]))
    status = _pull([(r["ssh"], r.get("name")) for r in _remotes()], stamp=True)
    if not args.no_verify:
        from . import github

        try:
            urls = list(store.load().prs)
            if urls:
                v = github.verify(urls)
                print("%sGitHub: %d PRs known, %d checked now, %d merged with %s as the author"
                      % (stamp, v["known"], v["checked_now"], v["merged_by_viewer"], v["viewer"]))
        except RuntimeError as exc:
            print("%sGitHub check skipped: %s" % (stamp, exc), file=sys.stderr)
    try:
        line = _upload_line(stamp)
        if line:
            print(line)
    except RuntimeError as exc:
        print("%supload skipped: %s" % (stamp, exc), file=sys.stderr)
        status = 1
    target = paths.load_config().get("card_push")
    if isinstance(target, dict) and target.get("repo"):
        try:
            print("%s%s" % (stamp, _push_card(target)))
        except RuntimeError as exc:
            print("%scard push skipped: %s" % (stamp, exc), file=sys.stderr)
    return status


def _upload_line(prefix: str = "") -> Optional[str]:
    from . import server

    if not server.link_config().get("token"):
        return None
    return _upload_summary(server.upload(), prefix)


def _upload_summary(res, prefix: str = "") -> str:
    from . import server

    line = "%s%s: %d of %d day rows sent" % (prefix, server.server_url(), res["sent"], res["total"])
    if res.get("prs_to_check"):
        line += ", %d PRs to check on the server" % res["prs_to_check"]
    hint = server.unreadable_hint(res)
    return line + ("\n%s%s" % (prefix, hint) if hint else "")


def cmd_link(args) -> int:
    from . import server

    res = server.link(args.host_name, args.server)
    print("linked this host to %s as GitHub user %s" % (server.server_url(), res["login"]))
    print(_upload_line() or "")
    print("Your page: %s (%s)" % (res["url"], "public" if res.get("public") else
                                  "private; run `tokstats publish` to make it public"))
    print("`tokstats sync` uploads new days from now on.")
    return 0


def cmd_upload(args) -> int:
    from . import server

    if args.dry_run:
        res = server.upload(dry_run=True, everything=args.all)
        print(json.dumps(res["rows"], indent=1))
        print("%d of %d day rows would be sent to %s" % (len(res["rows"]), res["total"], server.server_url()),
              file=sys.stderr)
        return 0
    if not server.link_config().get("token"):
        print("This host is not linked. Run `tokstats link` first.", file=sys.stderr)
        return 1
    print(_upload_summary(server.upload(everything=args.all)))
    return 0


def cmd_publish(args) -> int:
    from . import server

    res = server.publish(not args.private)
    if res["public"]:
        print("Your page is public: %s" % res["url"])
        print("Card: %s/card.svg" % res["url"])
    else:
        print("Your page is private now.")
    return 0


def cmd_unlink(args) -> int:
    from . import server

    print(server.unlink(delete=args.delete))
    return 0


def cmd_account(args) -> int:
    from . import server

    m = server.me()
    print("%s · GitHub user %s · page %s (%s)" % (server.server_url(), m["login"], m["url"],
                                                   "public" if m["public"] else "private"))
    prs = m.get("prs") or {}
    print("PRs: %s uploaded, %s checked by the server, %s merged with you as the author"
          % (prs.get("total") or 0, prs.get("checked") or 0, prs.get("merged") or 0))
    for h in m.get("hosts") or []:
        print("  %-16s %5d days, last day %s" % (h["host"], h["days"], h["last_day"]))
    print("Linked hosts: %s" % ", ".join(t["name"] for t in m.get("tokens") or []))
    hint = server.unreadable_hint(prs)
    if hint:
        print(hint)
    return 0


def cmd_remote(args) -> int:
    if args.action == "remove":
        if not args.ssh_host:
            raise RuntimeError("give the SSH host to remove")
        cfg = paths.load_config()
        before = len(cfg.get("remotes", []))
        cfg["remotes"] = [r for r in cfg.get("remotes", []) if r.get("ssh") != args.ssh_host]
        paths.save_config(cfg)
        print("removed" if len(cfg["remotes"]) < before else "not found")
        print("The archive of this host stays. `tokstats report --host` can still show it.")
        return 0
    remotes = _remotes()
    if not remotes:
        print("No remote hosts. `tokstats pull SSH_HOST` adds one.")
    for r in remotes:
        print("%s (ssh %s)" % (r.get("name"), r["ssh"]))
    return 0


def cmd_schedule(args) -> int:
    if args.action == "install":
        print(schedule.install(args.at))
    elif args.action == "uninstall":
        print(schedule.uninstall())
    else:
        print(schedule.status())
    return 0


def cmd_report(args) -> int:
    ds = store.load(args.host or None)
    if not ds.hosts:
        print("The archive is empty. Run `tokstats collect` first.", file=sys.stderr)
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


def _render_card(hosts=None, theme: str = "auto", title: Optional[str] = None) -> Optional[str]:
    from .card import render_card

    ds = store.load(hosts or None)
    if not ds.hosts:
        return None
    return render_card(report.compute(ds, redact=True), theme=theme, title=title)


def _push_card(target: dict) -> str:
    from . import github

    svg = _render_card(target.get("hosts"), target.get("theme", "auto"), target.get("title"))
    if svg is None:
        raise RuntimeError("the archive is empty; run `tokstats collect` first")
    changed = github.push_file(target["repo"], target["path"], svg, "Update the tokstats card")
    where = "%s/%s" % (target["repo"], target["path"])
    return ("pushed the card to %s" % where) if changed else ("the card in %s has no changes" % where)


def cmd_card(args) -> int:
    if args.push_stop:
        cfg = paths.load_config()
        print("the daily sync no longer pushes the card" if cfg.pop("card_push", None)
              else "the daily sync does not push the card")
        paths.save_config(cfg)
        return 0
    if args.push is not None:
        from . import github

        repo = args.push
        if not repo:
            login = github.viewer_login()
            repo = "%s/%s" % (login, login)
        target = {"repo": repo, "path": args.push_path, "theme": args.theme}
        if args.title:
            target["title"] = args.title
        if args.host:
            target["hosts"] = args.host
        print(_push_card(target))
        cfg = paths.load_config()
        cfg["card_push"] = target
        paths.save_config(cfg)
        print("The daily sync now pushes the card again. To show it on your profile, add this line "
              "to the README.md of %s:" % repo)
        print()
        print("  [![tokstats card](https://raw.githubusercontent.com/%s/HEAD/%s)](https://github.com/muradyan/tokstats)"
              % (repo, args.push_path))
        return 0
    svg = _render_card(args.host, args.theme, args.title)
    if svg is None:
        print("The archive is empty. Run `tokstats collect` first.", file=sys.stderr)
        return 1
    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print("wrote %s" % args.output)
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


def _hook_state() -> str:
    st = hook.state()
    if st == "outdated":
        return "installed, but with an old command (run `tokstats hook install` to update it)"
    return st


def cmd_hook(args) -> int:
    if args.action == "install":
        print(hook.install())
    elif args.action == "uninstall":
        print(hook.uninstall())
    else:
        print(_hook_state())
    return 0


def cmd_status(args) -> int:
    hosts = paths.list_hosts()
    local = paths.local_host_name()
    print("tokstats %s · data in %s · this host: %s" % (__version__, paths.home(), local))
    print("SessionEnd hook on this host: %s" % _hook_state())
    try:
        print("Daily sync: %s" % schedule.status())
    except RuntimeError as exc:
        print("Daily sync: unknown (%s)" % exc)
    if _remotes():
        print("Remote hosts: %s" % ", ".join("%s (ssh %s)" % (r.get("name"), r["ssh"]) for r in _remotes()))
    if not hosts:
        print("The archive is empty. Run `tokstats collect` first.")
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
        prog="tokstats",
        description="Keep and combine your Claude Code stats from all hosts and accounts.",
    )
    p.add_argument("--version", action="version", version="tokstats " + __version__)
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("collect", help="copy the transcripts of this host into the archive")
    c.add_argument("--host-name", help="the name of this host in the reports (saved for later runs)")
    c.add_argument("--quiet", action="store_true", help="print nothing")
    c.add_argument("--background", action="store_true",
                   help="start the copy as a separate process and return at once (for the SessionEnd hook)")
    c.set_defaults(func=cmd_collect)

    pl = sub.add_parser("pull", help="copy the transcripts of remote hosts through SSH")
    pl.add_argument("ssh_hosts", nargs="+", metavar="SSH_HOST", help="an SSH host, for example a name in ~/.ssh/config")
    pl.add_argument("--as", dest="name", help="the name of the host in the reports (one host only)")
    pl.set_defaults(func=cmd_pull)

    sy = sub.add_parser("sync", help="collect this host, pull all remote hosts, and check new PRs on GitHub")
    sy.add_argument("--no-verify", action="store_true", help="do not check PRs on GitHub")
    sy.set_defaults(func=cmd_sync)

    rm = sub.add_parser("remote", help="list or remove the remote hosts that `sync` pulls")
    rm.add_argument("action", choices=["list", "remove"])
    rm.add_argument("ssh_host", nargs="?")
    rm.set_defaults(func=cmd_remote)

    sc = sub.add_parser("schedule", help="run `tokstats sync` every day (launchd on macOS, cron on Linux)")
    sc.add_argument("action", choices=["install", "uninstall", "status"])
    sc.add_argument("--at", default="12:00", help="the time of day, HH:MM (default 12:00)")
    sc.set_defaults(func=cmd_schedule)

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

    cd = sub.add_parser("card", help="write an SVG card for a GitHub profile README or a CV")
    cd.add_argument("--output", "-o", default="tokstats-card.svg", help="the SVG file (default tokstats-card.svg)")
    cd.add_argument("--theme", choices=["auto", "light", "dark"], default="auto",
                    help="auto follows the light or dark setting of the viewer (default)")
    cd.add_argument("--title", help="the title on the card")
    cd.add_argument("--host", action="append", help="only this host (more than one is permitted)")
    cd.add_argument("--push", nargs="?", const="", metavar="OWNER/REPO",
                    help="write the card to a GitHub repository (default: your profile repo LOGIN/LOGIN) "
                         "and let the daily sync update it")
    cd.add_argument("--push-path", default="tokstats-card.svg",
                    help="the file in the repository (default tokstats-card.svg)")
    cd.add_argument("--push-stop", action="store_true", help="stop the push of the card in the daily sync")
    cd.set_defaults(func=cmd_card)

    v = sub.add_parser("verify-prs", help="check the PRs on GitHub with the gh CLI")
    v.add_argument("--host", action="append")
    v.add_argument("--force", action="store_true", help="check all PRs again")
    v.set_defaults(func=cmd_verify_prs)

    h = sub.add_parser("hook", help="run `tokstats collect` after each Claude Code session")
    h.add_argument("action", choices=["install", "uninstall", "status"])
    h.set_defaults(func=cmd_hook)

    lk = sub.add_parser("link", help="link this host to your page on tokstats.dev (uses gh to prove your GitHub account)")
    lk.add_argument("--host-name", help="the name of this host on the server (default: the archive name)")
    lk.add_argument("--server", help=argparse.SUPPRESS)
    lk.set_defaults(func=cmd_link)

    up = sub.add_parser("upload", help="send the changed day rows to tokstats.dev (sync does this)")
    up.add_argument("--dry-run", action="store_true", help="print the rows as JSON and send nothing")
    up.add_argument("--all", action="store_true", help="all days, not only the changed ones")
    up.set_defaults(func=cmd_upload)

    pb = sub.add_parser("publish", help="make your page on tokstats.dev public")
    pb.add_argument("--private", action="store_true", help="make it private again")
    pb.set_defaults(func=cmd_publish)

    ac = sub.add_parser("account", help="show what tokstats.dev has for you")
    ac.set_defaults(func=cmd_account)

    ul = sub.add_parser("unlink", help="remove the link of this host to tokstats.dev")
    ul.add_argument("--delete", action="store_true", help="also delete all your data on the server")
    ul.set_defaults(func=cmd_unlink)

    s = sub.add_parser("status", help="show the archive of each host and the data at risk")
    s.set_defaults(func=cmd_status)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except RuntimeError as exc:
        print("tokstats: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
