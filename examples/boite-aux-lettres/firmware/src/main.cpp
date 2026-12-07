/*
 * Boîte aux lettres connectée : ESP32-C3 en deep sleep (exemple domIOT).
 *
 * Câblage (voir ../README.md) :
 *   trappe   : interrupteur à lame entre 3V3 et GPIO5, 100 kΩ vers la masse
 *   porte    : interrupteur à lame entre 3V3 et GPIO3, 100 kΩ vers la masse
 *   batterie : pont 2 x 100 kΩ, point milieu sur GPIO4 (ADC1)
 *   LED      : GPIO10 (sur la DevKitM-1, GPIO8 pilote la LED RGB adressable)
 *
 * Choix des broches : seules GPIO0 à GPIO5 réveillent un C3 en deep sleep, et GPIO2,
 * GPIO8 et GPIO9 servent au démarrage (strapping). GPIO2 doit être haute au reset
 * (fiche technique ESP32-C3 v1.2, tableau 4) : un interrupteur avec résistance vers la
 * masse l'en empêcherait.
 *
 * Compile avec Arduino 2 (ESP-IDF 4.4), 3 (ESP-IDF 5) et 4 (ESP-IDF 6).
 * Les lignes « [domiot] cle=valeur » sont stables : les tests automatiques les lisent.
 */
#include <Arduino.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <time.h>

#include "esp_idf_version.h"
#include "esp_sleep.h"

#define PIN_TRAPPE 5
#define PIN_PORTE 3
#define PIN_BATT 4
#define PIN_LED 10

#ifndef WIFI_SSID_SIM
#define WIFI_SSID_SIM "Espressif"
#endif
#ifndef MQTT_HOST_SIM
#define MQTT_HOST_SIM "192.168.4.2"
#endif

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

// Tension de la batterie : moyenne de 8 mesures calibrées, x2 pour le pont 2 x 100 kΩ
static float lireBatterie() {
  uint32_t mv = 0;
  for (int i = 0; i < 8; i++) mv += analogReadMilliVolts(PIN_BATT);
  return (mv / 8) * 2 / 1000.0f;
}

static bool connecterWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID_SIM, "");
  Serial.print("Wi-Fi");
  const unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) {
    delay(250);
    Serial.print(".");
  }
  const bool ok = WiFi.status() == WL_CONNECTED;
  Serial.printf(" %s\n", ok ? WiFi.localIP().toString().c_str() : "échec");
  return ok;
}

static bool envoyer(uint8_t evenements) {
  const float v = lireBatterie();
  Serial.printf("Batterie %.2f V | courriers %lu | réveils %lu\n", v, (unsigned long)nbCourriers,
                (unsigned long)nbReveils);
  if (!connecterWifi()) {
    Serial.println("[domiot] mqtt=echec wifi");
    return false;
  }
  mqtt.setServer(MQTT_HOST_SIM, 1883);
  if (!mqtt.connect("bal-c3")) {
    Serial.printf("Échec MQTT (code %d)\n", mqtt.state());
    Serial.println("[domiot] mqtt=echec broker");
    WiFi.disconnect(true);
    return false;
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
