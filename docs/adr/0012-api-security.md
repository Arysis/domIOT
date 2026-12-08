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
