# Example: connected mailbox

- `domiot.yaml`: the board, the parts and how power flows.
- `scenarios/semaine.yaml`: one simulated week with daily mail and three grey days.
- `firmware/`: the mailbox firmware ported to the ESP32-C3 (PlatformIO, Arduino).
  The C3 has no ext1 wake-up: it uses `esp_deep_sleep_enable_gpio_wakeup` on GPIO2 (flap)
  and GPIO3 (door). In the emulator it joins the simulated Wi-Fi and publishes to the
  Mosquitto broker on the host side (`192.168.4.2`).
