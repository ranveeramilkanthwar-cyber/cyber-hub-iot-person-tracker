/*
  =============================================================================
  ARDUINO UNO R3 NON-BLOCKING TOUCH SENSOR PATTERN CONTROLLER (VERIFIED)
  -----------------------------------------------------------------------------
  Hardware Pinout:
    - TTP223 Touch Sensor : VCC -> 5V, GND -> GND, SIG -> Pin D2 (INPUT)
    - LED 1 (Primary LED) : (+) -> PWM Pin D5, (-) -> GND
    - LED 2 (Secondary)   : (+) -> PWM Pin D6, (-) -> GND

  Electrical Safety:
    - Uses LED_MAX = 160 (~3.2V safe PWM for bare 3.3V LEDs without resistors).
    - If using 220-ohm current-limiting resistors, change LED_MAX to 255.

  Global Rules:
    - ODD  (activeNumber % 2 != 0): ONLY LED 1 (Pin 5) active; LED 2 (Pin 6) = 0
    - EVEN (activeNumber % 2 == 0): BOTH LED 1 (Pin 5) & LED 2 (Pin 6) active
    - Every pattern automatically turns OFF after 6 seconds (PATTERN_MAX_MS)
    - Hold >= 1500ms: RESET - ALL LEDS OFF
  =============================================================================
*/

const int PIN_TOUCH = 2;   // TTP223 SIG (active HIGH)
const int PIN_LED1  = 5;   // Primary LED (Odd & Even)
const int PIN_LED2  = 6;   // Secondary LED (Even ONLY)

// ~3.2V safe PWM duty cycle for bare 3.3V LEDs without resistors.
// Change to 255 if using 220-ohm series resistors on each LED.
const int LED_MAX = 160;

// Timing constants (all milliseconds)
const unsigned long BOOT_SETTLE_MS   = 400;  // Let TTP223 calibrate after power-up
const unsigned long DEBOUNCE_MS      = 15;
const unsigned long TAP_MIN_MS       = 20;
const unsigned long TAP_MAX_MS       = 900;
const unsigned long LOCK_WINDOW_MS   = 1200;
const unsigned long RESET_HOLD_MS    = 1500;
const unsigned long TAP_FLASH_MS     = 50;
const unsigned long PATTERN_MAX_MS   = 6000; // Maximum LED runtime per pattern (6s cap)

// Input & Debounce State
bool          touchArmed         = false;
unsigned long lowStableSince     = 0;
int           lastRawTouch       = LOW;
int           debouncedTouch     = LOW;
unsigned long lastDebounceTime   = 0;
bool          touchPressed       = false;
unsigned long pressStartTime     = 0;
bool          longResetTriggered = false;

// Tap Counting & Pattern Lock-In State
int           currentTaps        = 0;
unsigned long lastTapReleaseTime = 0;
unsigned long tapFlashUntil      = 0;

int           activeNumber       = 0;
unsigned long patternStartTime   = 0;
int           lastPwm1           = -1;
int           lastPwm2           = -1;

// Enforce Odd vs. Even LED routing rule at hardware write level
void writeLeds(int pwm1, int pwm2) {
  pwm1 = constrain(pwm1, 0, LED_MAX);
  pwm2 = constrain(pwm2, 0, LED_MAX);
  if (pwm1 != lastPwm1) {
    lastPwm1 = pwm1;
    analogWrite(PIN_LED1, pwm1);
  }
  if (pwm2 != lastPwm2) {
    lastPwm2 = pwm2;
    analogWrite(PIN_LED2, pwm2);
  }
}

void setPatternOutput(int level) {
  if (activeNumber <= 0) {
    writeLeds(0, 0);
    return;
  }
  bool isEven = ((activeNumber % 2) == 0);
  // Global Odd rule: LED 2 stays strictly 0 (OFF) on odd numbers
  writeLeds(level, isEven ? level : 0);
}

