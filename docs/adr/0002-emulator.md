# 0002. ESP32 emulator

- Status: Accepted
- Date: 2026-12-06, revised 2026-12-07 after the code review

## Context

Espressif's QEMU fork emulates ESP32, ESP32-S3 and ESP32-C3 but has no Wi-Fi, no
GPIO matrix and no sleep modes. The [lcgamboa fork](https://github.com/lcgamboa/qemu)
(used by PICSimLab and Velxio) adds Wi-Fi with NAT, ESP-NOW, IOMUX and GPIO callbacks.
Renode has no ESP32 platform.

## Decision

Use the lcgamboa fork (branch `picsimlab-esp32`). Our patches (deep sleep, configurable
Wi-Fi, single virtual clock, time gate, deterministic randomness, bridge protocol) live
in a separate repository, [DomIOT-qemu](https://github.com/Arysis/DomIOT-qemu), kept
small and isolated.

### Revised 2026-12-07: a fork maintained over time

- QEMU's contribution policy refuses code generated with AI tools (since June 2025); a
  relaxation for small patches was still being discussed in May 2026. Most domIOT
  patches are written with an AI assistant, so they cannot be proposed to QEMU itself
  today.
- Our patches go to lcgamboa's fork first. Before proposing any, we ask its maintainer
  whether AI-assisted patches are welcome.
- We plan for a fork maintained over the long term: a short series of patches, rebased
  on each lcgamboa release and tested in CI on every pull request (end-to-end tests on
  three framework versions, see [compatibility](../compatibility.md)).
- Branches of DomIOT-qemu (2026-12-07): `domiot/main` (default) holds our series;
  `picsimlab-esp32` is an exact copy of lcgamboa's branch, so that his new commits can
  be fetched and our series rebased on them. Pull requests target `domiot/main`.

## Consequences

- ESP32-C6 is not emulated today: the MVP targets the ESP32-C3.
- Phase 0 confirmed the fork boots ESP-IDF v5.3 firmware on the C3 and that an
  unmodified Wi-Fi firmware connects once the SSID is configurable
  (see [phase 0](../phase0.md)).
- Phase 0 confirmed the RTC controller ignores the deep-sleep request: this is the
  first patch to write.
