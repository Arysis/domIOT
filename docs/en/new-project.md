# Making your own domIOT project

A domIOT project is a folder: `domiot.yaml` (the board, the parts and their pins, the
power, the services), a firmware (ESPHome, PlatformIO or ESP-IDF), one or more scenarios
and, optionally, the configuration of the run's Home Assistant.

```
domiot new my-project              # ESPHome on an ESP32-C3, over Wi-Fi
domiot new my-project --chip s3    # ESPHome on an ESP32-S3, over the emulated Ethernet
cd my-project
domiot check
domiot run --ui
```

`domiot new` writes a project that runs at once and passes `domiot check --strict`: a
push button toggles a LED, and Home Assistant sees both. Add your parts to `domiot.yaml`
and to the firmware, with the same pins. `domiot example NAME DIR` copies one of the
examples instead.

`domiot edit my-project` draws `domiot.yaml` instead of writing it: drag the parts onto
the sheet, wire their pins to the board's, fill in their settings; `domiot check` runs as
you draw. Ctrl+S saves `domiot.yaml` and `editor.json` (where the parts are on the
sheet); only the comments at the top of `domiot.yaml` are kept. Its Run button saves
and plays a scenario: each part shows its state on the drawing, and a part's form
offers its actions. Import Wokwi… takes the wiring of a Wokwi `diagram.json`.

What the emulator runs:

| Board (`board:`) | Chip | Network | Deep sleep | Firmware tested |
| --- | --- | --- | --- | --- |
| `esp32-c3-devkitm-1` | ESP32-C3 | open Wi-Fi | yes, wake-up on GPIO0 to GPIO5 | ESPHome, Arduino, ESP-IDF |
| `esp32-devkitc-v4` | classic ESP32 | open Wi-Fi | yes | Arduino |
| `esp32-s3-devkitc-1` | ESP32-S3 | emulated Ethernet (OPENETH) | no | ESPHome |

The firmware is never changed: it only has to reach the run's closed network, where the
broker, NTP and Home Assistant are at 192.168.4.2 (open Wi-Fi `Espressif`, log on UART0 at
115200 baud, ESPHome's `api: outgoing_connection` to 192.168.4.2). The files that
`domiot new` writes say what to change for the real board.

The French guide, [docs/fr/creer-un-projet.md](../fr/creer-un-projet.md), goes through a
battery-powered living room sensor step by step: wiring, firmware, scenario and checks,
Home Assistant.
