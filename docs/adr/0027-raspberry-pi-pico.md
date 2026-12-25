# 0027. The Raspberry Pi Pico

- Status: Accepted
- Date: 2026-12-25

## Context

After the ESP32 and the Uno, the Pico is the board makers ask for most. QEMU has no RP2040.
rp2040js (MIT) plays one, in JavaScript: domIOT would have to ship a JavaScript engine for it.

## Decision

- **An emulator of ours**, `emulators/rp2040`, in C, written from the datasheet and with rp2040js
  as a guide: both cores, the state machines, the DMA and the USB serial port. It speaks the
  bridge of ADR 0011 like the others.
- **One bridge for our emulators**: the messages, the simulated I2C, SPI, serial and one-wire
  parts, and the measure of the signals are in `emulators/common`, which `domiot-avr` uses too.
- **Our own boot ROM.** Raspberry Pi's holds floating-point code that may only run on a real
  RP2040. The program calls the ROM through tables, so ours has the same tables, and the
  emulator does the work in C.
- **Earle Philhower's Arduino core**, the one most libraries are tried with, at a fixed version.
  PlatformIO's registry does not have it: new projects give its archives' addresses.
- **The pins say which bus it is.** Each I2C, SPI and UART of the chip takes some pins only:
  `units:` in the board's file lists them, `domiot check` refuses the others, and the examples use
  `Wire` or `Wire1` accordingly.
- **The program waits for the serial monitor.** On a desk, what a Pico prints in its first second
  is lost while the computer opens the port. The emulator holds the program meanwhile (a few
  simulated milliseconds), so the first lines are always there.

## Consequences

- No network, so no MQTT, no Home Assistant, no ESPHome, as on an Arduino. The Pico W's radio
  would need its own chip (CYW43439) played.
- MicroPython is not offered: domIOT builds C++ only.
- Nothing measures the board's consumption yet: a battery drains by its parts only.
- A program that waits costs nothing. One that never does ran some three times faster than real
  time on one core of the machine this was written on.
