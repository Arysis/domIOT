# Example: connected mailbox

- `domiot.yaml`: the board, the parts and how power flows.
- `scenarios/semaine.yaml`: one simulated week with daily mail and three grey days.
- `firmware/`: the mailbox firmware for the ESP32-C3 (PlatformIO, Arduino 2, 3 or 4).
- `home-assistant/`: the Home Assistant configuration that sends the "new mail"
  notification.

## Wiring

| Part | Pin | Notes |
|---|---|---|
| Flap reed switch | GPIO5 | Switch to 3V3, 100 kΩ to ground |
| Door reed switch | GPIO3 | Switch to 3V3, 100 kΩ to ground |
| Battery divider (2 × 1 MΩ) | GPIO4 (ADC1) | Midpoint of the divider, 100 nF to ground; the firmware multiplies by 2 |
| Status LED | GPIO10 | With its resistor; GPIO8 drives the RGB LED of the DevKitM-1 |

Why these pins:

- Only GPIO0 to GPIO5 can wake an ESP32-C3 from deep sleep.
- GPIO2, GPIO8 and GPIO9 are strapping pins. GPIO2 must be high at reset
  ([ESP32-C3 datasheet](https://www.scs.stanford.edu/~zyedidia/docs/pcb/esp32_c3_datasheet.pdf)
  v1.2, table 4): a switch with a resistor to ground on GPIO2 can stop the chip from booting.
- An input with no resistor floats and wakes the chip at random. The firmware enables the
  internal pull-downs and ESP-IDF keeps them during deep sleep, but the external 100 kΩ
  resistors keep the level stable on long wires.

The battery divider is always connected, so it drains the cell all the time: about 2 µA
with 2 × 1 MΩ, against 21 µA with 2 × 100 kΩ, which is more than the chip itself in deep
sleep. With such high resistors the ADC needs the 100 nF capacitor from GPIO4 to ground
to read a steady value (`domiot check` warns when it is missing).

## Behaviour

- Wakes up when the flap or the door opens, and every 6 hours to report the battery.
- A flap or door left open is not armed as a wake-up source, otherwise the chip would wake
  up again at once, in a loop, until the battery is empty. It is checked again every
  10 minutes instead.
- An event that could not be sent (no Wi-Fi, no broker) is kept in RTC memory and sent at
  the next attempt: 15 minutes later, then 30, 60 and 120.
- The Wi-Fi channel, access point and addresses of the last connection are kept in RTC
  memory: the next wake-up joins that access point directly, without scanning for the
  network or asking for an address (DHCP), which is the most expensive part of a wake-up.
  If that fails within 3 seconds, the firmware scans as usual.
- At start-up the firmware publishes MQTT discovery messages (retained): Home Assistant
  creates the device "Boîte aux lettres" with two sensors, the number of letters waiting
  and the battery voltage.
- Lines starting with `[domiot]` on the serial port are stable, for automated tests:
  `wake=gpio|minuterie|demarrage`, `event=courrier|releve|batterie|demarrage`,
  `wifi=fast|full|echec`, `discovery=ok|echec`, `mqtt=ok|echec ...`,
  `sleep=<seconds> gpio_mask=... open=0|1 pending=...`.

## Simulator and real mailbox

- `pio run -e esp32-c3` (or `esp32-c3-arduino2`, `esp32-c3-arduino4`) builds for the
  simulator: it joins the simulated Wi-Fi and publishes to the Mosquitto broker on the host
  side (`192.168.4.2`).
- `pio run -e real -t upload` builds and flashes the real mailbox. Copy
  `firmware/secrets.example.ini` to `firmware/secrets.ini` first and fill in your Wi-Fi
  and MQTT settings: git ignores that file, so your passwords stay on your computer.

## Home Assistant

1. Install the Mosquitto broker add-on and the MQTT integration (Settings > Devices &
   services > Add integration > MQTT), and create a user for the mailbox.
2. Copy `home-assistant/automations.yaml` into your configuration, or paste its content
   in the automation editor (YAML mode).
3. The automation creates a notification in Home Assistant when the number of letters
   goes up. To get it on your phone, add the `notify.mobile_app_...` action shown in the
   file, with the name of your phone.

In the simulator, domIOT starts Home Assistant with this folder and connects the MQTT
integration to its own broker.
