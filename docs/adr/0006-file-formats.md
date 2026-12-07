# 0006. File formats

- Status: Accepted
- Date: 2026-12-06, completed 2026-12-07 after the code review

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

## Consequences

Adding a part type means editing `parts.yaml` and running `tools/gen_schemas.py`.
Adding a board means one YAML file, written from the chip datasheet and the board's
user guide, with the source of each pin role in a comment.
