# L'atelier en ligne

`domiot online` ouvre l'atelier à tout le monde : un visiteur fait son projet, le lance et
s'en va, sans compte. Rien n'est alors enregistré, et la page le dit ; le projet peut être
téléchargé puis rouvert. Qui le veut peut créer un compte, qui garde ses projets. (Pour ton propre atelier sur un serveur, avec un mot de passe et tes projets
gardés, voir [vps.md](vps.md).)

Chaque visiteur a son propre conteneur, sans réseau, sans droits et avec des limites. Les
raisons de ce choix : [ADR 0024](../adr/0024-visitors.md), et
[ADR 0026](../adr/0026-accounts.md) pour les comptes (en anglais).

## Ce qu'il faut

- Un serveur Linux (x86-64) **réservé à ça**, avec Docker et le plugin Compose, tenu à
  jour. Les visiteurs y lancent leur code : n'y mets rien d'autre.
- 2 Go de mémoire et jusqu'à 2 processeurs par visiteur en même temps, 2 Go de plus pour
  le reste, et 20 Go de disque. Pour 4 visiteurs : 10 Go de mémoire, et 4 processeurs ou
  plus.
- Un nom de domaine dont l'enregistrement A pointe sur le serveur, et les ports 80 et 443
  ouverts.

## Installer

```console
$ git clone https://github.com/Arysis/domIOT.git && cd domIOT
$ cp deploy/online/env.example deploy/online/.env
$ nano deploy/online/.env        # le domaine, le nombre de visiteurs
$ docker compose -f deploy/online/compose.yaml --profile image build
$ docker compose -f deploy/online/compose.yaml up -d
```

L'image des visiteurs est longue à construire : elle apporte les compilateurs (plusieurs
Go) et compile le cœur Arduino pour les trois puces.

Avant de l'ouvrir à qui que ce soit, vérifie l'isolation sur ton serveur :

```console
$ pip install .
$ python3 tests/e2e/online_isolation.py --build
```

## Un mur de plus : gVisor

Un conteneur partage le noyau du serveur.
[gVisor](https://gvisor.dev/docs/user_guide/install/) en met un autre entre les deux.
Installe-le, puis mets `DOMIOT_RUNTIME=runsc` dans `deploy/online/.env`. Les programmes
tournent plus lentement. Les tests de domIOT ne le couvrent pas encore : relance la
vérification ci-dessus avec lui.

## Ce que peut faire un visiteur

| | |
| --- | --- |
| Programmes | C++ (Arduino) sur ESP32-C3, ESP32-S3, ESP32, Arduino Uno, Nano et Mega, Raspberry Pi Pico ; envoi sur la vraie carte, ESP8266 compris |
| Bibliothèques | celles des exemples des composants ; pas de réseau pour en prendre d'autres |
| Absents | ESPHome, Home Assistant, les systèmes de plusieurs appareils |
| Mémoire, processeurs | 2 Go avec les fichiers, 2 processeurs, 512 processus |
| Durée | 4 heures, 1 heure sans rien faire, 15 minutes après une coupure |
| En même temps | 2 visites par adresse, et `DOMIOT_VISITORS` en tout |

## Les comptes

Un compte, c'est un pseudo et un mot de passe, sans adresse e-mail. Un code de secours,
affiché une seule fois, permet de changer le mot de passe oublié. Les projets s'enregistrent
tout seuls et se retrouvent sur n'importe quel appareil, 30 au plus. La personne peut tout
effacer depuis la page.

Tout est dans un fichier, dans le volume Docker `accounts`. Pour le sauvegarder :

```console
$ docker compose -f deploy/online/compose.yaml exec online \
    python3 -c "import sqlite3; sqlite3.connect('/accounts/accounts.db').execute('VACUUM INTO \'/accounts/copy.db\'')"
$ docker compose -f deploy/online/compose.yaml cp online:/accounts/copy.db accounts-$(date +%F).db
$ docker compose -f deploy/online/compose.yaml exec online rm /accounts/copy.db
```

Les pseudos et les projets sont les données d'autres personnes : range bien les copies,
jette les anciennes, et dis sur ton site qui s'en occupe. Pour un atelier sans comptes,
mets `DOMIOT_ACCOUNTS=` (vide) dans `deploy/online/.env`.

## Mettre à jour

```console
$ git pull
$ docker compose -f deploy/online/compose.yaml --profile image build
$ docker compose -f deploy/online/compose.yaml up -d
```

Le redémarrage met fin aux visites en cours ; les comptes et leurs projets restent.
