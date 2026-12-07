# Spike: Home Assistant on the simulated clock

Throwaway prototype behind [ADR 0014](../../../docs/adr/0014-home-assistant-time.md).
Linux only.

```console
sudo apt install libfaketime
python3.13 -m venv /tmp/ha && /tmp/ha/bin/pip install homeassistant==2026.2.3 \
    home-assistant-frontend==20260128.6 pyotp==2.9.0 PyQRCode==1.2.1
cd tools/spikes/ha-time
/tmp/ha/bin/python blind_jump.py       # for: 12 h, time window, history after jumps
/tmp/ha/bin/python step_to_timers.py   # moves the clock timer by timer: how late, how fast
```

`config/` is a minimal HA configuration with two automations and the `domiot_clock`
custom component. Delete `config/.storage` and `config/home-assistant_v2.db` between
runs: each run onboards a new owner.

Results of 2026-12-07 (HA 2026.2.3, Python 3.13, libfaketime 0.9.10):

```text
blind_jump.py
HA up after 5.8 s real
door open at 2027-01-11T06:00:05.763792+00:00
for: 12 h fired at 2027-01-11T18:00:20.004840+00:00
mail notifications (HHMM, Paris): ['courrier_1015']
27 simulated hours in 8.8 s real

step_to_timers.py
door open at 2027-01-11T06:00:06.288237+00:00, for: 12 h fired at 2027-01-11T18:00:06.289291+00:00: 1.1 ms late
12 h in 11258 steps, 6.5 s real
most common steps (s): [(1, 5784), (9, 3446), (0, 718), (4, 242), (3, 217), (8, 213)]
```
