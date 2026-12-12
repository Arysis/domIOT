# 0017. Outputs, timed single-wire parts and SPI, over the bridge

- Status: Accepted
- Date: 2026-12-11

## Context

Milestone M9 of [ADR 0015](0015-phase-2.md) adds the parts the firmware drives: LEDs,
an RGB LED, a WS2812 strip, a relay, a servo, a buzzer, plus a PIR sensor (an input)
and a character LCD. The bridge of [ADR 0011](0011-bridge.md) already sends each GPIO
level the firmware sets (`pin`). A dimmed LED, a servo and a passive buzzer are driven
by the LEDC (PWM), which the GPIO output register does not show. A WS2812 strip is
driven by the RMT, which the ESP32-C3 machine of the fork did not model.

## Decision

**The emulator reports, domIOT models.** DomIOT-qemu sends what the chip puts on its
pins; domIOT's part models turn it into what a person sees, hears or measures:

- `pwm` {t, channel, gpios, duty (%), freq (Hz)}: each change of a LEDC channel, with
  the GPIOs the GPIO matrix routes it to (`gpio_out_sel` 45 + channel on the C3);
- `rmt` {t, channel, gpios, tick_ns, symbols}: each RMT transmission, its RAM words
  (hex, 32-bit little-endian, two level/duration pairs each) and the GPIOs it goes
  to (`gpio_out_sel` 51 + channel). The fork's new C3 RMT model plays the
  transmission on the virtual clock: threshold interrupts in wrap mode, the end at a
  zero duration, then the done interrupt.

The hello's features say `pwm` and `rmt`. A model is a class of `domiot/parts/` (the
part contract v1 of [ADR 0016](0016-part-contract-and-i2c.md)) with `level`, `pwm` and
`rmt` handlers, `current()` (A), `state()` and `text()`.

**What changes is an event.** When a part's `text()` changes (`on`, `25 %`,
`8 of 8 lit, #ff9933`, `90 deg`), the run logs an `output` event, shows it in the
timeline and sends it to the web UI. The check `output of <part> within <duration>
after <part>.<action>` asks the firmware to react to the scenario in time.

**Rails.** Each part draws from its rail, 3v3 (through the regulator, like the chip)
or 5v (a boost from the cell, 90 % efficient, on a battery board). The energy model
adds both.

**Inputs and the LCD.** A PIR sensor is a scenario input like a reed switch
(`pir.motion`, `pir.still`). The LCD 16 x 2 or 20 x 4 (HD44780 behind a PCF8574) is an
I2C part: the emulator sends back each byte the firmware writes to the expander, the
model plays the 4-bit protocol and keeps the text, saved as `display-<id>.txt`.

**Timed single-wire parts.** A DS18B20 (1-Wire) and a DHT11 or DHT22 answer the
firmware's bit-banging within microseconds, too fast for a message over the socket.
domIOT sends each one to the emulator (`wire_dev` {gpio, type, rom and temp_raw, or
the DHT's 5 bytes}) at each pause, like the I2C tables. The ESP32-C3's GPIO model
tells the emulator's wire model when the firmware pulls the line low or lets it go
(output enabled and 0), and asks it the line's level when the firmware reads
GPIO_IN. The parts answer from the virtual clock, which also drives the firmware's
delays (icount, the cycle counter, the system timer): reset and presence, read and
write slots, Search ROM, Match ROM, Convert T and the scratchpad with its CRC; the
DHT's 80 us answer and its 40 bits. Several DS18B20 can share a pin.

**SPI.** The fork's ESP32-C3 machine gets a GPSPI2 model: a master transaction
(command, address, data out from W0-W15 or the GDMA channel tied to SPI2) ends at
once and goes to domIOT as an `spi` message {t, bus, data}. domIOT hands the bytes
to the SPI part whose chip select is low, with the level of its D/C pin then (both
known from the `pin` messages, which come in order). Data in reads 0xFF: the first
SPI parts, e-paper screens, only listen. The e-paper model (SSD1680/SSD1681) plays
the RAM windows and counters and shows the black and white RAM at each update.

## Consequences

- A firmware's outputs are tested in CI without hardware: `examples/veilleuse` turns
  on a WS2812 strip and a relay within 2 s of a motion.
- Outputs need `--link bridge`, like the energy model.
- The servo's and the strip's mechanics and light are not simulated beyond their
  state: an angle, colours.
- `examples/station-meteo` reads a DS18B20 and a DHT22 besides its I2C sensors, and
  draws on a 1.54" e-paper screen on SPI.
- SPI parts that answer (an SD card, an ADC on SPI) need data in: a later step.