void checkConnections() {
  int rawNow = digitalRead(PIN_TOUCH);
  pinMode(PIN_TOUCH, OUTPUT); digitalWrite(PIN_TOUCH, LOW); delay(1);
  pinMode(PIN_TOUCH, INPUT); delay(5);
  int afterLow = digitalRead(PIN_TOUCH);
  pinMode(PIN_TOUCH, OUTPUT); digitalWrite(PIN_TOUCH, HIGH); delay(1);
  pinMode(PIN_TOUCH, INPUT); delay(5);
  int afterHigh = digitalRead(PIN_TOUCH);

  Serial.print("CONN:D2_TOUCH=");
  if (afterLow == LOW && afterHigh == LOW)        Serial.println("OK_DRIVEN_LOW");
  else if (afterLow == HIGH && afterHigh == HIGH) Serial.println("DRIVEN_HIGH_TOUCHED_OR_INV");
  else                                            Serial.println("FLOATING_UNPLUGGED");
  Serial.print("CONN:D2_RAW_NOW="); Serial.println(rawNow);

  pinMode(PIN_LED1, INPUT_PULLUP); delay(2);
  Serial.println(digitalRead(PIN_LED1) == LOW ? "CONN:D5_LED1=OK_CONNECTED" : "CONN:D5_LED1=OPEN_OR_HIGH_VF");
  pinMode(PIN_LED1, OUTPUT);

  pinMode(PIN_LED2, INPUT_PULLUP); delay(2);
  Serial.println(digitalRead(PIN_LED2) == LOW ? "CONN:D6_LED2=OK_CONNECTED" : "CONN:D6_LED2=OPEN_OR_HIGH_VF");
  pinMode(PIN_LED2, OUTPUT);

  writeLeds(0, 0);
}

void handleTouchInput(unsigned long now) {
  int raw = digitalRead(PIN_TOUCH);

  // Wait until TTP223 settles steady LOW after boot before arming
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
      // Rising edge: immediately interrupt any playing pattern + give 50ms visual tap flash
      touchPressed = true;
      pressStartTime = now;
      longResetTriggered = false;
      tapFlashUntil = now + TAP_FLASH_MS;
      if (activeNumber != 0) {
        activeNumber = 0;
        Serial.println("INTERRUPT -> Counting new taps...");
      }
    } else {
      // Falling edge: evaluate tap pulse duration
      touchPressed = false;
      unsigned long heldMs = now - pressStartTime;
      if (!longResetTriggered && heldMs >= TAP_MIN_MS && heldMs <= TAP_MAX_MS) {
        currentTaps++;
        lastTapReleaseTime = now;
        Serial.print("TAP #");
        Serial.println(currentTaps);
      }
    }
  }

  // Long press hold (>= 1500ms) resets everything immediately
  if (touchPressed && !longResetTriggered && (now - pressStartTime >= RESET_HOLD_MS)) {
    longResetTriggered = true;
    currentTaps = 0;
    activeNumber = 0;
    tapFlashUntil = 0;
    writeLeds(0, 0);
    Serial.println("RESET - ALL LEDS OFF");
  }

  // Auto-lock once user stops tapping for 1200ms
  if (!touchPressed && currentTaps > 0 && (now - lastTapReleaseTime >= LOCK_WINDOW_MS)) {
    activeNumber = currentTaps;
    currentTaps = 0;
    tapFlashUntil = 0;
    patternStartTime = now;

    bool isEven = ((activeNumber % 2) == 0);
    Serial.print("LOCKED NUMBER: ");
    Serial.print(activeNumber);
    Serial.print(" -> ");
    Serial.println(isEven ? "EVEN (BOTH LED1 Pin5 + LED2 Pin6)" : "ODD (LED1 Pin5 ONLY)");
  }
}

