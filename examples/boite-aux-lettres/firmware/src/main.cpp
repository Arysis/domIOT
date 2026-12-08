/*
 * Boîte aux lettres connectée : ESP32-C3 en deep sleep (exemple domIOT).
 *
 * Câblage (voir ../README.md) :
 *   trappe   : interrupteur à lame entre 3V3 et GPIO5, 100 kΩ vers la masse
 *   porte    : interrupteur à lame entre 3V3 et GPIO3, 100 kΩ vers la masse
 *   batterie : pont 2 x 1 MΩ, point milieu sur GPIO4 (ADC1), 100 nF vers la masse
 *   LED      : GPIO10 (sur la DevKitM-1, GPIO8 pilote la LED RGB adressable)
 *
 * Choix des broches : seules GPIO0 à GPIO5 réveillent un C3 en deep sleep, et GPIO2,
 * GPIO8 et GPIO9 servent au démarrage (strapping). GPIO2 doit être haute au reset
 * (fiche technique ESP32-C3 v1.2, tableau 4) : un interrupteur avec résistance vers la
 * masse l'en empêcherait.
 *
 * Compile avec Arduino 2 (ESP-IDF 4.4), 3 (ESP-IDF 5) et 4 (ESP-IDF 6).
 * Environnements PlatformIO : esp32-c3* pour le simulateur, `real` pour le vrai boîtier
 * (réglages Wi-Fi et MQTT dans secrets.ini, voir secrets.example.ini).
 * Les lignes « [domiot] cle=valeur » sont stables : les tests automatiques les lisent.
 */
#include <Arduino.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <sys/time.h>
#include <time.h>

#include "esp_idf_version.h"
#include "esp_sleep.h"

#define PIN_TRAPPE 5
#define PIN_PORTE 3
#define PIN_BATT 4
#define PIN_LED 10

// Réglages donnés par platformio.ini : le simulateur ([sim]) ou secrets.ini (env:real)
#ifndef WIFI_SSID
#error "WIFI_SSID manquant : compile avec un environnement de platformio.ini"
#endif
#ifndef MQTT_USER
#define MQTT_USER ""
#define MQTT_PASSWORD ""
#endif
// Serveur de temps : celui du simulateur (date simulée), sinon le pool public
#ifndef NTP_HOST
#define NTP_HOST "pool.ntp.org"
#endif
static_assert(sizeof(WIFI_SSID) > 1 && sizeof(MQTT_HOST) > 1,
              "Réglages vides : copie secrets.example.ini en secrets.ini et remplis-le");

const char* TOPIC = "domiot/boite_aux_lettres/etat";
const time_t PERIODE_RAPPORT_S = 6 * 3600;  // rapport de batterie toutes les 6 h
const time_t REVERIFICATION_S = 10 * 60;    // trappe ou porte restée ouverte
const time_t NOUVEL_ESSAI_S = 15 * 60;      // envoi échoué : 15 min, puis 30, 60, 120

// Événements à envoyer, gardés en mémoire RTC tant que l'envoi échoue
enum : uint8_t { EV_DEMARRAGE = 1, EV_COURRIER = 2, EV_RELEVE = 4, EV_BATTERIE = 8 };

RTC_DATA_ATTR uint32_t nbReveils = 0;
RTC_DATA_ATTR uint32_t nbCourriers = 0;
RTC_DATA_ATTR uint8_t aEnvoyer = 0;
RTC_DATA_ATTR uint8_t nbEchecs = 0;
RTC_DATA_ATTR time_t prochainRapport = 0;

// Dernière connexion Wi-Fi réussie : canal, point d'accès et adresses. Au réveil suivant,
// la puce rejoint directement ce point d'accès avec ces adresses, sans chercher le réseau
// ni demander une adresse (DHCP) : c'est le plus gros poste d'énergie d'un réveil.
RTC_DATA_ATTR uint8_t wifiCanal = 0;  // 0 : rien en mémoire
RTC_DATA_ATTR uint8_t wifiBssid[6];
RTC_DATA_ATTR uint8_t wifiAdresses[4][4];  // IP, passerelle, masque, DNS

WiFiClient wifi;
PubSubClient mqtt(wifi);

