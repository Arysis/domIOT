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
| Deep sleep | ❌ Not implemented | `hw/misc/esp32c3_rtc_cntl.c` ignores `RTC_CNTL_STATE0.SLEEP_EN`; no wake-up from timer or GPIO, no `DEEPSLEEP_RESET` cause |
| Mailbox firmware on C3 | ⏳ Not built yet | The cloud sandbox cannot reach the PlatformIO registry; the build moves to GitHub Actions |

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

## Next steps

1. Build the mailbox firmware in CI and run it in the emulator.
2. Write the deep-sleep patch in the QEMU fork repository.
3. Define the bridge protocol (first version: GPIO, reset, sleep, time slices).
