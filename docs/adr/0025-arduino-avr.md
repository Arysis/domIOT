# 0025. Arduino boards with an AVR chip

- Status: Accepted
- Date: 2026-12-25

## Context

Many makers start with an Arduino Uno, and domIOT played ESP32s only. QEMU has an AVR
target, but no Uno peripherals beyond a serial port and timers: no I2C, SPI, ADC or
sleep that a sketch can use.

## Decision

- **A program of ours around simavr** (GPL-3.0), `emulators/avr`: simavr has the
  ATmega328P's and ATmega2560's peripherals, tested for years. The program, `domiot-avr`,
  speaks the bridge of DomIOT-qemu (ADR 0011), so the run, the parts, the scenarios and
  the web page are the same for all boards.
- **The emulator is told what is wired.** On an ESP32 the peripherals say what they do (a
  duty, a train of pulses). An Arduino library times each edge itself, so `setup` also
  names the pins of a servo, of a LED strip, of a remote, of a `SoftwareSerial`; the
  emulator measures them and gives the same messages (`domiot.avr.wiring`).
- **Pins by their printed names**: `D13`, `A0`. In the bridge, `Dn` is n and `An` is 100+n.
- **The parts' examples stay one text**, written for the ESP32, and `domiot.avr.sketch`
  turns them into the AVR's C++: no `printf`, no `analogReadMilliVolts`, texts in flash.
- **5 V.** `supply:` in the board's file; parts between the supply and ground use it.
- **Published from this repository**, for Linux and macOS (Intel and ARM) and Windows, by
  `.github/workflows/emulators.yml`, with the sources; `domiot emulator install` gets it.

## Consequences

- No network: `services:` and `wifi:` are refused on these boards, and so are ESPHome,
  the microphone, the speaker and the Minitel. The ATmega328P has 2 KB of memory: a
  128x128 screen buffer does not fit, and `domiot check`'s guide says so.
- Nothing measures these boards' consumption yet: a battery drains by its parts only.
- An Uno sketch that never sleeps runs every instruction, some 20 times faster than
  real time; there is no idle time to skip.
- Each new chip family needs its own emulator, but no longer its own domIOT.
