# Créer son propre projet domIOT

Un projet domIOT est un dossier : un fichier `domiot.yaml` (la carte, les pièces et leurs
broches, l'alimentation, les services), un firmware (ESPHome, PlatformIO ou ESP-IDF), un ou
plusieurs scénarios et, si on veut, la configuration du Home Assistant de la simulation.

Trois façons de démarrer :

- `domiot new mon-projet` écrit un petit projet ESPHome qui marche tout de suite : un bouton
  qui allume et éteint une LED, vus par Home Assistant. On y ajoute ses pièces.
- `domiot new mon-projet --firmware arduino` fait la même chose en C++ : le programme est
  dans `firmware/src/main.cpp`, avec `setup()` et `loop()`, et les bibliothèques dans
  `firmware/platformio.ini`. C'est aussi ce que l'atelier (`domiot studio`) propose d'abord.
- `domiot example NOM mon-projet` copie l'exemple le plus proche de son idée.

Les fichiers de ce guide sont vérifiés par les tests du dépôt (`tests/test_docs.py`) :
ils passent `domiot check --strict`.

Dans l'atelier (`domiot studio`), clique sur un composant du plan : domIOT explique à quoi il
sert et comment le brancher. Pour 106 composants, « Insérer le code » ajoute à `main.cpp` un
exemple qui marche, avec tes broches, et sa bibliothèque dans `platformio.ini`. Ctrl+Z l'enlève.

## Ce que domIOT sait émuler

| Carte (`board:`) | Puce | Réseau | Sommeil profond | Firmware testé |
| --- | --- | --- | --- | --- |
| `esp32-c3-devkitm-1` | ESP32-C3 | Wi-Fi ouvert | oui, réveil par GPIO0 à GPIO5 | ESPHome, Arduino, ESP-IDF |
| `esp32-devkitc-v4` | ESP32 classique | Wi-Fi ouvert | oui | Arduino |
| `esp32-s3-devkitc-1` | ESP32-S3 | Ethernet émulé (OPENETH) | non | ESPHome |
| `arduino-uno`, `arduino-nano`, `arduino-pro-mini` | ATmega328P, 5 V | aucun | oui, réveil par interruption ou chien de garde | Arduino |
| `arduino-mega-2560` | ATmega2560, 5 V | aucun | oui, réveil par interruption ou chien de garde | Arduino |
| `raspberry-pi-pico` | RP2040, deux cœurs | aucun | attentes (`delay`, interruptions), chien de garde | Arduino |

Sur un Arduino, une broche porte le nom imprimé sur la carte : `pin: D13`, `pin: A0`.

Vingt autres cartes ont une des trois puces ESP32 et se comportent pareil, avec leurs
propres broches : `esp32-devkit-v1`, `esp32-cam`, `esp32-2432s028r`, `wemos-lolin32-lite`,
`mch2022-badge`, `esp32-c3-rust-1`, `xiao-esp32-c3`, `aitewinrobot-esp32c3-supermini`,
`xiao-esp32-s3`, `arduino-nano-esp32`, `esp32-s3-box`, `esp32-s3-box-3`, `m5stack-core-s3`,
`deneyap-kart-v2`, `nodemcu-32s`, `wemos-d1-mini32`, `lilygo-t-display`,
`waveshare-esp32-s3-zero`, `waveshare-esp32-c3-zero` et `adafruit-qtpy-esp32-c3`. Leurs écrans
et capteurs intégrés s'ajoutent comme des composants.

Quatre autres ont le RP2040 du Pico : `raspberry-pi-pico-w` (sans son Wi-Fi, ni sa LED, qui
dépend de la puce Wi-Fi), `xiao-rp2040`, `waveshare-rp2040-zero` et
`arduino-nano-rp2040-connect`. Dans un programme compilé pour un Pico, écrivez le numéro du
GPIO et non le `D2` de la carte.

`nodemcu-v2` et `wemos-d1-mini` ont un ESP8266 : domIOT compile leur programme C++ et l'envoie sur
la vraie carte, mais ne les simule pas.

`esp32-c6-devkitc-1` est connue mais pas émulée (sa radio 802.15.4 non plus).

## Étape 1 : créer le dossier

```
domiot new mon-projet              # ESP32-C3 en Wi-Fi
domiot new mon-projet --chip s3    # ESP32-S3, réseau par l'Ethernet émulé
domiot new mon-projet --firmware arduino   # en C++ ; --chip c3, s3, esp32, uno, nano, mega, pico ou esp8266
cd mon-projet
domiot check
domiot run --ui
```

Le dossier a cette forme :

```
mon-projet/
  domiot.yaml            obligatoire : la carte, le firmware, les pièces, les services
  mon-projet.yaml        le firmware ESPHome (ou un dossier firmware/ pour PlatformIO)
  scenarios/             facultatif : sans scénario, on agit soi-même sur les pièces
    essai.yaml
  home-assistant/        facultatif : configuration.yaml (+ automations.yaml...)
  components/            ESP32-S3 seulement : un correctif d'ESPHome pour l'Ethernet émulé
  .domiot/               créé par domiot : compilations et journaux des runs
```

Lancez-le une première fois tel quel, avant de changer quoi que ce soit.

## Étape 2 : décrire son montage dans domiot.yaml

`domiot.yaml` décrit le câblage. Les unités s'écrivent dans les valeurs (`100 kohm`,
`3000 mAh`). Exemple : un capteur de salon sur batterie.

