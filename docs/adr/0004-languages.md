# 0004. Languages

- Status: Accepted
- Date: 2026-12-06

## Decision

| Part | Language | Why |
|---|---|---|
| Orchestrator, clock, bus router | Python 3.12+ (asyncio) | Same language as Home Assistant and ESPHome; readable by beginners |
| Parts | Python | A sensor is one short file |
| Emulator patches | C | Imposed by QEMU |
| Bridge protocol | Binary message spec + small C and Python libraries | Millions of GPIO events: JSON would be too slow |
| Web UI | TypeScript + Lit | Same stack as wokwi-elements |
| Files | YAML validated by JSON Schema | Familiar to ESPHome users; editor autocompletion |
| Tests | pytest | Standard |
| Docs | Markdown + MkDocs Material | Simple, published on GitHub Pages |

## Consequences

Python may be too slow for timing-critical parts (DHT22, 1-Wire, WS2812). The part
contract does not depend on the language, so such a part can later be rewritten in
Rust or C without changing anything for users.
