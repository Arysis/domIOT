# Night light (ESPHome, outputs)

Milestone M9 of domIOT: an ESP32-C3 powered from USB that never sleeps. A PIR
sensor turns on, for one minute, a strip of 8 WS2812, a relay and a dimmed LED;
an LCD 16 x 2 says what it sees. Home Assistant gets each entity through ESPHome's
native API.

| Part | Pin | How the firmware drives it |
|---|---|---|
| PIR (HC-SR501) | GPIO3 | an input: the scenario's `pir.motion` and `pir.still` |
| WS2812 x 8 | GPIO0 | the RMT |
| Relay | GPIO4 | a GPIO |
| Yellow LED | GPIO10 | the LEDC (PWM), 30 % |
| LCD 16 x 2 + PCF8574 | I2C 0x27 | GPIO6 (SDA), GPIO7 (SCL) |

The scenario `soiree` plays half an hour in the evening: someone walks by at 20:05
and at 20:20. The checks ask the strip and the relay to turn on within 2 seconds
of each motion, and Home Assistant to see it within 30 seconds.

```
domiot run examples/veilleuse --ui
```

The page shows the strip's colours, the LED, the relay and the LCD's text. The
run's timeline has a line for each change (`output  ruban 8 of 8 lit, #ff9933`);
the LCD's last text is saved as `display-afficheur.txt`.

The strip and the relay draw from the 5 V rail. With a battery in the project,
the energy model counts it through a 5 V boost from the cell (90 % efficient).