Plutôt que de l'écrire à la main, on peut aussi le dessiner : `domiot edit mon-projet`
(ou `domiot studio`, pour tous tes projets) ouvre l'atelier dans le navigateur. Le code est
à gauche, le plan à droite. Le bouton « + » montre les composants, rangés par catégorie,
avec une recherche. Clique sur l'un d'eux pour le poser, puis tire un fil de sa broche
jusqu'à une broche de la carte. L'alimentation (3V3, 5V, GND) se relie toute seule sur le
dessin. `domiot.yaml` se remplit à mesure, et ses problèmes s'affichent sous le code.
Un câble se range comme tu veux : clique dessus, puis tire sur un tronçon ou sur un de ses
points ; un double-clic ajoute ou retire un point, et ses réglages changent sa couleur ou
remettent le chemin automatique. Le bouton « ? » du plan rappelle tout cela.
Ctrl+Z annule, Ctrl+Y rétablit. Ctrl+S enregistre tout : le code, `domiot.yaml` et
`editor.json` (la place des composants et le chemin des câbles). Quand le montage change, seules les lignes concernées de `domiot.yaml`
changent : tes commentaires restent. Si le fichier a été modifié ailleurs entre-temps (une
autre page, VS Code), l'atelier demande quelle version garder.

La page « Mes projets » les range du plus récent au plus ancien. Le bouton « … » d'un projet le
renomme, le duplique ou le supprime. Un projet supprimé va dans la corbeille (le dossier
`.trash`, à côté de tes projets) : il en revient avec « Restaurer », tant que tu ne la vides pas.

La première compilation d'un ordinateur télécharge environ 4 Go d'outils. Pour ne pas
l'attendre au premier ▶, clique sur « Installer les outils C++ » dans la page des projets, ou
lance `domiot prepare` (`domiot prepare esphome` pour ESPHome). Ensuite un nouveau projet
reprend ce que les autres ont compilé, et une simulation relancée sans changement ne
recompile rien.

L'atelier compile aussi d'avance, en arrière-plan, quand tu ouvres un projet et à chaque
enregistrement : quand « Programme prêt » s'affiche en bas du code, ▶ démarre tout de suite.
Il ne le fait que pour les projets que tu as créés ou déjà lancés sur cet ordinateur, car
compiler exécute les scripts du projet. `domiot studio --no-build-ahead` l'arrête.

