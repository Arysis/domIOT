# 0009. Licensing

- Status: Accepted
- Date: 2026-12-06

## Decision

- This repository: Apache-2.0.
- The QEMU fork: GPL-2.0, in a separate repository.
- domIOT talks to QEMU through a socket, never by loading it in-process.
- No code is copied from Velxio (AGPL-3.0); we interoperate and contribute instead.
