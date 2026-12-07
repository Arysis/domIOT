# End-to-end tests

`mailbox_sleep.py` runs the mailbox firmware (`examples/boite-aux-lettres`) in
the emulator of [DomIOT-qemu](https://github.com/Arysis/DomIOT-qemu) and checks
the deep sleeps, the wake-ups, the Wi-Fi fast path, MQTT discovery, the time gate
and that two closed runs print the same bytes. It is not a pytest file: it needs
the emulator, a firmware image and a broker.

The CI job `e2e` builds the emulator at the commit given by `QEMU_REF` in
`.github/workflows/ci.yml` and the firmware of the same commit. By hand:

```sh
python3 tools/phase0/make_efuse_c3.py esp32c3.efuse
DOMIOT_QEMU_ARGS="-L path/to/qemu/pc-bios" \
  python3 tests/e2e/mailbox_sleep.py path/to/qemu-system-riscv32 flash.bin esp32c3.efuse
```

`DOMIOT_BROKER_STOP` and `DOMIOT_BROKER_START` (shell commands) enable the
lost-event test. Register-level tests of the emulator stay in DomIOT-qemu
(`tests/domiot/rtc_registers_test.py`).
