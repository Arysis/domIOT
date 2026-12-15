# Night light in plain ESP-IDF

The firmware is an ESP-IDF project (`firmware/`), without Arduino, PlatformIO or
ESPHome. `domiot run` builds it with `idf.py build`: in an ESP-IDF shell if you have
one, else in the ESP-IDF Docker image that domIOT pins. Then it merges the images
that `idf.py` lists in `build/flasher_args.json` into one flash image.

```
domiot run --project examples/veilleuse-idf
```

The scenario `couloir` checks that the LED lights up within a second of the motion.
