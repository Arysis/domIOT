# 0016. Part contract v1, I2C parts and the simulated world

- Status: Accepted
- Date: 2026-12-11

## Context

Milestone M8 of [ADR 0015](0015-phase-2.md) adds the first parts the firmware talks to
over a bus: BME280, AHT20, SHT31, BH1750, INA219 and an SSD1306 screen, all on I2C. They
read a world (temperature, humidity, pressure, light) that the scenario describes. The
bridge of [ADR 0011](0011-sensor-bridge.md) runs the machine; the question is how an
I2C transaction of the firmware reaches a part's model in domIOT.

A transaction that waits for domIOT over the socket would cost a round trip for each
byte, and the vCPU thread would block while holding QEMU's big lock. The ESP32-C3's
I2C controller also runs a whole command list (start, address, bytes, stop) in one
register write.

## Decision

**Tables in the emulator.** domIOT sends each I2C device to DomIOT-qemu as a table (the
bridge's new `i2c_dev` message), and the emulator answers the firmware from it at once:

- a **register device** (BME280, INA219): up to 256 bytes; the first byte of a write is
  the pointer, the next ones are written from it, reads go on from it (`stride` 2 for
  16-bit registers);
- a **command device** (AHT20, SHT31, BH1750): the reply to the last write, else a
  default. `latch` keeps some one-byte writes (BH1750's two MTreg halves) and puts
  them in the reply's key, for a firmware that changes a setting and reads with no
  pause between.

An address without a device does not acknowledge, so a bus scan finds the project's
parts only. The emulator reports each write of a device (`i2c` messages, before the
pause that follows them), so the model keeps the registers the firmware set (an
INA219's calibration, an SSD1306's picture).

**When the tables change.** At each pause, domIOT sends the tables for the time the
firmware will read them: the wake-up when the chip sleeps, else now. While the chip is
awake, the run pauses every 10 simulated seconds to bring them up to date. A table is
sent again only when it changed.

**Part contract v1.** A part type is its description in `data/parts.yaml` (pin, bus,
parameters, quantities, `addresses`) and, when it does more than sit on a pin, a Python
module in `domiot/parts/` named by `model:`. The module's `Model` (an `I2cPart`) gives
`device(t)` (the table), `write(t, data)`, `readings(t)` (for the web UI) and `frame()`
(a screen's picture). It reads the world and the energy model through an `Env` and must
be deterministic.

**The world.** A scenario's `world:` gives each quantity as a constant, a daily wave
(`mean`, `swing`, `peak`) or points joined by lines. Left out: 20 °C, 50 %, 1013.25 hPa,
and the light of the weather file's sun (110 lx per W/m²). New units: °C, lx, Pa and hPa.

**The check.** `<entity> follows world.<quantity> within <value> <unit>`: each number
the Home Assistant entity takes is within the value of the world at that time.

## Consequences

- Reads are as fast as on the chip, and the run stays deterministic: the tables depend
  only on simulated times.
- A model computes what the firmware will read before it reads it. A sensor whose
  answer depends on a sequence of writes within one awake slice needs a `latch` or a
  shorter slice; the BH1750 is the only one so far.
- **SPI moves to M9.** The ESP32-C3 machine of the emulator has no model of its SPI2
  controller yet (a placeholder), so the SPI parts (the e-paper screen, an SPI SSD1306)
  come with M9, with the same tables.
- The emulator's bridge stays at version 1: `i2c_dev`, `i2c` and the `i2c` feature are
  additions. domIOT checks for the feature only when the project has I2C parts.
