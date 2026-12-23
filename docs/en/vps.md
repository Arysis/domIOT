# The studio on a VPS

`domiot studio` can run on a server and open in any browser. The studio still listens
on 127.0.0.1; Caddy, in front of it, serves the page over HTTPS on your domain, and
the page asks for a password.

**Warning**: the studio builds and runs the projects' code. Whoever has the password
can run code on the server, and the studio can use Docker (root on that server). Use a
VPS for domIOT only, a long password, and keep it to yourself.

Needs: Docker with Compose, 2 cores and 4 GB of RAM or more, a domain whose A record
points at the VPS, ports 80 and 443 open.

```console
$ git clone https://github.com/Arysis/domIOT.git && cd domIOT
$ sudo mkdir -p /srv/domiot/projects
$ cp deploy/env.example deploy/.env   # set DOMIOT_DOMAIN and DOMIOT_STUDIO_PASSWORD
$ docker compose -f deploy/compose.yaml up -d --build
```

The projects are in `/srv/domiot/projects`, mounted at the same path in the container
(the server's Docker mounts project folders for some builds). Without Compose:
`domiot studio DIR --port 8765 --public-url https://your-domain`, with the password in
`DOMIOT_STUDIO_PASSWORD` or `--password-file`, behind an HTTPS proxy that passes the
WebSocket to 127.0.0.1:8765. The French guide, [docs/fr/vps.md](../fr/vps.md), has
more.
