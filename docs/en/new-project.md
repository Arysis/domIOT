# Making your own domIOT project

A domIOT project is a folder: `domiot.yaml` (the board, the parts and their pins, the
power, the services), a firmware (ESPHome, PlatformIO or ESP-IDF) and, optionally,
scenarios and the configuration of the run's Home Assistant.

```
domiot new my-project              # ESPHome on an ESP32-C3, over Wi-Fi
domiot new my-project --chip s3    # ESPHome on an ESP32-S3, over the emulated Ethernet
domiot new my-project --firmware arduino   # C++, firmware/src/main.cpp (--chip c3, s3 or esp32)
cd my-project
domiot check
domiot run --ui
```

`domiot new` writes a project that runs at once and passes `domiot check --strict`: a
push button toggles a LED, and Home Assistant sees both (the C++ one has no Home Assistant
and no scenario: you press the button yourself). Add your parts to `domiot.yaml`
and to the firmware, with the same pins. `domiot example NAME DIR` copies one of the
examples instead.

`domiot edit my-project` draws `domiot.yaml` instead of writing it (the page is in
French): the code is on the left, the plan on the right. The + button has the parts, by
category; click one, then wire its pins to the board's and fill in its settings. The
supply wires (3V3, 5V, GND) are drawn by themselves; `domiot check` runs as you draw.
A pump or a lamp can also go to the output of a relay or a MOSFET (`through: relais.no`), and
"Montage" has a breadboard: drop the parts on it, and wire from hole to hole.
A wire goes where you put it: click it, then drag a stretch or one of its points; a double
click adds or removes a point, and its settings change its colour or bring the automatic path
back. The plan's "?" button sums this up.
Ctrl+S saves the code, `domiot.yaml` and `editor.json` (where the parts and the wires are on the plan);
when the wiring changed, only the lines of `domiot.yaml` that say it change, so its comments
stay. If the file was changed elsewhere meanwhile (another page, a text editor), the studio
asks which version to keep. The ▶ button saves and plays a scenario: the parts show their state on the plan, sliders set
the temperature, the light and the other quantities, and buttons play the parts'
actions. "Importer de Wokwi" takes the wiring of a Wokwi `diagram.json`.

What the emulator runs:

| Board (`board:`) | Chip | Network | Deep sleep | Firmware tested |
| --- | --- | --- | --- | --- |
| `esp32-c3-devkitm-1` | ESP32-C3 | open Wi-Fi | yes, wake-up on GPIO0 to GPIO5 | ESPHome, Arduino, ESP-IDF |
| `esp32-devkitc-v4` | classic ESP32 | open Wi-Fi | yes | Arduino |
| `esp32-s3-devkitc-1` | ESP32-S3 | emulated Ethernet (OPENETH) | no | ESPHome |
| `arduino-uno`, `arduino-nano`, `arduino-pro-mini` | ATmega328P, 5 V | none | power-down, watchdog and interrupts | Arduino |
| `arduino-mega-2560` | ATmega2560, 5 V | none | power-down, watchdog and interrupts | Arduino |
| `raspberry-pi-pico` | RP2040, two cores | none | waits (`delay`, interrupts), watchdog | Arduino |

On an Arduino, a pin has its printed name: `pin: D13`, `pin: A0`.

Twenty more boards carry one of the three ESP32 chips and behave the same, with their own
pins: `esp32-devkit-v1`, `esp32-cam`, `esp32-2432s028r`, `wemos-lolin32-lite`,
`mch2022-badge`, `esp32-c3-rust-1`, `xiao-esp32-c3`, `aitewinrobot-esp32c3-supermini`,
`xiao-esp32-s3`, `arduino-nano-esp32`, `esp32-s3-box`, `esp32-s3-box-3`, `m5stack-core-s3`,
`deneyap-kart-v2`, `nodemcu-32s`, `wemos-d1-mini32`, `lilygo-t-display`,
`waveshare-esp32-s3-zero`, `waveshare-esp32-c3-zero` and `adafruit-qtpy-esp32-c3`. Add their
built-in screens and sensors as parts.

Four more carry the Pico's RP2040: `raspberry-pi-pico-w` (without its Wi-Fi, nor its LED, which
hangs on the Wi-Fi chip), `xiao-rp2040`, `waveshare-rp2040-zero` and
`arduino-nano-rp2040-connect`. In a program built for a Pico, write the GPIO's number and not
the board's own `D2`.

`nodemcu-v2` and `wemos-d1-mini` carry an ESP8266: domIOT builds their C++ program and the studio
sends it to the real board, but it does not simulate them.

In the studio, "Send to my board" writes the program on the board plugged in over USB
([ADR 0028](../adr/0028-real-boards.md)).

The firmware is never changed: it only has to reach the run's closed network, where the
broker, NTP and Home Assistant are at 192.168.4.2 (open Wi-Fi `Espressif`, log on UART0 at
115200 baud, ESPHome's `api: outgoing_connection` to 192.168.4.2). The files that
`domiot new` writes say what to change for the real board.

The French guide, [docs/fr/creer-un-projet.md](../fr/creer-un-projet.md), goes through a
battery-powered living room sensor step by step: wiring, firmware, scenario and checks,
Home Assistant.
