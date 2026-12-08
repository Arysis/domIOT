# Reference bench: the simulator against a real board

A simulator is only credible if it is compared with the real thing. Some faults are
invisible in the emulator: a strapping pin held low at reset, or an input left floating.
At each release, the same three scenarios run on a real board and in the simulator.
Their serial logs and the current they draw are then compared.

## Hardware (about 15 €)

| Item | Why |
|---|---|
| ESP32-C3-DevKitM-1 | The board that domIOT simulates |
| INA219 module (I2C) | Current during active phases: Wi-Fi bursts reach about 335 mA |
| Multimeter with a µA range | Current in deep sleep: about 5 µA for the chip alone, more for a development board |
| 2 reed switches and a magnet, or two wires | Flap and door |
| 4 resistors of 100 kΩ | Two pull-downs, and the battery divider |
| 5 V supply, or the 18650 with its charger | Power with the USB cable unplugged while measuring |

Wiring: the table in [the mailbox example](../examples/boite-aux-lettres/README.md).
Flap on GPIO5, door on GPIO3, each switching to 3V3, with a 100 kΩ pull-down to ground.
The divider goes on GPIO4.

## Firmware

The firmware is the same as in the simulator: `examples/boite-aux-lettres/firmware`,
built with the same core (espressif32 8.0.0). Only the Wi-Fi network and the MQTT broker
change, in the environment `real`: copy `secrets.example.ini` to `secrets.ini`, fill in
your network, its password and your broker, then build with `pio run -e real`. Git
ignores `secrets.ini`, and the firmware refuses to build `real` without it.

## Three scenarios

Record the serial log of each run, at 115200 baud, from power-on to the last line.

1. **Mail, then collection.** Power on. Wait for `[domiot] deep sleep`. Open the flap for
   2 s and close it. Wait for the next `deep sleep`. Open the door for 2 s and close it.
2. **Door left open.** Power on. Open the door and leave it open for 15 minutes. You
   should see one `event=releve`, then `sleep=600 ... open=1` and a quiet check after
   10 minutes, not a loop of wake-ups. Then close the door.
3. **Broker down.** Stop the MQTT broker. Open the flap for 2 s. You should see
   `mqtt=echec broker` and then `sleep=900`. Start the broker again: 15 minutes later,
   the mail is sent with `"echecs":1`.

Run the same scenarios in the simulator: the end-to-end tests of this repository
([`tests/e2e/mailbox_sleep.py`](../tests/e2e/README.md)), or `domiot run` with a
scenario that does the same; its `serial.log` has every line. Then compare the logs:

```console
domiot compare-logs simulateur.log carte.log
```

The command compares the `[domiot]` lines in order. It tolerates 1 s of difference on
sleep durations (`--sleep-tolerance`), because a real board computes them from its own
clock.

## Current

| Measure | How | Use |
|---|---|---|
| Deep sleep | Multimeter in series on the supply, µA range, after `deep sleep` | `board_overhead_ua` in the board file (current of the board minus 5 µA for the chip) |
| One wake-up with Wi-Fi and MQTT | INA219 sampled every 1 ms or faster, from wake-up to `deep sleep` | Charge in mA·s per wake-up, against the simulator's energy report |

## Results

| Date | domIOT | Board | Scenario 1 | Scenario 2 | Scenario 3 | Deep sleep | Wake-up |
|---|---|---|---|---|---|---|---|
| | | | | | | | |
