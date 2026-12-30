# 0029. Resistors, transistors, shift registers and expanders

- Status: Accepted
- Date: 2026-12-30

## Context

People run out of pins, or put a transistor between a pin and a buzzer. ADR 0023 left these
parts out: a load stood behind one switch, and only a relay or a MOSFET was one. A circuit solver
is still out of the question: domIOT simulates what the firmware sees and what a person sees.

## Decision

- `through` stays the only wire between two parts, and now chains: a GPIO, a resistor, a
  transistor, a relay, a pump. `domiot check` refuses a loop.
- What feeds is of two kinds. A relay, a MOSFET or a transistor gives a supply or not: behind it,
  powered is on, whatever `active` says. A shift register, an expander or a resistor
  (`logic: true` in `parts.yaml`) gives a level, like a GPIO: `active` counts.
- Expanders also read. A contact (`signal: contact`) goes on a channel of an MCP23017 or a
  PCF8574, an analog part (`signal: analog`) on one of an ADS1115, with the same `through: ext.a0`.
- A `resistor` is in series, and its value gives the current of the LED behind it. Pull-ups and
  pull-downs stay the `pull` and `pull_resistor` of the contacts, dividers stay parts.
- A `transistor` is open or closed, or follows the PWM. Its kind says which level closes it.
- A 74HC595 is clocked edge by edge, so with `shiftOut()`. Our emulators keep the edges of such
  pins instead of telling a PWM (`EDGES` of the part's model).
- The example of an expander or a shift register also deals with what is on it; the studio says
  so for a part behind one. Behind resistors and transistors, a part keeps its own example.

## Consequences

- No gain, no voltage drop, no overload: a transistor too small for its motor runs.
- Not played: the interrupt pins of the expanders, the ALERT pin of the ADS1115, the alarm pin of
  the DS3231, the XSHUT pin of the VL53L0X, the settings of the LD2410's gates, and a 74HC595 on
  the chip's hardware SPI.
- A part on an expander cannot wake the chip.