// ---- Adaptation aux versions d'ESP-IDF ----------------------------------------------
#if ESP_IDF_VERSION >= ESP_IDF_VERSION_VAL(6, 0, 0)
static void activerReveilGpio(uint64_t masque) {
  esp_sleep_enable_gpio_wakeup_on_hp_periph_powerdown(masque, ESP_GPIO_WAKEUP_GPIO_HIGH);
}
static bool reveilPar(esp_sleep_wakeup_cause_t cause) {
  return esp_sleep_get_wakeup_causes() & (1UL << cause);
}
#else
static void activerReveilGpio(uint64_t masque) {
  esp_deep_sleep_enable_gpio_wakeup(masque, ESP_GPIO_WAKEUP_GPIO_HIGH);
}
static bool reveilPar(esp_sleep_wakeup_cause_t cause) {
  return esp_sleep_get_wakeup_cause() == cause;
}
#endif
// -------------------------------------------------------------------------------------

static const char* nomEvenement(uint8_t evenements) {
  if (evenements & EV_COURRIER) return "courrier";
  if (evenements & EV_RELEVE) return "releve";
  if (evenements & EV_DEMARRAGE) return "demarrage";
  return "batterie";
}

// Tension de la batterie : moyenne de 8 mesures calibrées, x2 pour le pont 2 x 1 MΩ
static float lireBatterie() {
  uint32_t mv = 0;
  for (int i = 0; i < 8; i++) mv += analogReadMilliVolts(PIN_BATT);
  return (mv / 8) * 2 / 1000.0f;
}

static bool attendreWifi(unsigned long ms) {
  const unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < ms) {
    delay(50);
  }
  return WiFi.status() == WL_CONNECTED;
}

static IPAddress adresse(int i) {
  return IPAddress(wifiAdresses[i][0], wifiAdresses[i][1], wifiAdresses[i][2], wifiAdresses[i][3]);
}

static void retenirWifi() {
  wifiCanal = WiFi.channel();
  memcpy(wifiBssid, WiFi.BSSID(), sizeof wifiBssid);
  const IPAddress adresses[4] = {WiFi.localIP(), WiFi.gatewayIP(), WiFi.subnetMask(), WiFi.dnsIP(0)};
  for (int i = 0; i < 4; i++) {
    for (int j = 0; j < 4; j++) wifiAdresses[i][j] = adresses[i][j];
  }
}

static bool connecterWifi() {
  WiFi.persistent(false);  // ne pas réécrire la flash à chaque réveil
  WiFi.mode(WIFI_STA);
  bool rapide = wifiCanal != 0;
  bool ok = false;
  if (rapide) {
    WiFi.config(adresse(0), adresse(1), adresse(2), adresse(3));
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD, wifiCanal, wifiBssid, true);
    ok = attendreWifi(3000);
    if (!ok) {  // point d'accès changé ou adresse prise : on repart de zéro
      WiFi.disconnect();
      wifiCanal = 0;
      rapide = false;
      WiFi.config(IPAddress((uint32_t)0), IPAddress((uint32_t)0), IPAddress((uint32_t)0));
    }
  }
  if (!rapide) {
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    ok = attendreWifi(15000);
    if (ok) retenirWifi();
  }
  Serial.printf("Wi-Fi %s (%s)\n", ok ? WiFi.localIP().toString().c_str() : "échec",
                rapide ? "connexion rapide" : "recherche complète");
  Serial.printf("[domiot] wifi=%s\n", ok ? (rapide ? "fast" : "full") : "echec");
  return ok;
}

// Découverte MQTT : Home Assistant crée l'appareil et ses capteurs tout seul. Messages
// retenus par le broker, envoyés au démarrage seulement.
static const char* const APPAREIL =
    "\"dev\":{\"ids\":[\"domiot_bal\"],\"name\":\"Boîte aux lettres\",\"mdl\":\"ESP32-C3\","
    "\"mf\":\"domIOT\"}";

