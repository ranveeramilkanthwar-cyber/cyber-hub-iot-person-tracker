"""
=============================================================================
MASTER AI PEOPLE & OBJECT TRACKER & SMART ROOM IOT HUB
-----------------------------------------------------------------------------
Brain: Python (OpenCV + Ultralytics YOLOv11 Nano + Flask Cyber HUD)
Muscle: Arduino Uno R3 (COM4 @ 9600 baud)
Hardware:
  - Pin D9 : SG90 Servo PWM (Signal, 544-2400us, constrained 10-170 deg)
  - Pin D13: Built-in Occupancy LED
  - Pin D6 : 3V Safe PWM LED Output
  - Pin D7 : 5V Digital Output
  - Pin D8 : 5V Load Relay Module
=============================================================================
"""

import os
import sys
import time
import math
import csv
import io
import json
import subprocess
import threading
import datetime
import warnings
from collections import deque
import webbrowser

# ---------------------------------------------------------------------------
# 0. CLEAN LOGGING & HARDWARE WARNING SUPPRESSION
# ---------------------------------------------------------------------------
warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", module="torch")
os.environ["OPENCV_LOG_LEVEL"] = "OFF"
os.environ["OPENCV_VIDEOIO_DEBUG"] = "0"

# ---------------------------------------------------------------------------
# 1. AUTO-DEPENDENCY VERIFICATION
# ---------------------------------------------------------------------------
REQUIRED_PACKAGES = {
    "cv2": "opencv-python",
    "ultralytics": "ultralytics",
    "serial": "pyserial",
    "flask": "flask",
    "torch": "torch",
}

