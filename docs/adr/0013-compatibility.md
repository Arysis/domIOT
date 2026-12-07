# 0013. Firmware compatibility policy

- Status: Accepted
- Date: 2026-12-07

## Context

The goal is a simulator that runs firmware built with any version of Arduino, ESP-IDF
or ESPHome, but "any" cannot be tested. What breaks is usually a hardware detail the
emulator does not model or an API change: phase 0 needed a chip revision in the eFuses,
and ESP-IDF 6 replaced `esp_deep_sleep_enable_gpio_wakeup`.

## Decision

Supported versions, tested in CI on every pull request:

- **ESP-IDF**: the releases Espressif still maintains, used directly or through Arduino.
- **Arduino core for ESP32**: the last two major versions, plus 2.x (ESP-IDF 4.4) case by
  case while it stays widespread.
- **ESPHome**: the current stable release and the previous one, once ESPHome builds are
  in CI.

The same test firmware, the mailbox example, is built for each version (one PlatformIO
environment per version) and runs the end-to-end tests of the emulator. The reference
version must pass; the others are reported without blocking until they are promoted.
The results are kept in [docs/compatibility.md](../compatibility.md).

## Consequences

Firmware for a version outside the list may still work; issues about it are welcome
with the version noted. A version leaves the list when Espressif or ESPHome stops
maintaining it.