static bool publierDecouverte() {
  char json[400];
  snprintf(json, sizeof json,
           "{\"name\":\"Courriers\",\"uniq_id\":\"domiot_bal_courriers\",\"stat_t\":\"%s\","
           "\"val_tpl\":\"{{ value_json.courriers }}\",\"stat_cla\":\"measurement\","
           "\"ic\":\"mdi:mailbox\",%s}",
           TOPIC, APPAREIL);
  bool ok = mqtt.publish("homeassistant/sensor/domiot_bal/courriers/config", json, true);
  snprintf(json, sizeof json,
           "{\"name\":\"Batterie\",\"uniq_id\":\"domiot_bal_batterie\",\"stat_t\":\"%s\","
           "\"val_tpl\":\"{{ value_json.batterie_v }}\",\"dev_cla\":\"voltage\","
           "\"unit_of_meas\":\"V\",\"stat_cla\":\"measurement\",%s}",
           TOPIC, APPAREIL);
  ok = mqtt.publish("homeassistant/sensor/domiot_bal/batterie/config", json, true) && ok;
  Serial.printf("[domiot] discovery=%s\n", ok ? "ok" : "echec");
  return ok;
}

// L'heure, une fois par démarrage : elle tient ensuite pendant le deep sleep (horloge RTC).
// Sans réponse, la puce compte depuis 1970 et l'envoi se fait quand même.
// Une requête SNTP faite ici plutôt que configTime() : le client SNTP d'ESP-IDF 5 attend
// au hasard jusqu'à 5 s avant sa première requête (CONFIG_LWIP_SNTP_STARTUP_DELAY, figé dans
// le cœur Arduino), ce qui coûte de la batterie et rend chaque démarrage différent.
static void mettreALHeure() {
  WiFiUDP udp;
  uint8_t paquet[48] = {0x23};  // version 4, mode client
  bool ok = false;
  if (udp.begin(0)) {
    for (int essai = 0; essai < 2 && !ok; essai++) {
      udp.beginPacket(NTP_HOST, 123);
      udp.write(paquet, sizeof paquet);
      udp.endPacket();
      const unsigned long t0 = millis();
      while (millis() - t0 < 1500) {
        if (udp.parsePacket() >= 48 && udp.read(paquet, sizeof paquet) == 48 &&
            (paquet[0] & 7) == 4) {
          const uint32_t s1900 = (uint32_t)paquet[40] << 24 | (uint32_t)paquet[41] << 16 |
                                 (uint32_t)paquet[42] << 8 | paquet[43];
          const uint32_t frac = (uint32_t)paquet[44] << 24 | (uint32_t)paquet[45] << 16;
          struct timeval tv = {(time_t)(s1900 - 2208988800UL),
                               (suseconds_t)(((uint64_t)frac * 1000000ULL) >> 32)};
          settimeofday(&tv, nullptr);
          ok = true;
          break;
        }
        delay(10);
      }
    }
    udp.stop();
  }
  if (ok) {
    char date[24];
    const time_t maintenant = time(nullptr);
    strftime(date, sizeof date, "%Y-%m-%dT%H:%M:%SZ", gmtime(&maintenant));
    Serial.printf("[domiot] ntp=%s\n", date);
  } else {
    Serial.println("[domiot] ntp=echec");
  }
}

static bool envoyer(uint8_t evenements) {
  const float v = lireBatterie();
  Serial.printf("Batterie %.2f V | courriers %lu | réveils %lu\n", v, (unsigned long)nbCourriers,
                (unsigned long)nbReveils);
  if (!connecterWifi()) {
    Serial.println("[domiot] mqtt=echec wifi");
    return false;
  }
  if (evenements & EV_DEMARRAGE) mettreALHeure();
  mqtt.setServer(MQTT_HOST, 1883);
  mqtt.setBufferSize(512);  // la découverte dépasse les 256 octets par défaut
  const bool connecte = sizeof(MQTT_USER) > 1 ? mqtt.connect("bal-c3", MQTT_USER, MQTT_PASSWORD)
                                              : mqtt.connect("bal-c3");
  if (!connecte) {
    Serial.printf("Échec MQTT (code %d)\n", mqtt.state());
    Serial.println("[domiot] mqtt=echec broker");
    WiFi.disconnect(true);
    return false;
  }
  if ((evenements & EV_DEMARRAGE) && !publierDecouverte()) {
    mqtt.disconnect();
    WiFi.disconnect(true);
    return false;  // réessayé plus tard, avec le reste
  }
  char json[192];
  snprintf(json, sizeof json,
           "{\"evenement\":\"%s\",\"courriers\":%lu,\"batterie_v\":%.2f,\"reveils\":%lu,"
           "\"echecs\":%u}",
           nomEvenement(evenements), (unsigned long)nbCourriers, v, (unsigned long)nbReveils,
           (unsigned)nbEchecs);
  const bool ok = mqtt.publish(TOPIC, json, true);
  mqtt.loop();
  delay(100);
  mqtt.disconnect();
  WiFi.disconnect(true);
  Serial.printf("MQTT %s : %s\n", ok ? "OK" : "ÉCHEC", json);
  Serial.printf("[domiot] mqtt=%s\n", ok ? "ok" : "echec publish");
  return ok;
}

