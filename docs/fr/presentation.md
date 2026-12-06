# domIOT en bref

domIOT simule un objet connecté de bout en bout, avant de souder quoi que ce soit :

- le **vrai firmware** ESP32, sans modification ;
- les **capteurs** et actionneurs ;
- l'**énergie** : batterie 18650, panneau solaire, régulateurs ;
- le **Wi-Fi et MQTT**, vers un **vrai Home Assistant**.

Le tout sur une horloge virtuelle : une semaine de boîte aux lettres en quelques minutes,
avec le deep sleep et le réveil sur la trappe.

Le projet est en **phase 0** (exploration). Le premier objectif est la boîte aux lettres
connectée sur ESP32-C3, avec une interface web pour voir la simulation et une ligne de
commande complète.

La documentation de référence est en anglais pour ouvrir le projet à tous ; ce guide en
français sera complété avec le guide de démarrage.
