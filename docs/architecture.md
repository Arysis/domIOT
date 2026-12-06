# Architecture

domIOT runs as three isolated processes:

| Process | Language / licence | Contents |
|---|---|---|
| `domiot` | Python, Apache-2.0 | Control API, orchestrator, bus router, parts, simulated world, power rails, services, report |
| QEMU fork | C, GPL-2.0 | The emulated ESP32-C3 running the real firmware |
| Docker | — | Mosquitto, Home Assistant, ESPHome (build only) |

Only two links cross process boundaries: the **binary bridge** between QEMU and the bus
router, and the **network** between the emulated chip and Mosquitto. The orchestrator
reads Home Assistant only to check results.

| Module | Responsibility | Does not |
|---|---|---|
| `domiot` command and control API | Single entry point; reads YAML, starts processes | Contain simulation logic |
| Orchestrator | Owns the clock, runs the scenario, decides when QEMU runs and when time jumps | Know any specific part |
| Bus router | Turns bridge messages into part calls and back, following the wiring | Model anything |
| Parts | Behaviour of each part, per the four-layer contract | Talk to QEMU directly |
| Simulated world | Temperature, light, weather, people and objects at every instant | Know the sensors |
| Power rails | Sums currents, computes voltages, triggers brown-outs and resets | Know the firmware |
| Services | Starts Mosquitto, Home Assistant, ESPHome; generates their config | Touch the user's real installation |
| Report | Logs every timestamped event; writes HTML, JSON, JUnit | Compute anything |

## Mailbox cycle

1. Deep sleep — time **jumps**.
2. Scenario event — the postman opens the flap.
3. Wake-up — reset with cause GPIO — **fast** time.
4. Firmware reads the reed switch and the battery — **fast**.
5. Wi-Fi and MQTT to Home Assistant — **real time**.
6. Back to deep sleep, energy balance logged — **fast**.
