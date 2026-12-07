# Example: connected mailbox

- `domiot.yaml`: the board, the parts and how power flows.
- `scenarios/semaine.yaml`: one simulated week with daily mail and three grey days.
- `firmware/`: the mailbox firmware for the ESP32-C3 (PlatformIO, Arduino 2, 3 or 4).

## Wiring

| Part | Pin | Notes |
|---|---|---|
| Flap reed switch | GPIO5 | Switch to 3V3, 100 kΩ to ground |
| Door reed switch | GPIO3 | Switch to 3V3, 100 kΩ to ground |
| Battery divider (2 × 100 kΩ) | GPIO4 (ADC1) | Midpoint of the divider; the firmware multiplies by 2 |
| Status LED | GPIO10 | With its resistor; GPIO8 drives the RGB LED of the DevKitM-1 |

Why these pins:

- Only GPIO0 to GPIO5 can wake an ESP32-C3 from deep sleep.
- GPIO2, GPIO8 and GPIO9 are strapping pins. GPIO2 must be high at reset
  ([ESP32-C3 datasheet](https://www.scs.stanford.edu/~zyedidia/docs/pcb/esp32_c3_datasheet.pdf)
  v1.2, table 4): a switch with a resistor to ground on GPIO2 can stop the chip from booting.
- An input with no resistor floats and wakes the chip at random. The firmware enables the
  internal pull-downs and ESP-IDF keeps them during deep sleep, but the external 100 kΩ
  resistors keep the level stable on long wires.

## Behaviour

- Wakes up when the flap or the door opens, and every 6 hours to report the battery.
- A flap or door left open is not armed as a wake-up source, otherwise the chip would wake
  up again at once, in a loop, until the battery is empty. It is checked again every
  10 minutes instead.
- An event that could not be sent (no Wi-Fi, no broker) is kept in RTC memory and sent at
  the next attempt: 15 minutes later, then 30, 60 and 120.
- Lines starting with `[domiot]` on the serial port are stable, for automated tests:
  `wake=gpio|minuterie|demarrage`, `event=courrier|releve|batterie|demarrage`,
  `mqtt=ok|echec ...`, `sleep=<seconds> gpio_mask=... open=0|1 pending=...`.

In the emulator the firmware joins the simulated Wi-Fi and publishes to the Mosquitto broker
on the host side (`192.168.4.2`).
