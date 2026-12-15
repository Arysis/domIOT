# Minitel domotique (classic ESP32, MQTT)

Milestone M10 of domIOT: a classic ESP32 on a Minitel's DIN socket, like the iodeo
dongle, shows Home Assistant's states on a Vidéotex page. Typing `1` then **Envoi**
on the Minitel switches the living-room lamp.

| Minitel's DIN socket | ESP32 (DevKitC) | |
|---|---|---|
| pin 1, RX of the Minitel | GPIO17, TX of UART2 | the page |
| pin 3, TX of the Minitel | GPIO16, RX of UART2 | the keyboard |
| pin 2, ground | GND | |

The Minitel talks at 1200 baud, 7 bits, even parity (`Serial2.begin(1200,
SERIAL_7E1, 16, 17)`). At home, its TX is an open collector: add a pull-up to 3.3 V
(the iodeo dongle has one) and power the ESP32 from its USB or the Minitel's pin 5
through a regulator.

How it talks to Home Assistant, over MQTT:

- an automation publishes the states the page shows when they change, retained, on
  `maison/<domain>/<object>/state`: `light.salon` and `sun.sun`;
- the dongle declares the Minitel's keyboard to Home Assistant, an `event` entity
  (`event.minitel_clavier`, MQTT discovery on `minitel/clavier`). Once connected it
  sends `bonjour`: another automation sends it the states at once;
- `1` + **Envoi** sends `touche_1`: an automation toggles `light.salon`.

In the simulator, `light.salon` is a template light on `input_boolean.lampe_salon`. At
home, put your own lamp's entity in `configuration.yaml` and `automations.yaml`, and
set up the MQTT integration of Home Assistant.

## The scenario

`soiree` plays half an hour on a January evening. At 18:10 someone types `1` then
**Envoi**. The checks ask Home Assistant to switch the lamp within 30 seconds, the
Minitel to show « Lampe du salon : allumée » within 30 seconds, and the sun to be
set at the end.

```
domiot run examples/minitel --ui
```

The page shows the Minitel's screen and its keyboard: type a text, then **Enter**
(Envoi) or a function key. From a terminal, a run with `--api` takes keys too:

```
domiot ctl type minitel 1 --project examples/minitel
domiot ctl trigger minitel.envoi --project examples/minitel
```

The run saves the last page as `display-minitel.txt`.

## On the real dongle

```
cd examples/minitel/firmware
copy secrets.example.ini secrets.ini   (then fill in your Wi-Fi and MQTT)
pio run -e real -t upload
```
