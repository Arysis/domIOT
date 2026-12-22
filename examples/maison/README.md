# Maison: two devices (ESPHome, M17)

Two ESP32-C3 in the same house. The hall's motion detector (`detecteur`, a PIR on
GPIO4) tells Home Assistant; the hall's light (`eclairage`, an LED on GPIO3) follows
the detector's entity, `binary_sensor.detecteur_mouvement`, in Home Assistant. The
devices do not know each other: they talk through Home Assistant, as at home.

```
domiot run examples/maison
```

`system.yaml` lists the devices, each a domIOT project of its own, and the services
they share. Both play their scenario `soiree` on one clock: someone walks in the
hall at 20:02 and 20:06. The light's check waits for the detector's action:
`output of couloir within 5s after detecteur/pir.motion`. Each device's log is in
its own folder of the run (`detecteur/`, `eclairage/`).
