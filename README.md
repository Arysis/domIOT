# domIOT

**Simulate a whole connected object before you solder anything:** the real ESP32
firmware, its sensors, its battery and solar panel, its Wi-Fi and MQTT traffic, and
a real Home Assistant — on one shared virtual clock.

> 🇫🇷 **En français :** domIOT simule un objet connecté de bout en bout avant de
> souder quoi que ce soit : le vrai firmware ESP32, les capteurs, la batterie et le
> panneau solaire, le Wi-Fi et MQTT, et un vrai Home Assistant, sur une même horloge
> virtuelle. Voir [docs/fr/presentation.md](docs/fr/presentation.md).

## Status

**Version 0.3**, phases 1 to 3 done, and the studio (see [CHANGELOG.md](CHANGELOG.md)). `domiot run` plays a scenario on the real firmware
in the emulator, on a closed network with its own Mosquitto and its own Home Assistant
on the simulated clock, follows the battery with an energy model that the firmware
reads through its ADC, and can be watched and driven from your browser (`domiot run --ui`) or a local API
(`domiot ctl`).

## Why

Browser simulators are great for blinking LEDs, but they stop where real IoT projects
get hard:

- **deep sleep** and wake-up on a GPIO or a timer,
- **energy**: will a 18650 cell and a 1 W panel last through three grey days?
- **long durations**: a week of a battery-powered sensor in a few minutes,
- **the real backend**: an actual MQTT broker and an actual Home Assistant.

domIOT focuses on exactly these.

## How it works (planned)

```mermaid
flowchart TB
  cli[domiot command] --> api
  ui[Web UI] --> api
  subgraph sim[domiot process - Python, AGPL-3.0]
    api[Control API] --> orch[Orchestrator: one virtual clock, scenario, report]
    orch --- bus[Bus router] & parts[Parts] & world[Simulated world] & rails[Power rails]
  end
  bus <-->|bridge, ADR 0011| qemu[QEMU fork - ESP32-C3, real firmware]
  qemu -->|MQTT over simulated Wi-Fi| mqtt[Mosquitto]
  mqtt --> ha[Home Assistant]
  ha -.->|checks| orch
```

- **Real firmware, never modified**: the binary you flash is the binary you simulate.
- **Simulated time drives everything**: it jumps over deep sleep, runs fast while the
  chip computes, and runs at real speed only while it talks to the network.
- **Real software, not imitations**: Mosquitto, Home Assistant and ESPHome run as-is,
  in Docker; Home Assistant follows the simulated clock ([ADR 0014](docs/adr/0014-home-assistant-time.md)).
- **Everything is a part**: sensors, battery, regulator, panel share one contract.
- **Web UI and command line on equal footing**: both go through the same API.

See [docs/architecture.md](docs/architecture.md), the
[architecture decision records](docs/adr/), the [compatibility table](docs/compatibility.md)
and the [reference bench](docs/bench.md) that compares the simulator with a real board.

## Quick start

You need Python 3.12 or later, best in a virtual environment (`python -m venv .venv`,
then `.venv\Scripts\Activate.ps1` on Windows or `source .venv/bin/activate`). On Linux
the emulator needs a few system libraries: `sudo apt install libpixman-1-0 libgcrypt20
libsdl2-2.0-0` (Debian, Ubuntu). Docker is optional (Docker Desktop on Windows and
macOS): with it, each run also has its own Mosquitto and Home Assistant.

<!-- quick-start: the CI runs these commands as they are (tests/e2e/quick_start.py) -->
```console
$ python -m pip install platformio https://github.com/Arysis/domIOT/releases/download/v0.3.0/domiot-0.3.0-py3-none-any.whl
$ domiot emulator install
$ domiot example boite-aux-lettres
$ domiot run boite-aux-lettres
```
<!-- /quick-start -->

The first run builds the example's firmware with PlatformIO, which downloads the ESP32
tools once (about 4 GB); `domiot prepare` does it ahead, and so does a button on the
studio's first page. The projects share what they compile, in domIOT's data folder. Then the week of the mailbox plays in a few minutes:
one line per wake-up of the chip, the MQTT messages, the battery, and the scenario's
checks at the end. `domiot run boite-aux-lettres --ui` plays it in your browser instead,
where you can post letters yourself.

