# 0012. Security of the local control API

- Status: Accepted
- Date: 2026-12-07

## Context

The web UI and the command line drive the simulator through one local WebSocket API
([ADR 0003](0003-mvp.md)). Browsers do not apply the same-origin policy to WebSockets:
any web page open in the browser could connect to `ws://localhost` and drive a
simulator that runs firmware, talks to Home Assistant and writes files.

## Decision

- Listen on 127.0.0.1 and ::1 only. Another address needs an explicit option and prints
  a warning.
- A random token (`secrets.token_urlsafe(32)`) is created at each start. The UI receives
  it in the URL it is opened with, like Jupyter; the command line reads it from a file
  only the user can read (mode 0600). A connection without the token is refused. The
  token never appears in logs.
- The `Origin` header must be the UI's own origin, or absent (command line). The `Host`
  header must be `127.0.0.1:<port>` or `localhost:<port>`, against DNS rebinding.
- The API has no command that runs a program or reads a file outside the project folder.

### The emulator's control port (phase 1 review, finding 21)

QMP, which drives QEMU, has no password. QEMU used to listen on a port domiot chose,
then freed just before starting QEMU: any program of the PC could take the port in
between, or drive QEMU during the run. Since 2026-12-08 it goes the other way, as the
bridge will ([ADR 0011](0011-bridge.md)): domiot listens on 127.0.0.1, on a port the
system picks and holds from the start, and QEMU connects to it
(`-qmp tcp:127.0.0.1:PORT,nodelay=on`). domiot takes one connection, checks QEMU's QMP
greeting and closes the port: QEMU listens on nothing. A program that connected first
would get no machine to drive: QEMU could not connect and would stop, and so would
the run.

## Consequences

A few lines of code when the API is written, tested from the start: a connection without
the token, with a foreign `Origin` or a foreign `Host` is refused.

## As built (M4, 2026-12-10)

- `domiot run --api` opens the API: a WebSocket at `ws://127.0.0.1:PORT/api`, on a port
  the system picks, served by `src/domiot/wsock.py` (the standard library: domIOT adds
  no dependency for it). It listens on 127.0.0.1 only; ::1 and other addresses are not
  offered yet.
- The token (`secrets.token_urlsafe(32)`) is written with the URL to `api.json` in the
  run's folder and in the project's `.domiot/`, created with mode 0600, and removed at
  the end of the run. A client gives it as `Authorization: Bearer` (the command line)
  or `?token=` (the web UI of M5). It is compared in constant time and never printed:
  the header names the file.
- The `Host` header must be `127.0.0.1:PORT` or `localhost:PORT`; an `Origin` header,
  when there is one, must be `http://127.0.0.1:PORT` or `http://localhost:PORT` (the
  UI will be served from the same port). A refused connection gets an HTTP 403 with
  the reason. `tests/test_api.py` tries each case.
- The commands only move the run: `state`, `pause`, `resume`, `run_until`, `speed`,
  `trigger` (an action of a part on a pin), `set` (a quantity of the world, like the
  temperature) and `stop`. None reads a file or starts a
  program.

### The web UI (M5, 2026-12-10)

With `domiot run --ui` the API's port also answers plain HTTP for the UI's three static
files (`/`, `/app.js`, `/style.css`), with the same `Host` check, a strict
Content-Security-Policy (scripts and styles of the page only, WebSocket to the API's
port only, no frames) and `no-store`. The files hold no data. The browser opens
`http://127.0.0.1:PORT/#token=...`: the token is in the fragment, which the browser
never sends to a server; the page keeps it in the tab's sessionStorage, takes it out of
the address bar and gives it to the WebSocket as `?token=`. The console only shows the
address without the token; `domiot ctl ui` prints the whole link, read from `api.json`.
