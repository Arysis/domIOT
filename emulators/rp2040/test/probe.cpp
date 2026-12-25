// The sketch of test.py: what a run asks of the chip, in a few lines. Built for the Pico
// with the core of Earle Philhower, then: gzip -9n firmware.bin, as probe.bin.gz
#include <Arduino.h>
#include <Wire.h>
#include <hardware/watchdog.h>

volatile int presses = 0;
volatile int other = 0;
void pressed() { presses++; }

void setup1() {}
void loop1() {  // the second core
  other++;
  delay(10);
}

void setup() {
  pinMode(2, INPUT_PULLUP);
  pinMode(25, OUTPUT);
  attachInterrupt(digitalPinToInterrupt(2), pressed, FALLING);
  Serial.begin(115200);
  Serial.println(watchdog_caused_reboot() ? "again" : "ready");
  Wire.begin();
  Wire.beginTransmission(0x23);
  Serial.println(Wire.endTransmission() ? "I2C: nobody" : "I2C: a sensor");
  float x = 2;
  Serial.printf("sum %.3f\n", sqrtf(x) + sin(1.0));
}

void loop() {
  static int seen = 0;
  if (presses != seen) {
    seen = presses;
    digitalWrite(25, seen & 1);
    analogWrite(15, 64 * seen);
    Serial.printf("press %d A0 %d\n", seen, analogRead(A0));
    if (seen == 3) {
      Serial.println(other > 20 ? "two cores" : "one core");
      watchdog_enable(50, true);
      while (true) {}  // stuck: the watchdog restarts the board
    }
  }
  delay(5);
}
