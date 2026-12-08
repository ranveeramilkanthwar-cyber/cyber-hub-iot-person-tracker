/*
  =============================================================================
  MASTER ARDUINO UNO R3 HIGH-PERFORMANCE PRODUCTION FIRMWARE
  AI People & Object Tracker, Room Occupancy & Smart IoT Hub
  -----------------------------------------------------------------------------
  Hardware Pinout:
    - Pin D2 : TTP223 Touch Sensor SIG (INPUT, Active HIGH)
    - Pin D5 : LED 1 Primary Output (3.3V safe PWM LED_MAX=160; Odd & Even)
    - Pin D6 : LED 2 Secondary Output (3.3V safe PWM LED_MAX=160; Even ONLY)
    - Pin D9 : SG90 Micro Servo PWM (Signal, 544-2400us, constrained 10°-170°)
    - Pin D13: Built-in Room Occupancy LED
    - Pin D8 : 5V Load Relay Module (Active LOW: LOW = ON, HIGH = OFF)
    - Pin D7 : 5V Digital Output / Buzzer
    - Serial : COM4 @ 9600 baud (Zero-allocation non-blocking parser)
  =============================================================================
*/

#include <Servo.h>

Servo panServo;

const int PIN_TOUCH    = 2;  // TTP223 Touch Sensor SIG
const int PIN_LED1     = 5;  // Primary LED (Odd & Even)
const int PIN_LED2     = 6;  // Secondary LED (Even ONLY)
const int PIN_ALARM    = 7;  // 5V Buzzer / Digital Output
const int PIN_RELAY    = 8;  // 5V Load Relay (Active LOW)
const int PIN_SERVO    = 9;
const int PIN_LED      = 13; // Occupancy LED

// ~3.2V safe PWM duty cycle for bare 3.3V LEDs without resistors.
// Change to 255 if using 220-ohm series resistors on each LED.
const int LED_MAX = 160;

// Touch timing constants (non-blocking millis)
const unsigned long BOOT_SETTLE_MS = 400; // Wait for TTP223 & Servo power-on stabilization
const unsigned long DEBOUNCE_MS    = 15;
const unsigned long TAP_MIN_MS     = 20;
const unsigned long TAP_MAX_MS     = 900;
const unsigned long LOCK_WINDOW_MS = 1200;
const unsigned long RESET_HOLD_MS  = 1500;
const unsigned long TAP_FLASH_MS   = 50;
const unsigned long PATTERN_MAX_MS = 6000; // Hard 6s max LED runtime per pattern

// Hardware State Variables
bool autoMode     = true;
int  currentAngle = 90;
int  targetAngle  = 90;
bool lightState   = false;
bool alarmState   = false;

// Touch Sensor Debounce & Counter State
bool          touchArmed         = false;
unsigned long lowStableSince     = 0;
int           lastRawTouch       = LOW;
int           debouncedTouch     = LOW;
unsigned long lastDebounceTime   = 0;
bool          touchPressed       = false;
unsigned long pressStartTime     = 0;
bool          longResetTriggered = false;
int           currentTaps        = 0;
unsigned long lastTapReleaseTime = 0;
unsigned long tapFlashUntil      = 0;

// Arbitration ("One at a time"): Touch vs. Camera
enum InputSource { SRC_NONE = 0, SRC_TOUCH = 1, SRC_CAMERA = 2 };
InputSource   activeSource     = SRC_NONE;
int           activeNumber     = 0;
unsigned long patternStartTime = 0;
unsigned long cameraDurationMs = 0; // 0 = continuous loop (Touch), >0 = timed (Camera)
int           lastPwm1         = -1;
int           lastPwm2         = -1;

// Zero-allocation serial buffer + offline idle RX noise timeout
char rxBuffer[36];
byte rxIndex = 0;
unsigned long lastRxCharTime = 0;

