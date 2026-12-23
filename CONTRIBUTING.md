# Contributing to domIOT

Thank you! Contributions in English or French are welcome in issues; code, comments and
reference docs are in English.

## Ground rules

- **Sign off every commit** (Developer Certificate of Origin): `git commit -s`.
  This certifies you wrote the change or have the right to submit it under this
  repository's license: AGPL-3.0, or Apache-2.0 for `examples/` and `domiot new`'s files.
  The **DCO** check of each pull request verifies it; a forgotten sign-off is fixed with
  `git rebase --signoff origin/main` and a force-push.
- Follow the [code of conduct](CODE_OF_CONDUCT.md).
- Important design changes start with an [ADR](docs/adr/) in a pull request.

## AI-assisted contributions

AI assistants are welcome as tools; the responsibility stays with a person.

- A person submits the change, signs off every commit and answers for it in review.
  An AI cannot certify the Developer Certificate of Origin, so its own commits are
  signed off by the person who submits them (for example `git rebase --signoff`, or a
  squash merge whose message carries the person's `Signed-off-by:`). The DCO check
  shows such commits as warnings, as a reminder for whoever merges.
- Name the tool in a trailer, for example `Co-Authored-By: Claude <noreply@anthropic.com>`
  or `Assisted-by: <tool>`.
- The person has read the whole change and it is tested like any other.
- Changes for the QEMU fork follow the fork's own rules: QEMU itself refuses AI-generated
  code (see [ADR 0002](docs/adr/0002-emulator.md)).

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
