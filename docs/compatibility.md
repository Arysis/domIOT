# Compatibility

Policy: [ADR 0013](adr/0013-compatibility.md). The test firmware is the mailbox example
([`examples/boite-aux-lettres/firmware`](../examples/boite-aux-lettres/firmware)), one
PlatformIO environment per version. The end-to-end tests run in the CI of this
repository ([`tests/e2e`](../tests/e2e/README.md)), on the emulator of
[DomIOT-qemu](https://github.com/Arysis/DomIOT-qemu) at the commit given by `QEMU_REF`:
timer deep sleep skipped on the virtual clock, pause on sleep with an exact time gate,
GPIO wake-up, mail kept while the broker is down, two closed runs with the same output.
`domiot run` plays the example's week with each version as well (the CI job `run`; the
versions other than the reference do not block).

| Arduino core | ESP-IDF | PlatformIO platform | Environment | Builds | End-to-end tests | Status |
|---|---|---|---|---|---|---|
| 2.0.17 | 4.4.7 | espressif32 6.13.0 | `esp32-c3-arduino2` | yes | 5 of 5 | Case by case |
| 3.3.12 | 5.5.5 | espressif32 8.0.0 | `esp32-c3` | yes | 5 of 5 | Reference |
| 4.0.0 | 6.1.1 | espressif32 9.0.0 | `esp32-c3-arduino4` | yes | 5 of 5 | Supported |
| ESP-IDF without Arduino | 5.5.7 (Docker image) or yours | (none: `idf.py`) | `examples/veilleuse-idf` | yes | the example (job `idf`) | Supported |
| ESPHome 2026.11.3 | 5.5 | (ESPHome's own) | `examples/boite-aux-lettres-esphome` | yes | the example's week (job `esphome`) | Supported, native API |

I2C parts (ADR 0016), with ESPHome 2026.11.3's drivers in `examples/station-meteo`
(job `esphome`, a day played from the web UI): BME280 (`bme280_i2c`), AHT20 (`aht10`,
variant AHT20), SHT31 (`sht3xd`), BH1750 (`bh1750`), INA219 (`ina219`) and SSD1306
(`ssd1306_i2c`); on one wire (ADR 0017), DS18B20 (`one_wire` gpio + `dallas_temp`)
and DHT22 (`dht`); on SPI, a 1.54" e-paper (`waveshare_epaper`, model `1.54inv2`).

Outputs (ADR 0017), with ESPHome 2026.11.3 in `examples/veilleuse` (job `esphome`, half
an hour awake): WS2812 (`esp32_rmt_led_strip`, the RMT), LED dimmed by the LEDC
(`ledc` + `monochromatic`), relay (`gpio` switch), PIR (`gpio` binary sensor) and the
LCD 16 x 2 (`lcd_pcf8574`). The RGB LED, the servo and the buzzer have models and
tests, but no example firmware in CI yet.

The parts' C++ examples (Arduino 3, espressif32 8.0.0; job `guides`) run on the ESP32-C3,
the ESP32-S3 and the classic ESP32: I2C, SPI, one wire, ADC, LEDC and RMT. Analog readings
follow each chip's calibration (`src/domiot/adc.py`).

The classic ESP32 (ADR 0018), with Arduino 3 (espressif32 8.0.0, board `esp32dev`)
in `examples/minitel` (job `minitel`, half an hour awake, then the same from the web
page's keyboard): UART2 at 1200 baud 7E1 to a Minitel, Wi-Fi and MQTT to Home
Assistant. Its deep sleep is ported from the C3 and tested by the fork's own tests,
not by an example yet.

The ESP32-S3 (ADR 0019), with ESPHome 2026.11.3 (ESP-IDF 5.5) in
`examples/assistant-vocal` (job `voice`, ten minutes): Ethernet `OPENETH` instead of
Wi-Fi, `i2s_audio` full duplex with a microphone and a speaker at 16 kHz, 16-bit,
`voice_assistant` with Home Assistant's Assist on Whisper (`tiny-int8`) and Piper
(`fr_FR-siwis-low`). No deep sleep, no codec (ES7210, ES8311) and no screen yet.

Host systems: the CI runs the README's quick start, from the wheel to the example's
week, on Ubuntu 24.04 and Windows Server 2025 (job `new-user`). Job
`other-computers` runs the tests and a new Arduino project on Linux ARM64 (a Raspberry Pi
with a 64-bit system, an ARM server) and on a Mac with an Intel processor. The programs for
Apple Silicon are built but not started by the CI: GitHub's Apple Silicon machines are not
given to this repository.

The Arduino 4 build sometimes misses one MQTT send in a week (see the
[changelog](../CHANGELOG.md)); its job does not block.

Last update: 2026-12-25 (after domIOT 0.3.0, emulator v9.2.2-domiot.16). Two of its four Mac
builds are missing for want of a runner: the ESP32-C3's for Apple Silicon, and the classic
ESP32's and the ESP32-S3's for Intel Macs. `domiot emulator install` says which.
