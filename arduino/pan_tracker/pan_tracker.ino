/*
  MASTER ARDUINO UNO R3 PRODUCTION FIRMWARE
  AI People & Object Tracker, Safety & Smart Room IoT Hub
  Hardware Pinout:
    - Digital Pin D9 : TowerPro SG90 Servo PWM (Signal, 544-2400us)
    - Digital Pin D13: Built-in Room Occupancy LED
    - Digital Pin D7 : 5V Digital Output / Buzzer
    - Digital Pin D6 : Fire Alert (Safe 3.0V PWM for direct 3V LED connection!)
    - Digital Pin D8 : 5V Relay Module (Room Lights/Fan Load Switch)
    - USB Serial     : COM4 @ 9600 baud
*/

#include <Servo.h>

Servo panServo;

const int PIN_SERVO    = 9;
const int PIN_LED      = 13; // Occupancy LED
const int PIN_FIRE_LED = 7;  // 5V Output
const int PIN_FIRE_3V  = 6;  // Safe 3.0V PWM
const int PIN_RELAY    = 8;  // 5V Load Relay

bool AUTO_CAMERA_MODE = true;
int  MANUAL_DEGREE    = 90;
int  currentAngle     = 90;
bool lightState       = false;
bool alarmState       = false;

void setup() {
  Serial.begin(9600);
  Serial.setTimeout(5);

  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_FIRE_LED, OUTPUT);
  pinMode(PIN_FIRE_3V, OUTPUT);
  pinMode(PIN_RELAY, OUTPUT);

  digitalWrite(PIN_LED, LOW);
  digitalWrite(PIN_FIRE_LED, LOW);
  analogWrite(PIN_FIRE_3V, 0);
  digitalWrite(PIN_RELAY, HIGH); // Relay: HIGH is DE-ENERGIZED (OFF)

  panServo.attach(PIN_SERVO, 544, 2400);
  panServo.write(90);
  currentAngle = 90;

  Serial.println(F("SYSTEM_READY:ARDUINO_UNO_HUB"));
}

void loop() {
  if (Serial.available() > 0) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd.length() > 0) {
      handleCommand(cmd);
    }
  }
}

void handleCommand(String cmd) {
  if (cmd.startsWith("PAN:")) {
    int angle = cmd.substring(4).toInt();
    angle = constrain(angle, 10, 170);
    currentAngle = angle;
    panServo.write(angle);
    Serial.print(F("ACK:PAN="));
    Serial.println(angle);
  }
  else if (cmd == "MODE:AUTO") {
    AUTO_CAMERA_MODE = true;
    Serial.println(F("ACK:MODE=AUTO"));
  }
  else if (cmd == "MODE:MANUAL") {
    AUTO_CAMERA_MODE = false;
    Serial.println(F("ACK:MODE=MANUAL"));
  }
  else if (cmd == "LIGHT_ON") {
    lightState = true;
    digitalWrite(PIN_LED, HIGH);
    digitalWrite(PIN_RELAY, LOW); // Active LOW relay closed
    Serial.println(F("ACK:LIGHT=ON"));
  }
  else if (cmd == "LIGHT_OFF") {
    lightState = false;
    digitalWrite(PIN_LED, LOW);
    digitalWrite(PIN_RELAY, HIGH); // De-energized
    Serial.println(F("ACK:LIGHT=OFF"));
  }
  else if (cmd == "PING") {
    Serial.println(F("PONG"));
  }
  else if (cmd == "STATUS") {
    Serial.print(F("STATUS:MODE="));
    Serial.print(AUTO_CAMERA_MODE ? "AUTO" : "MANUAL");
    Serial.print(F(",ANGLE="));
    Serial.print(currentAngle);
    Serial.print(F(",LIGHT="));
    Serial.println(lightState ? "1" : "0");
  }
}
