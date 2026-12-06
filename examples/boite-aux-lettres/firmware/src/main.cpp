/*
 * Boîte aux lettres connectée — version ESP32-C3, vrai deep sleep.
 * Portage du sketch Wokwi pour la phase 0 de domIOT.
 *
 * Différences avec l'ESP32 classique :
 *  - le C3 n'a pas de réveil ext1 : on utilise esp_deep_sleep_enable_gpio_wakeup
 *    (seules les broches GPIO0 à GPIO5 peuvent réveiller la puce) ;
 *  - trappe = GPIO2, porte = GPIO3, batterie = GPIO4 (ADC1), LED = GPIO8.
 */
#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include "esp_sleep.h"

#define PIN_TRAPPE 2
#define PIN_PORTE  3
#define PIN_BATT   4
#define PIN_LED    8

#ifndef WIFI_SSID_SIM
#define WIFI_SSID_SIM "Espressif"
#endif
#ifndef MQTT_HOST_SIM
#define MQTT_HOST_SIM "192.168.4.2"
#endif

const char* TOPIC = "domiot/boite_aux_lettres/etat";
const uint64_t PERIODE_BATTERIE_US = 6ULL * 3600ULL * 1000000ULL;  // 6 h

RTC_DATA_ATTR uint32_t nbReveils = 0;
RTC_DATA_ATTR uint32_t nbCourriers = 0;

WiFiClient wifi;
PubSubClient mqtt(wifi);

static float lireBatterie() {
  int brut = analogRead(PIN_BATT);
  return 3.0f + 1.2f * brut / 4095.0f;
}

static bool connecterWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID_SIM, "");
  Serial.print("Wi-Fi");
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) {
    delay(250);
    Serial.print(".");
  }
  bool ok = WiFi.status() == WL_CONNECTED;
  Serial.printf(" %s\n", ok ? WiFi.localIP().toString().c_str() : "échec");
  return ok;
}

static void envoyer(const char* evenement) {
  float v = lireBatterie();
  Serial.printf("Batterie %.2f V | courriers %lu | réveils %lu\n", v, (unsigned long)nbCourriers,
                (unsigned long)nbReveils);
  if (!connecterWifi()) return;
  mqtt.setServer(MQTT_HOST_SIM, 1883);
  if (!mqtt.connect("bal-c3")) {
    Serial.printf("Échec MQTT (code %d)\n", mqtt.state());
    return;
  }
  char json[160];
  snprintf(json, sizeof json,
           "{\"evenement\":\"%s\",\"courriers\":%lu,\"batterie_v\":%.2f,\"reveils\":%lu}",
           evenement, (unsigned long)nbCourriers, v, (unsigned long)nbReveils);
  bool ok = mqtt.publish(TOPIC, json, true);
  mqtt.loop();
  delay(100);
  mqtt.disconnect();
  Serial.printf("MQTT %s : %s\n", ok ? "OK" : "ÉCHEC", json);
}

void setup() {
  Serial.begin(115200);
  delay(50);
  pinMode(PIN_TRAPPE, INPUT);
  pinMode(PIN_PORTE, INPUT);
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, HIGH);
  nbReveils++;

  const char* evenement = "demarrage";
  esp_sleep_wakeup_cause_t cause = esp_sleep_get_wakeup_cause();
  Serial.printf("\n[domiot] cause de réveil = %d\n", (int)cause);
  if (cause == ESP_SLEEP_WAKEUP_GPIO) {
    uint64_t m = esp_sleep_get_gpio_wakeup_status();
    if (m & (1ULL << PIN_TRAPPE)) { evenement = "courrier"; nbCourriers++; }
    else { evenement = "releve"; nbCourriers = 0; }
  } else if (cause == ESP_SLEEP_WAKEUP_TIMER) {
    evenement = "batterie";
  }
  Serial.printf("[domiot] événement = %s\n", evenement);
  envoyer(evenement);

  unsigned long t0 = millis();
  while ((digitalRead(PIN_TRAPPE) || digitalRead(PIN_PORTE)) && millis() - t0 < 30000) delay(20);

  esp_deep_sleep_enable_gpio_wakeup((1ULL << PIN_TRAPPE) | (1ULL << PIN_PORTE),
                                    ESP_GPIO_WAKEUP_GPIO_HIGH);
  esp_sleep_enable_timer_wakeup(PERIODE_BATTERIE_US);
  Serial.println("[domiot] deep sleep");
  Serial.flush();
  digitalWrite(PIN_LED, LOW);
  esp_deep_sleep_start();
  Serial.println("[domiot] ERREUR : toujours éveillé après esp_deep_sleep_start()");
}

void loop() {
  delay(1000);
  Serial.println("[domiot] ERREUR : loop() atteinte, la puce ne dort pas");
}