void writePatternLeds(int pwm1, int pwm2) {
  pwm1 = constrain(pwm1, 0, LED_MAX);
  pwm2 = constrain(pwm2, 0, LED_MAX);
  if (alarmState) {
    pwm2 = LED_MAX;
  }
  if (pwm1 != lastPwm1) {
    lastPwm1 = pwm1;
    analogWrite(PIN_LED1, pwm1);
  }
  if (pwm2 != lastPwm2) {
    lastPwm2 = pwm2;
    analogWrite(PIN_LED2, pwm2);
  }
}

void setOddEvenOutput(int level) {
  if (activeNumber <= 0) {
    writePatternLeds(0, 0);
    return;
  }
  bool isEven = ((activeNumber % 2) == 0);
  // Global Odd rule: LED 2 (Pin 6) stays strictly 0 (OFF) on odd numbers
  writePatternLeds(level, isEven ? level : 0);
}

void handleTouchInput(unsigned long now) {
  int raw = digitalRead(PIN_TOUCH);

  // Guard against boot calibration / power-on spikes until D2 sits steadily LOW
  if (!touchArmed) {
    if (now >= BOOT_SETTLE_MS && raw == LOW) {
      if (lowStableSince == 0) lowStableSince = now;
      if ((now - lowStableSince) >= 80UL) {
        touchArmed = true;
        lastRawTouch = LOW;
        debouncedTouch = LOW;
        lastDebounceTime = now;
      }
    } else {
      lowStableSince = 0;
    }
    return;
  }

  if (raw != lastRawTouch) {
    lastDebounceTime = now;
    lastRawTouch = raw;
  }

  if ((now - lastDebounceTime) >= DEBOUNCE_MS && raw != debouncedTouch) {
    debouncedTouch = raw;

    if (debouncedTouch == HIGH) {
      // Rising edge: immediately interrupt active pattern, flash LED1 50ms, claim touch
      touchPressed = true;
      pressStartTime = now;
      longResetTriggered = false;
      tapFlashUntil = now + TAP_FLASH_MS;
      activeSource = SRC_TOUCH;
      if (activeNumber != 0) {
        activeNumber = 0;
        cameraDurationMs = 0;
        Serial.println("TOUCH:INTERRUPT");
      }
    } else {
      // Falling edge: validate tap pulse between 20ms and 900ms
      touchPressed = false;
      unsigned long heldMs = now - pressStartTime;
      if (!longResetTriggered && heldMs >= TAP_MIN_MS && heldMs <= TAP_MAX_MS) {
        currentTaps++;
        lastTapReleaseTime = now;
        Serial.print("TOUCH:TAP=");
        Serial.println(currentTaps);
      }
    }
  }

  // Long press hold (>= 1500ms): immediate reset
  if (touchPressed && !longResetTriggered && (now - pressStartTime >= RESET_HOLD_MS)) {
    longResetTriggered = true;
    currentTaps = 0;
    activeNumber = 0;
    activeSource = SRC_NONE;
    cameraDurationMs = 0;
    tapFlashUntil = 0;
    writePatternLeds(0, 0);
    Serial.println("RESET - ALL LEDS OFF");
  }

  // Auto-lock once user pauses tapping for 1200ms
  if (!touchPressed && currentTaps > 0 && (now - lastTapReleaseTime >= LOCK_WINDOW_MS)) {
    activeNumber = currentTaps;
    currentTaps = 0;
    tapFlashUntil = 0;
    activeSource = SRC_TOUCH;
    cameraDurationMs = 0;
    patternStartTime = now;

    Serial.print("TOUCH:LOCK=");
    Serial.print(activeNumber);
    Serial.print(",PARITY=");
    Serial.println((activeNumber % 2 == 0) ? "EVEN" : "ODD");
  }
}

