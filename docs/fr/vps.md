# Le studio sur un VPS

`domiot studio` peut tourner sur un serveur et s'ouvrir depuis n'importe quel
navigateur, téléphone compris. Le studio écoute toujours sur 127.0.0.1 ; Caddy, devant
lui, sert la page en HTTPS sur ton domaine. La page demande un mot de passe.

**Attention** : le studio compile et lance le code des projets. Quiconque a le mot de
passe peut faire tourner du code sur le serveur, et le studio a accès à Docker (donc
aux droits root du serveur). Prends un VPS dédié à domIOT, un mot de passe long, et
ne le partage pas.

## Ce qu'il faut

- Un VPS Linux avec Docker et le plugin Compose (Debian 12 ou Ubuntu 24.04),
  **2 cœurs et 4 Go de RAM au moins** (Home Assistant et les compilations ESPHome
  sont gourmands), 20 Go de disque.
- Un nom de domaine (ou sous-domaine) dont l'enregistrement A pointe sur l'IP du VPS.
- Les ports 80 et 443 ouverts (Caddy obtient le certificat Let's Encrypt).

## Installer

```console
$ git clone https://github.com/Arysis/domIOT.git && cd domIOT
$ sudo mkdir -p /srv/domiot/projects
$ cp deploy/env.example deploy/.env
$ nano deploy/.env        # DOMIOT_DOMAIN et DOMIOT_STUDIO_PASSWORD
$ docker compose -f deploy/compose.yaml up -d --build
```

La première construction prend une dizaine de minutes (ESPHome, PlatformIO,
l'émulateur). Ouvre ensuite `https://ton-domaine`, entre le mot de passe : la page
garde ta session 30 jours sur cet appareil.

Les projets sont dans `/srv/domiot/projects` sur le VPS (un dossier par projet) :
sauvegarde ce dossier. Le même chemin est monté à l'identique dans le conteneur,
parce que le Docker du serveur monte des dossiers de projet pour certaines
compilations.

## Mettre à jour

```console
$ git pull
$ docker compose -f deploy/compose.yaml up -d --build
```

## Journal, arrêt

```console
$ docker compose -f deploy/compose.yaml logs -f studio
$ docker compose -f deploy/compose.yaml down
```

## Sans Docker Compose

`domiot studio DOSSIER --port 8765 --public-url https://ton-domaine` avec le mot de
passe dans `DOMIOT_STUDIO_PASSWORD` (ou `--password-file`), derrière n'importe quel
proxy HTTPS qui transmet le WebSocket vers `127.0.0.1:8765`.
