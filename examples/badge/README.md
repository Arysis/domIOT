# Badge (ESPHome, M17)

A door badge reader. An RC522 on SPI reads the MIFARE cards held to it; Alice's
card opens the door's strike, a relay, for three seconds, and any other card does
not. Home Assistant sees Alice's card as a binary sensor.

```
domiot run examples/badge
```

The scenario `matin` holds a stranger's card to the reader, then Alice's; its
check wants the strike within three seconds of Alice's card. The cards and their
UIDs are in `domiot.yaml`, under the reader's `cards`.
