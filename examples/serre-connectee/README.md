# Serre connectée (ESPHome, M16)

A greenhouse that waters itself: a capacitive soil moisture probe and a rain plate on
the ADC, a SCD40 on I2C, a solenoid valve behind a MOSFET and a touch pad to water by
hand. It wakes every hour, waters for 30 s when the soil is dry (below 30 %) and it
does not rain, or when the pad woke it, reports to Home Assistant and sleeps.

```
domiot run examples/serre-connectee
```

The scenario `semaine` plays a dry spring week with two rainy days: the soil dries
from 55 % to 22 %, the rain wets it on day 3. Its checks: the soil moisture, the CO2
and the temperature in Home Assistant follow the simulated world; touching the pad
on day 2 opens the valve within 5 s.

The soil does not get wetter when the valve opens: the world follows the scenario,
not the firmware.
