# domiot-rp2040

The emulator of the boards with an RP2040: the Raspberry Pi Pico and its cousins. Both cores, the
state machines (PIO), the DMA, the USB serial port and the usual peripherals are played, and the
program speaks domIOT's bridge ([ADR 0011](../../docs/adr/0011-bridge.md)) like the other
emulators; that part is in `../common`, shared with [domiot-avr](../avr).
[ADR 0027](../../docs/adr/0027-raspberry-pi-pico.md) says why it exists.

`domiot emulator install` downloads it. To build it: a C compiler and `make`.

```sh
make                                      # build/native/domiot-rp2040
make CC=x86_64-w64-mingw32-gcc EXE=.exe   # build/windows/domiot-rp2040.exe
python test/test.py build/native/domiot-rp2040
domiot run my-project --qemu emulators/rp2040/build/native/domiot-rp2040
```

What it does not do: the Pico W's radio, the I2C and SPI peripherals as slaves, the USB port as
anything but a serial port, the real-time clock's alarms, the caches' and the bus's delays (a loop
that counts its own instructions is a little faster than on a board). What the program writes to
its flash is lost at the end of the run.

To publish a change, raise `VERSION` in the Makefile: `.github/workflows/emulators.yml` builds and
tries it on Linux, Windows and macOS, and publishes `domiot-rp2040-<version>`.

License: GPL-3.0-or-later. The peripherals were written with the RP2040's datasheet and with
[rp2040js](https://github.com/wokwi/rp2040js) as a guide (MIT License, Copyright (c) 2021 Uri
Shaked). The boot ROM is ours: Raspberry Pi's may not be shared for another use. domIOT starts it
as a program of its own and talks to it on a local connection.
