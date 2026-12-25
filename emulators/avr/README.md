# domiot-avr

The emulator of the Arduino boards with an AVR chip: ATmega328P (Uno, Nano, Pro Mini) and
ATmega2560 (Mega 2560). It is [simavr](https://github.com/buserror/simavr)'s processor and
peripherals, with a program around them that speaks domIOT's bridge
([ADR 0011](../../docs/adr/0011-bridge.md)): the simulated time, the pins, the serial ports, the
I2C and SPI devices, the timed signals. What is not the chip's own is in `../common`, shared with
[domiot-rp2040](../rp2040). [ADR 0025](../../docs/adr/0025-arduino-avr.md) says why.

`domiot emulator install` downloads it. To build it: a C compiler, `make` and `git` (which gets
simavr at the tested commit).

```sh
make                                      # build/native/domiot-avr
make CC=x86_64-w64-mingw32-gcc EXE=.exe   # build/windows/domiot-avr.exe
python test/test.py build/native/domiot-avr
domiot run my-project --qemu emulators/avr/build/native/domiot-avr
```

What it does not do: the EEPROM is empty at each start, and brown-outs, the bootloader and the
Mega's external memory are not played. The chip runs 16 million instructions per simulated second
at most; a sketch that never sleeps takes a real processor's time for it.

To publish a change, raise `VERSION` in the Makefile: `.github/workflows/emulators.yml` builds and
tries it on Linux, Windows and macOS, and publishes `domiot-avr-<version>`.

License: GPL-3.0-or-later, as simavr. domIOT starts it as a program of its own and talks to it on a
local connection.
