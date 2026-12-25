"""The control API of a run (M4, ADR 0012)."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from domiot import api, runcompare, services, wsock
from domiot.cli import main
from domiot.run import Options, PinAction, _Player, run
from domiot.scenario import DAY, MIN, MS, H, S
from domiot.timeline import Action, Clock

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "boite-aux-lettres"
FAKE_QEMU = ROOT / "tests" / "fake_qemu.py"


@pytest.fixture(autouse=True)
def _no_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(services, "docker", lambda: None)


# --- The WebSocket and its guards ------------------------------------------------------


def _echo_server(tmp_path: Path) -> tuple[api.Server, threading.Thread]:
    import queue

    inbox: queue.Queue = queue.Queue()
    server = api.Server(inbox, [tmp_path / "api.json"])

    def echo() -> None:
        while True:
            kind, value = inbox.get()
            if kind == "quit":
                return
            if kind == "api":
                conn, message = value
                server.reply(conn, message.get("id"), echo=message)

    thread = threading.Thread(target=echo, daemon=True)
    thread.start()
    return server, thread


def test_a_client_with_the_token_talks_to_the_run(tmp_path: Path) -> None:
    server, _ = _echo_server(tmp_path)
    try:
        info = json.loads((tmp_path / "api.json").read_text())
        assert info["url"] == f"ws://127.0.0.1:{server.port}/api"
        if os.name == "posix":
            assert (tmp_path / "api.json").stat().st_mode & 0o777 == 0o600
        client = api.Client(info["url"], info["token"])
        big = "x" * 70_000  # a 64-bit length
        reply = client.call("state", note=big)
        assert reply["echo"]["note"] == big
        server.broadcast({"msg": "paused", "t_ns": 5})
        assert client.next() == {"msg": "paused", "t_ns": 5}
        # The token in the URL works too (for the web UI, like Jupyter)
        other = wsock.connect(f"{info['url']}?token={info['token']}")
        other.send("not json")
        assert json.loads(other.receive())["error"].startswith("bad JSON")
        other.close()
        client.close()
    finally:
        server.close()
    assert not (tmp_path / "api.json").exists()


@pytest.mark.parametrize(
    ("url_end", "headers", "why"),
    [
        ("", {}, "a valid token is needed"),
        ("?token=wrong", {}, "a valid token is needed"),
        ("?token={token}", {"Origin": "http://evil.example"}, "other origins"),
        ("?token={token}", {"Origin": "null"}, "other origins"),
    ],
)
def test_the_api_refuses_strangers(tmp_path: Path, url_end: str, headers: dict, why: str) -> None:
    server, _ = _echo_server(tmp_path)
    try:
        url = f"ws://127.0.0.1:{server.port}/api" + url_end.format(token=server.token)
        with pytest.raises(wsock.HandshakeError, match=why):
            wsock.connect(url, headers)
    finally:
        server.close()


def test_the_api_refuses_another_host_header_and_path(tmp_path: Path) -> None:
    """DNS rebinding: a page of evil.example that resolves to 127.0.0.1."""
    import socket

    server, _ = _echo_server(tmp_path)
    try:
        for path, host, why in (
            ("/api", "evil.example", b"Host header"),
            ("/other", f"127.0.0.1:{server.port}", b"the API is at /api"),
        ):
            with socket.create_connection(("127.0.0.1", server.port)) as sock:
                sock.sendall(
                    f"GET {path}?token={server.token} HTTP/1.1\r\nHost: {host}\r\n"
                    "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                    "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                    "Sec-WebSocket-Version: 13\r\n\r\n".encode()
                )
                answer = sock.recv(4096)
            assert answer.startswith(b"HTTP/1.1 403"), answer
            assert why in answer
        # Its own origin is welcome: the web UI of M5
        conn = wsock.connect(
            f"ws://127.0.0.1:{server.port}/api?token={server.token}",
            {"Origin": f"http://localhost:{server.port}"},
        )
        conn.close()
    finally:
        server.close()


def test_times_of_the_api() -> None:
    clock = Clock.of({"start": "2027-01-11T00:00:00+01:00", "timezone": "Europe/Paris"})
    assert api.parse_time(5, clock, 0) == 5
    assert api.parse_time("day 2 10:12", clock, 0) == DAY + 10 * H + 12 * MIN
    assert api.parse_time("day 1 00:00:03.5", clock, 0) == 3 * S + 500_000_000
    assert api.parse_time("+10min", clock, 7) == 7 + 10 * MIN
    for bad in ("tomorrow", True, "+soon", 1.5):
        with pytest.raises(api.ApiError):
            api.parse_time(bad, clock, 0)


# --- A run driven by a client ------------------------------------------------------------


def _example(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "boite"
    shutil.copytree(EXAMPLE, project, ignore=shutil.ignore_patterns("firmware", ".domiot"))
    (project / "firmware").mkdir()
    flash = tmp_path / "flash.bin"
    flash.write_bytes(b"\xff" * 4 * 1024 * 1024)
    return project, flash


class _Run:
    """domiot run on a thread, with the API."""

    def __init__(self, project: Path, flash: Path, out: Path, **opts: Any):
        self.out = io.StringIO()
        self.code: int | None = None
        options = Options(
            project=project, days=2, qemu=str(FAKE_QEMU), flash=flash, out=out, seed=1, **opts
        )
        self.thread = threading.Thread(target=self._run, args=(options,), daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 30
        while not (out / api.FILE).exists():
            assert time.monotonic() < deadline, self.out.getvalue()
            assert self.thread.is_alive(), self.out.getvalue()
            time.sleep(0.05)
        self.client = api.Client.from_file(out / api.FILE)

    def _run(self, options: Options) -> None:
        self.code = run(options, out=self.out)

    def join(self) -> int:
        self.thread.join(60)
        assert not self.thread.is_alive()
        assert self.code is not None
        return self.code


def test_a_scripted_client_gets_the_same_log_as_the_command_line(tmp_path: Path) -> None:
    """The criterion of M4, on the stand-in emulator (the CI does it on the firmware)."""
    project, flash = _example(tmp_path)
    assert run(
        Options(project=project, days=2, qemu=str(FAKE_QEMU), flash=flash,
                out=tmp_path / "cli", seed=1),
        out=io.StringIO(),
    ) == 0  # fmt: skip
    the_run = _Run(project, flash, tmp_path / "api", api=True, paused=True, actions="api")
    client = the_run.client
    hello = client.wait("hello")
    assert hello["msg"] == "hello" and hello["paused"] and hello["t_ns"] == 0
    todo = hello["next_actions"]
    assert [a["action"] for a in todo[:2]] == ["reed_trappe.open", "reed_trappe.close"]
    assert todo[0]["time"] == "day 1 10:12:00.000" and len(todo) == 8
    assert (project / ".domiot" / api.FILE).exists()
    for action in todo:
        client.call("run_until", t=action["t_ns"])
        assert client.wait("paused")["t_ns"] == action["t_ns"]
        client.call("trigger", action=action["action"])
    state = client.call("state")["state"]
    assert state["played"] == 8 and state["battery"]["soc_pct"] > 99
    client.call("resume")
    assert client.wait("end")["code"] == 0
    assert the_run.join() == 0
    same = runcompare.compare(runcompare.load(tmp_path / "cli"), runcompare.load(tmp_path / "api"))
    assert same.same, same
    assert not (project / ".domiot" / api.FILE).exists()


def test_pause_speed_and_stop(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    the_run = _Run(project, flash, tmp_path / "api", api=True, paused=True)
    client = the_run.client
    client.wait("hello")
    with pytest.raises(api.ApiError, match="not an action of a part on a pin"):
        client.call("trigger", action="weather.sunny")
    with pytest.raises(api.ApiError, match="after the end"):
        client.call("run_until", t="day 3 00:00:01")
    with pytest.raises(api.ApiError, match="unknown command"):
        client.call("fly")
    with pytest.raises(api.ApiError, match="value is a number"):
        client.call("set", quantity="temperature", value="warm")
    client.call("set", quantity="temperature", value=31.5)
    assert client.call("state")["state"]["world"]["temperature"] == {"value": 31.5, "set": True}
    client.call("set", quantity="temperature", value=None)
    assert client.call("state")["state"]["world"]["temperature"]["set"] is False
    # An hour per real second: about 2 s to day 1 02:00
    for x in (float("inf"), float("nan"), 0, "fast"):
        with pytest.raises(api.ApiError, match="above 0"):
            client.call("speed", x=x)
    assert client.call("speed", x=1e300)["speed"] == 1e6
    client.call("speed", x=3600)
    client.call("run_until", t="day 1 02:00")
    started = time.monotonic()
    assert client.wait("paused")["time"] == "day 1 02:00:00.000"
    assert 1.0 < time.monotonic() - started < 6
    # A part pressed at a pause plays at once; then at full speed to the next mail
    client.call("trigger", action="reed_porte.open")
    client.call("speed", x=None)
    client.call("run_until", t="day 1 10:12:01")
    assert client.wait("paused")["time"] == "day 1 10:12:01.000"
    state = client.call("state")["state"]
    assert state["played"] == 2  # the door, and the mail at 10:12 from the scenario
    assert state["next_actions"][0]["action"] == "reed_trappe.close"
    client.call("stop")
    assert client.wait("end")["code"] == 130
    assert the_run.join() == 130
    assert "Stopped by the API at day 1 10:12:01.000" in the_run.out.getvalue()
    events = [json.loads(x) for x in (tmp_path / "api" / "events.jsonl").read_text().splitlines()]
    played = [(e["time"], e["action"]) for e in events if e["kind"] == "scenario"]
    assert played == [
        ("day 1 02:00:00.000", "reed_porte.open"),
        ("day 1 10:12:00.000", "reed_trappe.open"),
    ]


def test_domiot_ctl(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project, flash = _example(tmp_path)
    the_run = _Run(project, flash, tmp_path / "api", api=True, paused=True)
    the_run.client.close()
    assert main(["ctl", "state", "--project", str(project)]) == 0
    state = json.loads(capsys.readouterr().out)
    assert state["paused"] is True and state["scenario"] == "semaine"
    assert (
        main(["ctl", "run-until", "day", "1", "06:00", "--wait", "--run", str(tmp_path / "api")])
        == 0
    )
    assert capsys.readouterr().out == "paused at day 1 06:00:00.000\n"
    assert main(["ctl", "trigger", "nothing.here", "--project", str(project)]) == 1
    assert "Refused" in capsys.readouterr().err
    assert main(["ctl", "stop", "--project", str(project)]) == 0
    assert the_run.join() == 130
    assert main(["ctl", "state", "--project", str(project)]) == 1
    assert "domiot run --api" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="the same code, one system is enough")
def test_a_run_without_the_api_writes_no_token(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    out = io.StringIO()
    assert run(Options(project=project, days=1, qemu=str(FAKE_QEMU), flash=flash,
                       out=tmp_path / "log"), out=out) == 0  # fmt: skip
    assert "  api " not in out.getvalue()
    assert not (tmp_path / "log" / api.FILE).exists()


# --- The web UI (M5) ------------------------------------------------------------------------


def _get(port: int, path: str, host: str | None = None) -> tuple[str, dict[str, str], bytes]:
    import socket

    with socket.create_connection(("127.0.0.1", port)) as sock:
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: {host or f'127.0.0.1:{port}'}\r\n\r\n".encode())
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = {k.lower(): v.strip() for k, _, v in (x.partition(":") for x in lines[1:])}
    return lines[0], headers, body


def test_the_run_serves_its_web_ui(tmp_path: Path) -> None:
    import queue

    server = api.Server(queue.Queue(), [tmp_path / "api.json"], ui=True)
    try:
        info = json.loads((tmp_path / "api.json").read_text())
        assert info["ui"] == f"http://127.0.0.1:{server.port}/#token={server.token}"
        status, headers, body = _get(server.port, "/")
        assert status == "HTTP/1.1 200 OK" and b'<script src="/app.js"' in body
        csp = headers["content-security-policy"]
        assert "default-src 'self'" in csp and f"ws://127.0.0.1:{server.port}" in csp
        assert headers["x-content-type-options"] == "nosniff"
        for path, kind in (("/app.js", "text/javascript"), ("/style.css", "text/css")):
            status, headers, body = _get(server.port, path)
            assert status.endswith("200 OK") and headers["content-type"].startswith(kind)
            assert server.token.encode() not in body
        assert _get(server.port, "/api.json")[0].endswith("404 Not Found")
        assert _get(server.port, "/../api.json")[0].endswith("404 Not Found")
        assert _get(server.port, "/", host="evil.example")[0].endswith("403 Forbidden")
    finally:
        server.close()
    plain = api.Server(queue.Queue(), [tmp_path / "plain.json"])  # no UI: WebSocket only
    try:
        assert _get(plain.port, "/")[0].endswith("426 Upgrade Required")
        assert "ui" not in json.loads((tmp_path / "plain.json").read_text())
    finally:
        plain.close()


def test_the_ui_gets_the_parts_and_the_battery_curve(tmp_path: Path) -> None:
    project, flash = _example(tmp_path)
    the_run = _Run(project, flash, tmp_path / "api", ui=True, browser=False, api=True, paused=True)
    client = the_run.client
    hello = client.wait("hello")
    assert [(p["id"], p["pin"], p["actions"], p["state"]) for p in hello["parts"]] == [
        ("reed_trappe", 5, ["open", "close"], "close"),
        ("reed_porte", 3, ["open", "close"], "close"),
    ]
    assert hello["battery"]["soc_pct"] == 100.0
    client.call("trigger", action="reed_trappe.open")
    flap = client.call("state")["state"]["parts"][0]
    assert (flap["state"], flap["level"]) == ("open", 1)
    client.call("trigger", action="reed_trappe.close")
    client.call("resume")
    curve: list[list[float]] = []
    while (message := client.next())["msg"] != "end":
        if message["msg"] == "battery":
            assert message["from"] == len(curve)
            curve += message["samples"]
        if message["msg"] == "paused" and message["at_end"]:  # the UI's pause at the end
            client.conn.send(json.dumps({"id": 99, "cmd": "finish"}))
    assert the_run.join() == 0
    assert len(curve) == 2 * 24 + 1 and curve[-1][0] == 2 * DAY
    assert "  ui        http://127.0.0.1:" in the_run.out.getvalue()


def test_a_quick_click_holds_the_button_long_enough_to_be_seen(tmp_path: Path) -> None:
    """arysis, 2026-12-25: the studio's click pressed and released between two stops of the
    machine, and the program saw nothing."""
    project, flash = _example(tmp_path)
    described = project / "domiot.yaml"
    button = "parts:\n  - id: bouton\n    type: push_button\n    pin: GPIO6\n    pull: up\n"
    text = described.read_text(encoding="utf-8")
    described.write_text(text.replace("parts:\n", button, 1), encoding="utf-8")
    the_run = _Run(project, flash, tmp_path / "api", api=True, paused=True)
    client = the_run.client
    client.wait("hello")
    for action in ("press", "release", "press", "release"):
        client.call("trigger", action=f"bouton.{action}")
    client.call("resume")
    assert client.wait("end")["code"] == 0
    assert the_run.join() == 0
    log = (tmp_path / "api" / "events.jsonl").read_text(encoding="utf-8")
    events = [json.loads(line) for line in log.splitlines()]
    played = [
        (e["t_ns"] // 1_000_000, e["action"])
        for e in events
        if str(e.get("action", "")).startswith("bouton.")
    ]
    assert played == [
        (0, "bouton.press"), (100, "bouton.release"),
        (200, "bouton.press"), (300, "bouton.release"),
    ]  # fmt: skip


def test_two_clicks_a_few_milliseconds_apart_are_two_clicks() -> None:
    """The CI, 2026-12-25: the second press came right after the release, between two looks of
    a program that looks every 20 ms, and it saw one long press."""
    played: list[tuple[int, str]] = []
    player = SimpleNamespace(
        injected=[], busy={}, pending=[],
        play_pin=lambda now, p: played.append((now // MS, p.action.action)),
    )  # fmt: skip
    for at, action in [(1000, "press"), (1010, "release"), (1500, "press"), (2000, "release"),
                       (2010, "press"), (2015, "release"), (3000, "press")]:  # fmt: skip
        player.injected.append(PinAction(Action(0, 0, "bouton", action, -1), 6, True))
        _Player.play_injected(player, at * MS)  # type: ignore[arg-type]
    played += [(p.action.t_ns // MS, p.action.action) for p in player.pending]
    assert sorted(played) == [
        (1000, "press"), (1100, "release"), (1500, "press"), (2000, "release"),
        (2100, "press"), (2200, "release"), (3000, "press"),
    ]  # fmt: skip


def test_the_ui_goes_on_after_the_end_of_the_scenario(tmp_path: Path) -> None:
    """arysis, 2026-12-10: past the scenario's last day, the page could not go on."""
    project, flash = _example(tmp_path)
    the_run = _Run(project, flash, tmp_path / "api", ui=True, browser=False, api=True, paused=True)
    client = the_run.client
    client.wait("hello")
    client.call("resume")
    end = client.wait("paused")
    assert end["at_end"] and end["t_ns"] == 2 * DAY
    assert client.call("state")["state"]["at_end"] is True
    with pytest.raises(api.ApiError, match="days is a number"):
        client.call("extend", days=0)
    assert client.call("extend", days=1.5)["time"] == "day 4 12:00:00.000"
    again = client.wait("paused")
    assert again["at_end"] and again["t_ns"] == 3 * DAY + 12 * H
    client.call("finish")
    assert client.wait("end")["code"] == 0
    assert the_run.join() == 0
    events = [json.loads(x) for x in (tmp_path / "api" / "events.jsonl").read_text().splitlines()]
    played = [e["time"] for e in events if e.get("action") == "reed_trappe.open"]
    assert played == [f"day {d} 10:12:00.000" for d in (1, 2, 3, 4)]
    assert events[-1]["kind"] == "end" and events[-1]["t_ns"] == 3 * DAY + 12 * H
    assert "Done: 3.5 day(s) simulated" in the_run.out.getvalue()
