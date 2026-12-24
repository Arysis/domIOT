# 0023. Wires between parts, and the breadboard

- Status: Accepted
- Date: 2026-12-24

## Context

A part's signal pin could only go to a GPIO. On the bench a GPIO never feeds a pump: it drives
a relay or a MOSFET, and that feeds the pump. People also build on a breadboard, where a wire
goes from hole to hole. A general circuit solver (every net, every current) would be far more
than domIOT needs: it simulates what the firmware sees and what a person sees.

## Decision

- Some types are switches, with `outputs` in `parts.yaml`: the relays (`no`, `nc`), the relay
  board (`k1` to `k8`), the MOSFET module and the solid state relay (`out`). Some are loads
  (`load: true`): pumps, valves, heaters, motors, lamps, locks.
- A load's pin goes to a GPIO (`pin`, `pins`) or behind a switch: `through: relais.no`, or
  `through: {up: carte.k1, down: carte.k2}` by role. `domiot check` wants one or the other.
- The run hands the load what its switch gives, at the same instant: fully on or off, or the
  duty of a MOSFET. `active` is about the level of a GPIO: behind a switch, powered is on.
- The C++ example of a load behind a switch drives the switch's pin, at the switch's levels.
- The breadboard is a drawing: its place, and the jumper wires, are in `editor.json`. The studio
  works out what the holes join and writes the same `pin`, `pins`, buses or `through` as a wire
  drawn straight. `domiot.yaml` says what is connected, not through which hole; a run, a check
  or a person who edits the YAML does not need the breadboard.
- The studio still draws the supply wires by itself; from a part in the breadboard they go to its
  + and - lines. It warns when the holes join two supplies, two GPIOs, or a supply and a signal.

## Consequences

- One level: a switch does not feed another switch, and the load's own supply is not drawn.
- No voltage or current goes through these wires: a pump that is too big for its MOSFET runs.
- The ESP32 board itself stays beside the breadboard, it does not plug into it.
- Resistors, transistors and logic chips as parts of their own would need nets in `domiot.yaml`.