void updateLedPattern(unsigned long now) {
  // Brief 50ms acknowledgment flash when user taps during counting
  if (now < tapFlashUntil) {
    writeLeds(LED_MAX, 0);
    return;
  }

  if (activeNumber <= 0) {
    writeLeds(0, 0);
    return;
  }

  unsigned long elapsed = now - patternStartTime;
  if (elapsed >= PATTERN_MAX_MS) {
    activeNumber = 0;
    writeLeds(0, 0);
    Serial.println("PATTERN COMPLETE (6s MAX) - ALL LEDS OFF");
    return;
  }

  switch (activeNumber) {
    case 1:
      // 1 (Odd - LED1 only): Steady Solid ON
      setPatternOutput(LED_MAX);
      break;

    case 2:
      // 2 (Even - Both LEDs): Steady Solid ON
      setPatternOutput(LED_MAX);
      break;

    case 3:
      // 3 (Odd - LED1 only): Slow Rhythmic Blink (600ms ON, 600ms OFF)
      setPatternOutput(((elapsed % 1200UL) < 600UL) ? LED_MAX : 0);
      break;

    case 4: {
      // 4 (Even - Both LEDs): Double Heartbeat Flash (150 ON, 150 OFF, 150 ON, 800 OFF)
      unsigned long slot = elapsed % 1250UL;
      bool on = (slot < 150UL) || (slot >= 300UL && slot < 450UL);
      setPatternOutput(on ? LED_MAX : 0);
      break;
    }

    case 5:
      // 5 (Odd - LED1 only): Fast Strobe Pulse (120ms ON, 120ms OFF)
      setPatternOutput(((elapsed % 240UL) < 120UL) ? LED_MAX : 0);
      break;

    case 6: {
      // 6 (Even - Both LEDs): Smooth Breathing Fade (0 -> LED_MAX -> 0 over 1.5s)
      unsigned long slot = elapsed % 1500UL;
      int pwm = (slot < 750UL)
                  ? (int)((slot * (unsigned long)LED_MAX) / 750UL)
                  : (int)(((1500UL - slot) * (unsigned long)LED_MAX) / 750UL);
      setPatternOutput(pwm);
      break;
    }

    case 7: {
      // 7 (Odd - LED1 only): Triple Burst (3 quick 150ms blinks + 900ms pause)
      unsigned long slot = elapsed % 1650UL;
      bool on = (slot < 750UL) && ((slot % 300UL) < 150UL);
      setPatternOutput(on ? LED_MAX : 0);
      break;
    }

    case 8: {
      // 8 (Even - Both LEDs): Long-Short Morse-Style Wave (700 ON, 200 OFF, 200 ON, 700 OFF)
      unsigned long slot = elapsed % 1800UL;
      bool on = (slot < 700UL) || (slot >= 900UL && slot < 1100UL);
      setPatternOutput(on ? LED_MAX : 0);
      break;
    }

    default: {
      // N >= 9: Blink N exact times (200ms ON / 200ms OFF) + 1200ms pause
      unsigned long blinkSpan = (unsigned long)activeNumber * 400UL;
      unsigned long period    = blinkSpan + 1000UL;
      unsigned long slot      = elapsed % period;
      bool on = (slot < blinkSpan) && ((slot % 400UL) < 200UL);
      setPatternOutput(on ? LED_MAX : 0);
      break;
    }
  }
}

void setup() {
  Serial.begin(9600);
  pinMode(PIN_TOUCH, INPUT);
  pinMode(PIN_LED1, OUTPUT);
  pinMode(PIN_LED2, OUTPUT);
  writeLeds(0, 0);

  checkConnections();

  // Brief startup visual LED check (Pin 5 then Pin 6)
  analogWrite(PIN_LED1, LED_MAX); delay(120); analogWrite(PIN_LED1, 0);
  analogWrite(PIN_LED2, LED_MAX); delay(120); analogWrite(PIN_LED2, 0);
  lastPwm1 = 0; lastPwm2 = 0;

  Serial.println("READY: Arduino Uno Touch Pattern Controller");
  Serial.println("Tap Touch Sensor (D2) to select 1..N | Hold >=1.5s to RESET");
}

void loop() {
  unsigned long now = millis();
  handleTouchInput(now);
  updateLedPattern(now);
}
