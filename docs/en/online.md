# The studio online

`domiot online` opens the studio to anyone: a visitor makes a project, runs it and
leaves, without an account. Nothing is then saved, and the page says so; the project can be
downloaded and opened again. Who wants to can make an account, which keeps the projects. (For a studio of your own on a server, with a password and your projects kept, see
[vps.md](vps.md).)

Each visitor gets a container of their own, without network, without rights and with
limits. Why it is built that way: [ADR 0024](../adr/0024-visitors.md), and
[ADR 0026](../adr/0026-accounts.md) for the accounts.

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
| Programs | C++ (Arduino) on ESP32-C3, ESP32-S3, ESP32, Arduino Uno, Nano and Mega, Raspberry Pi Pico; sent to the real board, ESP8266 included |
| Libraries | those of the parts' examples; there is no network to get others |
| Not there | ESPHome, Home Assistant, systems of several devices |
| Memory, processors | 2 GB with the files, 2 processors, 512 processes |
| Time | 4 hours, 1 hour without doing anything, 15 minutes after a cut |
| At once | 2 visits from one address, and `DOMIOT_VISITORS` in all |

## The accounts

An account is a name and a password, without an e-mail address. A recovery code, shown once,
gives a new password. The projects save themselves; they are found again on any device, up
to 30 of them. The person can erase everything from the page.

They are in one file, in the Docker volume `accounts`. To back it up:

```console
$ docker compose -f deploy/online/compose.yaml exec online \
    python3 -c "import sqlite3; sqlite3.connect('/accounts/accounts.db').execute('VACUUM INTO \'/accounts/copy.db\'')"
$ docker compose -f deploy/online/compose.yaml cp online:/accounts/copy.db accounts-$(date +%F).db
$ docker compose -f deploy/online/compose.yaml exec online rm /accounts/copy.db
```

Names and projects are other people's data: keep the copies safe, throw the old ones away,
and say on your site who runs it. For a studio without accounts, set `DOMIOT_ACCOUNTS=` (empty)
in `deploy/online/.env`.

## Update

```console
$ git pull
$ docker compose -f deploy/online/compose.yaml --profile image build
$ docker compose -f deploy/online/compose.yaml up -d
```

Restarting ends the visits going on; the accounts and their projects stay.
