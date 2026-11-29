/*
  =============================================================================
  MASTER ARDUINO UNO R3 HIGH-PERFORMANCE PRODUCTION FIRMWARE
  AI People & Object Tracker, Room Occupancy & Smart IoT Hub
  -----------------------------------------------------------------------------
  Hardware Pinout:
    - Pin D9 : SG90 Micro Servo PWM (Signal, 544-2400us, constrained 10°-170°)
    - Pin D13: Built-in Room Occupancy LED
    - Pin D8 : 5V Load Relay Module (Active LOW: LOW = ON, HIGH = OFF)
    - Pin D7 : 5V Digital Output / Buzzer
    - Pin D6 : 3.0V Safe PWM Hand-Gesture LED Output (direct LED + GND)
    - Serial : COM4 @ 9600 baud (Zero-allocation non-blocking parser)
  =============================================================================
*/

#include <Servo.h>

Servo panServo;

const int PIN_SERVO    = 9;
const int PIN_LED      = 13; // Occupancy LED
const int PIN_RELAY    = 8;  // 5V Load Relay (Active LOW)
const int PIN_ALARM    = 7;  // 5V Buzzer / Digital Output
const int PIN_FIRE_3V  = 6;  // 3.0V Safe PWM Gesture LED (Pin 6 + GND)

// State Variables
bool autoMode      = true;
int  currentAngle  = 90;
int  targetAngle   = 90;
bool lightState    = false;
bool alarmState    = false;

// Pin 6 Hand-Gesture LED State Machine (non-blocking millis engine)
enum Led6Mode {
  L6_OFF     = 0,
  L6_SOLID   = 1, // Solid ON (Palm=5s, 3-finger=1s)
  L6_BLINK6  = 2, // Continuous blink for 6s (2-finger)
  L6_FADE    = 3, // Slowly brighten then slowly off (1-finger)
  L6_BLINK10 = 4  // Double-pulse blink format for 10s (4-finger)
};
Led6Mode      led6Mode      = L6_OFF;
unsigned long led6StartTime = 0;
unsigned long led6Duration  = 0;
int           lastLed6Pwm   = -1;

// Zero-allocation serial buffer
char rxBuffer[36];
byte rxIndex = 0;

void setLed6Pwm(int pwm) {
  pwm = constrain(pwm, 0, 255);
  if (pwm != lastLed6Pwm) {
    lastLed6Pwm = pwm;
    analogWrite(PIN_FIRE_3V, pwm);
  }
}

void startLed6Mode(Led6Mode mode, unsigned long durationMs, const __FlashStringHelper* ackMsg) {
  led6Mode = mode;
  led6StartTime = millis();
  led6Duration = durationMs;
  lastLed6Pwm = -1;
  Serial.println(ackMsg);
}

void updateLed6() {
  if (led6Mode == L6_OFF) {
    if (!alarmState) setLed6Pwm(0);
    return;
  }

  unsigned long elapsed = millis() - led6StartTime;
  if (elapsed >= led6Duration) {
    led6Mode = L6_OFF;
    if (!alarmState) setLed6Pwm(0);
    Serial.println(F("ACK:LED6=DONE"));
    return;
  }

  if (led6Mode == L6_SOLID) {
    setLed6Pwm(180);
  }
  else if (led6Mode == L6_BLINK6) {
    // 2 fingers: continuous steady blink for 6s (200ms ON / 200ms OFF)
    setLed6Pwm((elapsed % 400UL) < 200UL ? 185 : 0);
  }
  else if (led6Mode == L6_FADE) {
    // 1 finger: slowly brighten (0..1500ms), hold (1500..1800ms), slowly off (1800..3300ms)
    int pwm = 0;
    if (elapsed < 1500UL) {
      pwm = (int)((elapsed * 200UL) / 1500UL);
    } else if (elapsed < 1800UL) {
      pwm = 200;
    } else {
      unsigned long fadeOut = elapsed - 1800UL;
      pwm = (fadeOut < 1500UL) ? (int)(200UL - (fadeOut * 200UL) / 1500UL) : 0;
    }
    setLed6Pwm(pwm);
  }
  else if (led6Mode == L6_BLINK10) {
    // 4 fingers: formatted double-pulse blinks (blink-blink ... pause) for 10s
    unsigned long slot = elapsed % 1000UL;
    bool on = (slot < 140UL) || (slot >= 280UL && slot < 420UL);
    setLed6Pwm(on ? 185 : 0);
  }
}

