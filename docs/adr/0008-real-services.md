# 0008. Real services

- Status: Accepted
- Date: 2026-12-06

## Decision

Mosquitto, Home Assistant and ESPHome run unchanged in Docker containers, on an
isolated network described by a generated Docker Compose file. The orchestrator reads
Home Assistant's state through its WebSocket API to check results.

### The run's network (M2a, built)

QEMU's user network runs closed (`restrict=on`). The firmware reaches only the services
that domiot redirects to it, each from its address and port on the simulated network
to a port of 127.0.0.1 picked per run (DomIOT-qemu's `guestfwd=...-redirect:` rule):
nothing of the PC, its network or the Internet, and nothing of another run. Mosquitto
runs in a container of the run, published on 127.0.0.1 only, on a Docker network of the
run where Home Assistant joins it in M2b; domiot reads the messages as an MQTT client.
domiot answers NTP itself, with the simulated date.

### Inbound connections (phase 1 review, finding 27; built with ESPHome support)

QEMU's user network only carries connections that the firmware opens: enough for MQTT,
not for ESPHome. Home Assistant connects to an ESPHome device (its native API, TCP port
6053) and finds it by mDNS (multicast UDP 5353), and neither reaches the guest today.
The plan, written before ESPHome support so that M2a's network leaves room for it:

- **The native API through a forwarded port.** Each run adds a QEMU forwarding rule
  (`hostfwd=tcp:ADDRESS:PORT-:6053`), on a port domiot picks, bound to the address of
  the run's Docker network on the host, never to every address of the PC, so the
  simulated device is not on the user's network. Several runs at once each have their
  own port.
- **No mDNS across the boundary.** Rather than carry multicast into the container,
  domiot adds the device to the run's Home Assistant itself, at that address and port
  (the ESPHome integration's configuration entry, created through Home Assistant's API).
  An mDNS answer on the run's Docker network is the fallback if an integration insists
  on discovery.
- **Closed runs** answer these connections from the orchestrator, in virtual time
  ([ADR 0007](0007-time.md)).
- **Done when** the ESPHome integration of the run's Home Assistant connects to a
  simulated ESPHome firmware and shows its entities, with two runs at once.

## Consequences

Docker is required. The user's own Home Assistant installation is never touched.
Home Assistant runs on the simulated clock under libfaketime: see
[ADR 0014](0014-home-assistant-time.md).
