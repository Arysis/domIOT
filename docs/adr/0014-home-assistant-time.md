# 0014. Home Assistant on the simulated clock

- Status: Accepted
- Date: 2026-12-07

## Context

Home Assistant runs on the PC's clock. When the mailbox lives 7 days in 5 minutes, HA
would receive 28 battery reports in 5 minutes: automations with a delay (`for:`, "no
news for 12 h"), time windows ("notify only between 08:00 and 22:00") and the history
would all be wrong. The code review asked for a spike before writing the bridge, with
two options: (A) HA in its own process under libfaketime, its time driven by the
orchestrator; (B) HA's core run as a Python library with the frozen clock of its own
tests.

## Spike

[`tools/spikes/ha-time`](../../tools/spikes/ha-time/). A real, unchanged Home Assistant
2026.2.3 (pip, Python 3.13) started with `LD_PRELOAD` of libfaketime 0.9.10 and
`FAKETIME_TIMESTAMP_FILE`: every clock of the process, wall clock and monotonic, in
every thread, follows a file that the orchestrator writes.

- HA starts in 6 s on a simulated date (2027-01-11), without errors once its Python
  requirements are installed.
- After a 12 h jump, a `for: "12:00:00"` automation fires. A time condition between
  08:00 and 22:00 (Europe/Paris) blocks at 23:30 and passes at 10:15, simulated. The
  history and `last_triggered` carry simulated times.
- A blind jump makes HA's timers late: they only run when something wakes HA's event
  loop (any websocket message does), and then at the time jumped to, 15 s after their
  due time in the test.
- Moving the clock to HA's next timer, never past it, fixes that. A 30-line custom
  component, `domiot_clock`, reports the earliest timer of HA's event loop on the
  websocket API. The `for: 12 h` automation then fired 1.1 ms after its due time, and 12
  simulated hours took 11,258 steps and 6.5 s (HA has timers every 1 to 9 s:
  recorder, sun, and so on).

## Decision

Option A.

- Home Assistant runs unchanged in its own process under libfaketime. The orchestrator
  writes the simulated time and never moves it past HA's next timer (`domiot_clock`)
  nor past QEMU's next event (time gate, [ADR 0007](0007-time.md)). After each move it
  waits until HA has nothing left to run.
- While the chip is awake and talking to HA (open runs), the clock ticks at real speed
  for every process.
- In Docker ([ADR 0008](0008-real-services.md)): an image built from the official HA
  image plus libfaketime compiled for its C library (musl), with `domiot_clock` mounted
  in `custom_components` and the time file in a shared volume. On Linux, a pinned pip
  install in a virtual environment is the quick path for development and CI.
- Option B is not pursued: it relies on HA's test helpers, ties domIOT to HA's
  internals and to a single Python process, and is not how people run HA.

## Consequences

- HA's Python requirements must be installed beforehand: HA installs missing packages
  at start-up, and that failed from inside the faked process in the spike. Integrations
  that reach cloud services over TLS may fail when the simulated date is far from the
  real one (certificate validity); domIOT's scenarios only need local services.
- `domiot_clock` reads asyncio's private list of timers. It is tested on each HA and
  Python release; the fallback is fixed 1 s steps (coarser, still in order).
- Cost: about 22,500 steps per simulated day while HA idles, so a week takes about 90 s
  of HA stepping with the spike's numbers. That fits in the 5-minute budget, but it is
  the first thing to measure in the phase 1 vertical slice.
- macOS needs `DYLD_INSERT_LIBRARIES` instead of `LD_PRELOAD`; on Windows HA runs in
  Docker anyway.
