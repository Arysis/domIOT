# Weather station (ESPHome, I2C)

Milestones M8 and M9 of domIOT: an ESP32-C3 with five I2C sensors and an OLED
screen on one bus, a DS18B20 probe on 1-Wire, a DHT22 and an e-paper screen on SPI, on a battery. Every 30 minutes it wakes, measures, hands the values to Home
Assistant through ESPHome's native API, draws them on the screen and sleeps.

| Part | Address | What it reads |
|---|---|---|
| BME280 | 0x76 | temperature, humidity, pressure |
| AHT20 | 0x38 | temperature, humidity |
| SHT31 | 0x44 | temperature, humidity |
| BH1750 | 0x23 | light |
| INA219 | 0x40 | the battery's voltage and current |
| SSD1306 | 0x3C | the screen, 128 x 64 |
| DS18B20 | GPIO4 (1-Wire) | temperature |
| DHT22 | GPIO5 | temperature, humidity |
| E-paper 1.54" (SSD1681) | SPI: GPIO1 (MOSI), GPIO0 (SCLK), CS GPIO10, D/C GPIO3 | the screen, 200 x 200 |

The scenario `journee` describes a summer day under `world:` (temperature,
humidity, pressure, light). The checks ask each value Home Assistant gets to follow
the world: within 0.1 °C for the I2C thermometers and the DHT22, 0.05 °C for the DS18B20.

```
domiot run examples/station-meteo --ui
```

The page shows the screen as the firmware drew it; the run also saves it as
`display-ecran.png` and `display-papier.png` in its folder.

The emulator plays the I2C sensors from tables that domIOT sends at each pause (ADR
0016), so they answer the firmware at once, as the real chips do. It plays the
DS18B20's 1-Wire slots and the DHT22's pulses from the virtual clock (ADR 0017).