void processCommand(char* cmd) {
  while (*cmd == ' ' || *cmd == '\t') cmd++;

  if (strncmp(cmd, "PAN:", 4) == 0) {
    int angle = atoi(cmd + 4);
    angle = constrain(angle, 10, 170);
    targetAngle = angle;
    currentAngle = angle;
    panServo.write(angle);
    Serial.print(F("ACK:PAN="));
    Serial.println(angle);
  }
  else if (strcmp(cmd, "MODE:AUTO") == 0) {
    autoMode = true;
    Serial.println(F("ACK:MODE=AUTO"));
  }
  else if (strcmp(cmd, "MODE:MANUAL") == 0) {
    autoMode = false;
    Serial.println(F("ACK:MODE=MANUAL"));
  }
  else if (strcmp(cmd, "LIGHT_ON") == 0) {
    lightState = true;
    digitalWrite(PIN_LED, HIGH);
    digitalWrite(PIN_RELAY, LOW); // Active LOW relay closed
    Serial.println(F("ACK:LIGHT=ON"));
  }
  else if (strcmp(cmd, "LIGHT_OFF") == 0) {
    lightState = false;
    digitalWrite(PIN_LED, LOW);
    digitalWrite(PIN_RELAY, HIGH); // Active LOW relay open
    Serial.println(F("ACK:LIGHT=OFF"));
  }
  else if (strcmp(cmd, "LED6:FADE") == 0) {
    startLed6Mode(L6_FADE, 3400UL, F("ACK:LED6=FADE"));
  }
  else if (strcmp(cmd, "LED6:BLINK6") == 0) {
    startLed6Mode(L6_BLINK6, 6000UL, F("ACK:LED6=BLINK6"));
  }
  else if (strcmp(cmd, "LED6:ON1") == 0) {
    startLed6Mode(L6_SOLID, 1000UL, F("ACK:LED6=ON1"));
  }
  else if (strcmp(cmd, "LED6:BLINK10") == 0) {
    startLed6Mode(L6_BLINK10, 10000UL, F("ACK:LED6=BLINK10"));
  }
  else if (strcmp(cmd, "LED6:ON5") == 0 || strcmp(cmd, "LED6_ON") == 0) {
    startLed6Mode(L6_SOLID, 5000UL, F("ACK:LED6=ON5"));
  }
  else if (strcmp(cmd, "LED6_OFF") == 0 || strcmp(cmd, "LED6:OFF") == 0) {
    led6Mode = L6_OFF;
    if (!alarmState) setLed6Pwm(0);
    Serial.println(F("ACK:LED6=OFF"));
  }
  else if (strcmp(cmd, "ALARM_ON") == 0 || strcmp(cmd, "BUZZER_ON") == 0) {
    alarmState = true;
    digitalWrite(PIN_ALARM, HIGH);
    setLed6Pwm(180);
    Serial.println(F("ACK:ALARM=ON"));
  }
  else if (strcmp(cmd, "ALARM_OFF") == 0 || strcmp(cmd, "BUZZER_OFF") == 0) {
    alarmState = false;
    digitalWrite(PIN_ALARM, LOW);
    if (led6Mode == L6_OFF) setLed6Pwm(0);
    Serial.println(F("ACK:ALARM=OFF"));
  }
  else if (strcmp(cmd, "CENTER") == 0) {
    targetAngle = 90;
    currentAngle = 90;
    panServo.write(90);
    Serial.println(F("ACK:CENTER=90"));
  }
  else if (strcmp(cmd, "PING") == 0) {
    Serial.println(F("PONG"));
  }
  else if (strcmp(cmd, "STATUS") == 0) {
    Serial.print(F("STATUS:MODE="));
    Serial.print(autoMode ? F("AUTO") : F("MANUAL"));
    Serial.print(F(",ANGLE="));
    Serial.print(currentAngle);
    Serial.print(F(",LIGHT="));
    Serial.print(lightState ? 1 : 0);
    Serial.print(F(",ALARM="));
    Serial.print(alarmState ? 1 : 0);
    Serial.print(F(",LED6_MODE="));
    Serial.println((int)led6Mode);
  }
  else if (strcmp(cmd, "RESET") == 0) {
    lightState = false;
    alarmState = false;
    led6Mode = L6_OFF;
    digitalWrite(PIN_LED, LOW);
    digitalWrite(PIN_RELAY, HIGH);
    digitalWrite(PIN_ALARM, LOW);
    setLed6Pwm(0);
    targetAngle = 90;
    currentAngle = 90;
    panServo.write(90);
    Serial.println(F("ACK:RESET=OK"));
  }
}

void setup() {
  Serial.begin(9600);

  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_RELAY, OUTPUT);
  pinMode(PIN_ALARM, OUTPUT);
  pinMode(PIN_FIRE_3V, OUTPUT);

  digitalWrite(PIN_LED, LOW);
  digitalWrite(PIN_RELAY, HIGH); // Relay: HIGH is DE-ENERGIZED (OFF)
  digitalWrite(PIN_ALARM, LOW);
  setLed6Pwm(0);

  panServo.write(90);
  panServo.attach(PIN_SERVO, 544, 2400);
  currentAngle = 90;
  targetAngle = 90;

  Serial.println(F("SYSTEM_READY:ARDUINO_UNO_HUB"));
}

void loop() {
  // Non-blocking serial packet parser (100% zero heap allocation)
  while (Serial.available() > 0) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (rxIndex > 0) {
        rxBuffer[rxIndex] = '\0';
        processCommand(rxBuffer);
        rxIndex = 0;
      }
    } else {
      if (rxIndex < sizeof(rxBuffer) - 1) {
        rxBuffer[rxIndex++] = c;
      }
    }
  }

  // Non-blocking Pin 6 Gesture LED animation runner
  updateLed6();
}
