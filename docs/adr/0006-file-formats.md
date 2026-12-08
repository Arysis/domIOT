# 0006. File formats

- Status: Accepted
- Date: 2026-12-06, completed 2026-12-07 after the code review and 2026-12-08 after the
  phase 1 review

## Decision

- A project is a folder with `domiot.yaml`, the firmware (or a path to it), a
  `scenarios/` folder and optionally a `parts/` folder for custom parts.
- Keys are in English, like ESPHome.
- Every file carries `format: 1`. Future versions migrate older files automatically.
- Files are validated by JSON Schemas in [`schemas/`](../../schemas/), which also gives
  autocompletion in editors.

### Added after the code review of 2026-12-07

- **YAML 1.2, not 1.1.** Files are read with the YAML 1.2 core schema
  ([`yaml12.py`](../../src/domiot/yaml12.py)): `at: 10:12` stays the text `10:12`
  (YAML 1.1 reads the number 612), dates stay text, and `on`, `yes` or `no` are not
  booleans. A key written twice is an error, not a silent overwrite.
- **The catalogue is the source of truth.** Part types, their parameters, scenario actions
  and readable quantities live in [`data/parts.yaml`](../../src/domiot/data/parts.yaml).
  `schemas/project.schema.json` is generated from it by `python tools/gen_schemas.py`
  (one strict sub-schema per type, so a misspelt parameter is an error); a test fails
  when the file is out of date.
- **One description file per board** in [`data/boards/`](../../src/domiot/data/boards/):
  pins that exist, flash and console pins, strapping pins and the level they need at
  reset, wake-up and ADC pins, what the board itself wires (RGB LED, BOOT button), power
  rails, and the chip's current draw. `emulated: false` marks a board that is known but
  cannot run yet.
- **Scenario grammar, written now** ([`scenario.py`](../../src/domiot/scenario.py)):
  - `at`: `day 3 18:00`, `18:00` or a duration such as `2h`. Clock times are in the time
    zone of `start`, day 1 is the date of `start`.
  - `every`: `day at 10:12`, `monday at 08:00` (needs `start`) or a duration.
  - checks: `batterie.voltage > 3.3 V always`, `... at end`, `... at day 3 12:00`, and
    `ha_notification within 30s after reed_trappe.open` (or `mqtt_message`). The unit is
    the catalogue's, or the same with a prefix (`3300 mV`).
- **Time is an integer number of nanoseconds** everywhere in the core, like QEMU's
  virtual clock. Seconds or days only appear in messages.
- **`domiot check` checks the meaning, not only the shape.** Errors mean the project
  cannot run as written; warnings point at something that runs in the simulator but is
  risky on the real board (a strapping pin, the board's RGB LED, the serial console,
  ADC2 on the ESP32-C3). Every message carries its file and line. `--strict` fails on
  warnings too.

### Added on 2026-12-07, second round

- **One convention for physical values: the unit is in the value, never in the key.** A
  value is text, a number then its unit, as printed on the part: `capacity: 3000 mAh`,
  `r_top: 1 Mohm`, `capacitor: 100 nF`, `power: 1 W`, `tilt: 30 deg`, the same as in the
  scenario checks (`batterie.voltage > 3.3 V always`). Any prefix of the unit is accepted
  (`3 Ah` is `3000 mAh`); prefixes are n, u (or µ), m, k and M, so `mohm` is a milliohm
  and `Mohm` a megohm. [`units.py`](../../src/domiot/units.py) reads them; the catalogue
  gives each parameter its unit and range, `domiot check` refuses a number without its
  unit, a unit of the wrong kind (`3000 V` for a capacity) and a value out of range. The
  board files follow the same rule (`deep_sleep: 5 uA`). Counts and identifiers stay plain
  numbers (`address: 0x36`).
- **Power links are structured.** Each power part declares its ports in the catalogue
  (`in`, `out`, or `both` for a battery), and `power:` lists links from an output to an
  input: `{from: panneau, to: chargeur}`, `{from: chargeur.bat, to: batterie}`,
  `{from: regulateur, to: board.3v3}`, with an optional current limit (`limit: 500 mA`).
  The port can be left out when only one fits. A rail must be one that the board file
  declares. Once a project describes its power, a power part left out of every link is a
  warning.
- **Home Assistant configuration** lives in the project folder: `services:
  home_assistant: {config: home-assistant}` points at a folder with `configuration.yaml`.

### Added after the phase 1 review (2026-12-08)

- **A named time zone.** `timezone: Europe/Paris` in a scenario reads its clock times
  (`day 3 18:00`, `every day at 10:12`) in that zone, with its daylight saving time, as
  Home Assistant does: `every day at 10:12` stays at 10:12 on the wall clock, and the
  day of the change lasts 23 or 25 hours. A clock time that does not exist that day (the
  hour skipped in spring) comes one hour later; one that comes twice (in autumn) is
  taken the first time. With `timezone`, `start` may leave out its offset; if it gives
  one, it must be the zone's on that date. Without `timezone`, the offset of `start`
  holds for the whole run, as before. Windows has no time zone database: the `tzdata`
  package comes with domiot there.
- **The Wi-Fi network of the simulation.** `wifi: {ssid: MaBox, channel: 6}` in
  `domiot.yaml` names the emulator's access point (the environment variables
  `DOMIOT_WIFI_SSID` and `DOMIOT_WIFI_CHANNEL` of DomIOT-qemu), so that a firmware built
  for that network finds it. The access point is open: `security: wpa2` is refused with
  an explanation until the emulator handles WPA2's handshake. Without `wifi`, the
  emulator's own open access points are there (Espressif, PICSimLabWifi, MasseyWifi).
- **`open` and `close` are about what a switch watches.** For a reed switch,
  `reed_trappe.open` is the flap opening, whatever the contact does. Its `normally`
  says what the contact does while what it watches is closed (at rest): `open`, the
  default, leaves the pin at its pull level until the flap opens; `closed` is the
  opposite. It is not the NO or NC of the switch's datasheet, which is about the magnet:
  a normally open (NO) reed switch whose magnet sits next to it while the door is closed
  has its contact closed at rest, so it is written `normally: closed`.

## Consequences

Adding a part type means editing `parts.yaml` and running `tools/gen_schemas.py`.
Adding a board means one YAML file, written from the chip datasheet and the board's
user guide, with the source of each pin role in a comment.
