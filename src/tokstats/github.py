"""Check PRs on GitHub with the GitHub CLI (``gh``).

A PR counts as "merged, verified" only when GitHub says that it is merged
and that its author is the signed-in ``gh`` user.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import paths

PR_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)/?$")
BATCH = 40
RECHECK_OPEN_AFTER = 24 * 3600


def _gh(args: List[str], stdin: Optional[str] = None) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(["gh"] + args, input=stdin, capture_output=True, text=True, timeout=120)
    except FileNotFoundError:
        raise RuntimeError("the GitHub CLI (gh) is not installed; see https://cli.github.com")
    return proc.returncode, proc.stdout, proc.stderr


def viewer_login() -> str:
    code, out, err = _gh(["api", "user", "--jq", ".login"])
    if code != 0 or not out.strip():
        raise RuntimeError("gh is not signed in: %s" % err.strip())
    return out.strip()


def parse_url(url: str) -> Optional[Tuple[str, str, int]]:
    m = PR_URL.match(url.strip())
    if not m:
        return None
    return m.group(1), m.group(2), int(m.group(3))


def _query(batch: List[Tuple[str, Tuple[str, str, int]]]) -> str:
    parts = []
    for i, (_url, (owner, repo, number)) in enumerate(batch):
        parts.append(
            'p%d: repository(owner: "%s", name: "%s") { pullRequest(number: %d) '
            "{ state merged mergedAt author { login } } }" % (i, owner, repo, number)
        )
    return "query { %s }" % " ".join(parts)


def verify(urls: Iterable[str], force: bool = False) -> Dict[str, Any]:
    """Check the PRs on GitHub and store the result in ``~/.tokstats/prs.json``."""
    store_path = paths.home() / "prs.json"
    store = paths.read_json(store_path, {})
    login = viewer_login()
    if (store.get("viewer") or "").lower() != login.lower():
        store = {"viewer": login, "prs": {}}
    prs: Dict[str, Any] = store.setdefault("prs", {})

    now = time.time()
    todo = []
    for url in sorted(set(urls)):
        parsed = parse_url(url)
        if parsed is None:
            continue
        old = prs.get(url)
        if not force and old:
            if old.get("state") in ("MERGED", "CLOSED"):
                continue
            if old.get("state") == "UNKNOWN" and now - old.get("checked_at", 0) < 7 * 24 * 3600:
                continue
            if now - old.get("checked_at", 0) < RECHECK_OPEN_AFTER:
                continue
        todo.append((url, parsed))

    checked = 0
    for i in range(0, len(todo), BATCH):
        batch = todo[i : i + BATCH]
        code, out, err = _gh(["api", "graphql", "-f", "query=" + _query(batch)])
        try:
            data = (json.loads(out) if out.strip() else {}).get("data") or {}
        except ValueError:
            data = {}
        if code != 0 and not data:
            raise RuntimeError("gh api graphql failed: %s" % err.strip())
        for j, (url, _p) in enumerate(batch):
            repo = data.get("p%d" % j) or {}
            pr = repo.get("pullRequest") if isinstance(repo, dict) else None
            if pr:
                prs[url] = {
                    "state": pr.get("state"),
                    "merged": bool(pr.get("merged")),
                    "merged_at": pr.get("mergedAt"),
                    "author": ((pr.get("author") or {}).get("login")),
                    "checked_at": now,
                }
            else:
                prs[url] = {"state": "UNKNOWN", "merged": False, "author": None, "checked_at": now}
            checked += 1
        paths.write_json(store_path, store)
    paths.write_json(store_path, store)

    mine = [u for u in urls if (prs.get(u) or {}).get("author", "") and prs[u]["author"].lower() == login.lower()]
    return {
        "viewer": login,
        "checked_now": checked,
        "known": sum(1 for u in set(urls) if u in prs),
        "merged_by_viewer": sum(1 for u in set(mine) if prs[u].get("merged")),
        "unknown": sum(1 for u in set(urls) if (prs.get(u) or {}).get("state") == "UNKNOWN"),
    }


def push_file(repo: str, path: str, content: str, message: str) -> bool:
    """Write one file to a GitHub repository through the API (no clone).

    Return False when the file in the repository already has this content.
    """
    import base64

    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
        raise RuntimeError("the repository must be OWNER/NAME, not %r" % repo)
    if not re.match(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$", path) or ".." in path.split("/"):
        raise RuntimeError("the path in the repository is not valid: %r" % path)
    url = "repos/%s/contents/%s" % (repo, path)
    code, out, err = _gh(["api", url])
    sha = None
    if code == 0:
        try:
            cur = json.loads(out)
        except ValueError:
            cur = {}
        sha = cur.get("sha")
        old = base64.b64decode((cur.get("content") or "").encode()).decode("utf-8", "replace")
        if old == content:
            return False
    elif "Not Found" not in err and "404" not in err:
        raise RuntimeError("could not read %s/%s: %s" % (repo, path, err.strip()))
    args = ["api", "-X", "PUT", url, "-f", "message=" + message,
            "-f", "content=" + base64.b64encode(content.encode("utf-8")).decode()]
    if sha:
        args += ["-f", "sha=" + sha]
    code, out, err = _gh(args)
    if code != 0:
        raise RuntimeError("could not write %s/%s: %s" % (repo, path, err.strip()))
    return True


def create_secret_gist(filename: str, content: str, description: str) -> str:
    """Make a secret gist as the signed-in gh user; return its id."""
    body = json.dumps({"description": description, "public": False, "files": {filename: {"content": content}}})
    code, out, err = _gh(["api", "-X", "POST", "gists", "--input", "-"], stdin=body)
    if code != 0:
        if "gist" in err.lower() and ("scope" in err.lower() or "403" in err or "404" in err):
            raise RuntimeError("gh cannot make a gist; run `gh auth refresh -s gist` and try again")
        raise RuntimeError("could not make the link gist: %s" % err.strip())
    return json.loads(out)["id"]


def delete_gist(gist_id: str) -> None:
    _gh(["api", "-X", "DELETE", "gists/%s" % gist_id])