Une pompe, une vanne ou une lampe se commande à travers un relais ou un MOSFET : relie le
relais à la carte, puis tire un fil de la pompe à la sortie du relais (NO : alimentée quand il
est actif, NC : l'inverse). Dans `domiot.yaml`, cela donne `through: relais.no`. Le bouton
« + », rubrique « Montage », pose aussi une breadboard : glisse un composant dessus, ses
pattes entrent dans les trous, et les fils vont d'un trou à l'autre, à la carte ou à un
composant. domIOT ne calcule ni les volts ni les ampères de ces fils.

Le code s'écrit dans un vrai éditeur : couleurs, Ctrl+F pour chercher, propositions des
fonctions Arduino pendant la frappe, et leur explication sous la souris. Si le programme ne
compile pas, l'éditeur s'ouvre sur la ligne à corriger. Le moniteur série, sous le plan,
montre ce que le programme écrit avec `Serial.println`.

Le bouton ▶ (ou Ctrl+Entrée) enregistre, compile, puis lance le programme, avec le scénario
choisi s'il y en a un : les LED s'allument sur le plan, les
écrans affichent, le journal défile en bas. Des curseurs changent la température, la
lumière et les autres mesures pendant la simulation, et un clic sur le bouton dessiné
l'enfonce. « Importer de Wokwi » reprend le câblage d'un `diagram.json` de Wokwi.

<!-- domiot.yaml du capteur de salon, vérifié par tests/test_docs.py -->
```yaml
# Un capteur de salon sur batterie.
format: 1                       # toujours 1
name: capteur-salon             # minuscules, chiffres et tirets
board: esp32-c3-devkitm-1
firmware:                       # UNE seule source
  esphome: capteur-salon.yaml   # ou platformio: firmware, ou idf: firmware

buses:                          # seulement avec de l'I2C ou du SPI
  i2c0: {type: i2c, sda: GPIO6, scl: GPIO7}

parts:
  - id: bouton                  # l'id sert dans le scénario : bouton.press
    type: push_button
    pin: GPIO1
    pull: down                  # obligatoire pour un bouton ou un contact
    wake: true                  # le firmware se réveille sur cette broche (C3 : GPIO0 à GPIO5)
  - id: porte
    type: reed_switch
    pin: GPIO3
    pull: down
    pull_resistor: 100 kohm     # résistance externe ; sans cette ligne, celle de la puce
    wake: true
  - id: voyant
    type: led
    pin: GPIO10                 # pas GPIO8 : il pilote la LED RGB de la DevKitM-1
    color: green
  - id: bme280                  # température, humidité, pression
    type: bme280
    bus: i2c0
    address: 0x76
  - id: pont_batterie           # le firmware lit la batterie sur son ADC
    type: voltage_divider
    pin: GPIO4
    r_top: 1 Mohm
    r_bottom: 1 Mohm
    capacitor: 100 nF
  - id: batterie
    type: li_ion_18650
    capacity: 3000 mAh
  - id: regulateur
    type: ldo_ht7333

power:                          # qui alimente qui, de la source vers la carte
  - {from: batterie, to: regulateur}
  - {from: regulateur, to: board.3v3}
  - {from: batterie, to: pont_batterie}

services:
  home_assistant:
    config: home-assistant      # dossier avec configuration.yaml
```

Règles que `domiot check` fait respecter, avec la ligne de l'erreur :

- il refuse les broches dangereuses : GPIO2 avec un pull-down empêche le C3 de démarrer, et
  il propose une autre broche ;
- avec un panneau solaire, ajoutez `{from: panneau, to: chargeur}` et
  `{from: chargeur, to: batterie}` (chargeur `cn3791` ou `tp4056`), comme dans l'exemple
  `boite-aux-lettres` ;
- un objet sur secteur n'a pas de section `power` : il ne dort jamais et sa batterie n'est
  pas suivie.

## Étape 3 : adapter le firmware au simulateur

domIOT ne modifie jamais le firmware : c'est le vrai binaire. Il doit seulement viser le
réseau fermé du run, où tout se trouve à 192.168.4.2.

| Réglage | Dans le simulateur | Pourquoi |
| --- | --- | --- |
| Wi-Fi | SSID `Espressif` (ou celui de `wifi:` dans domiot.yaml), mot de passe vide | Le point d'accès émulé est ouvert : WPA2 n'est pas émulé |
| Broker MQTT | 192.168.4.2, port 1883 | Le Mosquitto du run |
| Heure (NTP) | 192.168.4.2 | Il répond avec la date simulée ; pas d'Internet |
| Journal série | UART0, 115200 bauds | domiot lit les journaux là |
| ESPHome | `api: outgoing_connection: {host: 192.168.4.2}` | L'appareil appelle le Home Assistant du run |

Le firmware ESPHome écrit par `domiot new` contient déjà ces réglages, avec en commentaire ce
qu'il faut changer pour la vraie carte (son Wi-Fi depuis `secrets.yaml`, et enlever
`outgoing_connection`). Les broches de la configuration ESPHome doivent correspondre à
`domiot.yaml`.

En Arduino (PlatformIO), partez du `platformio.ini` de l'exemple `boite-aux-lettres` :
l'environnement du simulateur passe ces réglages en `build_flags`, et un environnement
`real` prend ceux de la maison dans `secrets.ini`.

## Étape 4 : écrire le scénario et ses contrôles

Un scénario dit ce qui arrive à l'objet et ce qui doit être vrai à la fin. Un fichier par
histoire, dans `scenarios/`.

