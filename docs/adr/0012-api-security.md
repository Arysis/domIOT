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

## Consequences

A few lines of code when the API is written, tested from the start: a connection without
the token, with a foreign `Origin` or a foreign `Host` is refused.
