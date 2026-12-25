// The sketch of test.py: what a run asks of the chip, in a few lines.
//   arduino-cli compile -b arduino:avr:uno --output-dir . probe.ino
#include <Arduino.h>
#include <avr/sleep.h>

volatile int presses = 0;
void pressed() { presses++; }

void setup() {
  pinMode(2, INPUT_PULLUP);
  pinMode(13, OUTPUT);
  attachInterrupt(digitalPinToInterrupt(2), pressed, FALLING);
  Serial.begin(115200);
  Serial.println("ready");
}

void loop() {
  static int seen = 0;
  if (presses != seen) {
    seen = presses;
    digitalWrite(13, seen & 1);
    analogWrite(9, 64 * seen);
    Serial.print("press ");
    Serial.print(seen);
    Serial.print(" A0 ");
    Serial.println(analogRead(A0));
  }
  set_sleep_mode(SLEEP_MODE_IDLE);
  sleep_mode();
}