<!-- scénario du capteur de salon, vérifié par tests/test_docs.py -->
```yaml
format: 1
description: Trois jours, la porte s'ouvre matin et soir, on appuie une fois.
duration: 3d                        # us, ms, s, min, h ou d
start: "2027-01-11T00:00:00+01:00"  # date simulée du début
timezone: Europe/Paris              # les heures suivent l'heure d'été, comme HA

world:                              # ce que lisent les capteurs
  temperature: {mean: 19 °C, swing: 3 °C, peak: "16:00"}
  humidity: 55 %

                                    # une pompe, un chauffage, un ventilateur… les changent
                                    # quand ils marchent (réglage effect)

events:                             # <id de la pièce>.<action>
  - every: day at 07:30
    do: porte.open
    for: 5s                         # l'action est défaite après 5 s
  - every: day at 19:00
    do: porte.open
    for: 5s
  - at: day 2 12:00
    do: bouton.press
    for: 200ms

checks:                             # évalués à la fin ; un échec = code de sortie 1
  - output of voyant within 2s after bouton.press
  - ha_state within 30s after porte.open
  - batterie.voltage > 3.4 V always
```

| Forme de contrôle | Exemple | Vrai quand |
| --- | --- | --- |
| Réaction à une action | `ha_state within 30s after porte.open` | Home Assistant voit un changement dans les 30 s, à chaque fois. Aussi `mqtt_message`, `ha_notification`, `output of <pièce>` |
| Grandeur d'une pièce | `batterie.voltage > 3.4 V always` | Toujours vrai ; ou `at end`, `at day 2 12:00` |
| Suivi du monde | `sensor.salon_temperature follows world.temperature within 0.1 °C` | L'entité suit la valeur simulée |
| Écran | `display of minitel shows "Lampe" within 30s after minitel.envoi` | Le texte apparaît |

Avec plusieurs scénarios, domiot prend le premier par ordre alphabétique ;
`--scenario nom` en choisit un autre.

## Étape 5 : le Home Assistant du projet

Chaque run a son Home Assistant jetable, dans Docker, à l'heure simulée. Votre vrai Home
Assistant n'est jamais touché.

- MQTT et ESPHome : rien à configurer, domIOT branche l'intégration et ajoute l'appareil.
- Automatisations : dans `automations.yaml`, comme chez vous. Vous pouvez y copier le YAML
  de vos automatisations pour les essayer sur l'objet simulé.
- `ha_state` avec MQTT : listez les entités suivies dans
  `services.home_assistant.watch`.

## Étape 6 : lancer, regarder, corriger

1. `domiot check` vérifie domiot.yaml et les scénarios ; `--strict` refuse aussi les
   avertissements.
2. `domiot build` compile seulement le firmware.
3. `domiot run --days 1` joue une seule journée.
4. `domiot run --ui` ouvre la page web, en pause : Lecture, puis les boutons de chaque pièce.
5. `--serial` affiche chaque ligne série ; chaque run laisse `events.jsonl`, `serial.log`,
   `energy.csv` et `home-assistant.log` dans `.domiot/runs/`.

## Étape 7 : l'envoyer sur la vraie carte

Dans l'atelier (`domiot studio`), branchez la carte en USB et cliquez sur « Envoyer sur ma
carte ». domIOT compile le programme, le navigateur l'écrit sur la carte, puis la fenêtre montre
ce qu'elle écrit sur son port série. Il faut Chrome, Edge ou Firefox (151 ou plus récent), sur un
ordinateur. Pour un Pico, l'atelier donne un fichier `.uf2` à copier sur la carte.

- Un projet relié au réseau simulé demande d'abord votre Wi-Fi. Vos fichiers ne changent pas : la
  version pour la vraie carte est dans `.domiot/board/`, que git et le zip de l'atelier ignorent.
- La liste des ports est vide ? Certains câbles USB ne font que charger, et certaines cartes
  demandent un pilote (CP210x ou CH340).
- La carte ne passe pas en mode envoi ? Tenez son bouton BOOT (ou FLASH) pendant la connexion.

## Pièges connus

- Wi-Fi ouvert seulement, pas d'Internet : tout passe par 192.168.4.2.
- L'ESP32-S3 n'a pas de Wi-Fi émulé : son réseau est l'Ethernet émulé (OPENETH, ESP-IDF
  seulement), et il ne dort pas encore.
- L'énergie est « non calibrée » tant que la carte n'a pas été mesurée (docs/bench.md).
- Sur le C3, évitez GPIO2, GPIO8 et GPIO9 pour les contacts ; `domiot check` le signale.
