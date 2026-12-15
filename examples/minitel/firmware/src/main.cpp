/*
 * Minitel domotique : un ESP32 entre la prise DIN d'un Minitel et Home Assistant
 * (exemple domIOT, M10).
 *
 * Câblage (voir ../README.md) : la prise DIN du Minitel sur UART2 de l'ESP32,
 * RX GPIO16 et TX GPIO17, comme sur le dongle iodeo. 1200 bauds, 7 bits, parité paire.
 *
 * Ce que fait le programme :
 *   - il affiche une page Vidéotex avec l'état de la lampe du salon et du soleil, que
 *     Home Assistant publie sur MQTT (sujets maison/<domaine>/<objet>/state),
 *     et l'heure ;
 *   - le clavier est une entité « event » de Home Assistant (découverte MQTT, sujet
 *     minitel/clavier) : une fois connecté, il dit « bonjour » et Home Assistant lui
 *     renvoie les états ;
 *   - « 1 » puis Envoi envoie « touche_1 » : une automatisation de Home Assistant
 *     allume ou éteint la lampe, et la page suit ;
 *   - Sommaire redessine la page, Correction efface la saisie.
 *
 * Les lignes « [domiot] cle=valeur » sont stables : les tests automatiques les lisent.
 */
#include <Arduino.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <time.h>

#define MINITEL_RX 16
#define MINITEL_TX 17

#ifndef WIFI_SSID
#error "WIFI_SSID manquant : compile avec un environnement de platformio.ini"
#endif
#ifndef MQTT_USER
#define MQTT_USER ""
#define MQTT_PASSWORD ""
#endif
#ifndef NTP_HOST
#define NTP_HOST "pool.ntp.org"
#endif
static_assert(sizeof(WIFI_SSID) > 1 && sizeof(MQTT_HOST) > 1,
              "Réglages vides : copie secrets.example.ini en secrets.ini et remplis-le");

// Codes Vidéotex (STUM 1B)
const uint8_t FF = 0x0C, US = 0x1F, ESC = 0x1B, CAN = 0x18, SEP = 0x13, COFF = 0x14,
              CON = 0x11, SO = 0x0E, SI = 0x0F, REP = 0x12, SS2 = 0x19;
const uint8_t ENVOI = 0x41, SOMMAIRE = 0x46, CORRECTION = 0x47;
const uint8_t ROUGE = 1, VERT = 2, JAUNE = 3, BLEU = 4, CYAN = 6, BLANC = 7;

HardwareSerial& minitel = Serial2;
WiFiClient wifi;
PubSubClient mqtt(wifi);

struct Entite {
  const char* sujet;
  const char* nom;
  uint8_t ligne;
  String etat;
};
Entite entites[] = {
    {"maison/light/salon/state", "Lampe du salon", 6, ""},
    {"maison/sun/sun/state", "Soleil", 8, ""},
};
// Le clavier, pour Home Assistant : une entité « event » (découverte MQTT)
const char* CLAVIER = "minitel/clavier";
const char* DECOUVERTE = "homeassistant/event/minitel/clavier/config";
unsigned long bonjourA = 0;  // millis() où dire bonjour, 0 : fait

String saisie;
int minuteAffichee = -1;

// ---- Vidéotex ----------------------------------------------------------------------

static void octet(uint8_t b) { minitel.write(b); }

static void position(uint8_t ligne, uint8_t colonne) {
  octet(US);
  octet(0x40 + ligne);
  octet(0x40 + colonne);
}

static void couleur(uint8_t c) {
  octet(ESC);
  octet(0x40 + c);
}

// Écrit du texte UTF-8 : les lettres accentuées deviennent des séquences SS2
static void ecrire(const char* texte) {
  for (const uint8_t* p = (const uint8_t*)texte; *p; p++) {
    if (*p == 0xC3 && p[1]) {
      const uint8_t c = *++p;
      uint8_t accent = 0, lettre = 0;
      switch (c) {
        case 0xA0: accent = 0x41; lettre = 'a'; break;  // à
        case 0xA2: accent = 0x43; lettre = 'a'; break;  // â
        case 0xA7: accent = 0x4B; lettre = 'c'; break;  // ç
        case 0xA8: accent = 0x41; lettre = 'e'; break;  // è
        case 0xA9: accent = 0x42; lettre = 'e'; break;  // é
        case 0xAA: accent = 0x43; lettre = 'e'; break;  // ê
        case 0xAB: accent = 0x48; lettre = 'e'; break;  // ë
        case 0xAE: accent = 0x43; lettre = 'i'; break;  // î
        case 0xAF: accent = 0x48; lettre = 'i'; break;  // ï
        case 0xB4: accent = 0x43; lettre = 'o'; break;  // ô
        case 0xB9: accent = 0x41; lettre = 'u'; break;  // ù
        case 0xBB: accent = 0x43; lettre = 'u'; break;  // û
      }
      if (accent) {
        octet(SS2);
        octet(accent);
        octet(lettre);
      } else {
        octet('?');
      }
    } else if (*p < 0x80) {
      octet(*p);
    }
  }
}

static const char* texteEtat(const Entite& e) {
  if (e.etat.isEmpty()) return "...";
  if (e.etat == "on") return "allumée";
  if (e.etat == "off") return "éteinte";
  if (e.etat == "above_horizon") return "levé";
  if (e.etat == "below_horizon") return "couché";
  return e.etat.c_str();
}

