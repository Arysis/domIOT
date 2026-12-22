# Télécommande (ESPHome, M17)

Two receivers on the ESP32-C3's RMT. The infrared one hears the TV remote: its
"power" key (NEC address 0x00FF, command 0x45) toggles the lamp, a relay. The
433 MHz one hears a wall button (RC Switch, protocol 1) that toggles the hall's
LED.

```
domiot run examples/telecommande
```

The scenario `soiree` sends the remote's "volume" key, which changes nothing, then
"power", then the wall button; its checks want the lamp and the LED within two
seconds. The codes are in `domiot.yaml`, under each receiver's `codes`.
