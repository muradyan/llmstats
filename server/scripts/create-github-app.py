#!/usr/bin/env python3
"""Make the tokstats.dev GitHub App with the GitHub manifest flow.

1. This script starts a small web server on 127.0.0.1 and opens the browser.
2. The browser sends the App manifest to GitHub. You click "Create GitHub App".
3. GitHub sends the browser back here with a one-time code. The script changes
   the code into the App id and private key, and writes them to
   ~/.config/tokstats-server/github-app.json (mode 600).

The private key never goes to the repository. Put it into the Worker with
`wrangler secret put GITHUB_APP_KEY`.
"""

import html
import http.server
import json
import os
import pathlib
import secrets
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser

OUT = pathlib.Path.home() / ".config" / "tokstats-server" / "github-app.json"
NAME = sys.argv[1] if len(sys.argv) > 1 else "tokstats-dev"
STATE = secrets.token_urlsafe(16)
done = threading.Event()


def manifest(port: int) -> dict:
    return {
        "name": NAME,
        "url": "https://tokstats.dev",
        "description": "Checks the state, author and merge date of the pull requests that tokstats users upload, "
        "so that tokstats.dev can count merged PRs in private repositories. Read-only.",
        "hook_attributes": {"url": "https://tokstats.dev/github/webhook", "active": False},
        "redirect_url": "http://127.0.0.1:%d/callback" % port,
        "setup_url": "https://tokstats.dev/github/installed",
        "setup_on_update": True,
        "public": True,
        "default_permissions": {"pull_requests": "read"},
        "default_events": [],
    }


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body: str, status: int = 200):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        if url.path == "/":
            m = html.escape(json.dumps(manifest(self.server.server_address[1])), quote=True)
            self.send(
                '<form id="f" method="post" action="https://github.com/settings/apps/new?state=%s">'
                '<input type="hidden" name="manifest" value="%s">'
                '<button>Continue to GitHub</button></form>'
                "<script>document.getElementById('f').submit()</script>" % (STATE, m)
            )
            return
        if url.path != "/callback":
            self.send("not found", 404)
            return
        if q.get("state", [""])[0] != STATE or not q.get("code"):
            self.send("The state or the code is not correct.", 400)
            return
        req = urllib.request.Request(
            "https://api.github.com/app-manifests/%s/conversions" % urllib.parse.quote(q["code"][0]),
            method="POST",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "tokstats-setup"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            app = json.loads(resp.read())
        OUT.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(OUT, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(app, f, indent=1)
        install = "https://github.com/apps/%s/installations/new" % app["slug"]
        self.send(
            "<p>The GitHub App <b>%s</b> is ready. You can close this tab.</p>"
            '<p>Install link (after the server update): <a href="%s">%s</a></p>'
            % (html.escape(app["name"]), install, install)
        )
        print(json.dumps({"id": app["id"], "slug": app["slug"], "owner": app["owner"]["login"], "saved": str(OUT)}))
        done.set()


def main():
    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    start = "http://127.0.0.1:%d/" % srv.server_address[1]
    print("Open %s if the browser does not open." % start, flush=True)
    webbrowser.open(start)
    if not done.wait(timeout=int(os.environ.get("WAIT_SECONDS", "1800"))):
        print("No answer from GitHub in time; run the script again.", file=sys.stderr)
        return 1
    srv.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