static void ligneEntite(const Entite& e) {
  position(e.ligne, 2);
  octet(CAN);
  couleur(BLANC);
  ecrire(e.nom);
  ecrire(" : ");
  couleur(e.etat == "on" || e.etat == "above_horizon" ? JAUNE : CYAN);
  ecrire(texteEtat(e));
}

static void ligneHeure() {
  struct tm t;
  if (!getLocalTime(&t, 0)) return;
  if (t.tm_min == minuteAffichee) return;
  minuteAffichee = t.tm_min;
  char texte[16];
  strftime(texte, sizeof texte, "%H:%M", &t);
  position(1, 35);
  couleur(VERT);
  ecrire(texte);
}

static void ligneSaisie() {
  position(20, 2);
  octet(CAN);
  couleur(BLANC);
  ecrire("Votre choix : ");
  ecrire(saisie.c_str());
}

static void page() {
  octet(FF);
  octet(COFF);
  // Titre en double taille
  position(2, 2);
  couleur(CYAN);
  octet(ESC);
  octet(0x4F);
  ecrire("DOMOTIQUE");
  octet(ESC);
  octet(0x4C);
  // Un trait en mosaïque sous le titre
  position(4, 1);
  couleur(BLEU);
  octet(SO);
  octet(0x23);
  octet(REP);
  octet(0x40 + 39);
  octet(SI);
  for (const Entite& e : entites) ligneEntite(e);
  position(16, 2);
  couleur(BLANC);
  ecrire("1 + Envoi : allumer ou éteindre");
  position(17, 14);
  ecrire("la lampe du salon");
  position(23, 2);
  couleur(CYAN);
  ecrire("Sommaire : rafraîchir la page");
  minuteAffichee = -1;
  ligneHeure();
  ligneSaisie();
  Serial.println("[domiot] page=sommaire");
}

// ---- Clavier du Minitel ------------------------------------------------------------

static void fonction(uint8_t code) {
  if (code == ENVOI) {
    Serial.printf("[domiot] envoi=%s\n", saisie.c_str());
    if (saisie == "1" && mqtt.connected()) {
      mqtt.publish(CLAVIER, "{\"event_type\":\"touche_1\"}");
      Serial.println("[domiot] touche=1");
    }
    saisie = "";
    ligneSaisie();
  } else if (code == SOMMAIRE) {
    saisie = "";
    page();
  } else if (code == CORRECTION) {
    saisie = "";
    ligneSaisie();
  }
}

static void lireClavier() {
  static bool apresSep = false;
  while (minitel.available()) {
    const uint8_t b = minitel.read() & 0x7F;
    if (apresSep) {
      apresSep = false;
      fonction(b);
    } else if (b == SEP) {
      apresSep = true;
    } else if (b >= '0' && b <= '9' && saisie.length() < 4) {
      saisie += (char)b;
      ligneSaisie();
    }
  }
}

// ---- MQTT -----------------------------------------------------------------------

static void recu(char* sujet, uint8_t* donnees, unsigned int taille) {
  String valeur;
  for (unsigned int i = 0; i < taille; i++) valeur += (char)donnees[i];
  for (Entite& e : entites) {
    if (strcmp(sujet, e.sujet) == 0 && e.etat != valeur) {
      e.etat = valeur;
      Serial.printf("[domiot] etat %s=%s\n", e.sujet, valeur.c_str());
      ligneEntite(e);
    }
  }
}

static void connecterMqtt() {
  if (mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  static unsigned long dernierEssai = 0;
  if (dernierEssai && millis() - dernierEssai < 5000) return;
  dernierEssai = millis();
  if (mqtt.connect("minitel", MQTT_USER, MQTT_PASSWORD)) {
    for (const Entite& e : entites) mqtt.subscribe(e.sujet);
    const bool ok = mqtt.publish(
        DECOUVERTE,
        "{\"name\":\"Clavier\",\"uniq_id\":\"minitel_clavier\",\"stat_t\":\"minitel/clavier\","
        "\"evt_typ\":[\"touche_1\",\"bonjour\"],"
        "\"dev\":{\"ids\":[\"minitel\"],\"name\":\"Minitel\"}}",
        true);
    Serial.printf("[domiot] mqtt=ok discovery=%s\n", ok ? "ok" : "echec");
    // Bonjour une fois l'entité créée : Home Assistant répond en publiant les états
    bonjourA = millis() + 3000;
  } else {
    Serial.printf("[domiot] mqtt=echec %d\n", mqtt.state());
  }
}

void setup() {
  Serial.begin(115200);
  minitel.begin(1200, SERIAL_7E1, MINITEL_RX, MINITEL_TX);
  Serial.println("[domiot] demarrage=minitel");
  page();
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  configTzTime("CET-1CEST,M3.5.0,M10.5.0/3", NTP_HOST);
  mqtt.setServer(MQTT_HOST, 1883);
  mqtt.setCallback(recu);
  mqtt.setBufferSize(512);  // le message de découverte dépasse les 256 octets par défaut
}

void loop() {
  static bool wifiVu = false;
  if (!wifiVu && WiFi.status() == WL_CONNECTED) {
    wifiVu = true;
    Serial.printf("[domiot] wifi=%s\n", WiFi.localIP().toString().c_str());
  }
  connecterMqtt();
  mqtt.loop();
  if (bonjourA && (long)(millis() - bonjourA) >= 0 && mqtt.connected()) {
    bonjourA = 0;
    mqtt.publish(CLAVIER, "{\"event_type\":\"bonjour\"}");
    Serial.println("[domiot] bonjour");
  }
  lireClavier();
  ligneHeure();
  delay(20);
}