def ensure_dependencies():
    import importlib.util
    missing = [pkg for mod, pkg in REQUIRED_PACKAGES.items() if importlib.util.find_spec(mod) is None]
    if missing:
        print(f"[Setup] Installing required packages: {', '.join(missing)} ...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])
        print("[Setup] Dependencies ready.\n")

ensure_dependencies()

import cv2
try:
    import cv2.utils.logging as cv_log
    cv_log.setLogLevel(cv_log.LOG_LEVEL_ERROR)
except Exception:
    pass
import numpy as np
import serial
import serial.tools.list_ports
import torch
from flask import Flask, Response, jsonify, request, render_template_string, send_from_directory
from ultralytics import YOLO

# ---------------------------------------------------------------------------
# 2. HARDWARE COMPATIBILITY & RTX 5050 (BLACKWELL sm_120) CUDA FALLBACK
# ---------------------------------------------------------------------------
def pick_inference_device():
    """Dynamically tests CUDA tensor execution to protect against sm_120 kernel mismatch."""
    if torch.cuda.is_available():
        try:
            _ = torch.zeros(1, device="cuda") + 1
            dev_name = torch.cuda.get_device_name(0)
            return 0, f"NVIDIA GPU (CUDA - {dev_name})"
        except Exception:
            return "cpu", "CPU Real-Time (Fast 320px Optimized)"
    return "cpu", "CPU Real-Time (Fast 320px Optimized)"

INFER_DEVICE, DEVICE_LABEL = pick_inference_device()
print(f"[Engine] Selected Inference Device: {DEVICE_LABEL}")

# ---------------------------------------------------------------------------
# 3. EMBEDDED PRODUCTION ARDUINO UNO FIRMWARE
# ---------------------------------------------------------------------------
ARDUINO_SKETCH = r"""/*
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

// Zero-allocation serial buffer
char rxBuffer[36];
byte rxIndex = 0;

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
      if (activeNumber != 0 || activeSource == SRC_CAMERA) {
        activeNumber = 0;
        activeSource = SRC_TOUCH;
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
        // Camera 4 fingers (Even -> Pin 5 + Pin 6): formatted double-pulse blinks 10s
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

  // 2. Non-blocking Touch Sensor tap & hold state machine (Pin D2)
  handleTouchInput(now);

  // 3. Non-blocking Odd/Even LED pattern runner (Pin D5 + Pin D6)
  updateLedPattern(now);
}
"""

SNAPSHOTS_DIR = os.path.join(os.path.dirname(__file__), "static", "snapshots")
os.makedirs(SNAPSHOTS_DIR, exist_ok=True)
_INO_DIR = os.path.join(os.path.dirname(__file__), "arduino", "pan_tracker")
_INO_PATH = os.path.join(_INO_DIR, "pan_tracker.ino")
os.makedirs(_INO_DIR, exist_ok=True)
if os.path.exists(_INO_PATH):
    with open(_INO_PATH, "r", encoding="utf-8") as f:
        ARDUINO_SKETCH = f.read()
else:
    with open(_INO_PATH, "w", encoding="utf-8") as f:
        f.write(ARDUINO_SKETCH)

# ---------------------------------------------------------------------------
# 4. GLOBAL STATE & THREAD SYNCHRONIZATION
# ---------------------------------------------------------------------------
DEFAULT_COM_PORT = "COM4"
DEFAULT_BAUD = 9600

serial_lock = threading.Lock()
frame_lock  = threading.Lock()
output_lock = threading.Lock()
data_lock   = threading.Lock()

arduino = None
serial_terminal_log = deque(maxlen=60)

# ---------------------------------------------------------------------------
# AUTOMATIC HARDWARE-LEVEL USB CAMERA DETECTION & HOT-PLUG ENGINE
# ---------------------------------------------------------------------------
def find_best_usb_camera():
    """
    Scans Windows DirectShow device names using FilterGraph.
    Returns: (index, friendly_name)
    - Automatically discovers the physical external USB camera ('HD camera', 'usb', 'webcam', 'uvc').
    - Strictly filters out virtual/phone cameras ('moto', 'virtual', 'smart connect', etc.).
    - If unplugged, falls back to the integrated laptop webcam ('Integrated Camera').
    """
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass

    try:
        from pygrabber.dshow_graph import FilterGraph
        devices = FilterGraph().get_input_devices()
        
        EXCLUDED = [
            "virtual", "smart connect", "moto", "droidcam", "iriun", 
            "obs", "epoccam", "scrcpy", "phone", "ip webcam", "camo", "vysor",
            "manycam", "snap camera", "splitcam", "xsplit", "unity"
        ]
        USB_KEYS = ["hd camera", "usb", "webcam", "uvc", "external"]
        
        # Priority 1: Match physical USB Camera by exact hardware name
        for idx, name in enumerate(devices):
            lname = name.lower()
            if any(k in lname for k in USB_KEYS):
                if not any(ex in lname for ex in EXCLUDED) and "integrated" not in lname:
                    return idx, name.strip()
                    
        # Priority 2: Any device that is NOT virtual and NOT integrated
        for idx, name in enumerate(devices):
            lname = name.lower()
            if not any(ex in lname for ex in EXCLUDED) and "integrated" not in lname:
                return idx, name.strip()

        # Priority 3: Fallback to integrated camera (Index 0)
        for idx, name in enumerate(devices):
            if "integrated" in name.lower():
                return idx, name.strip()
                
        if devices:
            return 0, devices[0].strip()
    except Exception as e:
        print(f"[Device Manager Warning] Error enumerating DirectShow devices: {e}")
        
    return 1, "HD camera"

INITIAL_CAMERA_IDX, INITIAL_CAMERA_NAME = find_best_usb_camera()
print(f"[Camera Hardware Manager] Selected Primary Camera: Index {INITIAL_CAMERA_IDX} ('{INITIAL_CAMERA_NAME}')")

state = {
    # Hardware Connection
    "com_port": DEFAULT_COM_PORT,
    "baud_rate": DEFAULT_BAUD,
    "arduino_connected": False,
    "arduino_status": "Connecting...",
    "available_ports": [],
    
    # Camera Config - Always Physical USB Camera First!
    "camera_idx": INITIAL_CAMERA_IDX,
    "camera_name": INITIAL_CAMERA_NAME,
    "fps": 0,
    "device": DEVICE_LABEL,
    
    # Tracking & Servo Control Modes
    # "AUTO": Smart Person & Object Follow (Rotates completely to search when empty!)
    # "OBJECT_ONLY": Follow Objects exclusively
    # "PERSON_ONLY": Follow Persons exclusively
    # "ROOM_LOCK": Fixed Whole-Room Angle (90 deg)
    # "MANUAL": Manual Slider Control
    "servo_mode": "AUTO",
    "tracking_preference": "AUTO", # "AUTO", "OBJECT", "PERSON"
    "manual_angle": 90,
    "current_pan": 90,
    "target_pan": 90,
    "invert_servo": True,       # 180 - angle for standard mirrored webcam mount
    "active_target_label": "Initializing Tracker...",
    "is_searching": False,
    "tracker_state": "SEARCHING", # "LOCKED_STILL", "RECENTERING", "EDGE_TRACK", "SEARCHING"
    
    # Tracked Counts & States
    "people_count": 0,
    "objects_count": 0,
    "upper_table_items": [],
    "people_list": [],
    "productivity_summary": {"working": 0, "phone": 0, "idle": 0},
    "total_visitors_today": 0,
    
    # Fire Feature Disabled for now as requested
    "fire_feature_enabled": False,
    "fire_detected": False,
    "alarm_active": False,
    
    # Lighting & Relay
    "led_mode": "AUTO",         # "AUTO", "ON", "OFF"
    "led_on": False,

    # Pin 5 & Pin 6 Touch + Camera Odd/Even Pattern Controller ("one at a time")
    "hand_detected": False,
    "finger_count": 0,
    "gesture_name": "NONE",
    "gesture_pattern": "Ready (Touch D2 or 1-5 Fingers)",
    "gesture_led_on": False,
    "gesture_led_remaining": 0.0,
    "input_source": "NONE",
    "active_number": 0,
    "active_parity": "NONE",
    "touch_taps": 0,
    "touch_busy": False,
    
    # Restricted Virtual Zone (normalized [x1, y1, x2, y2])
    "restricted_zone": {
        "enabled": False,
        "x1": 0.65,
        "y1": 0.15,
        "x2": 0.98,
        "y2": 0.85,
        "label": "RESTRICTED TRIPWIRE"
    },
    
    # Live Serial Command Log
    "serial_log": []
}

attendance_history = {}

# ---------------------------------------------------------------------------
# 5. ARDUINO SERIAL CONTROLLER (THREAD-SAFE & ZERO-LATENCY)
# ---------------------------------------------------------------------------
def log_serial(direction: str, message: str):
    ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    entry = {"time": ts, "dir": direction, "msg": message}
    with data_lock:
        serial_terminal_log.append(entry)
        state["serial_log"] = list(serial_terminal_log)

def list_com_ports():
    return [p.device for p in serial.tools.list_ports.comports()]

def connect_arduino(port: str, baud: int):
    global arduino
    with serial_lock:
        if arduino is not None:
            try:
                arduino.close()
            except (serial.SerialException, OSError) as se:
                with data_lock:
                    state["arduino_connected"] = False
                    state["arduino_status"] = "Disconnected (Reconnecting...)"
                try:
                    if arduino is not None:
                        arduino.close()
                except Exception:
                    pass
                log_serial("ERR", f"Serial read lost ({se})")
            except Exception:
                pass
            arduino = None
        state["com_port"] = port
        state["baud_rate"] = baud
        state["available_ports"] = list_com_ports()
        try:
            arduino = serial.Serial(port=port, baudrate=baud, timeout=0.04, write_timeout=0.04)
            time.sleep(1.8)
            state["arduino_connected"] = True
            state["arduino_status"] = f"Connected ({port} @ {baud})"
            log_serial("SYS", f"Connected to {port} at {baud} baud")
            
            arduino.write(b"MODE:AUTO\n")
            arduino.write(b"STATUS\n")
        except Exception as e:
            arduino = None
            state["arduino_connected"] = False
            state["arduino_status"] = f"Disconnected ({e})"
            log_serial("ERR", f"Failed to connect to {port}: {e}")

def send_arduino(cmd: str):
    global arduino
    if arduino is not None and arduino.is_open:
        with serial_lock:
            try:
                line = (cmd.strip() + "\n").encode()
                arduino.write(line)
                log_serial("TX", cmd.strip())
            except Exception as e:
                state["arduino_connected"] = False
                state["arduino_status"] = f"Write Error: {e}"
                log_serial("ERR", f"Serial Write Error: {e}")

def serial_reader_loop():
    """Background reader for incoming Arduino ACKs and Touch/Camera telemetry."""
    global arduino
    while True:
        if arduino is not None and arduino.is_open:
            try:
                if arduino.in_waiting > 0:
                    with serial_lock:
                        line = arduino.readline().decode(errors="ignore").strip()
                    if line:
                        log_serial("RX", line)
                        with data_lock:
                            rx_now = time.time()
                            if line.startswith("TOUCH:INTERRUPT"):
                                state["touch_busy"] = True
                                state["touch_busy_since"] = rx_now
                                state["input_source"] = "TOUCH"
                                state["camera_lock_until"] = 0.0
                                state["touch_lock_until"] = 0.0
                                state["gesture_led_on"] = False
                                state["gesture_led_remaining"] = 0.0
                                state["gesture_pattern"] = "Touch Active (Counting Taps...)"
                            elif line.startswith("BUSY:TOUCH_ACTIVE"):
                                state["touch_busy"] = True
                                state["touch_busy_since"] = rx_now
                                state["input_source"] = "TOUCH"
                                state["camera_lock_until"] = 0.0
                                state["gesture_led_on"] = False
                                state["gesture_led_remaining"] = 0.0
                                state["gesture_pattern"] = "Touch Active (Camera Yielding)"
                            elif line.startswith("TOUCH:TAP="):
                                try:
                                    taps = int(line.split("=", 1)[1])
                                except ValueError:
                                    taps = 0
                                state["touch_busy"] = True
                                state["touch_busy_since"] = rx_now
                                state["touch_taps"] = taps
                                state["input_source"] = "TOUCH"
                                state["camera_lock_until"] = 0.0
                                state["gesture_pattern"] = f"Touch Tap #{taps}..."
                            elif line.startswith("TOUCH:LOCK="):
                                try:
                                    parts = dict(item.split("=", 1) for item in line.replace("TOUCH:", "").split(",") if "=" in item)
                                    num = int(parts.get("LOCK", 0))
                                    par = parts.get("PARITY", "EVEN" if num % 2 == 0 else "ODD")
                                except Exception:
                                    num, par = 0, "NONE"
                                state["touch_busy"] = False
                                state["touch_taps"] = 0
                                state["input_source"] = "TOUCH"
                                state["active_number"] = num
                                state["active_parity"] = par
                                state["gesture_led_on"] = num > 0
                                state["touch_lock_until"] = (rx_now + 6.0) if num > 0 else 0.0
                                state["gesture_led_remaining"] = 6.0 if num > 0 else 0.0
                                state["camera_lock_until"] = 0.0
                                pins = "Pin 5+6" if (num % 2 == 0) else "Pin 5 Only"
                                state["gesture_pattern"] = f"Touch #{num} ({par} -> {pins})"
                            elif line == "RESET - ALL LEDS OFF":
                                state["touch_busy"] = False
                                state["touch_taps"] = 0
                                state["input_source"] = "NONE"
                                state["active_number"] = 0
                                state["active_parity"] = "NONE"
                                state["gesture_led_on"] = False
                                state["gesture_led_remaining"] = 0.0
                                state["touch_lock_until"] = 0.0
                                state["camera_lock_until"] = 0.0
                                state["gesture_pattern"] = "Reset (All LEDs Off)"
                            elif line == "ACK:LED_DONE" or line == "ACK:LED_OFF":
                                state["gesture_led_on"] = False
                                state["gesture_led_remaining"] = 0.0
                                state["active_number"] = 0
                                state["active_parity"] = "NONE"
                                state["input_source"] = "NONE"
                                state["touch_lock_until"] = 0.0
                                state["camera_lock_until"] = 0.0
                                state["gesture_pattern"] = "Ready (Touch D2 or 1-5 Fingers)"
            except (serial.SerialException, OSError) as se:
                with data_lock:
                    state["arduino_connected"] = False
                    state["arduino_status"] = "Disconnected (Reconnecting...)"
                try:
                    if arduino is not None:
                        arduino.close()
                except Exception:
                    pass
                log_serial("ERR", f"Serial read lost ({se})")
            except Exception:
                pass
        time.sleep(0.04)

def serial_auto_reconnect_loop():
    """Background watchdog that seamlessly auto-detects and reconnects Arduino Uno as soon as it is plugged in."""
    while True:
        try:
            if not state["arduino_connected"]:
                target_port = state["com_port"]
                baud = state["baud_rate"]
                
                available_ports = serial.tools.list_ports.comports()
                port_names = [p.device for p in available_ports]
                state["available_ports"] = port_names
                
                candidate_ports = []
                if target_port in port_names:
                    candidate_ports.append(target_port)
                
                for p in available_ports:
                    desc = f"{p.description} {p.manufacturer or ''} {p.device}".lower()
                    if any(k in desc for k in ["arduino", "uno", "ch340", "usb serial", "ftdi", "cp210"]):
                        if p.device not in candidate_ports:
                            candidate_ports.append(p.device)
                
                if not candidate_ports and len(port_names) == 1:
                    candidate_ports.append(port_names[0])
                
                for cp in candidate_ports:
                    try:
                        test_s = serial.Serial(port=cp, baudrate=baud, timeout=0.08, write_timeout=0.08)
                        test_s.close()
                        state["com_port"] = cp
                        print(f"[Serial Watchdog] Auto-detected Arduino at {cp}! Connecting...")
                        connect_arduino(cp, baud)
                        if state["arduino_connected"]:
                            break
                    except Exception:
                        pass
        except Exception:
            pass
        time.sleep(2.0)

# ---------------------------------------------------------------------------
# 6. CAMERA ACQUISITION ENGINE (ZERO-LAG BUFFER PURGING)
# ---------------------------------------------------------------------------
latest_raw_frame = None
latest_jpeg_bytes = None
camera_switching = False
auto_detect_requested = False
manual_camera_override = False
usb_retry_cooldown_until = 0.0
raw_frame_id = 0
new_frame_event = threading.Event()

def open_camera(idx: int):
    """
    DirectShow (CAP_DSHOW) primary camera opener.
    DirectShow guarantees exact index alignment with DirectShow FilterGraph device enumeration,
    preventing Windows Media Foundation (MSMF) index reordering / virtual camera mix-ups.
    """
    backends = [
        (cv2.CAP_DSHOW, "DSHOW"),
        (cv2.CAP_ANY, "ANY")
    ]
    for backend, bname in backends:
        cap = None
        try:
            cap = cv2.VideoCapture(idx, backend)
            if cap is not None and cap.isOpened():
                for prop, val in [
                    (cv2.CAP_PROP_FRAME_WIDTH, 640),
                    (cv2.CAP_PROP_FRAME_HEIGHT, 480),
                    (cv2.CAP_PROP_FPS, 30),
                    (cv2.CAP_PROP_BUFFERSIZE, 1)
                ]:
                    try:
                        cap.set(prop, val)
                    except Exception:
                        pass
                ret, test_frame = cap.read()
                if ret and test_frame is not None and test_frame.size > 0:
                    print(f"[Camera Engine] Successfully locked USB Camera Index {idx} using {bname} backend ({test_frame.shape[1]}x{test_frame.shape[0]})")
                    return cap
                cap.release()
        except Exception:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
    return None

def camera_reader_loop():
    global latest_raw_frame, camera_switching, auto_detect_requested, raw_frame_id, usb_retry_cooldown_until
    current_idx, current_name = find_best_usb_camera()
    state["camera_idx"] = current_idx
    state["camera_name"] = current_name
    
    cap = open_camera(current_idx)
    consecutive_errors = 0
    last_watchdog_time = time.time()

    while True:
        try:
            now = time.time()

            # --- HARDWARE HOT-PLUG WATCHDOG (Checks every 1.0s) ---
            if now - last_watchdog_time >= 1.0:
                last_watchdog_time = now
                if not manual_camera_override and now >= usb_retry_cooldown_until:
                    best_idx, best_name = find_best_usb_camera()
                    is_usb = any(k in best_name.lower() for k in ["hd camera", "usb", "webcam", "uvc", "external"])
                    
                    # If physical USB camera is detected and we are NOT on it:
                    if is_usb and (current_idx != best_idx or state["camera_idx"] != best_idx):
                        print(f"[Watchdog] Physical USB Camera ('{best_name}') confirmed at Index {best_idx}! Auto-locking onto USB camera...")
                        state["camera_idx"] = best_idx
                        state["camera_name"] = best_name
                        auto_detect_requested = True
                        camera_switching = True

            # --- SAFE THREAD-OWNED CAMERA SWITCHING ---
            if auto_detect_requested or camera_switching or (state["camera_idx"] != current_idx):
                camera_switching = False
                
                # Cleanly release current capture and allow driver filter graph to settle
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass
                    cap = None
                    time.sleep(0.3)

                if auto_detect_requested:
                    auto_detect_requested = False
                    current_idx, current_name = find_best_usb_camera()
                else:
                    current_idx = state["camera_idx"]
                    _, current_name = find_best_usb_camera()

                state["camera_idx"] = current_idx
                state["camera_name"] = current_name
                print(f"[Camera Reader] Connecting to Index {current_idx} ('{current_name}')...")
                cap = open_camera(current_idx)
                consecutive_errors = 0
                if cap is None or not cap.isOpened():
                    time.sleep(1.0)
                continue

            if cap is None or not cap.isOpened():
                consecutive_errors += 1
                if consecutive_errors >= 3 and current_idx != 0:
                    print(f"[Watchdog] Index {current_idx} ('{current_name}') could not be opened. Falling back to Integrated Camera (Index 0)...")
                    usb_retry_cooldown_until = now + 8.0
                    current_idx = 0
                    current_name = "Integrated Camera"
                    state["camera_idx"] = 0
                    state["camera_name"] = "Integrated Camera"
                    cap = open_camera(0)
                    consecutive_errors = 0
                    continue
                time.sleep(1.0)
                auto_detect_requested = True
                camera_switching = True
                continue

            ret, frame = cap.read()
            if ret and frame is not None:
                consecutive_errors = 0
                with frame_lock:
                    latest_raw_frame = frame
                    raw_frame_id += 1
            else:
                consecutive_errors += 1
                # If camera unplugged or frames stop:
                if consecutive_errors > 6:
                    print(f"[Watchdog] Camera feed lost (unplugged or bus reset). Auto-recovering...")
                    if cap is not None:
                        try:
                            cap.release()
                        except Exception:
                            pass
                        cap = None
                    time.sleep(0.25)
                    auto_detect_requested = True
                    camera_switching = True
                    consecutive_errors = 0
                time.sleep(0.01)

        except Exception as e:
            print(f"[Camera Loop Exception] Safely recovered: {e}")
            time.sleep(0.4)
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
                cap = None
            auto_detect_requested = True
            camera_switching = True
            cap = open_camera(state["camera_idx"])

# ---------------------------------------------------------------------------
# 7. HIGH-SPEED MULTI-OBJECT & PERSON TRACKING ENGINE
# ---------------------------------------------------------------------------
# Common everyday objects of interest from COCO 80 classes
TRACKABLE_OBJECT_CLASSES = {
    24: "BACKPACK", 26: "HANDBAG", 39: "BOTTLE", 41: "CUP", 42: "FORK", 43: "KNIFE",
    44: "SPOON", 45: "BOWL", 63: "LAPTOP", 64: "MOUSE", 65: "REMOTE", 66: "KEYBOARD",
    67: "PHONE", 73: "BOOK", 74: "CLOCK", 76: "SCISSORS", 77: "TEDDY BEAR", 79: "TOOTHBRUSH"
}

class SimplePersonTracker:
    """Pure-Python IoU + centroid multi-person tracker (immune to _lapjv DLL blocks)."""

    def __init__(self, max_lost: int = 18):
        self.next_id = 1
        self.tracks = {}  # tid -> {"box": (x1,y1,x2,y2), "cx": int, "cy": int, "lost": int}
        self.max_lost = max_lost

    @staticmethod
    def _iou(a, b) -> float:
        ax1, ay1, ax2, ay2 = a
        bx1, by1, bx2, by2 = b
        ix1, iy1 = max(ax1, bx1), max(ay1, by1)
        ix2, iy2 = min(ax2, bx2), min(ay2, by2)
        iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
        inter = iw * ih
        if inter <= 0:
            return 0.0
        area_a = max(1, (ax2 - ax1) * (ay2 - ay1))
        area_b = max(1, (bx2 - bx1) * (by2 - by1))
        return inter / float(area_a + area_b - inter)

    def update(self, detections):
        """Matches list of (box, conf) tuples and returns assigned IDs in order."""
        assigned_ids = [None] * len(detections)
        used_tids = set()

        for idx, (box, _) in enumerate(detections):
            cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
            best_tid, best_score = None, 0.0
            for tid, tr in self.tracks.items():
                if tid in used_tids:
                    continue
                iou = self._iou(box, tr["box"])
                dist = math.hypot(cx - tr["cx"], cy - tr["cy"])
                score = iou + (0.25 if dist < 110.0 else 0.0)
                if score > best_score and (iou >= 0.18 or dist < 110.0):
                    best_score, best_tid = score, tid
            if best_tid is not None:
                used_tids.add(best_tid)
                assigned_ids[idx] = best_tid
                self.tracks[best_tid] = {"box": box, "cx": cx, "cy": cy, "lost": 0}

        for idx, (box, _) in enumerate(detections):
            if assigned_ids[idx] is None:
                cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
                tid = self.next_id
                self.next_id += 1
                assigned_ids[idx] = tid
                self.tracks[tid] = {"box": box, "cx": cx, "cy": cy, "lost": 0}

        for tid in list(self.tracks.keys()):
            if tid not in used_tids and tid not in assigned_ids:
                self.tracks[tid]["lost"] += 1
                if self.tracks[tid]["lost"] > self.max_lost:
                    del self.tracks[tid]

        return assigned_ids


def ai_tracking_loop():
    global latest_jpeg_bytes
    print("[AI Engine] Loading YOLOv11 Multi-Object & Person Tracker...")
    # Optimize CPU multi-threading for 8-core / 16-thread architecture
    torch.set_num_threads(6)
    # Offline YOLOv11 nano model loading (strictly offline, zero internet required)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    model_path = os.path.join(base_dir, "yolo11n.pt")
    model = YOLO(model_path)
    person_tracker = SimplePersonTracker()

    # Offline Finger-Count Gesture Detector (OpenCV MediaPipe Palm + 21-Landmark ONNX)
    try:
        from hand_gesture.finger_counter import FingerGestureDetector
        gesture_detector = FingerGestureDetector(palm_score=0.36, pose_conf=0.36)
        print(f"[AI Engine] Finger Gesture Detector: READY (Offline ONNX, OpenCV {cv2.__version__})")
    except Exception as e:
        gesture_detector = None
        print(f"[AI Engine] Finger Gesture Detector DISABLED: {e}")

    entry_times = {}
    last_positions = {}
    idle_timers = {}
    status_tracker = {}
    last_seen_times = {}
    object_entry_times = {}

    last_serial_time = 0.0
    last_snapshot_time = 0.0

    # Debounced Lighting and Search State Variables
    last_light_eval_time = 0.0
    presence_confirm_count = 0

    # Finger Gesture -> Pin 5+6 LED Pattern State Machine
    gesture_led_active = False
    active_gesture_fingers = None
    gesture_led_off_time = 0.0
    gesture_cooldown_until = 0.0
    last_hand_seen_time = 0.0
    candidate_fingers = None
    candidate_streak = 0
    detected_fingers = None
    detected_label = "NONE"
    
    # Real Camera Tracker Control Engine (Deadband Auto-Centering + Hold)
    is_actively_recentering = False
    last_exit_direction = 1 # 1 = right, -1 = left
    tracker_state = "SEARCHING"
    
    # Complete Rotation Search Sweep (sweeps 10 deg to 170 deg and back smoothly)
    search_pan_angle = 90.0
    search_pan_dir = 1.0
    last_search_tick = 0.0
    last_target_seen_time = time.time()

    # Ultra-smooth low-pass filtered coordinates and float pan
    filtered_target_cx = 320.0
    filtered_target_cy = 240.0
    smooth_pan_float = float(state.get("current_pan", 90))

    last_processed_id = -1
    frame_counter = 0
    prev_time = time.time()

    while True:
        with frame_lock:
            if raw_frame_id == last_processed_id or latest_raw_frame is None:
                frame = None
            else:
                frame = latest_raw_frame.copy()
                last_processed_id = raw_frame_id

        if frame is None:
            time.sleep(0.005)
            continue

        try:
            frame_counter += 1
            h, w, _ = frame.shape
            now = time.time()
            dt = max(now - prev_time, 1e-4)
            prev_time = now
            state["fps"] = int(0.85 * state["fps"] + 0.15 * (1.0 / dt))
            live_clock_str = datetime.datetime.now().strftime("%H:%M:%S")

            # 1. Run YOLOv11 Person Detection + Pure-Python Tracker (Zero blocked DLLs)
            people = []
            detected_objects = []
            try:
                results = model.predict(
                    frame,
                    classes=[0],
                    imgsz=384,
                    conf=0.20,
                    device=INFER_DEVICE,
                    verbose=False,
                )

                if len(results) > 0 and results[0].boxes is not None and len(results[0].boxes) > 0:
                    boxes = results[0].boxes.xyxy.cpu().numpy()
                    confs = results[0].boxes.conf.cpu().numpy()
                    clss  = results[0].boxes.cls.int().cpu().numpy()
                    det_list = []
                    for box, cnf, cls_id in zip(boxes, confs, clss):
                        if cls_id == 0:
                            x1, y1, x2, y2 = map(int, box)
                            det_list.append(((x1, y1, x2, y2), float(cnf)))

                    tids = person_tracker.update(det_list)
                    for (box, cnf), tid in zip(det_list, tids):
                        x1, y1, x2, y2 = box
                        box_w = max(1, x2 - x1)
                        box_h = max(1, y2 - y1)
                        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
                        norm_area = (box_w * box_h) / float(w * h)
                        face_cx = cx
                        face_cy = int(y1 + box_h * 0.18)
                        people.append({
                            "tid": tid,
                            "box": (x1, y1, x2, y2),
                            "cx": cx,
                            "cy": cy,
                            "face_cx": face_cx,
                            "face_cy": face_cy,
                            "norm_area": norm_area,
                            "conf": cnf
                        })
            except Exception as pe:
                print(f"[Person Detector Warning] {pe}")

            # 2. Offline Finger Gesture <-> Touch Sensor Arbitration ("one at a time")
            # Touch interrupts & takes priority while tapping; Camera sends CAM_NUM:<1..5>
            # when Touch is idle. Arduino enforces Odd = LED1 Pin5 ONLY, Even = Pin5 + Pin6.
            if gesture_detector is not None:
                try:
                    person_rois = [p["box"] for p in people]
                    detected_fingers, detected_label = gesture_detector.detect(frame, rois=person_rois)
                except Exception as ge:
                    detected_fingers, detected_label = None, "NONE"
                    print(f"[Gesture Detector Warning] {ge}")
                if detected_fingers in FingerGestureDetector.GESTURE_MAP:
                    if detected_fingers == candidate_fingers:
                        candidate_streak = min(10, candidate_streak + 1)
                    else:
                        candidate_fingers = detected_fingers
                        candidate_streak = 1
                else:
                    candidate_streak = max(0, candidate_streak - 1)
                    if candidate_streak == 0:
                        candidate_fingers = None

            state["hand_detected"] = detected_fingers is not None
            state["finger_count"] = int(detected_fingers or 0)
            state["gesture_name"] = detected_label
            if detected_fingers is not None:
                last_hand_seen_time = now

            # Touch status housekeeping + failsafe expiry so dropped serial packets never deadlock gestures
            with data_lock:
                touch_busy_flag = bool(state.get("touch_busy"))
                if touch_busy_flag and (now - state.get("touch_busy_since", now) > 12.0):
                    state["touch_busy"] = False
                    state["touch_taps"] = 0
                    state["input_source"] = "NONE"
                    state["gesture_pattern"] = "Ready (Touch D2 or 1-5 Fingers)"
                    touch_busy_flag = False

                cur_src = state.get("input_source", "NONE")
                if cur_src == "TOUCH" and not touch_busy_flag:
                    t_until = state.get("touch_lock_until", 0.0)
                    if t_until > 0.0 and now < t_until:
                        state["gesture_led_remaining"] = round(max(0.0, t_until - now), 1)
                    elif t_until > 0.0 and now >= (t_until + 1.0):
                        # Failsafe cleanup if ACK:LED_DONE was missed
                        state["input_source"] = "NONE"
                        state["active_number"] = 0
                        state["active_parity"] = "NONE"
                        state["gesture_led_on"] = False
                        state["gesture_led_remaining"] = 0.0
                        state["touch_lock_until"] = 0.0
                        state["gesture_pattern"] = "Ready (Touch D2 or 1-5 Fingers)"
                        cur_src = "NONE"

            # Sync external Camera test triggers (/api/control test_cam_num) with local tracker timer
            if not gesture_led_active and cur_src == "CAMERA":
                ext_until = state.get("camera_lock_until", 0.0)
                if ext_until > now:
                    gesture_led_active = True
                    gesture_led_off_time = ext_until
                    active_gesture_fingers = state.get("active_number")

            # Yield immediately if Touch Sensor owns or interrupted the LEDs
            if touch_busy_flag or cur_src == "TOUCH":
                if gesture_led_active:
                    gesture_led_active = False
                    active_gesture_fingers = None
                    gesture_cooldown_until = now + 0.5
            else:
                if gesture_led_active and (now >= gesture_led_off_time or cur_src != "CAMERA"):
                    gesture_led_active = False
                    active_gesture_fingers = None
                    gesture_cooldown_until = now + 0.5
                    candidate_fingers = None
                    candidate_streak = 0
                    with data_lock:
                        if state.get("input_source") != "TOUCH":
                            state["gesture_led_on"] = False
                            state["gesture_led_remaining"] = 0.0
                            if cur_src == "CAMERA":
                                state["input_source"] = "NONE"
                                state["active_number"] = 0
                                state["active_parity"] = "NONE"
                            state["gesture_pattern"] = "Ready (Touch D2 or 1-5 Fingers)"

            should_trigger = (
                (not touch_busy_flag)
                and (cur_src != "TOUCH")
                and candidate_fingers in FingerGestureDetector.GESTURE_MAP
                and (
                    (not gesture_led_active and now >= gesture_cooldown_until and candidate_streak >= 2)
                    or (gesture_led_active and candidate_fingers != active_gesture_fingers and candidate_streak >= 3)
                )
            )

            if should_trigger:
                _, arduino_cmd, dur_s, desc = FingerGestureDetector.GESTURE_MAP[candidate_fingers]
                gesture_led_active = True
                active_gesture_fingers = candidate_fingers
                gesture_led_off_time = now + dur_s
                with data_lock:
                    state["input_source"] = "CAMERA"
                    state["active_number"] = int(candidate_fingers)
                    state["active_parity"] = "EVEN" if (candidate_fingers % 2 == 0) else "ODD"
                    state["gesture_led_on"] = True
                    state["gesture_led_remaining"] = dur_s
                    state["camera_lock_until"] = gesture_led_off_time
                    state["gesture_pattern"] = desc
                send_arduino(arduino_cmd)
            elif gesture_led_active:
                with data_lock:
                    if state.get("input_source") == "CAMERA":
                        state["gesture_led_on"] = True
                        state["gesture_led_remaining"] = round(max(0.0, gesture_led_off_time - now), 1)
            elif cur_src != "TOUCH":
                with data_lock:
                    state["gesture_led_on"] = False
                    state["gesture_led_remaining"] = 0.0

            detected_objects = []

            # 3. People Dwell Time & Activity Tracking
            active_ids = set()
            current_people_data = []
            prod_counts = {"working": 0, "phone": 0, "idle": 0}

            for p in people:
                tid = p["tid"]
                active_ids.add(tid)
                last_seen_times[tid] = now
                cx, cy = p["cx"], p["cy"]
                x1, y1, x2, y2 = p["box"]

                if tid not in entry_times:
                    entry_times[tid] = now
                    last_positions[tid] = (cx, cy)
                    idle_timers[tid] = 0.0
                    status_tracker[tid] = {"working": 0, "phone": 0, "idle": 0}
                    state["total_visitors_today"] += 1
                    attendance_history[tid] = {
                        "id": tid,
                        "first_seen": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "last_seen": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "total_dwell_sec": 0,
                        "peak_status": "WORKING"
                    }

                dwell_sec = int(now - entry_times[tid])
                dwell_str = f"{dwell_sec // 60:02d}m {dwell_sec % 60:02d}s"
                attendance_history[tid]["last_seen"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                attendance_history[tid]["total_dwell_sec"] = dwell_sec

                px, py = last_positions.get(tid, (cx, cy))
                movement = math.hypot(cx - px, cy - py)
                last_positions[tid] = (cx, cy)
                idle_timers[tid] = (idle_timers.get(tid, 0.0) + dt) if movement < 8.0 else 0.0

                if idle_timers[tid] > 15.0:
                    status = "IDLE"
                    color = (0, 0, 255)
                    prod_counts["idle"] += 1
                else:
                    status = "WORKING"
                    color = (0, 255, 128)
                    prod_counts["working"] += 1

                current_people_data.append({
                    "id": tid,
                    "cx": cx,
                    "cy": cy,
                    "dwell": dwell_str,
                    "first_seen": attendance_history[tid]["first_seen"],
                    "status": status,
                    "movement": round(movement, 1)
                })

                # NO BOXES ON VIDEO - Only show how much time above person's head!
                cv2.putText(frame, dwell_str, (cx - 24, max(26, y1 - 10)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.54, (0, 240, 255), 2)

            # Clean up departed persons (grace period 5s)
            for old_id in list(entry_times.keys()):
                if old_id not in active_ids and (now - last_seen_times.get(old_id, now) > 5.0):
                    entry_times.pop(old_id, None)
                    last_positions.pop(old_id, None)
                    idle_timers.pop(old_id, None)
                    status_tracker.pop(old_id, None)
                    last_seen_times.pop(old_id, None)

            # Update State Data
            state["people_count"] = len(people)
            state["objects_count"] = 0
            state["people_list"] = current_people_data
            state["tracked_objects"] = []
            state["productivity_summary"] = prod_counts

            # Debounced Pin 13 LED & Relay Control (Person Presence)
            if state["led_mode"] == "AUTO":
                has_presence = (len(people) > 0)
                if has_presence:
                    presence_confirm_count = min(10, presence_confirm_count + 1)
                else:
                    presence_confirm_count = max(0, presence_confirm_count - 1)

                should_light = presence_confirm_count >= 2
                if (should_light != state["led_on"]) and (now - last_light_eval_time >= 0.8):
                    last_light_eval_time = now
                    state["led_on"] = should_light
                    send_arduino("LIGHT_ON" if should_light else "LIGHT_OFF")

            # -------------------------------------------------------------------
            # 4. SMART PERSON TARGET SELECTION (FACE / HEAD CENTERING)
            # -------------------------------------------------------------------
            target_cx = None
            target_cy = None
            target_lbl = "No Target"
            has_valid_target = False

            if len(people) > 0:
                # If multiple people, track the person nearest / clearest (highest area)
                # Tracking their face/head area ensures accurate, natural framing
                chosen_p = max(people, key=lambda p: p["norm_area"])
                target_cx = chosen_p["face_cx"]
                target_cy = chosen_p["face_cy"]
                target_lbl = f"Person #{chosen_p['tid']} (Face)"
                has_valid_target = True
            else:
                has_valid_target = False
                target_lbl = "Searching Room for Person..."

            # Build Real-Time Upper Table Items for Dashboard (Exclusively People)
            upper_items = []
            for p in current_people_data:
                is_act = (has_valid_target and str(p["id"]) in target_lbl)
                upper_items.append({
                    "subject": f"Person #{p['id']}",
                    "type": "PERSON",
                    "dwell": p["dwell"],
                    "first_seen": p.get("first_seen", live_clock_str),
                    "status": p["status"],
                    "pan": f"{state['current_pan']}°",
                    "tracker_state": ("ACTIVE (CENTERED)" if tracker_state == "LOCKED_STILL" else "ACTIVE (RECENTERING)") if is_act else "IN VIEW",
                    "is_active": is_act
                })
            state["upper_table_items"] = upper_items

            # -------------------------------------------------------------------
            # 5. REAL CAMERA TRACKER: DEADBAND AUTO-CENTERING & COMPLETE SEARCH
            # -------------------------------------------------------------------
            mode = state["servo_mode"]
            target_angle = state["current_pan"]

            # NO GUIDES ON VIDEO - Pure clean webcam stream

            if mode == "AUTO":
                if has_valid_target:
                    last_target_seen_time = now
                    state["is_searching"] = False

                    # Update exit direction memory (for out-of-frame tracking)
                    if target_cx > (w / 2.0) + 20:
                        last_exit_direction = 1
                    elif target_cx < (w / 2.0) - 20:
                        last_exit_direction = -1

                    # Low-pass filter target coordinates to suppress noise
                    filtered_target_cx = 0.22 * float(target_cx) + 0.78 * filtered_target_cx
                    filtered_target_cy = 0.22 * float(target_cy) + 0.78 * filtered_target_cy

                    err = float(filtered_target_cx - (w / 2.0))
                    abs_err = abs(err)

                    # Hysteresis Deadband Logic:
                    # If target is inside the comfortable center zone [260, 380], MOTOR STAYS COMPLETELY STILL!
                    if not is_actively_recentering:
                        if abs_err <= 60.0:
                            # In Deadband: DO NOT MOVE! ("make that person at center and dont move")
                            step = 0.0
                            tracker_state = "LOCKED_STILL"
                        else:
                            # Target moved outside deadband -> wake up and begin gentle re-centering
                            is_actively_recentering = True
                            tracker_state = "RECENTERING"

                    if is_actively_recentering:
                        if abs_err <= 18.0:
                            # Target is now successfully brought back to center -> STOP AND HOLD!
                            is_actively_recentering = False
                            tracker_state = "LOCKED_STILL"
                            step = 0.0
                        else:
                            # Smooth, gentle re-centering glide (slow and graceful, not fast)
                            norm = min(1.0, (abs_err - 18.0) / 100.0)
                            speed = 0.35 + norm * 0.65 # 0.35 deg to 1.0 deg per update (slow & steady)
                            step = (1.0 if err > 0 else -1.0) * speed
                            if state["invert_servo"]:
                                step = -step
                            smooth_pan_float = max(10.0, min(170.0, smooth_pan_float + step))
                            target_angle = int(round(smooth_pan_float))
                            tracker_state = "RECENTERING"

                    # Sync search pan angle to current position
                    search_pan_angle = smooth_pan_float

                    # Target tracked quietly - NO BOXES ON VIDEO

                else:
                    # TARGET OUT OF VIEW / NOTHING IN FRAME
                    if (now - last_hand_seen_time) < 2.5:
                        # Hold servo steady when a hand gesture is being shown so camera never swings away!
                        tracker_state = "LOCKED_STILL"
                        state["is_searching"] = False
                        target_lbl = f"Hand Gesture Mode ({state['finger_count']}F)"
                    else:
                        time_since_target = now - last_target_seen_time

                        if time_since_target < 1.0:
                            # OUT-OF-FRAME EDGE TRACKING:
                            # The person just walked out of frame! Smoothly turn in the direction they left!
                            tracker_state = "EDGE_TRACK"
                            chase_dir = last_exit_direction
                            if state["invert_servo"]:
                                chase_dir = -chase_dir

                            if now - last_search_tick >= 0.045:
                                last_search_tick = now
                                smooth_pan_float = max(10.0, min(170.0, smooth_pan_float + chase_dir * 1.0))
                                target_angle = int(round(smooth_pan_float))

                            target_lbl = f"Tracking Out-of-Frame ({'RIGHT' if last_exit_direction > 0 else 'LEFT'})..."
                            

                        else:
                            # COMPLETE ROOM ROTATION SEARCH:
                            # Nothing in frame -> smoothly rotate across room (15 deg <---> 165 deg) to find a person
                            tracker_state = "SEARCHING"
                            state["is_searching"] = True
                            if now - last_search_tick >= 0.040:
                                last_search_tick = now
                                search_pan_angle += search_pan_dir * 0.8 # Smooth, calm 0.8 deg steps (zero motion blur)
                                if search_pan_angle >= 165.0:
                                    search_pan_dir = -1.0
                                elif search_pan_angle <= 15.0:
                                    search_pan_dir = 1.0

                                smooth_pan_float = search_pan_angle
                                target_angle = int(round(smooth_pan_float))

                            target_lbl = f"Searching Room for Person ({int(search_pan_angle)}°)..."
                        

            elif mode == "ROOM_LOCK":
                smooth_pan_float = 90.0
                target_angle = 90
                state["is_searching"] = False
                target_lbl = "Whole-Room Lock (90deg)"
                tracker_state = "LOCKED_STILL"
            elif mode == "MANUAL":
                smooth_pan_float = float(state["manual_angle"])
                target_angle = state["manual_angle"]
                state["is_searching"] = False
                target_lbl = f"Manual ({state['manual_angle']}deg)"
                tracker_state = "LOCKED_STILL"

            state["active_target_label"] = target_lbl
            state["target_pan"] = target_angle
            state["tracker_state"] = tracker_state

            # Throttled Serial Write (smooth 35ms micro-stepping, delta >= 1 degree)
            # When LOCKED_STILL, step is 0, target_angle == current_pan, so ZERO commands are sent!
            if (abs(target_angle - state["current_pan"]) >= 1) and (now - last_serial_time >= 0.035):
                last_serial_time = now
                state["current_pan"] = target_angle
                send_arduino(f"PAN:{target_angle}")

            # Clean Video Feed: ONLY show live time clock on top-left of video (NO BOXES)
            cv2.putText(frame, f"TIME: {live_clock_str}", (16, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (255, 255, 255), 2)

            # JPEG Compression
            ok, buffer = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
            if ok:
                with output_lock:
                    latest_jpeg_bytes = buffer.tobytes()
                new_frame_event.set()

        except Exception as e:
            print(f"[Tracking Loop Error] {e}")
            time.sleep(0.01)

def generate_mjpeg():
    while True:
        new_frame_event.wait(timeout=0.06)
        new_frame_event.clear()
        with output_lock:
            jpg = latest_jpeg_bytes
        if jpg is None:
            continue
        yield (b"--frame\r\n"
               b"Content-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n")

# ---------------------------------------------------------------------------
# 8. FLASK WEB SERVER & CYBER-HUB HUD UI
# ---------------------------------------------------------------------------
app = Flask(__name__)

HTML_DASHBOARD = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>CYBER-HUB // AI Person Tracker &amp; Counter</title>
  <style>
    :root {
      --bg: #090c10;
      --card-bg: #121720;
      --card-border: #1f2838;
      --cyan: #00f0ff;
      --magenta: #ff0055;
      --green: #10b981;
      --amber: #f59e0b;
      --red: #ef4444;
      --text: #f0f6fc;
      --text-muted: #8b949e;
      --font-mono: 'Consolas', 'Courier New', monospace;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; }
    body { background: var(--bg); color: var(--text); padding: 14px; min-height: 100vh; }
    
    /* Top Navigation HUD */
    .nav-hud {
      display: flex; justify-content: space-between; align-items: center;
      background: linear-gradient(90deg, #121824 0%, #0d121c 100%);
      border: 1px solid var(--card-border);
      border-radius: 12px; padding: 12px 18px; margin-bottom: 14px;
      box-shadow: 0 4px 20px rgba(0, 0, 0, 0.4);
      flex-wrap: wrap; gap: 10px;
    }
    .brand { display: flex; align-items: center; gap: 12px; }
    .brand-icon {
      width: 36px; height: 36px; border-radius: 8px;
      background: linear-gradient(135deg, var(--cyan), var(--magenta));
      display: flex; align-items: center; justify-content: center;
      font-weight: 900; font-size: 1.2rem; color: #fff;
      box-shadow: 0 0 12px rgba(0, 240, 255, 0.4);
    }
    .brand-title { font-size: 1.15rem; font-weight: 800; letter-spacing: 0.05em; color: #fff; }
    .brand-title span { color: var(--cyan); }
    .nav-badges { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    .badge {
      font-size: 0.76rem; font-weight: 700; padding: 4px 10px; border-radius: 6px;
      background: #171e2c; border: 1px solid #283347; display: flex; align-items: center; gap: 6px;
      text-transform: uppercase; letter-spacing: 0.04em;
    }
    .badge.ok { border-color: var(--green); color: #34d399; }
    .badge.err { border-color: var(--red); color: #f87171; }
    .badge.cyan { border-color: var(--cyan); color: var(--cyan); }
    .badge.amber { border-color: var(--amber); color: #fbbf24; }
    .dot { width: 8px; height: 8px; border-radius: 50%; background: currentColor; display: inline-block; animation: pulse 1.6s infinite; }
    @keyframes pulse { 0% { opacity: 0.4; transform: scale(0.9); } 50% { opacity: 1; transform: scale(1.15); } 100% { opacity: 0.4; transform: scale(0.9); } }

    /* Top Stats Grid */
    .top-stats {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 12px; margin-bottom: 14px;
    }
    .stat-card {
      background: var(--card-bg); border: 1px solid var(--card-border);
      border-radius: 10px; padding: 12px 14px; position: relative; overflow: hidden;
      transition: border-color 0.2s;
    }
    .stat-card:hover { border-color: var(--cyan); }
    .stat-card::before {
      content: ''; position: absolute; top: 0; left: 0; width: 4px; height: 100%;
      background: var(--cyan);
    }
    .stat-card.green::before { background: var(--green); }
    .stat-card.amber::before { background: var(--amber); }
    .stat-lbl { font-size: 0.72rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 4px; }
    .stat-num { font-size: 1.6rem; font-weight: 800; color: #fff; font-family: var(--font-mono); }
    .stat-sub { font-size: 0.74rem; color: var(--text-muted); margin-top: 4px; }

    /* Main Layout Grid */
    .main-grid {
      display: grid; grid-template-columns: 1.45fr 1fr; gap: 14px;
    }
    @media (max-width: 960px) {
      .main-grid { grid-template-columns: 1fr; }
    }

    /* Cards */
    .panel {
      background: var(--card-bg); border: 1px solid var(--card-border);
      border-radius: 12px; padding: 16px; margin-bottom: 14px;
      box-shadow: 0 4px 16px rgba(0,0,0,0.25);
    }
    .panel-hdr {
      display: flex; justify-content: space-between; align-items: center;
      margin-bottom: 14px; padding-bottom: 8px; border-bottom: 1px solid #1a2230;
    }
    .panel-title {
      font-size: 0.88rem; font-weight: 800; text-transform: uppercase;
      letter-spacing: 0.06em; color: #e2e8f0; display: flex; align-items: center; gap: 8px;
    }
    .panel-title span { color: var(--cyan); }

    /* Video Feed Container & Big Screen Mode */
    .video-frame {
      position: relative; width: 100%; border-radius: 8px; overflow: hidden;
      background: #000; border: 1px solid #232c3d; box-shadow: 0 0 20px rgba(0, 240, 255, 0.15);
      transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
    }
    .video-frame img { width: 100%; display: block; }
    
    .video-frame.fullscreen {
      position: fixed; top: 0; left: 0; width: 100vw; height: 100vh;
      z-index: 99999; border-radius: 0; border: none;
      display: flex; align-items: center; justify-content: center; background: #000;
    }
    .video-frame.fullscreen img {
      width: 100vw; height: 100vh; object-fit: contain;
    }
    .video-overlay-ctrls {
      position: absolute; bottom: 12px; right: 12px; display: flex; gap: 8px; z-index: 10;
    }
    .overlay-btn {
      background: rgba(18, 24, 36, 0.88); backdrop-filter: blur(6px);
      border: 1px solid rgba(0, 240, 255, 0.3); color: #fff;
      padding: 6px 12px; border-radius: 6px; font-size: 0.78rem; font-weight: 700;
      cursor: pointer; transition: 0.15s;
    }
    .overlay-btn:hover { background: var(--cyan); color: #000; border-color: var(--cyan); }
    .overlay-btn.active { background: var(--magenta); border-color: var(--magenta); color: #fff; }

    /* Buttons */
    .btn-group { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }
    button {
      background: #1b2332; color: #cbd5e1; border: 1px solid #2d3a4f;
      padding: 8px 12px; border-radius: 6px; font-size: 0.82rem; font-weight: 700;
      cursor: pointer; transition: all 0.15s ease; display: inline-flex; align-items: center; gap: 6px;
    }
    button:hover { background: #263247; border-color: var(--cyan); color: #fff; }
    button.active {
      background: linear-gradient(135deg, #0284c7 0%, #0369a1 100%);
      border-color: var(--cyan); color: #fff; box-shadow: 0 0 10px rgba(0, 240, 255, 0.3);
    }
    select, input[type=text], input[type=number] {
      background: #161d2a; color: #fff; border: 1px solid #2d3a4f;
      padding: 7px 10px; border-radius: 6px; font-size: 0.82rem; font-weight: 600;
    }
    select:focus, input:focus { outline: none; border-color: var(--cyan); }

    /* Servo Radar Dial */
    .radar-box {
      display: flex; align-items: center; justify-content: space-around;
      background: #0d121c; border: 1px solid #1a2230; border-radius: 10px;
      padding: 12px; margin-top: 10px; gap: 14px; flex-wrap: wrap;
    }
    .radar-svg-wrap { width: 140px; height: 90px; position: relative; }
    .radar-angle-text {
      font-size: 1.5rem; font-weight: 800; font-family: var(--font-mono);
      color: var(--cyan); text-align: center;
    }

    input[type=range] {
      width: 100%; height: 6px; background: #222b3b; border-radius: 4px;
      outline: none; accent-color: var(--cyan); cursor: pointer; margin: 10px 0;
    }

    /* Tables */
    table { width: 100%; border-collapse: collapse; font-size: 0.82rem; margin-top: 8px; }
    th { text-align: left; padding: 8px 10px; color: var(--text-muted); border-bottom: 1px solid #232c3d; font-size: 0.72rem; text-transform: uppercase; }
    td { padding: 9px 10px; border-bottom: 1px solid #18202d; }
    tr:hover td { background: #151c27; }
    .pill {
      display: inline-block; padding: 2px 8px; border-radius: 12px;
      font-size: 0.72rem; font-weight: 800; letter-spacing: 0.04em;
    }
    .pill.WORKING { background: rgba(16, 185, 129, 0.15); color: #34d399; border: 1px solid #059669; }
    .pill.PHONE   { background: rgba(245, 158, 11, 0.15); color: #fbbf24; border: 1px solid #d97706; }
    .pill.IDLE    { background: rgba(239, 68, 68, 0.15); color: #f87171; border: 1px solid #dc2626; }

    /* Serial Monitor Terminal */
    .terminal {
      background: #0a0d14; border: 1px solid #1d2533; border-radius: 8px;
      padding: 10px; font-family: var(--font-mono); font-size: 0.75rem;
      height: 140px; overflow-y: auto; color: #a5b4fc;
    }
    .term-line { margin-bottom: 3px; display: flex; gap: 8px; }
    .term-ts { color: #64748b; }
    .term-tx { color: var(--cyan); font-weight: bold; }
    .term-rx { color: var(--green); }
    .term-err { color: var(--red); }
    .term-sys { color: #f59e0b; }
  </style>
</head>
<body>

  <!-- Top Navigation & System Status HUD -->
  <header class="nav-hud">
    <div class="brand">
      <div class="brand-icon">AI</div>
      <div>
        <div class="brand-title">CYBER-HUB <span>//</span> AI PERSON TRACKER &amp; COUNTER</div>
        <div style="font-size:0.72rem; color:var(--text-muted);">SMOOTH PROPORTIONAL SERVO &amp; 360&deg; ROOM SEARCH</div>
      </div>
    </div>
    <div class="nav-badges">
      <div class="badge cyan" id="badgeEngine">ENGINE: LOADING</div>
      <div class="badge" id="badgeArduino"><span class="dot"></span>ARDUINO: CONNECTING</div>
      <div class="badge ok" id="badgeCamera">CAM: USB HD</div>
      <div class="badge" id="badgeGestureLed">PIN 6 LED: OFF</div>
      <div class="badge ok" id="badgeTrackState">TRACKING: AUTO</div>
    </div>
  </header>

  <!-- Telemetry Highlights Grid -->
  <div class="top-stats">
    <div class="stat-card cyan">
      <div class="stat-lbl">Inference Speed</div>
      <div class="stat-num" id="statFps">0 <span style="font-size:0.9rem; color:var(--text-muted)">FPS</span></div>
      <div class="stat-sub" id="statDeviceLabel">Real-Time Person Tracking</div>
    </div>
    <div class="stat-card green">
      <div class="stat-lbl">People in View</div>
      <div class="stat-num" id="statPeople">0</div>
      <div class="stat-sub"><span id="statVisitors">0</span> Total Visitors Today</div>
    </div>
    <div class="stat-card amber">
      <div class="stat-lbl">Active Target / Focus</div>
      <div class="stat-num" id="statTargetLbl" style="font-size:1.05rem; line-height:1.2; margin: 4px 0;">Searching...</div>
      <div class="stat-sub">Face Centering &amp; Deadband Hold</div>
    </div>
    <div class="stat-card">
      <div class="stat-lbl">Servo Physical Pan</div>
      <div class="stat-num" id="statPan">90&deg;</div>
      <div class="stat-sub" id="statServoTarget">Center</div>
    </div>
  </div>

  <!-- UPPER REAL-TIME TELEMETRY MATRIX TABLE -->
  <div class="panel" style="margin-bottom: 14px;">
    <div class="panel-hdr">
      <div class="panel-title">
        <span>&#9638;</span> LIVE PERSON TELEMETRY MATRIX &amp; DWELL MONITOR
      </div>
      <div style="display:flex; gap:8px;">
        <button onclick="exportAttendance()">&#128196; Export CSV</button>
      </div>
    </div>

    <table>
      <thead>
        <tr>
          <th>Subject / Target</th>
          <th>Type</th>
          <th>Dwell Time / Live Duration</th>
          <th>First Detected</th>
          <th>Activity State</th>
          <th>Camera Pan</th>
          <th>Tracker Status</th>
        </tr>
      </thead>
      <tbody id="upperTableBody">
        <tr><td colspan="7" style="color:var(--text-muted); text-align:center;">Scanning room (Rotation Search)... No targets currently in view</td></tr>
      </tbody>
    </table>
  </div>

  <!-- Main Split Dashboard Layout -->
  <div class="main-grid">
    
    <!-- LEFT COLUMN: Live Camera Feed & Cinema Controls -->
    <div>
      <div class="panel">
        <div class="panel-hdr">
          <div class="panel-title"><span>&#9673;</span> Live Computer Vision HUD Stream</div>
          <div class="btn-group" style="margin-top:0;">
            <button id="btnCamUsb" onclick="sendCtrl({force_usb_camera: true})" style="border-color:var(--cyan); color:var(--cyan); font-weight:700;">&#127916; Always USB Camera (Active)</button>
            <button id="btnCam0" onclick="sendCtrl({camera_idx: 0})">&#128187; Laptop Webcam (Index 0)</button>
          </div>
        </div>
        
        <!-- Live Video Frame with Big Screen Cinema Support -->
        <div class="video-frame" id="videoFrameContainer">
          <img id="liveFeedImg" src="/video_feed" alt="Real-Time Video Stream">
          <div class="video-overlay-ctrls">
            <button class="overlay-btn" id="btnBigScreen" onclick="toggleBigScreen()">&#9974; Big Screen / Cinema View</button>
            <button class="overlay-btn" onclick="triggerSnapshot()">&#128247; Snapshot</button>
          </div>
        </div>

        <div style="margin-top: 10px; font-size:0.8rem; color:var(--text-muted); display:flex; justify-content:space-between;">
          <span>Target Mode: <strong id="txtTargetMode" style="color:var(--cyan)">PERSON FACE TRACKING</strong></span>
          <span>Camera Pan: <strong id="txtCurrentPan" style="color:#fff">90&deg;</strong></span>
        </div>
      </div>

      <!-- Lower table moved to Upper Matrix -->
    </div>

    <!-- RIGHT COLUMN: Hardware Controls & Live Serial Monitor -->
    <div>
      
      <!-- Servo Pan Controls & Radar -->
      <div class="panel">
        <div class="panel-hdr">
          <div class="panel-title"><span>&#10530;</span> Servo Tracking &amp; Room Search</div>
          <label style="font-size:0.76rem; color:var(--text-muted); cursor:pointer; display:flex; align-items:center; gap:4px;">
            <input type="checkbox" id="invertCheck" onchange="sendCtrl({invert_servo: this.checked})"> Invert Axis
          </label>
        </div>

        <div style="font-size:0.78rem; color:var(--text-muted); margin-bottom:6px;">Tracking Mode:</div>
        <div class="btn-group">
          <button id="btnPrefPerson" class="active" onclick="sendCtrl({tracking_preference: 'PERSON'})">&#128100; Person &amp; Face Tracking (Active)</button>
          <button id="btnPrefObject" onclick="alert('Object tracking is temporarily off per your instructions.')" style="opacity:0.55;">&#128269; Object Tracker (Off)</button>
        </div>

        <div style="font-size:0.78rem; color:var(--text-muted); margin-top:12px; margin-bottom:6px;">Motor Operation Mode:</div>
        <div class="btn-group">
          <button id="btnModeAuto" onclick="sendCtrl({servo_mode: 'AUTO'})">&#128260; Auto Track &amp; Room Search</button>
          <button id="btnModeRoom" onclick="sendCtrl({servo_mode: 'ROOM_LOCK'})">&#127970; Lock Center (90&deg;)</button>
          <button id="btnModeManual" onclick="sendCtrl({servo_mode: 'MANUAL'})">&#127947; Manual Slider</button>
        </div>

        <!-- Interactive SVG Radar Dial -->
        <div class="radar-box">
          <div class="radar-svg-wrap">
            <svg viewBox="0 0 160 100" width="140" height="90">
              <path d="M 20 85 A 60 60 0 0 1 140 85" fill="none" stroke="#222c3d" stroke-width="8" stroke-linecap="round"/>
              <path id="radarArc" d="M 20 85 A 60 60 0 0 1 80 25" fill="none" stroke="var(--cyan)" stroke-width="8" stroke-linecap="round"/>
              <line id="radarNeedle" x1="80" y1="85" x2="80" y2="30" stroke="#ff0055" stroke-width="3" stroke-linecap="round"/>
              <circle cx="80" cy="85" r="5" fill="#fff"/>
            </svg>
          </div>
          <div>
            <div class="radar-angle-text" id="radarDeg">90&deg;</div>
            <div style="font-size:0.72rem; color:var(--text-muted); text-align:center;">CURRENT PHYSICAL PAN</div>
          </div>
        </div>

        <!-- Manual Slider & Presets -->
        <div style="margin-top:12px;">
          <div style="display:flex; justify-content:space-between; font-size:0.78rem;">
            <span>Manual Angle Slider:</span>
            <strong id="sliderDeg" style="color:var(--cyan)">90&deg;</strong>
          </div>
          <input type="range" id="angleSlider" min="10" max="170" value="90" oninput="onSliderMove(this.value)">
          <div class="btn-group">
            <button onclick="setAnglePreset(25)">Left (25&deg;)</button>
            <button onclick="setAnglePreset(90)">Center (90&deg;)</button>
            <button onclick="setAnglePreset(155)">Right (155&deg;)</button>
          </div>
        </div>
      </div>

      <!-- Serial & Room Lighting Hub -->
      <div class="panel">
        <div class="panel-hdr">
          <div class="panel-title"><span>&#128268;</span> Hardware Serial &amp; Lighting Hub</div>
        </div>

        <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:12px;">
          <input type="text" id="comPortInput" value="{{ com_port }}" style="width:90px;" placeholder="COM4">
          <button onclick="reconnectSerial()">Connect</button>
        </div>

        <div style="font-size:0.78rem; color:var(--text-muted); margin-bottom:6px;">Pin 13 LED &amp; Pin 8 Relay Mode:</div>
        <div class="btn-group">
          <button id="btnLedAuto" onclick="sendCtrl({led_mode: 'AUTO'})">Auto (Occupancy)</button>
          <button id="btnLedOn" onclick="sendCtrl({led_mode: 'ON'})">Force ON</button>
          <button id="btnLedOff" onclick="sendCtrl({led_mode: 'OFF'})">Force OFF</button>
        </div>
      </div>

      <!-- Touch D2 & Camera Finger Gesture Odd/Even LED Panel -->
      <div class="panel">
        <div class="panel-hdr">
          <div class="panel-title"><span>&#128161;</span> Odd/Even LEDs (D5 / D6), Touch (D2) &amp; Gestures</div>
          <span class="badge" id="ledParityBadge">IDLE</span>
        </div>
        <div style="display:flex; gap:10px; align-items:center; margin-bottom:10px; flex-wrap:wrap;">
          <span class="badge" id="led1PinBadge">D5 LED 1 (All #): OFF</span>
          <span class="badge" id="led2PinBadge">D6 LED 2 (Even Only): OFF</span>
          <span style="font-size:0.76rem; color:var(--text-muted);" id="ledPatternDetail">Ready (Touch D2 standalone or show 1-5 fingers)</span>
        </div>
        <div style="font-size:0.75rem; color:var(--text-muted); margin-bottom:5px;">Test Touch Patterns (1..6 Taps, max 6s &mdash; Touch D2 also works offline without laptop):</div>
        <div class="btn-group" style="margin-bottom:8px;">
          <button onclick="sendCtrl({test_touch_num: 1})">T1 (Odd)</button>
          <button onclick="sendCtrl({test_touch_num: 2})">T2 (Even)</button>
          <button onclick="sendCtrl({test_touch_num: 3})">T3 Blink</button>
          <button onclick="sendCtrl({test_touch_num: 4})">T4 Heart</button>
          <button onclick="sendCtrl({test_touch_num: 5})">T5 Strobe</button>
          <button onclick="sendCtrl({test_touch_num: 6})">T6 Fade</button>
        </div>
        <div style="font-size:0.75rem; color:var(--text-muted); margin-bottom:5px;">Test Camera Finger Gestures (1..5 Fingers):</div>
        <div class="btn-group">
          <button onclick="sendCtrl({test_cam_num: 1})">1F Fade (D5)</button>
          <button onclick="sendCtrl({test_cam_num: 2})">2F Blink (5+6)</button>
          <button onclick="sendCtrl({test_cam_num: 3})">3F On 1s (D5)</button>
          <button onclick="sendCtrl({test_cam_num: 4})">4F Pulse (5+6)</button>
          <button onclick="sendCtrl({test_cam_num: 5})">5F Palm (D5)</button>
          <button onclick="sendCtrl({led_pattern_off: true})" style="border-color:var(--red); color:#f87171;">LEDs OFF</button>
        </div>
      </div>

      <!-- Serial Terminal Console -->
      <div class="panel">
        <div class="panel-hdr">
          <div class="panel-title"><span>&#9002;</span> Live USB Serial Terminal (COM4)</div>
          <button onclick="clearTerminal()" style="padding:2px 8px; font-size:0.72rem;">Clear</button>
        </div>
        <div class="terminal" id="termConsole"></div>
      </div>

    </div>
  </div>

  <script>
    let lastSliderSend = 0;
    let isBigScreen = false;

    function toggleBigScreen() {
      isBigScreen = !isBigScreen;
      const cont = document.getElementById('videoFrameContainer');
      const btn = document.getElementById('btnBigScreen');
      if (isBigScreen) {
        cont.classList.add('fullscreen');
        btn.innerText = 'â›µ Exit Big Screen (Esc)';
        btn.classList.add('active');
        if (cont.requestFullscreen) {
          cont.requestFullscreen().catch(()=>{});
        }
      } else {
        cont.classList.remove('fullscreen');
        btn.innerText = 'â›µ Big Screen / Cinema View';
        btn.classList.remove('active');
        if (document.fullscreenElement && document.exitFullscreen) {
          document.exitFullscreen().catch(()=>{});
        }
      }
    }

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && isBigScreen) {
        toggleBigScreen();
      }
    });

    function sendCtrl(payload) {
      fetch('/api/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    }

    function onSliderMove(val) {
      document.getElementById('sliderDeg').innerText = val + 'Â°';
      updateRadarNeedle(val);
      const now = Date.now();
      if (now - lastSliderSend > 45) {
        lastSliderSend = now;
        sendCtrl({ servo_mode: 'MANUAL', manual_angle: parseInt(val) });
      }
    }

    function setAnglePreset(deg) {
      document.getElementById('angleSlider').value = deg;
      document.getElementById('sliderDeg').innerText = deg + 'Â°';
      updateRadarNeedle(deg);
      sendCtrl({ servo_mode: 'MANUAL', manual_angle: deg });
    }

    function updateRadarNeedle(deg) {
      const rad = (180 - deg) * (Math.PI / 180);
      const r = 50;
      const cx = 80, cy = 85;
      const x2 = cx + r * Math.cos(rad);
      const y2 = cy - r * Math.sin(rad);
      document.getElementById('radarNeedle').setAttribute('x2', x2);
      document.getElementById('radarNeedle').setAttribute('y2', y2);
      document.getElementById('radarDeg').innerText = deg + 'Â°';
    }

    function reconnectSerial() {
      const port = document.getElementById('comPortInput').value.trim();
      sendCtrl({ reconnect: { port, baud: 9600 } });
    }

    function triggerSnapshot() {
      fetch('/api/snapshot_now', { method: 'POST' })
        .then(r => r.json())
        .then(d => alert('Snapshot captured: ' + d.filename));
    }

    function exportAttendance() {
      window.open('/api/export_attendance', '_blank');
    }

    function clearTerminal() {
      document.getElementById('termConsole').innerHTML = '';
    }

    // Telemetry Poller (Zero-Lag 120ms)
    function pollTelemetry() {
      fetch('/api/status')
        .then(r => r.json())
        .then(d => {
          document.getElementById('badgeEngine').innerText = 'ENGINE: ' + d.device;
          const ardBadge = document.getElementById('badgeArduino');
          ardBadge.innerText = 'ARDUINO: ' + d.arduino_status;
          ardBadge.className = 'badge ' + (d.arduino_connected ? 'ok' : 'err');

          const camBadge = document.getElementById('badgeCamera');
          if (camBadge) {
            const isUsb = d.camera_name && (d.camera_name.toLowerCase().includes('hd') || d.camera_name.toLowerCase().includes('usb'));
            camBadge.innerText = 'CAM: ' + (d.camera_name || ('Index ' + d.camera_idx));
            camBadge.className = 'badge ' + (isUsb ? 'ok' : 'amber');
          }

          const gestBadge = document.getElementById('badgeGestureLed');
          if (gestBadge) {
            if (d.touch_busy) {
              gestBadge.innerText = d.gesture_pattern || ('TOUCH TAP #' + (d.touch_taps || 0));
              gestBadge.className = 'badge amber';
            } else if (d.gesture_led_on) {
              const remStr = d.gesture_led_remaining > 0 ? (' ' + d.gesture_led_remaining.toFixed(1) + 's') : '';
              gestBadge.innerText = (d.input_source === 'TOUCH' ? 'TOUCH: ' : 'CAM: ') + (d.gesture_pattern || d.gesture_name) + remStr;
              gestBadge.className = 'badge ok';
            } else if (d.finger_count > 0) {
              gestBadge.innerText = 'FINGERS: ' + d.finger_count + ' (' + d.gesture_name + ')';
              gestBadge.className = 'badge cyan';
            } else {
              gestBadge.innerText = 'TOUCH D2 / CAM: READY (ODD=Pin5, EVEN=5+6)';
              gestBadge.className = 'badge';
            }
          }

          const l1B = document.getElementById('led1PinBadge');
          const l2B = document.getElementById('led2PinBadge');
          const lpB = document.getElementById('ledParityBadge');
          const lDet = document.getElementById('ledPatternDetail');
          if (l1B && l2B && lpB && lDet) {
            const ledOn = Boolean(d.gesture_led_on) && (d.active_number > 0);
            const isEven = (d.active_parity === 'EVEN');
            l1B.innerText = 'D5 LED 1 (All #): ' + (ledOn ? 'ACTIVE' : 'OFF');
            l1B.className = 'badge ' + (ledOn ? 'ok' : '');
            l2B.innerText = 'D6 LED 2 (Even Only): ' + ((ledOn && isEven) ? 'ACTIVE' : 'OFF');
            l2B.className = 'badge ' + ((ledOn && isEven) ? 'ok' : '');
            if (d.touch_busy) {
              lpB.innerText = 'TAPPING (' + (d.touch_taps || 0) + ')';
              lpB.className = 'badge amber';
            } else if (ledOn) {
              lpB.innerText = d.input_source + ' #' + d.active_number + ' (' + d.active_parity + ')';
              lpB.className = 'badge ' + (isEven ? 'cyan' : 'ok');
            } else {
              lpB.innerText = 'IDLE';
              lpB.className = 'badge';
            }
            const remTxt = (d.gesture_led_remaining > 0) ? (' [' + d.gesture_led_remaining.toFixed(1) + 's left]') : '';
            lDet.innerText = (d.gesture_pattern || 'Ready (Touch D2 or 1-5 Fingers)') + remTxt;
          }

          const trackBadge = document.getElementById('badgeTrackState');
          if (d.tracker_state === 'LOCKED_STILL') {
            trackBadge.innerText = 'STATUS: CENTERED & STILL (' + d.current_pan + 'Â°)';
            trackBadge.className = 'badge ok';
          } else if (d.tracker_state === 'RECENTERING') {
            trackBadge.innerText = 'STATUS: RECENTERING...';
            trackBadge.className = 'badge cyan';
          } else if (d.tracker_state === 'EDGE_TRACK') {
            trackBadge.innerText = 'STATUS: FOLLOWING OUT-OF-FRAME...';
            trackBadge.className = 'badge amber';
          } else if (d.is_searching) {
            trackBadge.innerText = 'STATUS: ROTATING SEARCH (' + d.current_pan + 'Â°)';
            trackBadge.className = 'badge amber';
          } else {
            trackBadge.innerText = 'TRACKING: ' + d.active_target_label;
            trackBadge.className = 'badge ok';
          }

          document.getElementById('statFps').innerHTML = d.fps + ' <span style="font-size:0.9rem; color:var(--text-muted)">FPS</span>';
          document.getElementById('statPeople').innerText = d.people_count;
          if (document.getElementById('statTargetLbl')) {
            document.getElementById('statTargetLbl').innerText = d.active_target_label;
          }
          document.getElementById('statVisitors').innerText = d.total_visitors_today;
          document.getElementById('statPan').innerText = d.current_pan + '°';
          document.getElementById('statServoTarget').innerText = d.tracker_state === 'LOCKED_STILL' ? 'Holding Center' : d.tracker_state;
          document.getElementById('txtCurrentPan').innerText = d.current_pan + '°';
          document.getElementById('txtTargetMode').innerText = 'Person Face Tracking (' + d.servo_mode + ')';

          // Active Mode Buttons
          document.getElementById('btnModeAuto').className = (d.servo_mode === 'AUTO') ? 'active' : '';
          document.getElementById('btnModeRoom').className = (d.servo_mode === 'ROOM_LOCK') ? 'active' : '';
          document.getElementById('btnModeManual').className = (d.servo_mode === 'MANUAL') ? 'active' : '';

          if (document.getElementById('btnPrefPerson')) {
            document.getElementById('btnPrefPerson').className = 'active';
          }

          if (document.getElementById('btnCamUsb')) {
            const isUsbActive = d.camera_name && (d.camera_name.toLowerCase().includes('hd') || d.camera_name.toLowerCase().includes('usb'));
            document.getElementById('btnCamUsb').className = isUsbActive ? 'active' : '';
            document.getElementById('btnCamUsb').innerHTML = '&#127916; ' + (isUsbActive ? 'USB Camera: ' + d.camera_name : 'Switch to USB Camera');
          }
          if (document.getElementById('btnCam0')) {
            document.getElementById('btnCam0').className = (d.camera_idx === 0) ? 'active' : '';
          }

          document.getElementById('btnLedAuto').className = (d.led_mode === 'AUTO') ? 'active' : '';
          document.getElementById('btnLedOn').className = (d.led_mode === 'ON') ? 'active' : '';
          document.getElementById('btnLedOff').className = (d.led_mode === 'OFF') ? 'active' : '';

          document.getElementById('invertCheck').checked = d.invert_servo;

          updateRadarNeedle(d.current_pan);

          // Upper Telemetry Matrix Table
          const tbody = document.getElementById('upperTableBody');
          if (!d.upper_table_items || !d.upper_table_items.length) {
            tbody.innerHTML = '<tr><td colspan="7" style="color:var(--text-muted); text-align:center;">Scanning room (Rotation Search)... No targets currently in view</td></tr>';
          } else {
            tbody.innerHTML = d.upper_table_items.map(item => {
              const activeBadge = item.is_active ? 
                '<span class="pill" style="border:1px solid var(--cyan); color:var(--cyan); background:rgba(0,240,255,0.15)">● ' + item.tracker_state + '</span>' :
                '<span class="pill" style="border:1px solid #334155; color:#94a3b8">' + item.tracker_state + '</span>';
              const typeBadge = item.type === 'PERSON' ?
                '<span class="pill WORKING">PERSON</span>' :
                '<span class="pill PHONE">OBJECT</span>';
              return `
                <tr>
                  <td><strong>${item.subject}</strong></td>
                  <td>${typeBadge}</td>
                  <td><strong style="color:var(--cyan); font-family:var(--font-mono);">${item.dwell}</strong></td>
                  <td style="color:var(--text-muted);">${item.first_seen}</td>
                  <td><span class="pill ${item.status}">${item.status}</span></td>
                  <td><strong style="color:#fff;">${item.pan}</strong></td>
                  <td>${activeBadge}</td>
                </tr>
              `;
            }).join('');
          }

          // Terminal Updates
          if (d.serial_log && d.serial_log.length > 0) {
            const term = document.getElementById('termConsole');
            term.innerHTML = d.serial_log.map(item => `
              <div class="term-line">
                <span class="term-ts">[${item.time}]</span>
                <span class="term-${item.dir.toLowerCase()}">${item.dir}:</span>
                <span>${item.msg}</span>
              </div>
            `).join('');
            term.scrollTop = term.scrollHeight;
          }
        })
        .catch(() => {});
    }

    const liveImg = document.getElementById('liveFeedImg');
    if (liveImg) {
      liveImg.onerror = function() {
        setTimeout(() => { liveImg.src = '/video_feed?t=' + Date.now(); }, 1200);
      };
    }

    setInterval(pollTelemetry, 130);
    pollTelemetry();
  </script>
</body>
</html>
"""

# ---------------------------------------------------------------------------
# 9. API ROUTES & DATA CONTROLLERS
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template_string(
        HTML_DASHBOARD,
        ino_code=ARDUINO_SKETCH,
        com_port=state["com_port"]
    )

@app.route("/video_feed")
def video_feed():
    return Response(
        generate_mjpeg(),
        mimetype="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}
    )

@app.route("/api/status")
def api_status():
    with data_lock:
        data = dict(state)
    return jsonify(data)

@app.route("/api/control", methods=["POST"])
def api_control():
    global camera_switching, auto_detect_requested, manual_camera_override, usb_retry_cooldown_until
    data = request.get_json(force=True)
    
    if "reconnect" in data:
        port = data["reconnect"]["port"]
        baud = int(data["reconnect"]["baud"])
        connect_arduino(port, baud)
        
    if "servo_mode" in data:
        state["servo_mode"] = data["servo_mode"]
        if state["servo_mode"] == "MANUAL":
            send_arduino("MODE:MANUAL")
        else:
            send_arduino("MODE:AUTO")

    if "tracking_preference" in data:
        state["tracking_preference"] = data["tracking_preference"]
            
    if "manual_angle" in data:
        deg = max(10, min(170, int(data["manual_angle"])))
        state["manual_angle"] = deg
        state["current_pan"] = deg
        send_arduino(f"PAN:{deg}")
        
    if "invert_servo" in data:
        state["invert_servo"] = bool(data["invert_servo"])
        
    if "led_mode" in data:
        state["led_mode"] = data["led_mode"]
        if state["led_mode"] == "ON":
            state["led_on"] = True
            send_arduino("LIGHT_ON")
        elif state["led_mode"] == "OFF":
            state["led_on"] = False
            send_arduino("LIGHT_OFF")
        
    if data.get("auto_detect_camera") or data.get("force_usb_camera"):
        usb_idx, usb_name = find_best_usb_camera()
        manual_camera_override = False
        usb_retry_cooldown_until = 0.0
        state["camera_idx"] = usb_idx
        state["camera_name"] = usb_name
        auto_detect_requested = True
        camera_switching = True
        return jsonify({"success": True, "camera_idx": usb_idx, "camera_name": usb_name})

    if data.get("led_pattern_off"):
        with data_lock:
            state["touch_busy"] = False
            state["gesture_led_on"] = False
            state["gesture_led_remaining"] = 0.0
            state["active_number"] = 0
            state["active_parity"] = "NONE"
            state["input_source"] = "NONE"
            state["touch_lock_until"] = 0.0
            state["camera_lock_until"] = 0.0
            state["gesture_pattern"] = "Ready (Touch D2 or 1-5 Fingers)"
        send_arduino("LED_OFF")

    if "test_touch_num" in data:
        tn = max(1, min(20, int(data["test_touch_num"])))
        send_arduino(f"TOUCH_NUM:{tn}")

    if "test_cam_num" in data:
        from hand_gesture.finger_counter import FingerGestureDetector
        cn = max(1, min(5, int(data["test_cam_num"])))
        _, cam_cmd, dur_s, desc = FingerGestureDetector.GESTURE_MAP[cn]
        with data_lock:
            now_t = time.time()
            state["touch_busy"] = False
            state["input_source"] = "CAMERA"
            state["active_number"] = cn
            state["active_parity"] = "EVEN" if (cn % 2 == 0) else "ODD"
            state["gesture_led_on"] = True
            state["gesture_led_remaining"] = dur_s
            state["camera_lock_until"] = now_t + dur_s
            state["gesture_pattern"] = desc
        send_arduino(cam_cmd)

    if "camera_idx" in data and int(data["camera_idx"]) != state["camera_idx"]:
        new_idx = int(data["camera_idx"])
        manual_camera_override = (new_idx == 0)
        state["camera_idx"] = new_idx
        state["camera_name"] = "Integrated Laptop Webcam" if new_idx == 0 else f"Camera Index {new_idx}"
        camera_switching = True
        
    return jsonify({"success": True})

@app.route("/api/snapshot_now", methods=["POST"])
def api_snapshot_now():
    with frame_lock:
        frame = None if latest_raw_frame is None else latest_raw_frame.copy()
    if frame is not None:
        filename = f"manual_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
        filepath = os.path.join(SNAPSHOTS_DIR, filename)
        cv2.imwrite(filepath, frame)
        return jsonify({"success": True, "filename": filename})
    return jsonify({"success": False, "error": "No frame available"}), 400

@app.route("/api/export_attendance")
def api_export_attendance():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Track ID", "First Seen", "Last Seen", "Total Dwell Seconds", "Formatted Dwell", "Peak Activity Status"])
    
    with data_lock:
        for tid, entry in attendance_history.items():
            dwell_s = entry["total_dwell_sec"]
            fmt_dwell = f"{dwell_s // 60}m {dwell_s % 60}s"
            writer.writerow([
                entry["id"],
                entry["first_seen"],
                entry["last_seen"],
                dwell_s,
                fmt_dwell,
                entry["peak_status"]
            ])
            
    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment;filename=attendance_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"}
    )

def snapshot_auto_cleaner_loop():
    """Continuously purges snapshots older than 60 seconds (1 minute)."""
    while True:
        try:
            now = time.time()
            if os.path.exists(SNAPSHOTS_DIR):
                for fname in os.listdir(SNAPSHOTS_DIR):
                    fpath = os.path.join(SNAPSHOTS_DIR, fname)
                    if os.path.isfile(fpath) and fname.lower().endswith(('.jpg', '.jpeg', '.png')):
                        file_age = now - os.path.getmtime(fpath)
                        if file_age >= 60.0:
                            try:
                                os.remove(fpath)
                            except Exception:
                                pass
        except Exception:
            pass
        time.sleep(5.0)

def pick_available_port(default_port=5000):
    import socket
    for p in [default_port, 5001, 5002]:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(('127.0.0.1', p))
            s.close()
            return p
        except OSError:
            continue
    return default_port

# ---------------------------------------------------------------------------
# 10. MAIN ENTRY POINT & SYSTEM LAUNCHER
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    active_port = pick_available_port(5000)
    try:
        with open(os.path.join(os.path.dirname(__file__), "active_port.txt"), "w") as f:
            f.write(str(active_port))
    except Exception:
        pass

    print("=" * 70)
    print(" CYBER-HUB // AI PEOPLE & OBJECT TRACKER & SMART ROOM IOT")
    print(f" Live Web HUD    : http://127.0.0.1:{active_port}")
    print(f" Vision Engine   : {DEVICE_LABEL}")
    print(f" Microcontroller : {state['com_port']} @ {state['baud_rate']} baud")
    print("=" * 70)

    # Initialize Hardware Serial Link
    connect_arduino(DEFAULT_COM_PORT, DEFAULT_BAUD)

    # Spawn High-Speed Pipeline Threads
    threading.Thread(target=camera_reader_loop, daemon=True).start()
    threading.Thread(target=ai_tracking_loop, daemon=True).start()
    threading.Thread(target=serial_reader_loop, daemon=True).start()
    threading.Thread(target=serial_auto_reconnect_loop, daemon=True).start()
    threading.Thread(target=snapshot_auto_cleaner_loop, daemon=True).start()

    # Launch Flask Zero-Lag Server
    app.run(host="127.0.0.1", port=active_port, debug=False, threaded=True)
