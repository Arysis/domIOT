# 0008. Real services

- Status: Accepted
- Date: 2026-12-06

## Decision

Mosquitto, Home Assistant and ESPHome run unchanged in Docker containers, on an
isolated network described by a generated Docker Compose file. The orchestrator reads
Home Assistant's state through its WebSocket API to check results.

## Consequences

Docker is required. The user's own Home Assistant installation is never touched.
