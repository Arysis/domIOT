# Phase 0 — exploration

Goal: measure where real ESP32-C3 firmware stands in the emulator before writing the core.

## Setup

- Emulator: [lcgamboa/qemu](https://github.com/lcgamboa/qemu), branch `picsimlab-esp32`,
  commit `faf8ac1` (2026-12-06), built for `riscv32-softmmu` on Linux x86_64.
- Machine: `-M esp32c3-picsimlab`, deterministic time `-icount shift=3,align=off,sleep=on`.
- Test firmware: Wokwi's precompiled ESP-IDF v5.3 examples
  ([wokwi/esp32-test-binaries](https://github.com/wokwi/esp32-test-binaries)), converted
  from UF2 to a raw 4 MB flash image with [`tools/phase0/uf2_to_flash.py`](../tools/phase0/uf2_to_flash.py).

## Results

| Test | Result | Notes |
|---|---|---|
| `hello_world` (ESP-IDF v5.3) | ✅ Boots | Bootloader, app start, 160 MHz |
| Wi-Fi station, unmodified firmware (`Wokwi-GUEST`, channel 6) | ✅ Gets `192.168.4.15` | Needs a 6-line emulator patch: SSID and channel from `DOMIOT_WIFI_SSID` / `DOMIOT_WIFI_CHANNEL` |
| Wi-Fi with `-nic` and no eFuse file | ❌ Assertion in `esp_efuse_reload_from_blk` | Workaround: generate an eFuse file with chip rev v0.3 ([`tools/phase0/make_efuse_c3.py`](../tools/phase0/make_efuse_c3.py)) |
| Deep sleep | ✅ Implemented in [DomIOT-qemu PR 1](https://github.com/Arysis/DomIOT-qemu/pull/1) | Was missing: `RTC_CNTL_STATE0.SLEEP_EN` was ignored and ESP-IDF busy-waited forever on the RTC memory CRC unit |
| Mailbox firmware on C3 (Arduino 3.3 / ESP-IDF 5.5, QIO flash) | ✅ Built in CI, runs end to end | Timer wake-up after 6 h skipped instantly, GPIO2 wake-up from QMP, Wi-Fi, MQTT to a real Mosquitto, `RTC_DATA_ATTR` counters kept |
| QIO flash (Arduino default) | ✅ Fixed | The emulated GD25Q32 did not handle its quad enable bit; the app aborted in `init_flash` |

## Findings

1. **The emulator is a solid base.** Real ESP-IDF firmware boots and Wi-Fi works through NAT.
2. **Deep sleep is the first real patch**, as expected. The registers are already declared
   (`RTC_CNTL_RTC_SLP_TIMER0/1`, `RTC_STATE0`, `RTC_WAKEUP_STATE`, `RTC_SLP_WAKEUP_CAUSE`);
   what is missing is the behaviour: stop the CPU, keep RTC memory, wake on timer or GPIO,
   reset with cause `DEEPSLEEP_RESET` (5).
3. **The ESP32-C3 has no ext1 wake-up.** Firmware written for the classic ESP32
   (`esp_sleep_enable_ext1_wakeup`) must use `esp_deep_sleep_enable_gpio_wakeup`, and only
   GPIO0–GPIO5 can wake the chip. The mailbox firmware was ported accordingly
   ([`examples/boite-aux-lettres/firmware`](../examples/boite-aux-lettres/firmware/)).
4. The emulator needs a valid eFuse image when networking is enabled; domIOT will generate it.

5. **Two sleep modes.** `sleep-mode=jump` (default) adds the sleep time to the RTC clock
   at once: a 6 h sleep costs nothing. `sleep-mode=wait` halts the CPU and lets the virtual
   clock run, so an outside event (a pin set over QMP) can end the sleep. The orchestrator
   will combine them: jump to the next scenario event, never past it.
6. **Toolchain versions matter.** PlatformIO `espressif32` 9.x moved to Arduino 4 / ESP-IDF 6,
   where `esp_deep_sleep_enable_gpio_wakeup` no longer exists. The example is pinned to
   `espressif32@8.0.0`; a compatibility matrix (ESP-IDF 4.4/5.x/6.x, Arduino 2/3/4, ESPHome)
   will run in CI later.

## Next steps

1. ~~Build the mailbox firmware in CI and run it in the emulator.~~ Done.
2. ~~Write the deep-sleep patch in the QEMU fork repository.~~ Done, see above.
3. Define the bridge protocol (first version: GPIO, reset, sleep, time slices).
