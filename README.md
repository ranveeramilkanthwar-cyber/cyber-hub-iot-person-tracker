# CYBER-HUB // Real-Time AI Person Tracker & IoT Room Monitor

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![YOLOv11](https://img.shields.io/badge/YOLO-v11n-00f0ff.svg)](https://github.com/ultralytics/ultralytics)
[![Arduino Uno](https://img.shields.io/badge/Hardware-Arduino%20Uno%20%7C%20SG90-00979D.svg)](https://www.arduino.cc/)
[![100% Offline](https://img.shields.io/badge/Offline-100%25%20Ready-success.svg)](#100-offline-operation)

An autonomous, edge-optimized computer vision and IoT robotic pan tracker. The system tracks human presence, targets faces for natural framing, maintains stable deadband auto-centering without servo jitter, sweeps the room when empty, and controls room lighting/relays via Arduino—**running 100% offline with zero cloud dependency**.

---

## ⚡ Instant Offline Quickstart

Simply open this directory and type:
```powershell
run
```
*(Or double-click `run.bat` / `OPEN_DASHBOARD.html`)*

1. The Cyber-Hub AI engine starts automatically in the background.
2. The browser immediately opens to **`http://127.0.0.1:5000`**.
3. Arduino Uno and the USB Camera are auto-detected via hardware watchdogs.

---

## 🚀 Key Features

- **100% Offline Execution:** All YOLO neural weights (`yolo11n.pt`), DirectShow camera pipelines, and HUD assets run completely local without internet access.
- **Smart Person & Face Centering:** Tracks Class 0 (Person) using ByteTrack. Directly targets the face/head area for natural visual framing.
- **Stable Hysteresis Deadband:**
  - **Deadband Hold (`LOCKED_STILL`):** When the target is within the center deadband zone ($x \in [260, 380]$ in $640\times480$), the servo holds completely still with zero jitter.
  - **Gentle Re-Centering:** When the person moves outside the deadband, the servo glides smoothly at $0.35^\circ - 1.0^\circ$ steps back to center, then locks.
  - **Edge Tracking (`EDGE_TRACK`):** If a person exits the frame, the camera glides in their direction of departure.
  - **Panoramic Room Search (`SEARCHING`):** When no person is detected, the camera rotates across the room ($15^\circ \longleftrightarrow 165^\circ$) to search for visitors.
- **Plug-and-Play Hardware Auto-Detection:**
  - **USB Webcam Hot-Plug Watchdog:** Automatically discovers and binds to `Index 2 ('HD camera')`. Auto-reconnects in $<1$ second if unplugged/replugged.
  - **Arduino Uno Serial Watchdog:** Continuously scans COM ports (e.g. `COM4`) and connects automatically the second the Uno is plugged in.
- **Clean Cyber-HUD & Telemetry Matrix:**
  - **Clean Video Stream:** Video displays live system clock on top-left and dwell time above each person's head with **no cluttered bounding boxes**.
  - **Live Room Matrix Table:** Upper telemetry table displays subject, dwell time, first detected timestamp, activity state (`WORKING`, `IDLE`), camera pan, and tracking state.
  - **Cinema View:** One-click full-screen big screen mode for clean monitoring.
- **Automated Pin 13 LED & Relay Occupancy:** Auto-toggles lighting and relays when person presence is confirmed.

---

## 🔌 Hardware Setup & Pinout

| Component | Arduino Pin | Notes |
|---|---|---|
| **TTP223 Touch Sensor (`SIG`)** | **Pin D2** | `VCC -> 5V`, `GND -> GND`, `SIG -> Pin D2` (`INPUT`) |
| **LED 1 (Primary LED `+`)** | **Pin D5 (PWM)** | Safe `LED_MAX = 160` (~3.2V PWM without resistor; `255` with 220Ω resistor); `- -> GND` |
| **LED 2 (Secondary LED `+`)** | **Pin D6 (PWM)** | Active ONLY on **Even** counts (`2, 4, 6...`); `- -> GND` |
| **SG90 Micro Servo (Pan)** | **Pin D9** | PWM Signal to servo orange wire ($5\text{V}$, GND) |
| **Room Relay / Auxiliary** | **Pin D8** | Active LOW digital output |
| **5V Buzzer / Alarm** | **Pin D7** | Digital output |
| **Presence LED Indicator** | **Pin D13** | Built-in Arduino LED / External indicator |
| **USB HD Webcam** | USB Port | Mounted physically on the SG90 servo horn |
| **Serial Communication** | USB Serial | Default: `COM4` @ `9600` baud (Auto-reconnects) |

---

## ✋ Touch Sensor & Camera Odd/Even Pattern Reference

Both **TTP223 Touch Sensor (D2)** taps and **Offline Camera Finger Gestures (1–5)** share LED 1 (Pin 5) & LED 2 (Pin 6) **one at a time** (maximum **6 seconds** runtime per pattern; any touch tap immediately overrides camera mode; hold touch `>= 1.5s` for `RESET - ALL LEDS OFF`).

- **Global Odd Rule (`N % 2 != 0`):** **ONLY LED 1 (Pin 5)** lights up or blinks; **LED 2 (Pin 6) stays `0` (OFF)**.
- **Global Even Rule (`N % 2 == 0`):** **BOTH LED 1 (Pin 5) and LED 2 (Pin 6)** light up and blink together.

| Number (`N`) | Parity & Active LEDs | Touch Pattern (`uno_touch_pattern_controller.ino`, max `6s`) | Camera Finger Mode (`app.py`, max `6s`) |
|---|---|---|---|
| **1** | **ODD** — Pin 5 only | Steady Solid ON (`LED_MAX`, auto-off `6s`) | Slow Fade In & Off (~3.4s) |
| **2** | **EVEN** — Pin 5 + Pin 6 | Steady Solid ON (`LED_MAX`, auto-off `6s`) | Continuous Blink (`6s`) |
| **3** | **ODD** — Pin 5 only | Slow Rhythmic Blink (`600ms` ON / `600ms` OFF, `6s`) | Solid ON (`1s`) then OFF |
| **4** | **EVEN** — Pin 5 + Pin 6 | Double Heartbeat Flash (`2x150ms` + `800ms` pause, `6s`) | Formatted Blinks (`6s`) |
| **5** | **ODD** — Pin 5 only | Fast Strobe Pulse (`120ms` ON / `120ms` OFF, `6s`) | Palm Solid ON (`5s`) then OFF |
| **6** | **EVEN** — Pin 5 + Pin 6 | Smooth Breathing Fade (`0 -> LED_MAX -> 0`, `1.5s`, `6s`) | — |
| **7** | **ODD** — Pin 5 only | Triple Burst (3 blinks + `900ms` OFF pause, `6s`) | — |
| **8** | **EVEN** — Pin 5 + Pin 6 | Long-Short Morse Wave (`700ms`/`200ms`/`200ms`/`700ms`, `6s`) | — |
| **N ≥ 9** | Odd: Pin 5 / Even: Pin 5+6 | Blink `N` exact times (`200ms` ON/OFF) + `1200ms` pause (`6s` cap) | — |

> **Wokwi Simulation & Standalone Sketch:** Open [uno_touch_pattern_controller.ino](file:///m:/ppl%20tracker%20IOT/uno_touch_pattern_controller.ino) with [diagram.json](file:///m:/ppl%20tracker%20IOT/diagram.json) (compiled also in `arduino/uno_touch_pattern_controller/`).

---

## 📁 Repository Structure

```
.
├── app.py                         # Production Cyber-Hub server, YOLOv11 tracker & HUD
├── PeopleTracker_Antigravity_app.py # Standalone reference tracking implementation
├── yolo11n.pt                     # Offline YOLOv11 nano weights (5.6 MB)
├── yolo11n-pose.pt                # Offline YOLOv11 pose weights (6.2 MB)
├── requirements.txt               # Python package dependencies
├── run.bat                        # One-command batch launcher (type 'run')
├── run.cmd                        # Command alias launcher
├── run.ps1                        # PowerShell native launcher
├── OPEN_DASHBOARD.html            # One-click desktop shortcut to localhost:5000
├── START_DASHBOARD.bat            # Dedicated dashboard launcher
├── UPLOAD_ARDUINO.bat             # Arduino CLI upload script
├── arduino/
│   └── pan_tracker/
│       └── pan_tracker.ino        # Production Arduino Uno firmware
├── static/
│   └── snapshots/                 # Rolling snapshot buffer (auto-purged)
└── .antigravity/
    └── rules.md                   # System rules and pinout definitions
```

---

## 🛠️ Requirements & Manual Setup

If running manually from terminal:
```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Upload Arduino firmware (optional if already uploaded)
UPLOAD_ARDUINO.bat

# 3. Start Python backend
python app.py
```
Open your browser at:
```
http://127.0.0.1:5000
```

---

## 📜 License

MIT License. Designed & Developed by **Ranveer Amilkanthwar**.
