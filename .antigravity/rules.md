# AI People & Object Tracking Smart Room IoT Hub — Persistent Workspace Rules

## 1. Hardware Pinout Map (Arduino Uno R3)
- **Actuator (PWM Servo): Digital Pin D9**
  - TowerPro SG90 9g Micro Servo
  - Signal (Orange): Pin D9 (`panServo.attach(9, 544, 2400)` for full physical torque and travel)
  - VCC (Red): 5V Pin
  - GND (Brown/Black): GND Pin
  - Range constrained strictly to `10°–170°` (Default Center: `90°`)
- **Occupancy Indicator: Built-in LED Pin D13**
  - Debounced: Requires steady presence to turn ON; turns OFF after 1.5s of absence
- **Hardware Serial Port:** `COM4` @ `9600` baud
  - Protocol: `PAN:<deg>\n`, `MODE:AUTO\n`, `MODE:MANUAL\n`, `LIGHT_ON\n`, `LIGHT_OFF\n`

## 2. Real Camera Tracker Control Engine (Deadband Auto-Centering + Hold)
- **Problem Solved:** Prevents continuous hunting, motor micro-buzzing, or twitching when a subject is in view.
- **Center Deadband Zone:**
  - In a 640px wide frame ($center = 320\text{ px}$), the deadband is $x \in [260, 380]$ ($\pm 60\text{ px}$).
  - **When the subject's face/object is inside this zone:**
    - Motor velocity is **0**.
    - No commands are sent over serial.
    - Motor state is **`LOCKED_STILL`** (holding completely still and quiet).
  - **When the subject moves outside the deadband ($x < 260$ or $x > 380$):**
    - The tracker enters **`RECENTERING`** mode.
    - Moves smoothly and gently ($0.35^\circ$ to $1.0^\circ$ per 35ms update) to re-center the subject.
    - Once the subject reaches near-center ($|err| \le 18\text{ px}$), the motor **immediately stops and holds still**!
- **Out-of-Frame Edge Tracking (`EDGE_TRACK`):**
  - If a person or object rapidly exits the camera frame, the system remembers their departure direction ($last\_exit\_direction$) and smoothly rotates in that direction to re-acquire them.
- **Empty Frame Panoramic Room Scan (`SEARCHING`):**
  - When no person or object is in view for $> 1.0\text{s}$, the camera smoothly sweeps across the entire room ($15^\circ \longleftrightarrow 165^\circ$, $1.0^\circ$ every 45ms).
  - The instant a person appears anywhere in the frame:
    - Search rotation stops immediately.
    - Glides the face to center slowly and smoothly.
    - Once centered: **STOPS AND HOLDS STILL**!

## 3. High-Speed Detection Models
- **YOLOv11 Nano (`yolo11n.pt`):**
  - CPU inference at 320px with zero buffer lag (`CAP_PROP_BUFFERSIZE = 1`).
  - Detects people (`class 0`) and 79 everyday objects (`cell phone`, `cup`, `bottle`, `laptop`, `book`, `scissors`, `remote`, `pen`, etc.) in a single forward pass (~50ms).
  - Head/Face area for people is computed as $(cx, y_1 + 0.18 \times h)$.
- **Fire Feature:** Temporarily disabled per user specification.

## 4. USB Camera Auto-Enforcement & Driver Stability
- **DirectShow Friendly Name Matching (`HD camera`):**
  - Uses `pygrabber.dshow_graph.FilterGraph().get_input_devices()` with `pythoncom.CoInitialize()`.
  - Automatically queries the exact FriendlyName from Windows DirectShow without opening hardware handles.
  - Matches the physical external USB webcam (`HD camera`, Index 2) and locks onto it.
  - Background watchdog checks every 1.0s. If unplugged, gracefully falls back to `Integrated Camera` (Index 0). The instant it is re-plugged, it detects `HD camera` and auto-switches immediately!
- **DirectShow Only (`cv2.CAP_DSHOW`):**
  - Never call `cv2.VideoCapture(idx)` without `cv2.CAP_DSHOW` on Windows; avoiding MSMF prevents COM multi-threading sample errors (`-1072873821`).
  - Safe 250ms settling pause on device release.

