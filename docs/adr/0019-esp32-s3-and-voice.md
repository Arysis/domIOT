# 0019. The ESP32-S3, I2S audio and Assist

- Status: Proposed
- Date: 2026-12-15

## Context

Milestone M11 of [ADR 0015](0015-phase-2.md): the voice assistant project of the
person who started domIOT. An ESP32-S3 (the ESP32-S3-BOX-3) runs ESPHome's
`voice_assistant`: a button or a wake word starts it, the microphone's audio goes to
Home Assistant's Assist, which turns it into text, acts on it and answers with a
voice that the device plays.

Criterion (ADR 0015): "Allume la lumière" as a WAV file turns the light on in Home
Assistant, and the answer plays.

The fork's `esp32s3` machine (Espressif's, in `qemu-system-xtensa`) has neither
Wi-Fi nor I2S, and none of what domIOT drives (time gate, bridge).

## Decision

**The network is the emulated OpenCores Ethernet** (`open_eth`), which the S3
machine has: ESPHome's `ethernet: type: OPENETH` (ESP-IDF only) reaches the run's
Home Assistant as it would over Wi-Fi. The example's firmware says so; on the real
board, `wifi:` replaces `ethernet:`. ESPHome 2026.11 does not build OPENETH on the
S3 by itself (a type of the classic ESP32's EMAC in its header): the example has a
small local component that stands an `int` in for it.

**The S3 machine gets the time gate and the pins over the bridge**, as the C3 and
the classic ESP32 have them (not deep sleep yet: a voice assistant stays awake).

**I2S is modelled in the fork for what ESP-IDF's `i2s_std` driver uses**: clocks,
slots and the START bits of both ports, and the GDMA's circular links walked one
descriptor at a time at the audio rate, in virtual time. The rate comes from the
registers (source clock, dividers, slots and their bits), rounded to the usual rates.
The GDMA gets a streaming API for it: a cursor per channel, DONE and EOF per
descriptor, as the driver's interrupts expect.

**The audio crosses the bridge as samples**, not as pins:

- `i2s` (machine to domIOT): what the firmware played, as the DMA held it, about
  0.1 s per message with its time, rate, bits and channels; silent chunks are left
  out. The `speaker` part puts the silences back and saves `speaker-<id>.wav`;
- `i2s_in` (domIOT to machine): 16-bit mono samples at their own rate, queued for a
  port. The machine hands them to the firmware at its rate, in its bits and
  channels, then silence. The `microphone` part names WAV files of the project
  (`sounds:`); the scenario action `say_<name>` plays one.

**Assist runs in the run**, on its closed network: `services.home_assistant.assist`
starts Whisper (speech to text) and Piper (text to speech), the Wyoming servers of
the Home Assistant project, in Docker next to Home Assistant, pinned by digest.
Their models go in a Docker volume that later runs share. domIOT adds their Wyoming
entries as the user interface would, and points the preferred pipeline at them in
the project's language.

**A check names an entity**: `ha_state of light.lumiere within 60s after
micro.say_allume`.

## Consequences

- The first run of a voice project downloads two images and their models (some
  hundreds of MB); later runs start in seconds.
- Whisper and Piper run at real speed while the firmware and Home Assistant run on
  the simulated clock: what the device waits for from Assist is a few real seconds,
  which the simulated clock may cover several times over. The example's checks
  leave a minute for it.
- The BOX-3's codecs (ES7210, ES8311) and its screen are not modelled: the example
  uses the plain I2S microphone and amplifier of the same pins. The screen needs an
  SPI master on the S3 machine, which it has not yet.
- A recording of one's own voice works as well as a synthetic one: any 16-bit WAV.
