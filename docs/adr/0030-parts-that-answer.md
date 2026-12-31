# 0030. Parts that answer at once, and memory cards

- Status: Accepted
- Date: 2026-12-30

## Context

An HC-SR04, an HX711, a matrix keypad and a TM1637 answer the firmware's pins within
microseconds: a message to domIOT and back is too slow, as for the DHT (ADR 0017). A flow
meter's pulses and the 50 Hz of a current clamp are too many messages. A microSD card is
thousands of sectors.

## Decision

- The emulators play them. domIOT sends what a part is and what it measures now in a `logic_dev`
  message, at each pause where it changed: `hcsr04`, `hx711`, `keypad`, `tm1637`, `pulses`,
  `wave`. The fields are at the top of `emulators/common/logic.c`. A TM1637 tells its digits back
  in a `logic` message; the edges of these pins are not told.
- A microSD card is a `spi_dev` of type `sd` with the path of an image. The emulator reads and
  writes its sectors, which do not go through domIOT.
- `logic.c` and `sdcard.c` are the same files in our emulators and in DomIOT-qemu, under
  GPL-2.0-or-later, around a small header of what each emulator gives.
- domIOT makes the image (FAT16, 64 MB) from a folder of the project, `files`, and copies the
  card's files in the run's folder at the end (`src/domiot/fat.py`, which trusts nothing that
  the firmware wrote).
- The world gets a `weight` and a `flow`. The clamp reads the `power` that the PZEM meter reads.
- An emulator says `logic` and `sd` in its features; `domiot run` asks for a newer one without
  them, and only when a part needs it.

## Consequences

- One key at a time on a keypad, from the studio and the scenarios, though the emulators can
  hold several.
- One card at a time, always an SDHC on SPI: the 1-bit and 4-bit SD bus of the ESP32 is not
  played.
- The HX711's channel B reads 0, and its 80 readings a second are not played.