void updateLedPattern(unsigned long now) {
  if (now < tapFlashUntil) {
    writePatternLeds(LED_MAX, 0);
    return;
  }

  if (activeNumber <= 0) {
    writePatternLeds(0, 0);
    return;
  }

  unsigned long elapsed = now - patternStartTime;
  unsigned long maxDur = (activeSource == SRC_CAMERA && cameraDurationMs > 0 && cameraDurationMs < PATTERN_MAX_MS)
                           ? cameraDurationMs
                           : PATTERN_MAX_MS;
  if (elapsed >= maxDur) {
    activeNumber = 0;
    activeSource = SRC_NONE;
    cameraDurationMs = 0;
    writePatternLeds(0, 0);
    Serial.println("ACK:LED_DONE");
    return;
  }

  // Camera gesture patterns have dedicated timings (<= 6s max)
  if (activeSource == SRC_CAMERA) {
    switch (activeNumber) {
      case 1: {
        // Camera 1 finger (Odd -> LED1 Pin 5): slowly brighten then slowly off (~3.4s)
        int pwm = 0;
        if (elapsed < 1500UL) {
          pwm = (int)((elapsed * (unsigned long)LED_MAX) / 1500UL);
        } else if (elapsed < 1800UL) {
          pwm = LED_MAX;
        } else {
          unsigned long fadeOut = elapsed - 1800UL;
          pwm = (fadeOut < 1500UL) ? (int)(LED_MAX - (fadeOut * (unsigned long)LED_MAX) / 1500UL) : 0;
        }
        setOddEvenOutput(pwm);
        return;
      }
      case 2:
        // Camera 2 fingers (Even -> Pin 5 + Pin 6): continuous blink for 6s
        setOddEvenOutput(((elapsed % 400UL) < 200UL) ? LED_MAX : 0);
        return;
      case 3:
        // Camera 3 fingers (Odd -> LED1 Pin 5): ON 1s then OFF
        setOddEvenOutput(LED_MAX);
        return;
      case 4: {
        // Camera 4 fingers (Even -> Pin 5 + Pin 6): formatted double-pulse blinks 6s
        unsigned long slot = elapsed % 1000UL;
        bool on = (slot < 140UL) || (slot >= 280UL && slot < 420UL);
        setOddEvenOutput(on ? LED_MAX : 0);
        return;
      }
      case 5:
        // Camera Palm/5 fingers (Odd -> LED1 Pin 5): ON 5s then OFF
        setOddEvenOutput(LED_MAX);
        return;
      default:
        break;
    }
  }

  // Unified non-blocking Touch Sensor Pattern State Machine (1..8 + N>=9)
  switch (activeNumber) {
    case 1:
      // 1 (Odd - LED1 only): Steady Solid ON
      setOddEvenOutput(LED_MAX);
      break;

    case 2:
      // 2 (Even - Both LEDs): Steady Solid ON
      setOddEvenOutput(LED_MAX);
      break;

    case 3:
      // 3 (Odd - LED1 only): Slow Rhythmic Blink (600ms ON, 600ms OFF)
      setOddEvenOutput(((elapsed % 1200UL) < 600UL) ? LED_MAX : 0);
      break;

    case 4: {
      // 4 (Even - Both LEDs): Double Heartbeat Flash (2x150ms + 800ms pause)
      unsigned long slot = elapsed % 1250UL;
      bool on = (slot < 150UL) || (slot >= 300UL && slot < 450UL);
      setOddEvenOutput(on ? LED_MAX : 0);
      break;
    }

    case 5:
      // 5 (Odd - LED1 only): Fast Strobe Pulse (120ms ON, 120ms OFF)
      setOddEvenOutput(((elapsed % 240UL) < 120UL) ? LED_MAX : 0);
      break;

    case 6: {
      // 6 (Even - Both LEDs): Smooth Breathing Fade (0 -> LED_MAX -> 0 over 1.5s)
      unsigned long slot = elapsed % 1500UL;
      int pwm = (slot < 750UL)
                  ? (int)((slot * (unsigned long)LED_MAX) / 750UL)
                  : (int)(((1500UL - slot) * (unsigned long)LED_MAX) / 750UL);
      setOddEvenOutput(pwm);
      break;
    }

    case 7: {
      // 7 (Odd - LED1 only): Triple Burst (3 quick 150ms blinks + 900ms OFF pause)
      unsigned long slot = elapsed % 1650UL;
      bool on = (slot < 750UL) && ((slot % 300UL) < 150UL);
      setOddEvenOutput(on ? LED_MAX : 0);
      break;
    }

    case 8: {
      // 8 (Even - Both LEDs): Long-Short Morse Wave (700 ON, 200 OFF, 200 ON, 700 OFF)
      unsigned long slot = elapsed % 1800UL;
      bool on = (slot < 700UL) || (slot >= 900UL && slot < 1100UL);
      setOddEvenOutput(on ? LED_MAX : 0);
      break;
    }

    default: {
      // N >= 9: Blink N exact times (200ms ON/OFF) + 1200ms pause
      unsigned long blinkSpan = (unsigned long)activeNumber * 400UL;
      unsigned long period    = blinkSpan + 1000UL;
      unsigned long slot      = elapsed % period;
      bool on = (slot < blinkSpan) && ((slot % 400UL) < 200UL);
      setOddEvenOutput(on ? LED_MAX : 0);
      break;
    }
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
    Serial.print("ACK:PAN=");
    Serial.println(angle);
  }
  else if (strcmp(cmd, "MODE:AUTO") == 0) {
    autoMode = true;
    Serial.println("ACK:MODE=AUTO");
  }
  else if (strcmp(cmd, "MODE:MANUAL") == 0) {
    autoMode = false;
    Serial.println("ACK:MODE=MANUAL");
  }
  else if (strcmp(cmd, "LIGHT_ON") == 0) {
    lightState = true;
    digitalWrite(PIN_LED, HIGH);
    digitalWrite(PIN_RELAY, LOW);
    Serial.println("ACK:LIGHT=ON");
  }
  else if (strcmp(cmd, "LIGHT_OFF") == 0) {
    lightState = false;
    digitalWrite(PIN_LED, LOW);
    digitalWrite(PIN_RELAY, HIGH);
    Serial.println("ACK:LIGHT=OFF");
  }
  else if (strncmp(cmd, "CAM_NUM:", 8) == 0) {
    // Yield to active physical touch sequence ("one at a time")
    if (touchPressed || currentTaps > 0) {
      Serial.println("BUSY:TOUCH_ACTIVE");
      return;
    }
    int n = atoi(cmd + 8);
    if (n <= 0) {
      activeNumber = 0;
      activeSource = SRC_NONE;
      cameraDurationMs = 0;
      writePatternLeds(0, 0);
      Serial.println("ACK:LED_OFF");
      return;
    }
    activeNumber = n;
    activeSource = SRC_CAMERA;
    patternStartTime = millis();
    if (n == 1)      cameraDurationMs = 3400UL;
    else if (n == 2) cameraDurationMs = 6000UL;
    else if (n == 3) cameraDurationMs = 1000UL;
    else if (n == 4) cameraDurationMs = 6000UL;
    else if (n == 5) cameraDurationMs = 5000UL;
    else             cameraDurationMs = PATTERN_MAX_MS;
    Serial.print("ACK:CAM_NUM=");
    Serial.print(n);
    Serial.print(",PARITY=");
    Serial.println((n % 2 == 0) ? "EVEN" : "ODD");
  }
  else if (strncmp(cmd, "TOUCH_NUM:", 10) == 0) {
    int n = atoi(cmd + 10);
    if (n > 0) {
      currentTaps = 0;
      activeNumber = n;
      activeSource = SRC_TOUCH;
      cameraDurationMs = 0;
      patternStartTime = millis();
      Serial.print("TOUCH:LOCK=");
      Serial.print(activeNumber);
      Serial.print(",PARITY=");
      Serial.println((activeNumber % 2 == 0) ? "EVEN" : "ODD");
    }
  }
  else if (strcmp(cmd, "LED6_OFF") == 0 || strcmp(cmd, "LED_OFF") == 0) {
    activeNumber = 0;
    activeSource = SRC_NONE;
    cameraDurationMs = 0;
    writePatternLeds(0, 0);
    Serial.println("ACK:LED_OFF");
  }
  else if (strcmp(cmd, "ALARM_ON") == 0 || strcmp(cmd, "BUZZER_ON") == 0) {
    alarmState = true;
    digitalWrite(PIN_ALARM, HIGH);
    writePatternLeds(lastPwm1 > 0 ? lastPwm1 : 0, LED_MAX);
    Serial.println("ACK:ALARM=ON");
  }
  else if (strcmp(cmd, "ALARM_OFF") == 0 || strcmp(cmd, "BUZZER_OFF") == 0) {
    alarmState = false;
    digitalWrite(PIN_ALARM, LOW);
    lastPwm2 = -1;
    Serial.println("ACK:ALARM=OFF");
  }
  else if (strcmp(cmd, "CENTER") == 0) {
    targetAngle = 90;
    currentAngle = 90;
    panServo.write(90);
    Serial.println("ACK:CENTER=90");
  }
  else if (strcmp(cmd, "PING") == 0) {
    Serial.println("PONG");
  }
  else if (strcmp(cmd, "CHECK") == 0) {
    int rawNow = digitalRead(PIN_TOUCH);
    pinMode(PIN_TOUCH, OUTPUT); digitalWrite(PIN_TOUCH, LOW); delay(1);
    pinMode(PIN_TOUCH, INPUT); delay(5);
    int afterLow = digitalRead(PIN_TOUCH);
    pinMode(PIN_TOUCH, OUTPUT); digitalWrite(PIN_TOUCH, HIGH); delay(1);
    pinMode(PIN_TOUCH, INPUT); delay(5);
    int afterHigh = digitalRead(PIN_TOUCH);

    Serial.print("CONN:D2_TOUCH=");
    if (afterLow == LOW && afterHigh == LOW)        Serial.print("OK_DRIVEN_LOW");
    else if (afterLow == HIGH && afterHigh == HIGH) Serial.print("DRIVEN_HIGH_TOUCHED_OR_INV");
    else                                            Serial.print("FLOATING_UNPLUGGED");
    Serial.print("(NOW="); Serial.print(rawNow); Serial.print(")");

    pinMode(PIN_LED1, INPUT_PULLUP); delay(2);
    Serial.print(",D5_LED1="); Serial.print(digitalRead(PIN_LED1) == LOW ? "OK" : "OPEN");
    pinMode(PIN_LED1, OUTPUT);

    pinMode(PIN_LED2, INPUT_PULLUP); delay(2);
    Serial.print(",D6_LED2="); Serial.print(digitalRead(PIN_LED2) == LOW ? "OK" : "OPEN");
    pinMode(PIN_LED2, OUTPUT);

    Serial.print(",D9_SERVO="); Serial.println(panServo.attached() ? "ATTACHED_90" : "DETACHED");
    // Re-sync touch baseline after temporarily driving D2 during CHECK
    delay(2);
    lastRawTouch = digitalRead(PIN_TOUCH);
    debouncedTouch = lastRawTouch;
    lastDebounceTime = millis();
    lastPwm1 = -1; lastPwm2 = -1;
    writePatternLeds(0, 0);
  }
  else if (strcmp(cmd, "SELFTEST") == 0) {
    activeNumber = 0; activeSource = SRC_NONE;
    analogWrite(PIN_LED1, LED_MAX); delay(180); analogWrite(PIN_LED1, 0);
    analogWrite(PIN_LED2, LED_MAX); delay(180); analogWrite(PIN_LED2, 0);
    analogWrite(PIN_LED1, LED_MAX); analogWrite(PIN_LED2, LED_MAX); delay(220);
    analogWrite(PIN_LED1, 0); analogWrite(PIN_LED2, 0);
    digitalWrite(PIN_LED, HIGH); delay(120); digitalWrite(PIN_LED, LOW);
    lastPwm1 = -1; lastPwm2 = -1;
    Serial.println("ACK:SELFTEST=OK");
  }
  else if (strcmp(cmd, "STATUS") == 0) {
    Serial.print("STATUS:MODE=");
    Serial.print(autoMode ? "AUTO" : "MANUAL");
    Serial.print(",ANGLE=");
    Serial.print(currentAngle);
    Serial.print(",LIGHT=");
    Serial.print(lightState ? 1 : 0);
    Serial.print(",SRC=");
    Serial.print(activeSource == SRC_TOUCH ? "TOUCH" : (activeSource == SRC_CAMERA ? "CAMERA" : "NONE"));
    Serial.print(",NUM=");
    Serial.print(activeNumber);
    Serial.print(",PARITY=");
    Serial.print(activeNumber <= 0 ? "OFF" : ((activeNumber % 2 == 0) ? "EVEN" : "ODD"));
    Serial.print(",D2=");
    Serial.println(digitalRead(PIN_TOUCH));
  }
  else if (strcmp(cmd, "RESET") == 0) {
    lightState = false;
    alarmState = false;
    currentTaps = 0;
    activeNumber = 0;
    activeSource = SRC_NONE;
    cameraDurationMs = 0;
    tapFlashUntil = 0;
    digitalWrite(PIN_LED, LOW);
    digitalWrite(PIN_RELAY, HIGH);
    digitalWrite(PIN_ALARM, LOW);
    writePatternLeds(0, 0);
    targetAngle = 90;
    currentAngle = 90;
    panServo.write(90);
    Serial.println("ACK:RESET=OK");
  }
}

