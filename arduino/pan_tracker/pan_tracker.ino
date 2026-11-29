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
    - Pin D6 : 3.0V Safe PWM Finger-Gesture LED #1 (Odd & Even gestures)
    - Pin D5 : 3.0V Safe PWM Finger-Gesture LED #2 (Even gestures: 2 & 4 fingers)
    - Serial : COM4 @ 9600 baud (Zero-allocation non-blocking parser)
  =============================================================================
*/

#include <Servo.h>

Servo panServo;

const int PIN_SERVO    = 9;
const int PIN_LED      = 13; // Occupancy LED
const int PIN_RELAY    = 8;  // 5V Load Relay (Active LOW)
const int PIN_ALARM    = 7;  // 5V Buzzer / Digital Output
const int PIN_FIRE_3V  = 6;  // 3.0V Safe PWM Gesture LED 1 (Pin 6 + GND)
const int PIN_LED5_3V  = 5;  // 3.0V Safe PWM Gesture LED 2 (Pin 5 + GND)

// State Variables
bool autoMode      = true;
int  currentAngle  = 90;
int  targetAngle   = 90;
bool lightState    = false;
bool alarmState    = false;

// Pin 6 & Pin 5 Finger-Gesture LED State Machine (non-blocking millis engine)
enum Led6Mode {
  L6_OFF     = 0,
  L6_SOLID   = 1, // Solid ON (Palm=5s, 3-finger=1s)
  L6_BLINK6  = 2, // Continuous blink for 6s (2-finger -> BOTH Pin 5 & Pin 6)
  L6_FADE    = 3, // Slowly brighten then slowly off (1-finger -> Pin 6 only)
  L6_BLINK10 = 4  // Double-pulse blink format for 10s (4-finger -> BOTH Pin 5 & Pin 6)
};
Led6Mode      led6Mode      = L6_OFF;
bool          ledDual       = false; // false = Pin 6 only (odd/palm), true = Pin 5 & Pin 6 (even)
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
    analogWrite(PIN_LED5_3V, ledDual ? pwm : 0);
  }
}

void startLed6Mode(Led6Mode mode, unsigned long durationMs, bool dual, const __FlashStringHelper* ackMsg) {
  led6Mode = mode;
  ledDual = dual;
  if (!dual) {
    analogWrite(PIN_LED5_3V, 0);
  }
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
    ledDual = false;
    analogWrite(PIN_LED5_3V, 0);
    if (!alarmState) setLed6Pwm(0);
    Serial.println(F("ACK:LED6=DONE"));
    return;
  }

  if (led6Mode == L6_SOLID) {
    setLed6Pwm(200);
  }
  else if (led6Mode == L6_BLINK6) {
    // 2 fingers (even): continuous steady blink on Pin 5 & Pin 6 for 6s
    setLed6Pwm((elapsed % 400UL) < 200UL ? 205 : 0);
  }
  else if (led6Mode == L6_FADE) {
    // 1 finger (odd): slowly brighten (0..1500ms), hold (1500..1800ms), slowly off (1800..3300ms) on Pin 6
    int pwm = 0;
    if (elapsed < 1500UL) {
      pwm = (int)((elapsed * 225UL) / 1500UL);
    } else if (elapsed < 1800UL) {
      pwm = 225;
    } else {
      unsigned long fadeOut = elapsed - 1800UL;
      pwm = (fadeOut < 1500UL) ? (int)(225UL - (fadeOut * 225UL) / 1500UL) : 0;
    }
    setLed6Pwm(pwm);
  }
  else if (led6Mode == L6_BLINK10) {
    // 4 fingers (even): formatted double-pulse blinks on Pin 5 & Pin 6 for 10s
    unsigned long slot = elapsed % 1000UL;
    bool on = (slot < 140UL) || (slot >= 280UL && slot < 420UL);
    setLed6Pwm(on ? 205 : 0);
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
    startLed6Mode(L6_FADE, 3400UL, false, F("ACK:LED6=FADE,PINS=6"));
  }
  else if (strcmp(cmd, "LED6:BLINK6") == 0) {
    startLed6Mode(L6_BLINK6, 6000UL, true, F("ACK:LED6=BLINK6,PINS=5+6"));
  }
  else if (strcmp(cmd, "LED6:ON1") == 0) {
    startLed6Mode(L6_SOLID, 1000UL, false, F("ACK:LED6=ON1,PINS=6"));
  }
  else if (strcmp(cmd, "LED6:BLINK10") == 0) {
    startLed6Mode(L6_BLINK10, 10000UL, true, F("ACK:LED6=BLINK10,PINS=5+6"));
  }
  else if (strcmp(cmd, "LED6:ON5") == 0 || strcmp(cmd, "LED6_ON") == 0) {
    startLed6Mode(L6_SOLID, 5000UL, false, F("ACK:LED6=ON5,PINS=6"));
  }
  else if (strcmp(cmd, "LED6_OFF") == 0 || strcmp(cmd, "LED6:OFF") == 0) {
    led6Mode = L6_OFF;
    ledDual = false;
    analogWrite(PIN_LED5_3V, 0);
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
    Serial.print((int)led6Mode);
    Serial.print(F(",DUAL="));
    Serial.println(ledDual ? 1 : 0);
  }
  else if (strcmp(cmd, "RESET") == 0) {
    lightState = false;
    alarmState = false;
    led6Mode = L6_OFF;
    ledDual = false;
    digitalWrite(PIN_LED, LOW);
    digitalWrite(PIN_RELAY, HIGH);
    digitalWrite(PIN_ALARM, LOW);
    analogWrite(PIN_LED5_3V, 0);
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
  pinMode(PIN_LED5_3V, OUTPUT);

  digitalWrite(PIN_LED, LOW);
  digitalWrite(PIN_RELAY, HIGH); // Relay: HIGH is DE-ENERGIZED (OFF)
  digitalWrite(PIN_ALARM, LOW);
  analogWrite(PIN_LED5_3V, 0);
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
