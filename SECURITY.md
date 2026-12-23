# Security policy

domIOT is pre-release software meant to run on a developer's machine. It starts local
containers and an emulator, and builds and runs the projects' code. Never expose
`domiot run`, `domiot edit` or its ports to the internet.

The one exception is `domiot studio --public-url`, behind an HTTPS proxy and with a
password, as in [docs/en/vps.md](docs/en/vps.md): whoever has that password can run code
as root on the server, so use a server for domIOT only.

To report a vulnerability, open a private
[security advisory](../../security/advisories/new) instead of a public issue.
