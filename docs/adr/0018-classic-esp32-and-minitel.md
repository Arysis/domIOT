# 0018. The classic ESP32, raw UARTs and the Minitel

- Status: Accepted
- Date: 2026-12-15

## Context

Milestone M10 of [ADR 0015](0015-phase-2.md): the Minitel project of the person who
started domIOT. A classic ESP32 (the iodeo dongle) sits on the Minitel's DIN socket,
writes Vidéotex pages on a UART at 1200 baud and reads the Minitel's keyboard on the
same UART. Until now domIOT ran the ESP32-C3 only (`qemu-system-riscv32`), and the
bridge of [ADR 0011](0011-bridge.md) cut the firmware's serial output into lines,
which a Vidéotex page is not.

Criterion (ADR 0015): the dongle's firmware shows Home Assistant's states on the
page's Minitel, and a key on it switches a light in Home Assistant.

## Decision

**The classic ESP32 is the fork's `esp32-picsimlab` machine**, in
`qemu-system-xtensa`, with what domIOT needs ported from the C3: deep sleep with the
pause on sleep and the time gate, the timer, ext0/ext1 and GPIO wake-ups, the power
states and the pins over the bridge. The flash cache reads the m25p80's storage
directly (a block read from the vCPU thread could deadlock). Its eFuse defaults hold a
MAC already: domIOT writes no eFuse file for it.

**A board names its chip** (`chip: esp32` in `esp32-devkitc-v4.yaml`); `domiot run`
picks the emulator, the machine, the ROM and the Wi-Fi model from it. `--qemu` and
`DOMIOT_QEMU` may name the other chip's emulator: the right one is looked for next to
it. The pinned release lists both archives (`assets` and `assets_xtensa`); `domiot
emulator install` installs both.

**Raw UARTs.** The setup message names the UARTs a terminal part sits on
(`raw_uarts`). Their bytes come as `uart {t, uart, data}` messages, hex, flushed 5 ms
of virtual time after the first byte or at a stop, instead of serial lines; domIOT
sends `uart_in {uart, data}` to their receivers. The hello's features say `uart`.

**The Minitel is a part** (`type: minitel`, `uart`, `pins: {rx, tx}`). Its model plays
the bytes on a 40 x 25 screen from the STUM 1B: C0 controls, the ESC attributes,
PRO1/2/3 skipped, SS2 accents and the G1 mosaics as Unicode sextants. Its actions are
the keys (`minitel.envoi`, `minitel.key_1` ...); the API's `type` command and the web
page's keyboard send text. The screen is an output: the run's timeline, the web UI
(`format: videotex`, each cell's colours, size and polarity) and `display-<id>.txt`.

**A check reads the screen**: `display of <part> shows "TEXT" at end` or `within W
after <part>.<action>`.

**The example talks MQTT to Home Assistant**, not its REST API (no token to give the
dongle). The dongle declares its keyboard as an `event` entity (MQTT discovery,
like the mailbox's sensors); automations publish the states when they change and
when the keyboard says `bonjour`, another toggles the lamp on `touche_1`. Not
`mqtt_statestream` nor MQTT triggers: both need MQTT when Home Assistant starts
(`mqtt_not_setup_cannot_subscribe`), and the run sets MQTT up afterwards, from its
configuration flow, as a user does.
`services.home_assistant.watch` lists the entities whose changes count for
`ha_state` checks, for a firmware that is not ESPHome.

## Consequences

- A second emulator binary in each release and in the CI's build.
- The ESP32's Wi-Fi model (`esp32_wifi`) is the fork's; its throughput was not
  measured.
- Only the Minitel takes raw bytes for now; a GPS or a GSM modem would be other
  terminal parts on the same messages.
