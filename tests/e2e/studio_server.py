#!/usr/bin/env python3
"""The studio on a server (deploy/): through its proxy's Host and Origin, the page
needs the password, then creates a project that domiot check's rules accept.

    python3 tests/e2e/studio_server.py --port 8765 --host studio.test --password PASSWORD
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

from domiot import wsock


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", required=True, help="the public host name")
    parser.add_argument("--password", required=True)
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}/"
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never a proxy
    for _ in range(60):  # the container starts
        try:
            request = urllib.request.Request(base, headers={"Host": args.host})
            with direct.open(request, timeout=5) as page:
                assert page.status == 200 and b"domIOT" in page.read()
                csp = page.headers["Content-Security-Policy"]
                assert f"wss://{args.host}" in csp, csp
            break
        except (urllib.error.URLError, ConnectionError):
            time.sleep(1)
    else:
        print("the studio does not answer")
        return 1
    try:
        direct.open(urllib.request.Request(base, headers={"Host": "evil.example"}), timeout=5)
        print("another Host was served")
        return 1
    except urllib.error.HTTPError as exc:
        assert exc.code == 403, exc.code
    headers = {"Host": args.host, "Origin": f"https://{args.host}"}
    conn = wsock.connect(f"ws://127.0.0.1:{args.port}/editor", headers=headers)

    def ask(**message: object) -> dict:
        conn.send(json.dumps({"id": 1, **message}))
        return json.loads(conn.receive())

    assert ask(cmd="hello")["error"] == "log in first"
    assert ask(cmd="login", password="not-the-password")["error"] == "wrong password"
    assert "session" in ask(cmd="login", password=args.password)
    opened = ask(cmd="new_project", name="essai-serveur", chip="c3")
    assert opened["ok"], opened
    issues = ask(cmd="check", project=opened["project"], header=opened["header"])["issues"]
    assert not [i for i in issues if i["severity"] == "error"], issues
    print("The studio on a server asks for its password and creates a project.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
