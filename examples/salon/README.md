# Salon (ESPHome, M17)

Two buttons in the living room. The first sends the TV's "power" code in infrared
(NEC) and starts the ceiling fan, a DC motor on a L298N; the second switches a
433 MHz socket (RC Switch) and turns the curtain's stepper (A4988) one turn. The
ESP32-C3's RMT drives both transmitters; domIOT decodes what they send.

```
domiot run examples/salon
```

The scenario `soiree` presses the TV button once and the lamp button twice; its
checks want each transmitter's code, the fan and the curtain within seconds.
