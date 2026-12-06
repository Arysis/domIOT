# 0005. Part contract

- Status: Accepted
- Date: 2026-12-06

## Decision

Every part (sensor, actuator, display, battery, regulator…) is described on four layers:

| Layer | Question |
|---|---|
| Bus | How does the chip talk to it (GPIO, ADC, PWM, RMT, I2C, SPI, UART, I2S, timed bit-bang)? |
| Electrical | What does it draw, on which rail, at which voltage? |
| Physical | Which quantity of the simulated world does it follow, with which delay and error? |
| Rendering | What does the user see or hear? |

A part = a description file + a Python class reacting to optional events:
`on_pin`, `on_i2c`, `on_spi`, `on_uart`, `on_world`, `wake_at`, `current`, `state`.

## Consequences

Adding a part never requires touching the core or QEMU. Every part cites its source
(datasheet or measurement) and its known error against real hardware.
