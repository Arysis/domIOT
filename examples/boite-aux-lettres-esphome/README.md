# Example: connected mailbox in ESPHome

The same mailbox as [`../boite-aux-lettres`](../boite-aux-lettres) (same wiring, same
parts, same week), with an ESPHome configuration instead of the Arduino firmware.
Home Assistant gets the mail count through ESPHome's native API, without MQTT.

- `boite-aux-lettres.yaml`: the ESPHome configuration for the ESP32-C3.
- `domiot.yaml`: the board, the parts and how power flows; `firmware: {esphome: ...}`.
- `scenarios/semaine.yaml`: one simulated week; its checks wait for Home Assistant's
  state (`ha_state`) and its notification after each letter.
- `home-assistant/`: the "new mail" notification, on `sensor.boite_aux_lettres_courriers`.

Run it with `domiot run boite-aux-lettres-esphome`: domiot builds the configuration
(`pip install esphome`, or Docker), starts Mosquitto and Home Assistant, adds the
mailbox to Home Assistant and plays the week.

In the simulator the device dials Home Assistant (`api: outgoing_connection` with
`host: 192.168.4.2`): the simulated network is closed. On your own network, remove
`outgoing_connection`, put your Wi-Fi in `secrets.yaml` and Home Assistant finds the
device by itself. The API key in the file is for the simulator only: generate your own.
