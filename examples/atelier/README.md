# Atelier (ESPHome, M17)

A workshop meter: a PZEM-004T measures what the workshop draws from the mains
(Modbus on UART1), a Nextion screen shows it (UART2) and Home Assistant gets it.
It runs on an ESP32-S3 (three UARTs: the log keeps UART0), on the emulated
Ethernet like the voice assistant.

```
domiot run examples/atelier
```

The scenario `soiree` plays half an hour: the table saw draws 2300 W for ten
minutes. Its checks: Home Assistant's power follows the simulated world within
1 W, and the screen ends on the last power.
