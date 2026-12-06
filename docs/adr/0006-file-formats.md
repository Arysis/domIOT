# 0006. File formats

- Status: Accepted
- Date: 2026-12-06

## Decision

- A project is a folder with `domiot.yaml`, the firmware (or a path to it), a
  `scenarios/` folder and optionally a `parts/` folder for custom parts.
- Keys are in English, like ESPHome.
- Every file carries `format: 1`. Future versions migrate older files automatically.
- Files are validated by JSON Schemas in [`schemas/`](../../schemas/), which also gives
  autocompletion in editors.
