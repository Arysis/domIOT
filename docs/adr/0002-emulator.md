# 0002. ESP32 emulator

- Status: Accepted
- Date: 2026-12-06

## Context

Espressif's QEMU fork emulates ESP32, ESP32-S3 and ESP32-C3 but has no Wi-Fi, no
GPIO matrix and no sleep modes. The [lcgamboa fork](https://github.com/lcgamboa/qemu)
(used by PICSimLab and Velxio) adds Wi-Fi with NAT, ESP-NOW, IOMUX and GPIO callbacks.
Renode has no ESP32 platform.

## Decision

Use the lcgamboa fork (branch `picsimlab-esp32`). Our patches (deep sleep, configurable
Wi-Fi, bridge protocol) live in a separate repository, kept small and isolated so they
can be proposed upstream.

## Consequences

- ESP32-C6 is not emulated today: the MVP targets the ESP32-C3.
- Phase 0 confirmed the fork boots ESP-IDF v5.3 firmware on the C3 and that an
  unmodified Wi-Fi firmware connects once the SSID is configurable
  (see [phase 0](../phase0.md)).
- Phase 0 confirmed the RTC controller ignores the deep-sleep request: this is the
  first patch to write.
