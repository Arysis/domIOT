# Contributing to domIOT

Thank you! Contributions in English or French are welcome in issues; code, comments and
reference docs are in English.

## Ground rules

- **Sign off every commit** (Developer Certificate of Origin): `git commit -s`.
  This certifies you wrote the change or have the right to submit it under Apache-2.0.
- Follow the [code of conduct](CODE_OF_CONDUCT.md).
- Important design changes start with an [ADR](docs/adr/) in a pull request.

## Development setup

```console
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
domiot check examples/boite-aux-lettres
```

## Adding a part (once the core exists)

Every part needs:

1. a description file (pins, bus, voltages, current per state),
2. a Python class implementing the events it needs (`on_pin`, `on_i2c`, …),
3. a unit test with a fake bus,
4. the source of its values (datasheet link or measurement) and its known error,
5. an example using it.

## Emulator changes

Changes to the ESP32 emulator go to the separate QEMU fork repository (GPL-2.0), never here.
