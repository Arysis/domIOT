# 0011. Bridge between QEMU and the orchestrator

- Status: Accepted; the message list is versioned with the first implementation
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
