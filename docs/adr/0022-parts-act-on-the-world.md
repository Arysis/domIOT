# 0022. Parts act on the simulated world

- Status: Accepted
- Date: 2026-12-24

## Context

The world (temperature, soil moisture…) followed the scenario alone: a pump could run for
an hour, the soil sensor read the same. A program that waters until the soil is wet never
ended its loop. The maintainer wants to try such a program whole, without a physical model
of a room or a drone: only what the electronics see.

## Decision

- A part can have an `effect`: how much it changes one quantity in a minute at full power
  (at PWM 50 %, half of it). The quantity is fixed by the type: the pump and the solenoid
  valve wet the soil, the heater warms the air, the fan and the Peltier module cool it, the
  humidifier raises the humidity, the LED strip adds light.
- The change comes on top of the scenario's value and fades with a time constant: 30 minutes
  for the air, 12 hours for the soil. Light is there at once, while the strip is on. The result
  stays in the quantity's limits (100 % of moisture), and what is beyond is lost.
- It is an exact formula of the time, not a step by step sum: `World.at(t)` answers for a
  future wake-up too, and the same run gives the same values.
- A value a person sets by hand during a run wins: what the parts did before is forgotten.
- The new types have a non-zero default. The solenoid valve existed: its default is 0, so
  the runs of today do not change. So is the LED strip's: whether it lights the sensor depends
  on where it is.
- A part that moves by itself (a shutter) is stepped at the run's pauses, every 100 ms while
  the chip is awake if it has limit switches, and drives those input pins.

## Consequences

- One value for the whole project: two pots with two pumps share their soil moisture.
- It is not physics: a fan can cool below the air it blows. `effect` is a setting to match what
  a person measured, or 0.
- A sensor is refreshed every 10 seconds while the chip is awake (ADR 0016), so it sees the
  effect with that delay.
- The relay or MOSFET in front of a pump is not wired to it: the pump's pin is the GPIO that
  commands it. Wires between parts are for later.