void setup() {
  Serial.begin(9600);

  pinMode(PIN_TOUCH, INPUT);
  pinMode(PIN_LED1, OUTPUT);
  pinMode(PIN_LED2, OUTPUT);
  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_RELAY, OUTPUT);
  pinMode(PIN_ALARM, OUTPUT);

  digitalWrite(PIN_LED, LOW);
  digitalWrite(PIN_RELAY, HIGH); // Relay: HIGH is DE-ENERGIZED (OFF)
  digitalWrite(PIN_ALARM, LOW);
  writePatternLeds(0, 0);

  panServo.write(90);
  panServo.attach(PIN_SERVO, 544, 2400);
  currentAngle = 90;
  targetAngle = 90;

  // Brief power-on visual LED verification (Pin 5 then Pin 6) before arming touch
  analogWrite(PIN_LED1, LED_MAX); delay(100); analogWrite(PIN_LED1, 0);
  analogWrite(PIN_LED2, LED_MAX); delay(100); analogWrite(PIN_LED2, 0);
  lastPwm1 = 0; lastPwm2 = 0;

  Serial.println("SYSTEM_READY:ARDUINO_UNO_HUB");
}

void loop() {
  unsigned long now = millis();

  // 1. Non-blocking serial parser (Camera gestures & Cyber-Hub control)
  // Stale partial bytes (e.g. electrical noise when running offline without laptop) auto-clear after 500ms
  if (rxIndex > 0 && (now - lastRxCharTime >= 500UL)) {
    rxIndex = 0;
  }
  while (Serial.available() > 0) {
    char c = Serial.read();
    lastRxCharTime = now;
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

  // 2. Non-blocking Touch Sensor tap & hold state machine (Pin D2)
  handleTouchInput(now);

  // 3. Non-blocking Odd/Even LED pattern runner (Pin D5 + Pin D6)
  updateLedPattern(now);
}
