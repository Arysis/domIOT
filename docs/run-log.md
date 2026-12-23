# The log of a run

`domiot run` writes one folder per run (`.domiot/runs/<scenario>-<date>/`, or `--out`):

| File | Content |
|---|---|
| `events.jsonl` | Every step of the run, one JSON object per line (below) |
| `serial.log` | Every line the firmware wrote on its UARTs, with its simulated time |
| `qemu.log` | QEMU's own messages (warnings, errors); the serial lines are not in it |
| `energy.csv` | The energy model's battery curve (M3b): at the start, then every simulated hour, `t_ns`, `time`, `soc_pct`, `voltage_v` (under load), `load_ma` (what the cell gives), `charge_ma` (what the charger puts in) and `irradiance_wm2` (on the panel, over the hour before, times the scenario's weather). Only with a battery and `--link bridge` |
| `qemu-command.txt` | The QEMU command line, to start the same machine by hand |
| `esp32c3.efuse` | The eFuse file of the run |

The flash image is not copied there: `domiot run` and `domiot build` keep it in
`.domiot/build/<PlatformIO environment>/flash.bin`.

## events.jsonl, format 1

Each line has `t_ns`, the simulated time in nanoseconds since the start of the
scenario, `time` (`day 1 10:12:00.058`), `wall` (the date and time in the scenario's
time zone, when it has a `start`) and `kind`:

| kind | Fields | When |
|---|---|---|
| `start` | `format` (1), `project`, `scenario`, `duration_ns`, `fast_idle`, `link`, `timezone`, `wifi_ssid` | First line |
| `firmware` | `line` | A `[domiot]` line of the firmware (every line with `--serial`) |
| `scenario` | `action`, `pin`, `level` | The scenario changed a pin |
| `world` | `quantity`, `value` | A person set a quantity of the world during the run (the control API's `set`), in its base unit; `null` gives it back to the scenario |
| `chip` | `state`, `wake_deadline_ns`, `wake_gpio_high`, `wake_gpio_low` | The chip falls asleep, and how it can wake up |
| `wake` | `cause` (`timer` or `gpio`), `pins`, `deep` | The chip wakes up: what woke it, as the emulator saw it |
| `mqtt` | `topic`, `payload`, `retain` | The firmware published a message |
| `pin` | `gpio`, `level` | An output pin the firmware drives changed (`--link bridge` only; not shown) |
| `power` | `cpu` (`run`, `sleep`), `radio` (`on`, `off`) | A power state changed (`--link bridge` only; not shown; the energy model's input, M3b) |
| `ntp` | | domiot's NTP server answered the firmware with the simulated date (`wall`) |
| `ha` | `notification_id`, `title`, `message`, `start_up` | The run's Home Assistant created or updated a persistent notification (M2b); `start_up` when it did so before the scenario started (logged at 0) |
| `energy` | `battery`, `soc_start`, `soc_end`, `min_voltage`, `min_voltage_ns`, `wake_charge_mas`, `wakes`, `calibrated` | The energy model's summary (M3b), at the end, before the checks: the cell's charge, its lowest voltage under load, the mean charge of a wake-up at the 3.3 V rail (mA·s), and whether the board's currents were measured on the bench |
| `check` | `check`, `status` (`ok`, `failed`, `later`, `none`), `detail` | A check of the scenario, at the end, before `end` |
| `stall` | `why` | The simulated clock stopped moving (`--stall`): the run stops, without `end` |
| `end` | `real_seconds` | Last line, at the end of the scenario |

`timezone` and `wifi_ssid` are `null` when the scenario has no `timezone` and the
project no `wifi`. A reader ignores the kinds and fields it does not know.

Where the times come from:

- A serial line has the simulated time of its first byte, given by the emulator
  (the `DOMIOT_SERIAL` QMP event of DomIOT-qemu), whatever the time domiot reads it.
- An MQTT message has the simulated time of the firmware's last network packet when
  domiot receives it: the moment it left the chip, within a few milliseconds.
- A scenario action and a sleep have the exact time at which the machine paused.
- A wake-up has the time at which the RTC woke the chip (the `DOMIOT_WAKE` QMP event):
  its alarm, or the scenario action that moved a wake-up pin.
- A Home Assistant notification has the time of Home Assistant's own clock when it
  created it, which follows the simulated clock ([ADR 0014](adr/0014-home-assistant-time.md)):
  within a few milliseconds of the message that caused it.

`format` changes when a field changes meaning or disappears; new fields can appear
without a new format.

## When are two runs the same?

`domiot compare-runs RUN_A RUN_B` answers, with the definition milestone M4 uses for
"the same log" ([ADR 0003](adr/0003-mvp.md)). Two runs of the same scenario are the
same when

1. they play the same project and scenario over the same simulated span, to its end;
2. for each source of events (`firmware`, `scenario`, `chip`, `wake`, `mqtt`, `ha`, `check`)
   they have the same events in the same order: same line, same action and pin level,
   same sleep state and wake-up pins, same wake-up cause and pins, same topic, payload
   and retain flag, same check result;
3. each event happens at the same simulated time within a tolerance, 1 s by default
   (`--tolerance`); for a sleep, its wake-up time too.

The tolerance exists because a run is open ([ADR 0007](adr/0007-time.md)): while the
firmware waits for the MQTT broker, time follows real time, so each wake-up can last a
few milliseconds more or less from one run to the next. The sources are compared one
by one because their relative order within such milliseconds is not part of the
simulation. Real time, folders and QEMU's messages are ignored. Give both runs the
same `--seed`: without it, the firmware's random numbers differ from one run to the
next, and so does what depends on them (a random back-off before a retry, for example).

The CI runs the example's week twice on every pull request and compares the two logs
(job `run`). It also checks the real time: at most 15 s per simulated day, well inside
the MVP's promise of 7 days in 5 minutes (the week took 37 s on 2026-12-07, and the two
runs had the same times to the millisecond).
