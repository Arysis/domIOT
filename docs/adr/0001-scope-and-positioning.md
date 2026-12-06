# 0001. Scope: time, energy and Home Assistant

- Status: Accepted
- Date: 2026-12-06

## Context

Open-source "Wokwi-like" simulators already exist; [Velxio](https://github.com/davidmonterocrespo24/velxio)
(AGPL-3.0) emulates ESP32 boards in the browser. None of them simulates deep sleep,
long durations, energy (battery, solar) or a real Home Assistant.

## Decision

domIOT is an independent project focused on what nobody covers: simulated time,
deep sleep, energy and integration with real home-automation software. It does not
rebuild a browser circuit editor first. It stays interoperable with Velxio and
contributes emulator fixes upstream where possible.

Out of scope at first: Zigbee, Bluetooth, Thread/Matter, cameras. They will be
replaced by recorded data.

## Consequences

The first audience is people building battery-powered ESPHome / Home Assistant
devices. A full graphical editor comes later (phase 3).
