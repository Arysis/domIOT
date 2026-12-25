# Security policy

domIOT is pre-release software meant to run on a developer's machine. It starts local
containers and an emulator, and builds and runs the projects' code. Never expose
`domiot run`, `domiot edit` or its ports to the internet.

There are two exceptions. The first is `domiot studio --public-url`, behind an HTTPS proxy and with a
password, as in [docs/en/vps.md](docs/en/vps.md): whoever has that password can run code
as root on the server, so use a server for domIOT only.

The second is `domiot online`, the studio for visitors, as in
[docs/en/online.md](docs/en/online.md): each visitor's code runs in a container without
network and without rights. Use a server for that only. With accounts, it holds people's
names, password digests and projects: back the file up, and keep it safe.

To report a vulnerability, open a private
[security advisory](../../security/advisories/new) instead of a public issue.
