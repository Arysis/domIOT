# The studio online, without an account

`domiot online` opens the studio to anyone: a visitor makes a project, runs it and
leaves. Nothing is saved, and the page says so; the project can be downloaded and opened
again. (For a studio of your own on a server, with a password and your projects kept, see
[vps.md](vps.md).)

Each visitor gets a container of their own, without network, without rights and with
limits. Why it is built that way: [ADR 0024](../adr/0024-visitors.md).

## What you need

- A Linux server (x86-64) **for this only**, with Docker and the Compose plugin, kept up
  to date. Visitors run their code there: put nothing else on it.
- 2 GB of memory and up to 2 processors per visitor at once, 2 GB more for the rest, and
  20 GB of disk. For 4 visitors: 10 GB of memory, and 4 processors or more.
- A domain name whose A record points at the server, and ports 80 and 443 open.

## Install

```console
$ git clone https://github.com/Arysis/domIOT.git && cd domIOT
$ cp deploy/online/env.example deploy/online/.env
$ nano deploy/online/.env        # the domain, the number of visitors
$ docker compose -f deploy/online/compose.yaml --profile image build
$ docker compose -f deploy/online/compose.yaml up -d
```

The visitors' image takes a while to build: it brings the compilers (several GB) and
compiles the Arduino core for each chip.

Before you open it to anyone, check the walls on your server:

```console
$ pip install .
$ python3 tests/e2e/online_isolation.py --build
```

## A stronger wall: gVisor

A container shares the server's kernel. [gVisor](https://gvisor.dev/docs/user_guide/install/)
puts one of its own in between. Install it, then set `DOMIOT_RUNTIME=runsc` in
`deploy/online/.env`. Programs run more slowly. domIOT's tests do not cover it yet: run the
check above with it.

## What a visitor can do

| | |
| --- | --- |
| Programs | C++ (Arduino) on ESP32-C3, ESP32-S3, ESP32, Arduino Uno, Nano and Mega |
| Libraries | those of the parts' examples; there is no network to get others |
| Not there | ESPHome, Home Assistant, systems of several devices |
| Memory, processors | 2 GB with the files, 2 processors, 512 processes |
| Time | 4 hours, 1 hour without doing anything, 15 minutes after a cut |
| At once | 2 visits from one address, and `DOMIOT_VISITORS` in all |

## Update

```console
$ git pull
$ docker compose -f deploy/online/compose.yaml --profile image build
$ docker compose -f deploy/online/compose.yaml up -d
```

Restarting ends the visits going on.
