# 0028. The program on a real board, from the studio

- Status: Accepted
- Date: 2026-12-30

## Context

Once a project works in the simulation, one wants it on the board on the desk. Until now that
meant PlatformIO's command line, and a copy of the settings for the real network. The studio may
also run on a server, far from the board. And one popular chip, the ESP8266, is not simulated:
our fork of QEMU does not play it.

## Decision

- **domIOT builds, the browser writes.** `domiot build` makes the program where domIOT runs; the
  page takes it and writes it over Web Serial (Chrome, Edge, Firefox 151 and later, on a
  computer). Nothing is installed next to the board but, at times, its USB driver, and it works
  the same from the online studio.
- **ESP boards through Espressif's esptool-js**, bundled like the code editor
  (`tools/esptool`, Apache-2.0) and loaded only when a program is sent. PlatformIO's images go to
  their own addresses, so what the program saved in its flash (NVS) stays.
- **Arduinos through their own bootloader**: STK500v1 at 115200 then 57600 baud (Uno, Nano, Pro
  Mini), STK500v2 (Mega 2560), in `flash.js`. Each page is read back.
- **A Pico takes a file**: domIOT makes the `.uf2`, to copy on the drive it shows with BOOTSEL.
- **The chip is checked first.** Another chip than the project's: nothing is written.
- **The real network is asked, and never put in the project.** An ESPHome project on the
  simulated network, or a PlatformIO one with `[secrets]` and `[env:real]` (the examples'
  convention), is copied in `.domiot/board/` with the person's settings, and that copy is built.
  Git and the studio's zip leave `.domiot/` out. C++ that names the simulated network itself is
  not rewritten: the page says so.
- **The ESP8266 is built and sent, not simulated** (`nodemcu-v2`, `wemos-d1-mini`). `domiot run`
  refuses it, `domiot check` warns, and the studio says it on the board and on ▶. The parts' C++
  examples adapt to it. In C++ only.

## Consequences

- CI writes on the real boot ROM of an ESP32 and an ESP32-C3 (in QEMU's download mode) and on
  the real bootloaders of the Uno, the old Nano and the Mega (on simavr), then compares the
  flash. The ESP8266 is a stand-in that esptool's own protocol was checked against, and the
  ESP32-S3's emulated ROM does not take the stub: those two, USB itself and the drivers are only
  tried on real boards.
- The Wi-Fi's password is in the copy and in the program built from it, on the computer that
  runs domIOT. In the online studio that is the visitor's container, which goes with them.
- On a computer only: sending from a phone is not tried.
