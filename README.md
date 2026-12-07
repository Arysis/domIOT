# domIOT

**Simulate a whole connected object before you solder anything:** the real ESP32
firmware, its sensors, its battery and solar panel, its Wi-Fi and MQTT traffic, and
a real Home Assistant — on one shared virtual clock.

> 🇫🇷 **En français :** domIOT simule un objet connecté de bout en bout avant de
> souder quoi que ce soit : le vrai firmware ESP32, les capteurs, la batterie et le
> panneau solaire, le Wi-Fi et MQTT, et un vrai Home Assistant, sur une même horloge
> virtuelle. Voir [docs/fr/presentation.md](docs/fr/presentation.md).

## Status

**Phase 1, milestone M1** ([ADR 0003](docs/adr/0003-mvp.md)). Phase 0 is done
([docs/phase0.md](docs/phase0.md)). `domiot run` plays a scenario on the real firmware
in the emulator, without Mosquitto and Home Assistant yet (M2) and without the energy
model (M3).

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
  subgraph sim[domiot process - Python, Apache-2.0]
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

```console
$ pip install -e . platformio
$ domiot run examples/boite-aux-lettres --days 1 --qemu path/to/qemu-system-riscv32
day 1 00:00:00.105  firmware  wake=demarrage pending=0x09
day 1 00:00:01.675  firmware  wifi=full
day 1 00:00:01.698  firmware  discovery=ok
...
day 1 00:00:01.801  chip      deep-sleep, wakes in 6 h (day 1 06:00:01.800) or when GPIO3/GPIO5 goes high
day 1 06:00:01.859  firmware  wake=minuterie pending=0x08
...
day 1 10:12:00.000  scenario  reed_trappe.open (GPIO5 high)
day 1 10:12:00.058  firmware  wake=gpio pending=0x02
day 1 10:12:00.058  firmware  event=courrier
day 1 10:12:00.149  mqtt      domiot/boite_aux_lettres/etat (retained) {"evenement":"courrier","courriers":1,...
...
Done: 1 day(s) simulated in 1 min 57 s (x735 faster than real time).
```

A small MQTT broker built into domiot stands in for Mosquitto on `127.0.0.1:1883` (the
firmware's `192.168.4.2`). If that port is already taken, by a broker on your PC or by
another run, domiot refuses to start: the simulated mailbox would publish into it with
the same topics as the real one. Idle time passes at once while the firmware's network
is quiet (`--idle real` keeps it in real time); serial lines and messages carry the
simulated time at which the firmware sent them ([the run's log](docs/run-log.md)).

`domiot build` alone builds the firmware into one 4 MB flash image, at the addresses
PlatformIO's upload uses (`.domiot/build/<environment>/flash.bin`). `--flash` takes a
ready merged image instead (esptool or `idf.py merge-bin`, ESPHome's
`firmware.factory.bin`), `--serial` prints every serial line, `domiot run --help` lists
the rest. `domiot compare-runs A B` tells whether two runs are the same. The CI job
`run` plays the example's week twice on every pull request, checks it with
`tests/e2e/check_run.py` (in under 5 minutes) and compares the two runs.

## Contributing

Contributions are welcome, especially new parts (sensors, displays, actuators).
Read [CONTRIBUTING.md](CONTRIBUTING.md). All commits must be signed off (DCO).

## License

Apache-2.0 for this repository. The QEMU fork that emulates the ESP32 is a separate
repository under GPL-2.0; domIOT runs it as a separate process.
