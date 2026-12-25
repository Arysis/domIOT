// The studio in French: what domIOT's Python side says (the checks, the errors), which
// stays in English in the command line. A message without a rule here is shown as it
// came. Names of parts, settings and actions are in fr.json, next to this file.
"use strict";

const q = "(?:'([^']*)'|\"([^\"]*)\")";  // Python's repr of a text

// [English pattern, French text]: $1, $2… are the pattern's groups; Q is a quoted name
const RULES = [
  // project.py: the schema
  ["Q needs its unit: write (.+)", "$1 a besoin de son unité : écris $2"],
  ["(-?[\\d.]+) needs its unit: write (.+)", "$1 a besoin de son unité : écris $2"],
  ["Q is not a value with its unit, write it like '(.+)'", "« $1 » n'est pas une valeur avec son unité. Exemple : $2"],
  ["missing 'pin'.*", "sa broche n'est reliée à rien : tire un fil jusqu'à la carte"],
  ["missing 'pins'.*", "ses broches ne sont reliées à rien : tire des fils jusqu'à la carte"],
  ["missing 'bus'.*", "il n'est relié à rien : tire un fil jusqu'à la carte"],
  ["missing '(sda|scl|mosi|sclk|miso)'.*", "la broche $1 n'est pas reliée à la carte"],
  ["missing '(\\w+)'.*", "il manque « $1 »"],
  ["Q is not text; if you meant text, put it in quotes", "« $1 » n'est pas du texte ; si c'en est, mets-le entre guillemets"],
  ["expected keys and values \\(key: value\\), not (.+)", "il faut des lignes « clé: valeur », pas $1"],
  ["expected a list \\(one '- ' line per item\\), not (.+)", "il faut une liste (une ligne « - » par élément), pas $1"],
  ["Q is not a pin name.*", "« $1 » n'est pas un nom de broche : écris GPIO et un numéro, comme GPIO5 (sur un Arduino, D5 ou A0)"],
  ["Q is not a valid project name.*", "« $1 » n'est pas un nom de projet : minuscules, chiffres et tirets"],
  ["Q is not a valid name.*", "« $1 » n'est pas un nom valable : minuscules, chiffres et _, avec une lettre au début"],
  ["Q is not a duration.*", "« $1 » n'est pas une durée : écris un nombre et une unité (us, ms, s, min, h, d), comme 30s ou 1.5h"],
  ["Q is not an action.*", "« $1 » n'est pas une action : écris composant.action, comme reed_trappe.open"],
  ["Q is not a part, a port or a rail.*", "« $1 » n'est ni un composant ni une alimentation de la carte"],
  ["(.+) is not allowed, use one of: (.+)", "$1 n'est pas possible. Au choix : $2"],
  ["needs exactly one of (.+)", "il en faut un et un seul parmi : $1"],
  ["unknown key '(\\w+)', did you mean '(\\w+)'\\?.*", "« $1 » n'existe pas ici ; peut-être « $2 » ?"],
  ["unknown key (.+?)(?: \\(allowed: (.+)\\))?", "clé inconnue : $1 (possibles : $2)"],
  // The compiler (gcc), what one meets most
  ["expected ['‘](.+?)['’] before ['‘](.+?)['’] token", "il manque « $1 » avant « $2 »"],
  ["expected ['‘](.+?)['’] before (.+)", "il manque « $1 » avant $2"],
  ["expected ['‘](.+?)['’] at end of input", "il manque « $1 » à la fin du fichier"],
  ["['‘](.+?)['’] was not declared in this scope(?:; did you mean ['‘](.+?)['’]\\?)?", (m) => `« ${m[1]} » n'est pas déclaré ici${m[2] ? ` ; peut-être « ${m[2]} » ?` : ""}`],
  ["(\\S+\\.h\\w*): No such file or directory", "$1 est introuvable : ajoute sa bibliothèque dans platformio.ini, sous lib_deps"],
  // The build
  ["The emulator is installed but does not start: [^]*apt install ([^\\n(]+)[^]*", "il manque des bibliothèques du système pour l'émulateur : lance « sudo apt install $1 », puis recommence"],
  ["The emulator is installed but does not start: ([^]+)", "l'émulateur est installé, mais il ne démarre pas : $1"],
  ["Cannot (?:prepare|install): ([^]+)", (m) => `installation impossible : ${fr(m[1])}`],
  ["PlatformIO not found.*", "PlatformIO n'est pas installé : lance « pip install platformio », puis relance l'atelier"],
  ["(?:Cannot start: )?neither the esphome command .*", "il faut Docker (ou la commande esphome) pour compiler un projet ESPHome : installe Docker Desktop, puis relance l'atelier"],
  ["Cannot start: PlatformIO not found.*", "PlatformIO n'est pas installé : lance « pip install platformio », puis relance l'atelier"],
  ["Cannot start: this DomIOT-qemu plays the sensors.*", "L'émulateur installé est trop ancien pour cette carte : lance « domiot emulator install », puis relance l'atelier"],
  ["Cannot start: the firmware build failed.*", "La compilation a échoué : le détail est dans l'onglet Compilation"],
  // project.py: domiot.yaml
  ["file not found", "fichier introuvable"],
  ["invalid YAML: (.+)", "ce YAML n'est pas valable : $1"],
  ["expected a mapping.*", "il faut des lignes « clé: valeur »"],
  ["unknown board Q.*", "la carte « $1 » est inconnue"],
  ["(ESPHome|ESP-IDF) does not run on (.+)", "$1 ne marche pas sur $2 : choisis le C++ (Arduino)"],
  ["(.+) has no UART(\\d): write uart: 1", "la carte $1 n'a pas de port série $2 : choisis le port 1"],
  ["(.+) has no network", "la carte $1 n'a pas de réseau"],
  ["on (.+), (\\w+) of UART(\\d) is always (\\w+)", "sur la carte $1, la broche $2 du port série $3 est toujours $4"],
  ["on (.+), (\\w+) is always (\\w+)", "sur la carte $1, $2 est toujours la broche $3"],
  ["(\\w+) is not played on (.+)", "« $1 » n'est pas simulé sur la carte $2"],
  ["(.+) has no pull-down resistor inside: .*", "la carte $1 n'a pas de résistance pull-down : choisis « up », ou ajoute ta propre résistance avec pull_resistor"],
  ["(\\w+) of (.+) only reads analog levels", "$1 de la carte $2 ne sert qu'à lire une tension"],
  ["(.+) is known but cannot be simulated yet.*Boards that can: (.+)", "$1 ne peut pas encore être simulée. Cartes possibles : $2"],
  ["((?:GPIO|D|A)\\d+) is already used by (.+)", "$1 est déjà prise par $2"],
  ["((?:GPIO|D|A)\\d+) does not exist on (.+?) \\(.*", "$1 n'existe pas sur la carte $2"],
  ["((?:GPIO|D|A)\\d+) is reserved on (.+?): (.+)", (m) => `${m[1]} n'est pas utilisable sur la carte ${m[2]} : ${note(m[3])}`],
  ["((?:GPIO|D|A)\\d+) is (.+): domIOT reads the firmware log there", (m) => `${m[1]} : ${note(m[2])}. domIOT y lit le journal du programme`],
  ["on (.+), ((?:GPIO|D|A)\\d+) (.+)", (m) => `sur la carte ${m[1]}, ${m[2]} ${note(m[3])}`],
  ["((?:GPIO|D|A)\\d+) is a strapping pin that (.+): a pull-down holds it low.*Free pins that fit: (.+)", (m) => `${m[1]} sert au démarrage (${note(m[2])}) : tirée vers le GND, la carte ne démarrera pas. Broches possibles : ${m[3].replaceAll(" to ", " à ")}`],
  ["((?:GPIO|D|A)\\d+) is a strapping pin \\((.+)\\): make sure.*", (m) => `${m[1]} sert au démarrage (${note(m[2])}) : le composant ne doit pas changer son état à ce moment-là`],
  ["((?:GPIO|D|A)\\d+) is a strapping pin: (.+)", (m) => `${m[1]} sert au démarrage (${note(m[2])})`],
  ["((?:GPIO|D|A)\\d+) cannot wake the chip from deep sleep; wake-up pins on (.+): (.+)", "$1 ne peut pas réveiller la puce. Broches qui le peuvent : $3"],
  ["(\\w+) needs an analog input and ((?:GPIO|D|A)\\d+) has none; ADC pins: (.+)", "il faut une entrée analogique, et $2 n'en est pas une. Broches possibles : $3"],
  ["((?:GPIO|D|A)\\d+) is on ADC(\\d): .*Other ADC pins: (.+)", "$1 est sur l'ADC$2, qui a des limites. Autres broches : $3"],
  ["nothing drives its Q: give it a GPIO.*", "rien ne commande sa broche « $1 » : tire un fil jusqu'à la carte, ou jusqu'à la sortie d'un relais ou d'un MOSFET"],
  ["Q has a GPIO and a switch: keep one of them", "« $1 » est relié à la carte et à un relais : garde un seul des deux"],
  ["Q \\((.+)\\) is not a switch: .*", "« $1 » ne commande rien : prends un relais, un MOSFET ou un relais statique"],
  ["a (\\w+) has no output Q, it has: (.+)", "« $1 » n'a pas de sortie « $2 » ; il a : $3"],
  ["(\\w+)\\.(k\\d): nothing drives Q of Q", "le relais $2 de « $1 » n'est pas commandé : relie sa broche $3 à la carte"],
  ["duplicate part id Q", "le nom « $1 » est pris deux fois"],
  ["Q is reserved for scenario actions", "le nom « $1 » est réservé aux scénarios"],
  ["unknown part type Q.*", "le composant « $1 » est inconnu"],
  ["unknown bus Q.*", "le bus « $1 » n'existe pas"],
  ["(\\w+) needs an (\\w+) bus", "$1 a besoin d'un bus $2"],
  ["no file Q in the project", "le fichier « $1 » n'est pas dans le projet"],
  ["an? (\\w+) answers at (.+), not (0x\\w+)", "un $1 répond à l'adresse $2, pas $3"],
  ["(0x\\w+) on bus Q is already Q's", "l'adresse $1 est déjà prise par « $3 » sur ce bus"],
  ["Q is out of range: at least (.+)", "« $1 » est trop petit : au moins $2"],
  ["Q is out of range: at most (.+)", "« $1 » est trop grand : au plus $2"],
  ["(.+) in total: the ADC reads such a divider wrong without a capacitor.*", "$1 au total : sans condensateur entre la broche et le GND, la mesure sera fausse"],
  ["Q is not in any power link.*", "« $1 » n'est relié à aucune alimentation"],
  ["(.+) has no rail Q.*", "$1 n'a pas d'alimentation « $2 »"],
  ["unknown part Q.*", "le composant « $1 » n'existe pas"],
  ["Q \\((\\w+)\\) has no power connection", "« $1 » n'a pas de borne d'alimentation"],
  ["an? (\\w+) has no port Q, it has: (.+)", "un $1 n'a pas de borne « $2 » ; il a : $3"],
  ["(\\S+) is an (in|out)put, not a (\\w+)", "$1 n'est pas dans le bon sens"],
  ["Q \\((\\w+)\\) cannot be a source", "« $1 » ne fournit pas de courant"],
  ["Q \\((\\w+)\\) cannot be a destination", "« $1 » ne reçoit pas de courant"],
  ["Q has several (?:in|out)puts: write (.+)", "« $1 » a plusieurs bornes : écris $2"],
  ["(\\S+)/configuration\\.yaml does not exist", "$1/configuration.yaml n'existe pas"],
  ["Q is longer than 32 bytes.*", "« $1 » est trop long : 32 caractères au plus pour un nom de Wi-Fi"],
  ["WPA2 is not emulated yet.*", "le WPA2 n'est pas encore simulé : le Wi-Fi du simulateur est ouvert. Compile le programme avec un mot de passe vide"],
  ["Q does not exist", "« $1 » n'existe pas"],
  ["Q is not an ESP-IDF project: no CMakeLists.txt", "« $1 » n'est pas un projet ESP-IDF : pas de CMakeLists.txt"],
  ["Q is not a file", "« $1 » n'est pas un fichier"],
  ["an Arduino sketch is not built by domiot yet.*", "domIOT ne compile pas encore un croquis Arduino : mets-le dans un projet PlatformIO, comme examples/boite-aux-lettres"],
  ["(.+): it has no api: section.*", "$1 : il n'y a pas de section api:, donc Home Assistant ne voit pas l'appareil"],
  ["(.+): it has no api: outgoing_connection.*add (.+)", "$1 : le réseau simulé est fermé, l'appareil doit appeler Home Assistant lui-même. Ajoute $2"],
  // project.py: the scenarios
  ["the scenario must last longer than zero", "le scénario doit durer plus de zéro"],
  ["timezone needs 'start'.*", "timezone a besoin de « start », pour connaître la date"],
  ["Q is not a date and time.*", "« $1 » n'est pas une date et une heure. Exemple : 2027-01-11T00:00:00+01:00"],
  ["Q needs a time zone.*", "« $1 » a besoin d'un fuseau horaire : ajoute +01:00 à la fin, ou une ligne timezone: Europe/Paris"],
  ["Q does not match (.+), which is at (.+) on that date.*", "« $1 » ne correspond pas à $2, qui est à $3 ce jour-là"],
  ["pvgis needs the location.*", "pvgis a besoin de la position (lat et lon) du panneau"],
  ["Q is before the start of the scenario", "« $1 » est avant le début du scénario"],
  ["Q is after the end of the scenario \\((.+)\\)", "« $1 » est après la fin du scénario ($2)"],
  ["Q needs 'start' to know which weekday.*", "« $1 » a besoin de « start », pour connaître le jour de la semaine"],
  ["'for' must be longer than zero", "« for » doit durer plus de zéro"],
  ["'for' \\((.+)\\) must be shorter than the repetition \\((.+)\\)", "« for » ($1) doit être plus court que la répétition ($2)"],
  ["unknown target Q.*", "« $1 » n'existe pas dans le projet"],
  ["(\\S+): (.+) cannot Q, it can: (.+)", "$1 : cette action n'existe pas. Au choix : $4"],
  ["(\\S+): (.+) has no scenario action", "$1 : ce composant n'a pas d'action"],
  ["invalid duration Q.*", "« $1 » n'est pas une durée : écris un nombre et une unité (us, ms, s, min, h, d), comme 30s"],
  ["invalid time of day (.+)", "$1 n'est pas une heure"],
  ["days are counted from 1", "les jours se comptent à partir de 1"],
  ["invalid 'at' Q.*", "« $1 » : écris « day 3 18:00 », « 18:00 » ou une durée comme « 2h »"],
  ["invalid 'every' Q.*", "« $1 » : écris « day at 10:12 », « monday at 08:00 » ou une durée comme « 30min »"],
  ["invalid check Q.*", "la vérification « $1 » n'est pas comprise. Exemple : batterie.voltage > 3.3 V always"],
  ["(\\S+): an? (\\w+) has no Q, it has: (.+)", "$1 : un $2 n'a pas « $3 » ; il a : $4"],
  ["(\\S+) needs its unit after the value, in (.+)", "$1 a besoin de son unité après la valeur, en $2"],
  ["(\\S+) is in (\\S+), not (\\S+)", "$1 est en $2, pas en $3"],
  ["unknown unit Q", "l'unité « $1 » est inconnue"],
  ["Q is not a number followed by a unit, like Q", "« $1 » n'est pas un nombre suivi d'une unité, comme $2"],
  ["(.+); write it in (\\S+), like '(.+)'", (m) => `${fr(m[1])}. Écris-le en ${m[2]}, comme « ${m[3]} »`],
  // editor.py, studio.py, system.py
  ["(\\S+) was changed elsewhere since this page read it", "le fichier $1 a été modifié ailleurs (une autre page ou un éditeur de texte) depuis que cette page l'a lu"],
  ["fix domiot.yaml in Code first: ([^]+)", (m) => `corrige d'abord domiot.yaml : ${fr(m[1])}`],
  ["(?:.*[\\\\/])?(\\S+) is not valid YAML: ([^]+)", "$1 n'est pas un YAML valable : $2"],
  ["(?:.*[\\\\/])?(\\S+), line (\\d+): (\\S+): (.+)", (m) => `${m[1]}, ligne ${m[2]}, ${m[3]} : ${fr(m[4])}`],
  ["(?:.*[\\\\/])?(\\S+) is not a mapping", "$1 doit contenir des lignes « clé: valeur »"],
  ["the tools are already being installed", "les outils sont déjà en cours d'installation"],
  ["a run is already going: stop it first", "une simulation tourne déjà : arrête-la d'abord"],
  ["a run of (\\S+) is already going: stop it first", "une simulation de $1 tourne déjà : arrête-la d'abord"],
  ["a system's run is already going: stop it first", "la simulation d'un système tourne déjà : arrête-la d'abord"],
  ["a project's run is going: stop it first", "la simulation d'un projet tourne : arrête-la d'abord"],
  ["no run (?:of this project )?is going", "aucune simulation ne tourne"],
  ["fix the problems first.*", "corrige d'abord les erreurs de la liste des problèmes"],
  ["fix the system first: ([^]+)", "corrige d'abord le système : $1"],
  ["every place is taken", "tout l'atelier est occupé pour l'instant. Cette page réessaie toute seule : garde-la ouverte"],
  ["too many visits from this address", "trop de visites en même temps depuis ta connexion. Ferme un autre onglet de l'atelier : cette page réessaie toute seule"],
  ["this visit is over", "ta visite est terminée"],
  ["the studio did not start.*", "l'atelier n'a pas démarré. Cette page réessaie toute seule"],
  ["not without an account", "impossible sans compte"],
  ["without an account, a project is in C\\+\\+", "sans compte, un projet est en C++"],
  ["too many commands at once", "trop de demandes à la fois : attends un instant"],
  ["this file is not a project downloaded from the studio", "ce fichier n'est pas un projet téléchargé depuis l'atelier"],
  ["this file is too big \\((\\d+) KB at most\\)", "ce fichier est trop gros ($1 Ko au plus)"],
  ["too many wrong passwords.*", "trop de mots de passe faux : attends dix minutes"],
  ["wrong password", "mot de passe faux"],
  ["log in (?:again|first)", "connecte-toi"],
  ["this project was renamed or deleted: go back to the list", "ce projet a été renommé ou supprimé depuis une autre page : reviens à « Mes projets »"],
  ["this project is no longer in the trash", "ce projet n'est plus dans la corbeille"],
  ["some files of the trash could not be deleted.*", "certains fichiers n'ont pas pu être supprimés : un autre programme les utilise"],
  ["(\\S+) is in use: close the programs.*", "« $1 » est utilisé par un autre programme : ferme-le (éditeur, terminal, explorateur), puis recommence"],
  ["(\\S+) was not copied: ([^]+)", "« $1 » n'a pas pu être copié : $2"],
  ["a device belongs to its system.*", "un appareil fait partie de son système : change-le dans system.yaml"],
  ["wire (\\S+) to the board first: its pins are in the code", "relie d'abord $1 à la carte : ses broches sont dans le code"],
  ["the program has no void (\\w+)\\(\\)", "le programme n'a pas de void $1()"],
  ["a brace is missing at the end of (\\w+)\\(\\)", "il manque une accolade à la fin de $1()"],
  ["this part has no example yet", "ce composant n'a pas encore d'exemple"],
  ["the program already deals with (\\S+)", "le programme s'occupe déjà de $1"],
  ["the library of (\\S+) only knows the first I2C bus", "la bibliothèque de $1 ne connaît que le premier bus I2C"],
  ["(\\S+) is a system: open one of its devices", "$1 est un système : ouvre un de ses appareils"],
  ["open a project first", "ouvre d'abord un projet"],
  ["no project Q", "le projet « $1 » n'existe pas"],
  ["Q: a project's name is lowercase letters.*", "« $1 » : un nom de projet s'écrit en minuscules, chiffres et tirets, 32 caractères au plus"],
  ["there is already a folder (\\S+) in (\\S+)", "il y a déjà un dossier $1 dans $2"],
  ["there is already a folder (\\S+)", "il y a déjà un dossier $1"],
  ["there is already a scenario (\\S+)", "il y a déjà un scénario $1"],
  ["(\\S+) has no devices: \\[\\.\\.\\.\\] list to add to", "$1 n'a pas de liste devices: [...] à compléter"],
  ["a system has two devices or more", "un système a au moins deux appareils"],
  ["each device needs a name of its own", "chaque appareil a besoin d'un nom à lui"],
  ["Q: a scenario's name is.*", "« $1 » : un nom de scénario s'écrit en minuscules, chiffres, - et _"],
  ["Q: (?:a device's name is )?lowercase letters.*", "« $1 » : minuscules, chiffres et tirets seulement"],
  ["new_system needs the devices' names", "donne le nom des appareils"],
  ["Q is not a file of the project", "« $1 » n'est pas un fichier du projet"],
  ["Q is not a text file the studio edits", "« $1 » n'est pas un fichier que l'atelier peut modifier"],
  ["no file (\\S+)", "le fichier $1 n'existe pas"],
  ["(?:(\\S+) is )?too big(?: for the page)?.*", "fichier trop gros pour cette page"],
  ["domiot.yaml is the project itself: it stays", "domiot.yaml est le projet lui-même : il ne se supprime pas"],
  ["(\\S+): devices: two or more project folders", "$1 : il faut au moins deux appareils dans devices"],
  ["(\\S+): device Q: no .*", "$1 : l'appareil « $2 » n'a pas de domiot.yaml"],
  ["(\\S+): each device's project needs a name of its own", "$1 : chaque appareil a besoin d'un nom à lui"],
  ["(\\S+): scenario (\\S+): no device Q", "$1, scénario $2 : l'appareil « $3 » n'existe pas"],
  ["(\\S+): scenario (\\S+): (\\S+) has no Q", "$1, scénario $2 : $3 n'a pas « $4 »"],
  ["(\\S+): scenario (\\S+): the same (\\S+) as (\\S+)'s", "$1, scénario $2 : « $3 » doit être le même que pour $4"],
  // wokwi.py
  ["not JSON.*", "ce fichier n'est pas un diagram.json de Wokwi"],
  ["not a Wokwi diagram.*", "ce fichier n'est pas un schéma de Wokwi"],
  ["the diagram has no ESP32 or Arduino board", "ce schéma n'a pas de carte ESP32 ou Arduino"],
  ["the board (\\S+) is not emulated by domiot: (.+)", "la carte $1 n'est pas simulée par domIOT. Cartes possibles : $2"],
  ["(\\S+): the colour (.+) is not one of domiot's, red instead", "$1 : la couleur $2 n'existe pas ici, rouge à la place"],
  ["(\\S+): on a second I2C bus.*", "$1 : sur un deuxième bus I2C, non repris"],
  ["(\\S+): SDA or SCL is not wired to a GPIO", "$1 : SDA ou SCL n'est pas relié à une broche"],
  ["(\\S+) \\((\\S+)\\): not a part domiot imports, left out", "$1 ($2) : composant non repris"],
  ["(\\S+) \\((\\S+)\\): its signal pin.*", "$1 ($2) : sa broche n'est reliée à rien, non repris"],
  // run.py, the control API
  ["the project has no scenario.*", "le projet n'a pas de scénario"],
  ["no scenario Q.*", "le scénario « $1 » n'existe pas"],
  // runchecks.py: a check's detail
  ["(\\d+) of (\\d+)", "$1 sur $2"],
  ["(\\d+) of (\\d+), the first miss at day (\\d+) (.+)", "$1 sur $2, premier manqué le jour $3 à $4"],
  ["not evaluated without a broker", "pas évaluée sans MQTT"],
  ["not evaluated without Home Assistant", "pas évaluée sans Home Assistant"],
  ["not evaluated without output parts", "pas évaluée sans composant de sortie"],
  ["not evaluated: (.+)", "pas évaluée : $1"],
  ["lowest (.+)", "au plus bas $1"],
  ["highest (.+)", "au plus haut $1"],
  ["(\\S+ \\S+) at day (\\d+) (.+)", "$1 le jour $2 à $3"],
  ["at day (\\d+) (.+)", "le jour $1 à $2"],
  ["not on the screen at the end", "pas à l'écran à la fin"],
  ["(\\S+) took no number in this run", "$1 n'a pas eu de valeur"],
  ["(\\d+) values, at most (.+) off", "$1 valeurs, écart d'au plus $2"],
].map(([pattern, text]) => [new RegExp(`^${pattern.replace(/Q/g, q)}$`), text]);

function fr(message) {
  const said = String(message).trim();
  if (LANG !== "fr") return said;
  for (const [pattern, text] of RULES) {
    const hit = pattern.exec(said);
    if (!hit) continue;
    // A quoted name fills one of two groups: keep the one that matched
    const quoted = [];
    const source = pattern.source.split(q);
    let at = 0;
    source.forEach((piece, i) => {
      for (let n = groupsIn(piece); n > 0; n--) quoted.push(hit[++at]);
      if (i < source.length - 1) { quoted.push(hit[at + 1] ?? hit[at + 2]); at += 2; }
    });
    const groups = [said, ...quoted];
    if (typeof text === "function") return text(groups);
    return text.replace(/\$(\d)/g, (_, n) => (groups[+n] ?? "").replace(/ to (?=(?:GPIO|D|A)\d)/g, " à ")).replace(" (possibles : )", "");
  }
  return said;
}

// Capturing groups in a piece of a pattern
function groupsIn(piece) {
  return (piece.replace(/\\./g, "").match(/\((?!\?)/g) || []).length;
}

// A board's remark on a pin (boards/*.yaml)
function note(text) {
  return (typeof cat === "object" && cat && cat.words.notes[text]) || text;
}
