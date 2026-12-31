# Architecture decision records

One page per important decision, so the *why* is never lost.
To propose a new one, copy `template.md`, give it the next number, and open a pull request.

| # | Decision | Status |
|---|---|---|
| [0001](0001-scope-and-positioning.md) | Scope: time, energy and Home Assistant, compatible with Velxio | Accepted |
| [0002](0002-emulator.md) | ESP32 emulator: lcgamboa QEMU fork, patched in a separate repository maintained over time | Accepted |
| [0003](0003-mvp.md) | MVP: the mailbox on ESP32-C3, web UI + full command line | Accepted |
| [0004](0004-languages.md) | Python core and parts, C in QEMU, TypeScript web UI | Accepted |
| [0005](0005-part-contract.md) | One part contract with four layers, language-independent | Accepted |
| [0006](0006-file-formats.md) | YAML 1.2 project and scenario files, catalogue and board files, scenario grammar | Accepted |
| [0007](0007-time.md) | One virtual clock owned by the orchestrator, time gate, two levels of reproducibility | Accepted |
| [0008](0008-real-services.md) | Real Mosquitto and Home Assistant in Docker | Accepted |
| [0009](0009-licensing.md) | Apache-2.0 here, GPL-2.0 for the QEMU fork, separate processes | Superseded by 0021 |
| [0010](0010-community.md) | DCO, English reference docs, French getting-started guide | Accepted |
| [0011](0011-bridge.md) | Bridge between QEMU and the orchestrator: TCP, timestamps, sleep as a question, synchronous buses | Accepted |
| [0012](0012-api-security.md) | Local control API: 127.0.0.1, random token, Origin and Host checks | Accepted |
| [0013](0013-compatibility.md) | Firmware compatibility policy and CI matrix | Accepted |
| [0014](0014-home-assistant-time.md) | Home Assistant on the simulated clock (libfaketime, step to HA's next timer) | Accepted |
| [0015](0015-phase-2.md) | Phase 2: ESPHome, parts on buses, the Minitel and the voice assistant | Accepted |
| [0016](0016-part-contract-and-i2c.md) | Part contract v1, I2C parts and the simulated world | Accepted |
| [0017](0017-outputs.md) | Outputs, timed single-wire parts and SPI, over the bridge | Accepted |
| [0018](0018-classic-esp32-and-minitel.md) | The classic ESP32, raw UARTs and the Minitel | Accepted |
| [0019](0019-esp32-s3-and-voice.md) | The ESP32-S3, I2S audio and Assist | Proposed |
| [0020](0020-phase-3.md) | Phase 3: the wiring editor, more parts, several devices, version 0.3 | Accepted |
| [0021](0021-agpl.md) | AGPL-3.0 for domIOT, Apache-2.0 for the examples and new projects | Accepted |
| [0022](0022-parts-act-on-the-world.md) | Parts act on the simulated world | Accepted |
| [0023](0023-wires-between-parts.md) | Wires between parts, and the breadboard | Accepted |
| [0024](0024-visitors.md) | Visitors without an account, one container each | Accepted |
| [0025](0025-arduino-avr.md) | Arduino boards with an AVR chip, on simavr | Accepted |
| [0026](0026-accounts.md) | Optional accounts in the online studio | Accepted |
| [0027](0027-raspberry-pi-pico.md) | The Raspberry Pi Pico, in an emulator of ours | Accepted |
| [0028](0028-real-boards.md) | The program on a real board, from the studio | Accepted |
| [0029](0029-logic-and-expanders.md) | Resistors, transistors, shift registers and expanders | Accepted |
| [0030](0030-parts-that-answer.md) | Parts that answer at once, and memory cards | Accepted |
