# The log of a run

`domiot run` writes one folder per run (`.domiot/runs/<scenario>-<date>/`, or `--out`):

| File | Content |
|---|---|
| `events.jsonl` | Every step of the run, one JSON object per line (below) |
| `serial.log` | Every line the firmware wrote on its UARTs, with its simulated time |
| `qemu.log` | QEMU's own messages (warnings, errors); the serial lines are not in it |
| `qemu-command.txt` | The QEMU command line, to start the same machine by hand |
| `esp32c3.efuse` | The eFuse file of the run |

The flash image is not copied there: `domiot run` and `domiot build` keep it in
`.domiot/build/<PlatformIO environment>/flash.bin`.

## events.jsonl, format 1

Each line has `t_ns`, the simulated time in nanoseconds since the start of the
scenario, `time` (`day 1 10:12:00.058`), `wall` (the date and time in the scenario's
calendar, when it has a `start`) and `kind`:

| kind | Fields | When |
|---|---|---|
| `start` | `format` (1), `project`, `scenario`, `duration_ns`, `fast_idle` | First line |
| `firmware` | `line` | A `[domiot]` line of the firmware (every line with `--serial`) |
| `scenario` | `action`, `pin`, `level` | The scenario changed a pin |
| `chip` | `state`, `wake_deadline_ns`, `wake_gpio_high`, `wake_gpio_low` | The chip falls asleep, and how it can wake up |
| `mqtt` | `topic`, `payload`, `retain` | The firmware published a message |
| `end` | `real_seconds` | Last line, at the end of the scenario |

Where the times come from:

- A serial line has the simulated time of its first byte, given by the emulator
  (the `DOMIOT_SERIAL` QMP event of DomIOT-qemu), whatever the time domiot reads it.
- An MQTT message has the simulated time of the firmware's last network packet when
  domiot receives it: the moment it left the chip, within a few milliseconds.
- A scenario action and a sleep have the exact time at which the machine paused.

`format` changes when a field changes meaning or disappears; new fields can appear
without a new format.

## When are two runs the same?

`domiot compare-runs RUN_A RUN_B` answers, with the definition milestone M4 uses for
"the same log" ([ADR 0003](adr/0003-mvp.md)). Two runs of the same scenario are the
same when

1. they play the same project and scenario over the same simulated span, to its end;
2. for each source of events (`firmware`, `scenario`, `chip`, `mqtt`) they have the
   same events in the same order: same line, same action and pin level, same sleep
   state and wake-up pins, same topic, payload and retain flag;
3. each event happens at the same simulated time within a tolerance, 1 s by default
   (`--tolerance`); for a sleep, its wake-up time too.

The tolerance exists because a run is open ([ADR 0007](adr/0007-time.md)): while the
firmware waits for the MQTT broker, time follows real time, so each wake-up can last a
few milliseconds more or less from one run to the next. The sources are compared one
by one because their relative order within such milliseconds is not part of the
simulation. Real time, folders and QEMU's messages are ignored.

The CI runs the example's week twice on every pull request and compares the two logs
(job `run`). It also checks the real time: at most 15 s per simulated day, well inside
the MVP's promise of 7 days in 5 minutes (the week took 37 s on 2026-12-07, and the two
runs had the same times to the millisecond).