static void dormir() {
  // Laisser à la trappe et à la porte le temps de se refermer
  const unsigned long t0 = millis();
  while ((digitalRead(PIN_TRAPPE) || digitalRead(PIN_PORTE)) && millis() - t0 < 2000) delay(20);

  // N'armer que les broches basses : une broche déjà haute réveillerait la puce aussitôt,
  // en boucle, jusqu'à vider la batterie. Une porte restée ouverte est revérifiée plus tard.
  uint64_t masque = 0;
  bool resteOuverte = false;
  const int broches[] = {PIN_TRAPPE, PIN_PORTE};
  for (int broche : broches) {
    if (digitalRead(broche)) {
      resteOuverte = true;
    } else {
      masque |= 1ULL << broche;
    }
  }
  if (masque) activerReveilGpio(masque);

  time_t attente;
  if (aEnvoyer) {
    const int k = nbEchecs > 4 ? 3 : (nbEchecs > 0 ? nbEchecs - 1 : 0);
    attente = NOUVEL_ESSAI_S << k;  // nouvel essai, le rapport en retard partira avec
  } else {
    attente = prochainRapport - time(nullptr);
    if (attente < 60) attente = 60;
  }
  if (resteOuverte && attente > REVERIFICATION_S) attente = REVERIFICATION_S;
  esp_sleep_enable_timer_wakeup((uint64_t)attente * 1000000ULL);

  Serial.printf("[domiot] sleep=%lu gpio_mask=0x%02x open=%d pending=0x%02x\n",
                (unsigned long)attente, (unsigned)masque, resteOuverte ? 1 : 0, aEnvoyer);
  Serial.println("[domiot] deep sleep");
  Serial.flush();
  digitalWrite(PIN_LED, LOW);
  esp_deep_sleep_start();
  Serial.println("[domiot] ERREUR : toujours éveillé après esp_deep_sleep_start()");
}

void setup() {
  Serial.begin(115200);
  delay(50);
  pinMode(PIN_TRAPPE, INPUT_PULLDOWN);
  pinMode(PIN_PORTE, INPUT_PULLDOWN);
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, HIGH);
  nbReveils++;
  const time_t maintenant = time(nullptr);

  const char* reveil;
  if (reveilPar(ESP_SLEEP_WAKEUP_GPIO)) {
    reveil = "gpio";
    const uint64_t broches = esp_sleep_get_gpio_wakeup_status();
    if (broches & (1ULL << PIN_PORTE)) {  // courrier relevé
      aEnvoyer = (aEnvoyer & ~EV_COURRIER) | EV_RELEVE;
      nbCourriers = 0;
    }
    if (broches & (1ULL << PIN_TRAPPE)) {  // nouveau courrier
      aEnvoyer |= EV_COURRIER;
      nbCourriers++;
    }
  } else if (reveilPar(ESP_SLEEP_WAKEUP_TIMER)) {
    reveil = "minuterie";
  } else {
    reveil = "demarrage";
    aEnvoyer |= EV_DEMARRAGE;
  }
  if (maintenant + 60 >= prochainRapport) aEnvoyer |= EV_BATTERIE;

  Serial.printf("\nRéveil n° %lu (%s), ESP-IDF %s\n", (unsigned long)nbReveils, reveil,
                esp_get_idf_version());
  Serial.printf("[domiot] wake=%s pending=0x%02x\n", reveil, aEnvoyer);

  if (aEnvoyer) {
    Serial.printf("[domiot] event=%s\n", nomEvenement(aEnvoyer));
    if (envoyer(aEnvoyer)) {
      aEnvoyer = 0;
      nbEchecs = 0;
      prochainRapport = time(nullptr) + PERIODE_RAPPORT_S;
    } else if (nbEchecs < 255) {
      nbEchecs++;
    }
  }
  dormir();
}

void loop() {
  delay(1000);
  Serial.println("[domiot] ERREUR : loop() atteinte, la puce ne dort pas");
}
