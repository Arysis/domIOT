# 0011. Bridge between QEMU and the orchestrator

- Status: Accepted; version 1 built in M3a (see "As built")
- Date: 2026-12-07

## Context

Everything in phase 1 goes through this link: time, pins, sensors on buses, energy and
the UI. lcgamboa's fork already calls back into PICSimLab when the firmware touches a
pin, I2C, SPI, UART or RMT, but PICSimLab loads QEMU as a library in its own process,
which [ADR 0009](0009-licensing.md) forbids for domIOT (Apache-2.0 orchestrator,
GPL-2.0 emulator).

## Decision

- **Transport.** One TCP connection on 127.0.0.1, opened by QEMU to the orchestrator at
  start (asyncio has no Unix sockets on Windows). Version 1 sends one JSON object per
  line, easy to read in a log; a binary encoding can be negotiated later if profiling
  asks for it.
- **Handshake.** Each side starts with
  `{"hello": "domiot-bridge", "version": 1, "chip": "esp32c3", "features": [...]}`.
  A different major version stops the run with a clear message.
- **Timestamps.** Every message carries `t`, the virtual time in nanoseconds at which it
  happened.
- **Time slices.** QEMU runs only up to the time the orchestrator granted (`run_until`),
  then reports where it stopped. This is the time gate of [ADR 0007](0007-time.md).
- **Sleep as a question.** QEMU sends `sleep {kind, wake_at, gpio_high, gpio_low}` and
  waits; the orchestrator answers `wake {at, cause, pins}` after integrating the energy
  of the interval. This is the pause on sleep of ADR 0007.
- **Pins.** QEMU reports levels the firmware drives (`pin {gpio, level}`); the
  orchestrator sets inputs (`pin_in {gpio, level}`) and analog values
  (`adc_in {channel, mv}`).
- **I2C and SPI are synchronous.** A bus transaction blocks the virtual CPU until the
  part answers (`i2c {bus, addr, write, read_len}` then `i2c_reply {ack, read}`); the
  virtual clock does not move meanwhile.
- **UART.** Serial bytes with their virtual time, so that every log line has one.
- **Power states.** QEMU reports every change of CPU state and frequency and of radio
  state (`power {cpu, mhz, radio, tx_dbm}`). The energy model turns them into current
  with the `power:` section of the board file plus the parts. Reports say which board
  is simulated: in deep sleep a development board (regulator, power LED, USB bridge)
  draws far more than the bare chip (about 5 µA), so its battery life is not that of a
  bare module.
- **Network.** Open runs keep QEMU's user network (slirp) to the real services. Closed
  runs send Wi-Fi frames through the orchestrator, which answers in virtual time.
- **Reuse lcgamboa's callbacks.** Our QEMU code relays them on the socket instead of
  calling into PICSimLab, and takes QEMU's global lock first (the review found a GPIO
  callback reachable without it). No QEMU library is ever loaded in the orchestrator.

## Consequences

- One owner of time and one log of everything that happened, with virtual timestamps.
- The QMP properties of phase 0 (time gate, sleep state, pins) stay for debugging and
  tests.
- Order of implementation in phase 1: handshake, time, sleep, pins and UART first; then
  ADC, I2C, SPI and power states.

## As built (M3a, version 1)

DomIOT-qemu's `domiot-bridge` object (`hw/misc/domiot_bridge.c`, fork PR 10), used by
`domiot run` (the default link since v9.2.2-domiot.3; `--link qmp` keeps QMP). QEMU is started with
`-chardev socket,id=domiot,host=127.0.0.1,port=P,nodelay=on -object domiot-bridge,id=bridge,chardev=domiot`
and connects to the port domiot holds, as for QMP ([ADR 0012](0012-api-security.md)).
Every message is one JSON object on one line with a `msg` field; `t` is the virtual
clock in nanoseconds.

| From | `msg` | Fields | Meaning |
|---|---|---|---|
| QEMU | `hello` | `bridge` ("domiot"), `version` (1), `machine`, `features` | First message; domiot checks the version and the features it needs |
| domiot | `hello` | `version` | domiot's answer |
| domiot | `setup` | `fast_idle` | Serial lines go to the bridge; idle time at once or in real time |
| domiot | `run_until` | `t` (optional) | Arm the time gate at `t` (left out: keep it), then resume |
| domiot | `pin_in` | `gpio`, `level` | Drive an input pin |
| domiot | `adc_in` | `channel` (0–4), `raw` (0–4095) | An ADC1 channel's reading |
| domiot | `query` | `id`, `what` (`clock`, `net_time`, `fired`) | Answered by `reply {id, value}` or `reply {id, error}`, also while the machine runs |
| domiot | `quit` | | End QEMU; closing the socket does too |
| QEMU | `serial` | `t`, `uart`, `line`, `eol` | A line the firmware wrote (`eol` false: unfinished at a pause) |
| QEMU | `wake` | `t`, `cause` (`timer`, `gpio`), `pins`, `deep` | The RTC woke the chip |
| QEMU | `pin` | `t`, `gpio`, `level` | An output pin changed |
| QEMU | `power` | `t`, `cpu` (`run`, `sleep`), `radio` (`on`, `off`) | A power state changed |
| QEMU | `stop` | `t`, `gate`, `sleep`, `wake_at`, `gpio_high`, `gpio_low` | The machine paused, at a time gate (`gate` counts the gates fired) or as the chip fell asleep; every message before the pause comes before it |
| QEMU | `error` | `text` | A message without an `id` failed; the run stops with it |

Differences from the decision above, for now:

- **Sleep.** QEMU does not wait for an answer to a sleep: it pauses (pause-on-sleep)
  and sends `stop` with the sleep state, and domiot resumes it with `run_until`, as
  over QMP. The time gate and the RTC's jump do the rest
  ([ADR 0007](0007-time.md)). M3b integrates the energy at that pause.
- **ADC.** `adc_in` takes the raw 12-bit reading, not millivolts: the conversion
  (attenuation, calibration) belongs to the part's model in domiot.
- **Power.** No `mhz` and no `tx_dbm` yet: the clock tree and the transmit power are
  not modelled. The radio counts as on from the first Wi-Fi register write after a
  wake-up until the next sleep. Both are approximations for M3b to calibrate.
- **Pins.** Without PICSimLab, every GPIO output (0–21) goes to the bridge, sent when
  its level changes.
- **I2C, SPI, network through the orchestrator**: later milestones; the `features` of
  `hello` will name them.
- QMP stays available beside the bridge (`--qemu-args "-qmp ..."`) for debugging.

The run's log is the same over both links: the CI plays the example's week over QMP
and over the bridge and compares them with `domiot compare-runs` (M3a's criterion).
The bridge adds `pin` and `power` events to `events.jsonl`, which the comparison
ignores ([the run's log](../run-log.md)).
