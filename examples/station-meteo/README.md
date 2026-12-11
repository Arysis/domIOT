# Weather station (ESPHome, I2C)

Milestone M8 of domIOT: an ESP32-C3 with five I2C sensors and an OLED screen on one
bus, on a battery. Every 30 minutes it wakes, measures, hands the values to Home
Assistant through ESPHome's native API, draws them on the screen and sleeps.

| Part | Address | What it reads |
|---|---|---|
| BME280 | 0x76 | temperature, humidity, pressure |
| AHT20 | 0x38 | temperature, humidity |
| SHT31 | 0x44 | temperature, humidity |
| BH1750 | 0x23 | light |
| INA219 | 0x40 | the battery's voltage and current |
| SSD1306 | 0x3C | the screen, 128 x 64 |

The scenario `journee` describes a summer day under `world:` (temperature,
humidity, pressure, light). The checks ask each value Home Assistant gets to follow
the world: within 0.1 °C for the three thermometers.

```
domiot run examples/station-meteo --ui
```

The page shows the screen as the firmware drew it; the run also saves it as
`display-ecran.png` in its folder.

The emulator plays the sensors from tables that domIOT sends at each pause (ADR
0016), so they answer the firmware at once, as the real chips do.