## Your own project

```console
$ domiot new my-project        # ESPHome on an ESP32-C3: a button, a LED, Home Assistant
$ domiot edit my-project       # draw your parts with the mouse, run it from there
$ domiot run my-project --ui
```

`domiot new` writes a small project that runs at once (`--chip s3` for an ESP32-S3), in
ESPHome, or in C++ with `--firmware arduino` (`firmware/src/main.cpp`, PlatformIO); add
your parts to it. See [docs/en/new-project.md](docs/en/new-project.md), and the step by step
guide in French, [docs/fr/creer-un-projet.md](docs/fr/creer-un-projet.md).

### All in the browser: the studio

```console
$ domiot studio my-projects    # a folder of projects; it stays open until Ctrl+C
```

The page (in French) lists the projects of the folder and creates new ones, in C++
(`main.cpp`) or in ESPHome. A project opens with its code on the left, in a code editor
([CodeMirror](https://codemirror.net)) that proposes Arduino's functions and shows the
compiler's errors on their lines, and its plan on the right: the board and the parts as
they look, a + button with all the parts by category, and ▶ to run the program in the
emulator, with a serial monitor and sliders for what the sensors measure. Each part says what it is
for and how to wire it, and 113 of them have a C++ example that goes in the program in one
click ([data/guides](src/domiot/data/guides/)). A scenario is optional. Like the editor, it listens on
127.0.0.1 only, with a token in its link, and reaches only the projects' text files.
On a server, behind HTTPS and with a password: [docs/en/vps.md](docs/en/vps.md)
(`deploy/` has a Docker Compose with Caddy).
Open to visitors, with or without an account, one container each: [docs/en/online.md](docs/en/online.md).

## Project files (format v1, draft)

A project is a folder with a `domiot.yaml` file and scenarios. See the
[mailbox example](examples/boite-aux-lettres/), the [JSON schemas](schemas/) and
[ADR 0006](docs/adr/0006-file-formats.md). `domiot check` checks what the files mean:
pins of the board, part parameters, scenario times and checks, each error with its line.

```console
$ pip install -e .
$ domiot check examples/boite-aux-lettres
```

## Run the example

`domiot run` builds the firmware with PlatformIO, boots it in the emulator
([DomIOT-qemu](https://github.com/Arysis/DomIOT-qemu), `qemu-system-riscv32`) and plays
the scenario on the simulated clock: deep sleeps are skipped, the flap and the door
open at their scenario time, and every step goes to `events.jsonl` and `serial.log`.
`domiot emulator install` downloads the emulator this domiot was tested with (a
DomIOT-qemu pre-release and domIOT's own emulators, checked against their SHA-256; it
says which ones do not exist yet for your computer). On Linux it needs a few system libraries:
`sudo apt install libpixman-1-0 libgcrypt20 libsdl2-2.0-0` (Debian, Ubuntu).

```console
$ pip install -e . platformio
$ domiot emulator install
$ domiot run examples/boite-aux-lettres
domIOT run: boite-aux-lettres, scenario semaine, 7 day(s) from 2027-01-11 00:00:00+01:00 (Europe/Paris)
...
day 1 00:00:00.000  wake      power-on: awake 1.8 s, 3 MQTT messages (homeassistant/sensor/domiot_bal/courriers/config, homeassistant/sensor/domiot_bal/batterie/config, domiot/boite_aux_lettres/etat); deep-sleep, wakes in 6 h or when GPIO3/GPIO5 goes high
day 1 06:00:01.800  wake      timer: awake 0.3 s, 1 MQTT message (domiot/boite_aux_lettres/etat); deep-sleep, wakes in 6 h or when GPIO3/GPIO5 goes high
day 1 10:12:00.000  wake      GPIO5 (reed_trappe.open): awake 2.3 s, 1 MQTT message (domiot/boite_aux_lettres/etat); deep-sleep, wakes in 10 min or when GPIO3 goes high
day 1 10:12:03.000  scenario  reed_trappe.close
day 1 10:22:02.251  wake      timer: awake 0.1 s, no MQTT message; deep-sleep, wakes in 5 h 50 min or when GPIO3/GPIO5 goes high
day 1 16:12:00.308  wake      timer: awake 0.3 s, 1 MQTT message (domiot/boite_aux_lettres/etat); deep-sleep, wakes in 6 h or when GPIO3/GPIO5 goes high
day 1 18:30:00.000  wake      GPIO3 (reed_porte.open): awake 2.3 s, 1 MQTT message (domiot/boite_aux_lettres/etat); deep-sleep, wakes in 10 min or when GPIO5 goes high
day 1 18:30:10.000  scenario  reed_porte.close
day 1 18:40:02.251  wake      timer: awake 0.1 s, no MQTT message; deep-sleep, wakes in 5 h 50 min or when GPIO3/GPIO5 goes high
day 2 00:30:00.308  wake      timer: awake 0.3 s, 1 MQTT message (domiot/boite_aux_lettres/etat); deep-sleep, wakes in 6 h or when GPIO3/GPIO5 goes high
...

Done: 7 day(s) simulated in 1 min 37 s (x6,203 faster than real time).
  deep sleeps        49
  wake-ups           48 (gpio 14, timer 34)
  scenario actions   28
  MQTT messages      37
  battery            batterie: 100.0 % -> 99.9 %, lowest 4.194 V at day 7 18:30:00.071
  energy per wake-up 61.4 mA·s at 3.3 V (wake-up 1.6, Wi-Fi and MQTT 59.8)
                     not calibrated: datasheet currents, the board was not measured on the bench (docs/bench.md)
  battery curve      examples/boite-aux-lettres/.domiot/runs/semaine-YYYYMMDD-HHMMSS/energy.csv
Checks of the scenario:
  ok      mqtt_message within 30s after reed_trappe.open: 7 of 7
  ok      mqtt_message within 30s after reed_porte.open: 7 of 7
  ok      ha_notification within 30s after reed_trappe.open: 7 of 7
  ok      batterie.voltage > 3.3 V always: lowest 4.194 V
Event log: examples/boite-aux-lettres/.domiot/runs/semaine-YYYYMMDD-HHMMSS/events.jsonl
```

With Docker (Docker Desktop on Windows and macOS), the run also has its own Home
Assistant (M2b): the example's configuration (`services.home_assistant` in
`domiot.yaml`), its MQTT integration on the run's Mosquitto, and a clock that follows
the simulated one ([ADR 0014](docs/adr/0014-home-assistant-time.md)). Its notifications
show at their simulated time, and the `ha_notification` checks are evaluated:

```text
day 1 10:12:00.000  wake      GPIO5 (reed_trappe.open): awake 2.3 s, 1 MQTT message (domiot/boite_aux_lettres/etat); deep-sleep, wakes in 10 min or when GPIO3 goes high
day 1 10:12:00.016  ha        notification Boîte aux lettres: Du courrier vient d'arriver (1 en attente).
...
  ok      ha_notification within 30s after reed_trappe.open: 7 of 7
```

The first run builds domIOT's Home Assistant image (the official image plus
libfaketime; Docker downloads about 700 MB once). Home Assistant's clock adds about
10 s per simulated day. `--home-assistant none` runs without it, `--home-assistant
docker` fails when it cannot start; its log is `home-assistant.log` in the run's
folder.

The energy model (M3b) follows the battery of the board file through the run: the
chip's power states come over the emulator's bridge (the default `--link bridge`), the
panel charges with the hourly sunshine of a PVGIS file in the project's `weather/`
folder (`python tools/fetch_pvgis.py examples/boite-aux-lettres` downloads it; the
scenario's `weather` actions dim it), and the firmware reads the battery's voltage on
its ADC pin. `energy.csv` in the run's folder has one line per simulated hour. The
currents come from datasheets until the board is measured on the bench
([docs/bench.md](docs/bench.md)), so the run says "not calibrated".

This output comes from the CI, on a GitHub Actions runner; the header, cut here, also
names the emulator, the firmware, the Wi-Fi network and the broker. Each line is one
awake period: what woke the chip (the timer, or a pin and the scenario action that
moved it), how long it stayed awake, what it sent and how it went back to sleep.
`--details` prints every step instead, `--serial` every serial line too.
The scenario's checks are evaluated at the end of the run; a
failed check makes `domiot run` exit with code 1. If the simulated clock stops moving
for a minute of real time, the run stops and shows what the emulator last did
(`--stall`).

Each run has its own closed network: the firmware reaches only the run's services,
never your PC, your network or the Internet. Its broker is at `192.168.4.2:1883`:
Mosquitto in Docker when Docker runs (Docker Desktop on Windows and macOS), else a
small broker built into domiot (`--broker mosquitto|builtin|none`; Home Assistant
needs Mosquitto). A broker or a Home Assistant on your PC gets nothing, and two runs at once never see each other's
messages. `192.168.4.2:123` answers NTP with the simulated date: the example sets its
clock there at boot. Idle time passes at once while the firmware's network
is quiet (`--idle real` keeps it in real time); serial lines, wake-ups and messages
carry the simulated time at which they happened ([the run's log](docs/run-log.md)). A
scenario's `timezone: Europe/Paris` makes its clock times follow daylight saving time,
and a `wifi: {ssid: ...}` section in `domiot.yaml` names the emulator's access point
after your network (open networks only for now). domiot drives the emulator over
DomIOT-qemu's bridge ([ADR 0011](docs/adr/0011-bridge.md)), which also logs the
firmware's output pins and power states; `--link qmp` uses QEMU's QMP instead, for an
emulator older than v9.2.2-domiot.3, with the same log otherwise.

`domiot build` alone builds the firmware into one 4 MB flash image, at the addresses
PlatformIO's upload uses (`.domiot/build/<environment>/flash.bin`). `--flash` takes a
ready merged image instead (esptool or `idf.py merge-bin`, ESPHome's
`firmware.factory.bin`), `--qemu` another emulator, `domiot run --help` lists the rest.
`domiot compare-runs A B` tells whether two runs are the same. The CI job `run` plays
the example's week twice on every pull request with Arduino 2, 3 and 4, checks it with
`tests/e2e/check_run.py` (in under 5 minutes) and compares the two runs; the second one
is driven through the control API.

### An ESPHome firmware

A project can give an ESPHome configuration instead of a PlatformIO folder:
`firmware: {esphome: my-device.yaml}`. `domiot build` and `domiot run` compile it
with the `esphome` command (`pip install esphome`), or with ESPHome's Docker image
when the command is not there, and boot its `firmware.factory.bin`. Home Assistant
sees the device through the native API, without MQTT: the simulated network is
closed, so the device dials the run's Home Assistant, which needs these lines under
`api:` (ESPHome 2026.11 or later, `domiot check` reminds you):

```yaml
api:
  outgoing_connection:
    host: 192.168.4.2
    delay: 0s
```

domIOT adds the device to Home Assistant with its name and API key, as you would from
Home Assistant's interface. A scenario check `ha_state within 30s after
reed_trappe.open` passes when one of the device's entities changes in Home Assistant
in time. `examples/boite-aux-lettres-esphome` is the mailbox in ESPHome.

### Sensors and screens on I2C

Parts on an I2C bus: BME280, AHT20, SHT31 (temperature, humidity, pressure), BH1750
(light), INA219 (the battery's voltage and current) and the SSD1306 screen. Declare the
bus and give each part its bus and, when not the chip's default, its address:

```yaml
buses:
  i2c0: {type: i2c, sda: GPIO6, scl: GPIO7}
parts:
  - {id: bme280, type: bme280, bus: i2c0, address: 0x76}
  - {id: ecran, type: ssd1306, bus: i2c0}
```

The sensors read the world of the scenario: a constant, a daily wave or points joined
by lines.

```yaml
world:
  temperature: {mean: 19 °C, swing: 7 °C, peak: "16:00"}
  humidity: 62 %
  light: {points: {"06:00": 0 lx, "14:00": 52000 lx, "22:00": 0 lx}}
checks:
  - sensor.station_meteo_temperature_bme280 follows world.temperature within 0.1 °C
```

The emulator answers the firmware from tables domIOT sends at each pause
([ADR 0016](docs/adr/0016-part-contract-and-i2c.md)). The web UI shows the values and
the screen as the firmware drew it, and the run saves it as `display-<id>.png`.
`examples/station-meteo` is a weather station in ESPHome with all six parts.

A DS18B20 (1-Wire; several can share a pin) and a DHT22 or DHT11 sit on a GPIO:
`{id: sonde, type: ds18b20, pin: GPIO4}`. The emulator plays their timing from the
virtual clock, so a firmware's own bit-banging reads them as on hardware.

An e-paper screen sits on a SPI bus, with its chip select and data/command pins:

```yaml
buses:
  spi0: {type: spi, mosi: GPIO1, sclk: GPIO0}
parts:
  - {id: papier, type: epaper, bus: spi0, pins: {cs: GPIO10, dc: GPIO3}}
```

### LEDs, relays, strips and other outputs

The parts the firmware drives: `led` (on a pin or a PWM channel), `rgb_led`, `ws2812`,
`relay`, `servo`, `buzzer`, and `lcd1602` on I2C. A `pir` motion sensor is an input
the scenario drives, like a switch.

```yaml
parts:
  - {id: pir, type: pir, pin: GPIO3}
  - {id: ruban, type: ws2812, pin: GPIO0, count: 8}
  - {id: relais, type: relay, pin: GPIO4}
  - {id: rgb, type: rgb_led, pins: {red: GPIO1, green: GPIO2, blue: GPIO5}}
checks:
  - output of ruban within 2s after pir.motion
```

The emulator tells each GPIO level, PWM duty and RMT transmission of the firmware
([ADR 0017](docs/adr/0017-outputs.md)). The run's timeline has a line for each change
(`output  ruban 8 of 8 lit, #ff9933`), the web UI shows the colours, and the energy
model counts what the parts draw. `examples/veilleuse` is a night light in ESPHome.

### More inputs, analog sensors and a greenhouse

Modules with a digital output are inputs the scenario drives like the PIR:
`vibration_sensor`, `touch_sensor`, `flame_sensor` (active low), `tilt_switch` (with
its pull) and `sound_sensor`. Analog sensors sit on an ADC pin and follow the world:
`soil_moisture`, `rain_sensor`, `mq2` (the world's `gas`) and `mq135` (its `co2`); the
`scd40` reads CO2, temperature and humidity on I2C; a `solenoid_valve` is an output.

```yaml
parts:
  - {id: sol, type: soil_moisture, pin: GPIO0}
  - {id: air, type: scd40, bus: i2c0}
  - {id: vanne, type: solenoid_valve, pin: GPIO10}
```

```yaml
world:
  soil_moisture: {points: {"00:00": 55 %, "day 8 00:00": 22 %}}
  co2: {mean: 700 ppm, swing: 300 ppm, peak: "06:00"}
checks:
  - sensor.serre_connectee_humidite_du_sol follows world.soil_moisture within 1 %
```

A part that acts changes what the sensors read ([ADR 0022](docs/adr/0022-parts-act-on-the-world.md)):
a `water_pump` wets the soil, a `heater` warms the air, a `fan` cools it. `effect` is the
change in a minute at full power, and the world slowly comes back to the scenario's value:

```yaml
parts:
  - {id: sol, type: soil_moisture, pin: GPIO0}
  - {id: pompe, type: water_pump, pin: GPIO10, effect: 20 %}
```

A load can be behind a relay or a MOSFET, as on the bench
([ADR 0023](docs/adr/0023-wires-between-parts.md)): `through` names the switch and its output
(`no`, `nc`, or `k1` to `k8` on a relay board):

```yaml
parts:
  - {id: relais, type: relay, pin: GPIO10}
  - {id: pompe, type: water_pump, through: relais.no}
  - {id: carte, type: relay_board, pins: {in1: GPIO4, in2: GPIO5}}
  - {id: volet, type: cover_motor, through: {up: carte.k1, down: carte.k2}}
```

When pins run out, `through` also goes through resistors, transistors, a 74HC595, and the I2C
expanders, which read as well ([ADR 0029](docs/adr/0029-logic-and-expanders.md)):

```yaml
parts:
  - {id: extension, type: mcp23017, bus: i2c0}
  - {id: voyant, type: led, through: extension.a0}
  - {id: bouton, type: push_button, pull: up, through: extension.b0}
  - {id: mesures, type: ads1115, bus: i2c0}
  - {id: sol, type: soil_moisture, through: mesures.a0}
```

An `hcsr04`, an `hx711` scale, a `keypad`, a `tm1637`, a `yf_s201` flow meter and an `sct013`
clamp are played by the emulator itself ([ADR 0030](docs/adr/0030-parts-that-answer.md)). An
`sd_card` starts with the files of a folder of the project (`files: carte`), and the run's folder
has what the firmware left on it.

`examples/serre-connectee` waters a greenhouse in ESPHome when its soil is dry and it
does not rain.

### Parts on a UART

A `pzem004t` mains meter (Modbus, the world's `power`), a `gps`, a `dfplayer` MP3
player and a `nextion` screen talk to the firmware on a UART; UART0 keeps the log.
The emulator answers them from tables, at the speed of the firmware.

```yaml
parts:
  - {id: compteur, type: pzem004t, uart: 1, pins: {rx: GPIO18, tx: GPIO17}}
  - {id: ecran, type: nextion, uart: 2, pins: {rx: GPIO16, tx: GPIO15}}
checks:
  - 'display of ecran shows "t0: 450 W" at end'
```

`examples/atelier` is a workshop meter on an ESP32-S3.

### Motors and remote controls

`stepper_a4988`, `stepper_uln2003` and `dc_motor` (a L298N channel) follow the pins
the firmware drives; `ir_transmitter` and `rf_transmitter` decode the NEC and RC
Switch codes it sends through the RMT (`output of tv within 2s after bouton_tv.press`).
`examples/salon` has both.

### An RFID reader

An `rc522` on a SPI bus reads the cards listed under its `cards`; the scenario holds
one to it with `present_<card>` and takes it away with `remove`.

```yaml
parts:
  - {id: lecteur, type: rc522, bus: spi0, pins: {cs: GPIO7}, cards: {alice: DE-AD-BE-EF}}
events:
  - {at: day 1 08:05, do: lecteur.present_alice}
```

`examples/badge` opens a door's strike for Alice's card.

### Remote control receivers

`ir_receiver` and `rf_receiver` hear the codes listed under their `codes` (NEC
`NEC 0x00FF 0x45`, or the bits of an RC Switch code); the scenario sends one with
`receive_<code>`. On the ESP32-C3, give each ESPHome `remote_receiver`
`rmt_symbols: 48`: the two receive channels share two RAM blocks.
`examples/telecommande` has both.

### Several devices

A folder with a `system.yaml` holds several projects, one per device; `domiot run`
plays them on one virtual clock, each on its own emulator, with one Mosquitto and one
Home Assistant, so that they talk to each other as at home:

```yaml
format: 1
name: maison
devices: [detecteur, eclairage]      # folders, each a domIOT project
services:
  home_assistant: {config: home-assistant}
```

Each device plays its own scenario of the same name (same start and duration); a
check may wait for another device's action, `after detecteur/pir.motion`. Each
device's log is in its own folder of the run. `examples/maison`: a motion detector
and, on another ESP32-C3, the light that follows it through Home Assistant. Radios
between devices (LoRa, nRF24) come later.

### An Arduino Uno, Nano or Mega

`domiot new blink --firmware arduino --chip uno` (or `nano`, `mega`) makes a C++ project for
an Arduino board: a button on D7 lights the LED on D8. Pins have their printed names (`D13`,
`A0`), and the board works at 5 V. The parts, the scenarios and the studio are the same as
on an ESP32; there is no network, so no MQTT and no Home Assistant. The emulator is
[domiot-avr](emulators/avr/README.md)
([ADR 0025](docs/adr/0025-arduino-avr.md)).

### A Raspberry Pi Pico

`domiot new blink --firmware arduino --chip pico` makes a C++ project for a Pico, with Earle
Philhower's Arduino core: a button on GPIO14 lights the LED on GPIO15. Both cores and the state
machines run; there is no network. Each I2C, SPI and serial port of the chip takes some pins
only, and `domiot check` says which. The emulator is [domiot-rp2040](emulators/rp2040/README.md)
([ADR 0027](docs/adr/0027-raspberry-pi-pico.md)).

### On the real board

In the studio, "Send to my board" builds the program and writes it on the board plugged in over
USB, from the browser (Chrome, Edge, or Firefox 151 and later, on a computer): ESP32, ESP32-S3,
ESP32-C3, ESP8266, Arduino Uno, Nano, Pro Mini and Mega. For a Pico it gives the `.uf2` file to
copy. A connected project asks for your Wi-Fi first, and your files are not changed. Then the
dialog shows what the board prints.

The ESP8266 (`--firmware arduino --chip esp8266`, NodeMCU v2 or WEMOS D1 mini) is built and
sent, but not simulated ([ADR 0028](docs/adr/0028-real-boards.md)).

### A Minitel on a classic ESP32

The `esp32-devkitc-v4` board runs a classic ESP32 (`qemu-system-xtensa`). A `minitel`
part on one of its UARTs shows the Vidéotex pages the firmware writes, and sends the
keys a scenario presses or you type in the web page:

```yaml
board: esp32-devkitc-v4
parts:
  - {id: minitel, type: minitel, uart: 2, pins: {rx: GPIO16, tx: GPIO17}}
```

```yaml
events:
  - {at: "day 1 18:10", do: minitel.key_1}
  - {at: "day 1 18:10:01", do: minitel.envoi}
checks:
  - 'display of minitel shows "Lampe du salon : allumée" within 30s after minitel.envoi'
```

`examples/minitel` shows Home Assistant's states and switches a lamp over MQTT
([ADR 0018](docs/adr/0018-classic-esp32-and-minitel.md)).

### A voice assistant on an ESP32-S3

The `esp32-s3-devkitc-1` board runs an ESP32-S3 (`qemu-system-xtensa`), on the
emulated Ethernet (ESPHome's `ethernet: type: OPENETH`). A `microphone` part hears the
WAV files the scenario says, a `speaker` part keeps what the firmware plays, and
`assist` starts Whisper and Piper in Docker for Home Assistant's Assist:

```yaml
board: esp32-s3-devkitc-1
parts:
  - {id: micro, type: microphone, pins: {ws: GPIO45, sck: GPIO17, sd: GPIO16},
     sounds: {allume: sons/allume-la-lumiere.wav}}
  - {id: haut_parleur, type: speaker, pins: {ws: GPIO45, sck: GPIO17, din: GPIO15}}
services:
  home_assistant: {config: home-assistant, watch: [light.lumiere], assist: {language: fr}}
```

```yaml
events:
  - {at: "day 1 20:05", do: bouton.press, for: 1s}
  - {at: "day 1 20:05:01", do: micro.say_allume}
checks:
  - ha_state of light.lumiere within 60s after micro.say_allume
  - output of haut_parleur within 90s after micro.say_allume
```

The answer is saved as `speaker-haut_parleur.wav` in the run's folder. The first run
downloads Whisper's and Piper's models. `examples/assistant-vocal` is the whole
assistant in ESPHome ([ADR 0019](docs/adr/0019-esp32-s3-and-voice.md)).

### From a Wokwi circuit

`domiot import-wokwi diagram.json` writes a `domiot.yaml` from a Wokwi project: the
board (17 of Wokwi's ESP32, ESP32-S3 and ESP32-C3 boards, the Arduino Uno, Nano
and Mega, the Pi Pico and Pico W), and each part it knows (LEDs, buttons,
 switches, potentiometers, joystick, encoder, relays, servo, buzzer, WS2812, the
common sensors, and the I2C and SPI screens), on the GPIO its wires reach. It says what it left out. The firmware next to the diagram becomes the
project's (`platformio.ini`, an ESP-IDF `CMakeLists.txt`, an ESPHome YAML); for a bare
`sketch.ino`, give the merged image as `firmware.bin`. Then add a scenario.

### Plain ESP-IDF, or a ready flash image

A firmware written with ESP-IDF alone, without Arduino or PlatformIO, is an ESP-IDF
project folder. domiot builds it with `idf.py build`, in your ESP-IDF shell if `idf.py`
is on the PATH, else in the ESP-IDF image it pins (`espressif/idf:v5.5.7`, with
Docker), and merges the images listed in `build/flasher_args.json`:

```yaml
firmware:
  idf: firmware      # the folder with the project's CMakeLists.txt
```

A firmware built elsewhere can be given as one merged flash image (`esptool
merge-bin`, ESPHome's `firmware.factory.bin`):

```yaml
firmware:
  binary: firmware.bin
```

`examples/veilleuse-idf` is a night light in plain ESP-IDF.

### In your CI (GitHub Action)

The repository is a GitHub Action: it installs domiot and the emulator it pins,
builds the firmware, plays a scenario and fails the job when a check fails. The run's
logs are uploaded as an artifact, and the checks go to the job's summary.

```yaml
jobs:
  simulate:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
      - uses: Arysis/domIOT@v0.2.0
        with:
          project: .                 # where domiot.yaml is
          scenario: semaine          # optional: the scenario's file name
          tools: platformio          # what your build needs (or esphome==2026.11.3)
```

Other inputs: `days`, `flash` (a ready image instead of building), `args` (more
options for `domiot run`), `out` and `artifact`. Use a release tag or a commit SHA.

### Watch and drive a run in your browser (web UI)

```console
$ domiot run examples/boite-aux-lettres --ui
```

The run opens in your browser, paused: press **Play**. The page shows the simulated
time, the parts (click **open** on `reed_trappe` to post a letter at that moment), the
battery's curve, the timeline of wake-ups, MQTT messages and Home Assistant
notifications, the serial console, and the checks at the end. Pause, the speed
(real time, a minute or an hour per second, as fast as possible) and "Run until
day 2 10:00" are at the top. At the end of the scenario the page pauses and offers more
days (its daily events go on) or the end of the run. The page only talks to the run, on 127.0.0.1, with the
run's token (M5, [ADR 0012](docs/adr/0012-api-security.md)); `domiot ctl ui` prints its
link again, `--no-browser` does not open it.

### Drive a run (control API)

`domiot run --api` opens a local WebSocket API for the run (M4,
[ADR 0012](docs/adr/0012-api-security.md)): on 127.0.0.1 only, with a token that only
you can read, in `api.json` in the run's folder. From another terminal, `domiot ctl`
drives the project's latest run:

```console
$ domiot run examples/boite-aux-lettres --api --paused
$ domiot ctl state --project examples/boite-aux-lettres       # time, chip, battery, next actions
$ domiot ctl run-until day 1 10:00 --wait --project examples/boite-aux-lettres
paused at day 1 10:00:00.000
$ domiot ctl trigger reed_trappe.open --project examples/boite-aux-lettres
$ domiot ctl speed 60 --project examples/boite-aux-lettres    # a simulated minute per second
$ domiot ctl resume --project examples/boite-aux-lettres
```

`domiot ctl events` follows the run's log, `pause` and `stop` do what they say. With
`--actions api` the scenario's part actions wait for the client, which plays them
itself (`tests/e2e/api_drive.py` is such a client). Scripts can use
`domiot.api.Client`, or any WebSocket client: the messages are in
[ADR 0003, M4 as built](docs/adr/0003-mvp.md#amended-on-2026-12-10-m4-as-built).

## Contributing

Contributions are welcome, especially new parts (sensors, displays, actuators).
Read [CONTRIBUTING.md](CONTRIBUTING.md). All commits must be signed off (DCO).

## License

[AGPL-3.0](LICENSE) for this repository: you can use, change and share domIOT, also
commercially, but whoever distributes a changed version, or lets others use one over a
network, gives them its source code. **Your projects are yours**: the
[examples](examples/) and what `domiot new` writes are under
[Apache-2.0](examples/LICENSE), and running a firmware in domIOT asks nothing of it.
Versions before 2026-12-24 stay under Apache-2.0
([ADR 0021](docs/adr/0021-agpl.md)). The QEMU fork that emulates the ESP32 is a separate
repository under GPL-2.0; domIOT runs it as a separate process.
