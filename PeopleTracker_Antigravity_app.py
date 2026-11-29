"""
AI People Tracker & Arduino Servo Hub — All-in-One Single-File Application
Hardware:
  - Arduino Uno R3 (USB Serial on COM4)
  - 1x TowerPro SG90 Servo (Signal -> D9, VCC -> 5V, GND -> GND)
  - USB Webcam connected to PC
"""

import os
import sys
import time
import subprocess
import threading
import webbrowser

# ---------------------------------------------------------------------------
# 1. AUTO-DEPENDENCY CHECKER (Installs missing packages automatically)
# ---------------------------------------------------------------------------
REQUIRED_PACKAGES = {
    "cv2": "opencv-python",
    "ultralytics": "ultralytics",
    "serial": "pyserial",
    "flask": "flask",
}

def ensure_dependencies():
    missing = []
    for mod, pkg in REQUIRED_PACKAGES.items():
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        print(f"[Setup] Installing missing packages: {', '.join(missing)} ...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])
        print("[Setup] Dependencies installed successfully!\n")

ensure_dependencies()

import cv2
import serial
import serial.tools.list_ports
import torch
from flask import Flask, Response, jsonify, request, render_template_string
from ultralytics import YOLO

# ---------------------------------------------------------------------------
# 2. EMBEDDED ARDUINO SKETCH (Can be exported or copied directly from Web UI)
# ---------------------------------------------------------------------------
ARDUINO_SKETCH = """#include <Servo.h>

Servo panServo;
bool AUTO_CAMERA_MODE = true;
int MANUAL_DEGREE = 90;

const int PAN_PIN = 9;
const int LED_PIN = 13;

void setup() {
  Serial.begin(9600);
  Serial.setTimeout(5);
  panServo.attach(PAN_PIN, 1000, 2000);
  pinMode(LED_PIN, OUTPUT);
  panServo.write(90);
  digitalWrite(LED_PIN, LOW);
}

void loop() {
  if (!AUTO_CAMERA_MODE) {
    panServo.write(constrain(MANUAL_DEGREE, 10, 170));
  }
  if (Serial.available() > 0) {
    String cmd = Serial.readStringUntil('\\n');
    cmd.trim();
    if (cmd == "MODE:AUTO") {
      AUTO_CAMERA_MODE = true;
    } else if (cmd == "MODE:MANUAL") {
      AUTO_CAMERA_MODE = false;
      panServo.write(constrain(MANUAL_DEGREE, 10, 170));
    } else if (cmd == "LIGHT_ON") {
      digitalWrite(LED_PIN, HIGH);
    } else if (cmd == "LIGHT_OFF") {
      digitalWrite(LED_PIN, LOW);
    } else if (cmd.startsWith("PAN:") && AUTO_CAMERA_MODE) {
      int xAngle = cmd.substring(4).toInt();
      panServo.write(constrain(180 - xAngle, 10, 170));
    }
  }
}
"""

if "--export-ino" in sys.argv:
    os.makedirs("arduino/pan_tracker", exist_ok=True)
    with open("arduino/pan_tracker/pan_tracker.ino", "w", encoding="utf-8") as f:
        f.write(ARDUINO_SKETCH)
    print("Exported arduino/pan_tracker/pan_tracker.ino")
    sys.exit(0)

# ---------------------------------------------------------------------------
# 3. CONFIGURATION & SAFE DEVICE SELECTION
# ---------------------------------------------------------------------------
DEFAULT_COM_PORT = "COM4"
DEFAULT_BAUD = 9600

def find_best_usb_camera():
    try:
        from pygrabber.dshow_graph import FilterGraph
        devices = FilterGraph().get_input_devices()
        EXCLUDED = ["virtual", "smart connect", "moto", "droidcam", "iriun", "obs", "epoccam", "scrcpy", "phone"]
        USB_KEYS = ["hd camera", "usb", "webcam", "uvc", "external"]
        for idx, name in enumerate(devices):
            lname = name.lower()
            if any(k in lname for k in USB_KEYS) and not any(ex in lname for ex in EXCLUDED) and "integrated" not in lname:
                return idx, name.strip()
        for idx, name in enumerate(devices):
            lname = name.lower()
            if not any(ex in lname for ex in EXCLUDED) and "integrated" not in lname:
                return idx, name.strip()
        if devices:
            return 0, devices[0].strip()
    except Exception:
        pass
    return 1, "HD camera"

DEFAULT_CAM_IDX, DEFAULT_CAM_NAME = find_best_usb_camera()

def pick_inference_device():
    if torch.cuda.is_available():
        try:
            # Verify kernel compatibility (prevents RTX 50-series sm_120 mismatch crash)
            _ = torch.zeros(1, device="cuda") + 1
            return 0, "NVIDIA GPU (CUDA)"
        except Exception:
            pass
    return "cpu", "Fast CPU (320px Real-Time)"

INFER_DEVICE, DEVICE_LABEL = pick_inference_device()

app = Flask(__name__)
serial_lock = threading.Lock()
frame_lock = threading.Lock()
output_lock = threading.Lock()

arduino = None

state = {
    "com_port": DEFAULT_COM_PORT,
    "baud_rate": DEFAULT_BAUD,
    "arduino_connected": False,
    "arduino_status": "Connecting...",
    "auto_track": True,
    "manual_angle": 90,
    "current_pan": 90,
    "led_mode": "AUTO",
    "led_on": False,
    "camera_idx": DEFAULT_CAM_IDX,
    "people_count": 0,
    "fps": 0,
    "device": DEVICE_LABEL,
    "people_list": [],
    "available_ports": [],
}

def list_com_ports():
    return [p.device for p in serial.tools.list_ports.comports()]

def connect_arduino(port: str, baud: int):
    global arduino
    with serial_lock:
        if arduino is not None:
            try:
                arduino.close()
            except Exception:
                pass
            arduino = None
        state["com_port"] = port
        state["baud_rate"] = baud
        state["available_ports"] = list_com_ports()
        try:
            arduino = serial.Serial(port=port, baudrate=baud, timeout=0.05, write_timeout=0.05)
            time.sleep(1.8)
            state["arduino_connected"] = True
            state["arduino_status"] = f"Connected ({port} @ {baud})"
        except Exception as e:
            arduino = None
            state["arduino_connected"] = False
            state["arduino_status"] = f"Disconnected ({e})"

def send_arduino(cmd: str):
    if arduino is not None and arduino.is_open:
        with serial_lock:
            try:
                arduino.write((cmd.strip() + "\n").encode())
            except Exception:
                state["arduino_connected"] = False
                state["arduino_status"] = "Serial Write Error"

connect_arduino(DEFAULT_COM_PORT, DEFAULT_BAUD)

# Load YOLO11 Nano model
model = YOLO("yolo11n.pt")

latest_raw_frame = None
latest_jpeg_bytes = None
camera_switching = False

def open_camera(idx: int):
    for backend in [cv2.CAP_MSMF, cv2.CAP_DSHOW, cv2.CAP_ANY]:
        try:
            cap = cv2.VideoCapture(idx, backend)
            if cap is not None and cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cap.set(cv2.CAP_PROP_FPS, 30)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                ret, frame = cap.read()
                if ret and frame is not None:
                    return cap
                cap.release()
        except Exception:
            pass
    return None

def camera_reader_loop():
    global latest_raw_frame, camera_switching
    current_idx = state["camera_idx"]
    cap = open_camera(current_idx)

    while True:
        if state["camera_idx"] != current_idx or camera_switching:
            camera_switching = False
            current_idx = state["camera_idx"]
            if cap is not None:
                cap.release()
            cap = open_camera(current_idx)

        if cap is None or not cap.isOpened():
            time.sleep(0.1)
            continue

        ret, frame = cap.read()
        if ret:
            with frame_lock:
                latest_raw_frame = frame
        else:
            time.sleep(0.01)

def ai_tracking_loop():
    global latest_jpeg_bytes
    entry_times = {}
    last_positions = {}
    idle_timers = {}
    last_serial_time = 0.0
    prev_time = time.time()

    while True:
        with frame_lock:
            frame = None if latest_raw_frame is None else latest_raw_frame.copy()

        if frame is None:
            time.sleep(0.01)
            continue

        h, w, _ = frame.shape
        now = time.time()
        dt = max(now - prev_time, 1e-4)
        prev_time = now
        state["fps"] = int(0.8 * state["fps"] + 0.2 * (1.0 / dt))

        results = model.track(
            frame,
            persist=True,
            classes=[0, 67],
            imgsz=320,
            conf=0.4,
            device=INFER_DEVICE,
            verbose=False,
        )

        people, phones = [], []
        if results[0].boxes is not None and results[0].boxes.id is not None:
            for box, tid, cls in zip(
                results[0].boxes.xyxy.cpu().numpy(),
                results[0].boxes.id.int().cpu().tolist(),
                results[0].boxes.cls.int().cpu().tolist(),
            ):
                x1, y1, x2, y2 = map(int, box)
                if cls == 0:
                    people.append((tid, x1, y1, x2, y2))
                elif cls == 67:
                    phones.append((x1, y1, x2, y2))

        if state["led_mode"] == "AUTO":
            should_light = len(people) > 0
            if should_light != state["led_on"]:
                send_arduino("LIGHT_ON" if should_light else "LIGHT_OFF")
                state["led_on"] = should_light

        active_ids = set()
        current_people_data = []

        for idx, (tid, x1, y1, x2, y2) in enumerate(people):
            active_ids.add(tid)
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2

            if tid not in entry_times:
                entry_times[tid] = now
                last_positions[tid] = (cx, cy)
                idle_timers[tid] = 0.0

            dwell_sec = int(now - entry_times[tid])
            px, py = last_positions[tid]
            dist = ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5
            last_positions[tid] = (cx, cy)
            idle_timers[tid] = idle_timers[tid] + dt if dist < 8 else 0.0

            using_phone = any(
                px1 > x1 and px2 < x2 and py1 > y1 and py2 < y2
                for (px1, py1, px2, py2) in phones
            )

            if using_phone:
                status, color = "PHONE", (0, 165, 255)
            elif idle_timers[tid] > 15:
                status, color = "IDLE", (0, 0, 255)
            else:
                status, color = "WORKING", (0, 255, 0)

            if idx == 0 and state["auto_track"]:
                pan_angle = int(max(10, min(170, (cx / w) * 180)))
                if abs(pan_angle - state["current_pan"]) >= 2 and (now - last_serial_time) >= 0.04:
                    send_arduino(f"PAN:{pan_angle}")
                    state["current_pan"] = pan_angle
                    last_serial_time = now

            current_people_data.append({
                "id": tid,
                "dwell": f"{dwell_sec // 60:02d}m {dwell_sec % 60:02d}s",
                "status": status,
            })

            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            cv2.putText(frame, f"ID #{tid} | {dwell_sec}s | {status}", (x1, max(22, y1 - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)

        for old_id in list(entry_times.keys()):
            if old_id not in active_ids:
                entry_times.pop(old_id, None)
                last_positions.pop(old_id, None)
                idle_timers.pop(old_id, None)

        state["people_count"] = len(people)
        state["people_list"] = current_people_data

        cv2.putText(frame, f"FPS: {state['fps']} | People: {len(people)} | Servo: {state['current_pan']} deg",
                    (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)

        ok, buffer = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if ok:
            with output_lock:
                latest_jpeg_bytes = buffer.tobytes()

def generate_mjpeg():
    while True:
        with output_lock:
            jpg = latest_jpeg_bytes
        if jpg is None:
            time.sleep(0.01)
            continue
        yield (b"--frame\r\n"
               b"Content-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n")
        time.sleep(0.025)

HTML_PAGE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Real-Time AI People Tracker &amp; Servo Control Hub</title>
  <style>
    * { box-sizing: border-box; font-family: 'Segoe UI', system-ui, sans-serif; }
    body { margin: 0; background: #111317; color: #f1f3f5; padding: 18px; }
    .header { display: flex; justify-content: space-between; align-items: center; max-width: 1240px; margin: 0 auto 16px; border-bottom: 1px solid #2b3038; padding-bottom: 12px; flex-wrap: wrap; gap: 10px; }
    .header h1 { margin: 0; font-size: 1.3rem; color: #fff7ed; }
    .badges { display: flex; gap: 8px; flex-wrap: wrap; }
    .badge { padding: 5px 12px; border-radius: 20px; font-size: 0.82rem; background: #1c2026; border: 1px solid #353b45; }
    .badge.ok { border-color: #16a34a; color: #86efac; }
    .badge.err { border-color: #dc2626; color: #fca5a5; }
    .grid { display: grid; grid-template-columns: 1.55fr 1fr; gap: 18px; max-width: 1240px; margin: 0 auto; }
    @media (max-width: 860px) { .grid { grid-template-columns: 1fr; } }
    .card { background: #191c22; border: 1px solid #2b3038; border-radius: 12px; padding: 16px; margin-bottom: 16px; }
    .card h2 { margin: 0 0 12px; font-size: 0.95rem; color: #fed7aa; text-transform: uppercase; letter-spacing: 0.04em; }
    .video-wrap { width: 100%; border-radius: 8px; overflow: hidden; background: #000; border: 1px solid #2b3038; }
    .video-wrap img { width: 100%; display: block; }
    .stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-bottom: 16px; }
    .stat-box { background: #111317; border: 1px solid #2b3038; border-radius: 8px; padding: 10px 6px; text-align: center; }
    .stat-val { font-size: 1.3rem; font-weight: 700; color: #fff; }
    .stat-lbl { font-size: 0.72rem; color: #9ca3af; margin-top: 2px; }
    .ctrl-group { margin-bottom: 15px; padding-bottom: 14px; border-bottom: 1px solid #2b3038; }
    .ctrl-group:last-child { border-bottom: none; margin-bottom: 0; padding-bottom: 0; }
    .btn-row { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; align-items: center; }
    button, select, input[type=text] { background: #252932; color: #f3f4f6; border: 1px solid #3b414e; padding: 8px 12px; border-radius: 8px; font-weight: 600; font-size: 0.84rem; }
    button { cursor: pointer; transition: 0.1s; }
    button:hover { background: #313744; }
    button.active { background: #ea580c; border-color: #f97316; color: #fff; }
    input[type=range] { width: 100%; margin: 10px 0; accent-color: #f97316; cursor: pointer; }
    table { width: 100%; border-collapse: collapse; font-size: 0.86rem; margin-top: 8px; }
    th, td { text-align: left; padding: 8px; border-bottom: 1px solid #2b3038; }
    .pill { padding: 2px 8px; border-radius: 12px; font-size: 0.74rem; font-weight: 700; }
    .WORKING { background: #14532d; color: #86efac; }
    .PHONE { background: #7c2d12; color: #fdba74; }
    .IDLE { background: #7f1d1d; color: #fca5a5; }
    pre { background: #111317; border: 1px solid #2b3038; padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 0.8rem; color: #e2e8f0; }
  </style>
</head>
<body>
  <div class="header">
    <h1>Real-Time AI People Tracker &amp; Servo Hub</h1>
    <div class="badges">
      <div class="badge" id="devBadge">Engine: Loading...</div>
      <div class="badge" id="arduinoStatus">Arduino: Connecting...</div>
    </div>
  </div>

  <div class="grid">
    <div>
      <div class="card">
        <h2>Live Zero-Lag Webcam &amp; YOLOv11 Feed</h2>
        <div class="video-wrap">
          <img src="/video_feed" alt="Live Webcam Stream" />
        </div>
        <div class="btn-row" style="margin-top:12px;">
          <button id="cam0Btn" onclick="sendCtrl({camera_idx: 0})">Camera 0</button>
          <button id="cam1Btn" onclick="sendCtrl({camera_idx: 1})">Camera 1</button>
        </div>
      </div>

      <div class="card">
        <h2>Embedded Arduino Uno Firmware (Pin D9 Servo + Pin D13 LED)</h2>
        <div class="btn-row" style="margin-bottom:8px;">
          <button onclick="copyIno()">Copy Arduino .ino Code</button>
          <span id="copyMsg" style="font-size:0.82rem; color:#86efac;"></span>
        </div>
        <pre id="inoCode">{{ ino_code }}</pre>
      </div>
    </div>

    <div>
      <div class="card">
        <h2>Instant Telemetry &amp; Hardware Controls</h2>
        <div class="stats">
          <div class="stat-box"><div class="stat-val" id="fpsVal">0</div><div class="stat-lbl">Live FPS</div></div>
          <div class="stat-box"><div class="stat-val" id="cntVal">0</div><div class="stat-lbl">People</div></div>
          <div class="stat-box"><div class="stat-val" id="panVal">90°</div><div class="stat-lbl">Servo</div></div>
          <div class="stat-box"><div class="stat-val" id="ledVal">OFF</div><div class="stat-lbl">Pin 13 LED</div></div>
        </div>

        <div class="ctrl-group">
          <strong>1. Arduino Serial Connection</strong>
          <div class="btn-row">
            <input type="text" id="comInput" value="{{ com_port }}" style="width:95px;" placeholder="COM4" />
            <select id="baudSelect">
              <option value="9600" selected>9600 baud</option>
              <option value="115200">115200 baud</option>
            </select>
            <button onclick="reconnectSerial()">Connect / Reconnect</button>
          </div>
        </div>

        <div class="ctrl-group">
          <strong>2. Servo Rotation Mode (Instant)</strong>
          <div class="btn-row">
            <button id="autoBtn" onclick="sendCtrl({auto_track: true})">Auto Camera Track</button>
            <button id="manBtn" onclick="sendCtrl({auto_track: false})">Manual Angle</button>
          </div>
          <div style="margin-top:10px;">
            <label for="angleSlider">Live Manual Angle: <span id="sliderLabel">90</span>°</label>
            <input type="range" id="angleSlider" min="10" max="170" value="90"
                   oninput="liveSlider(this.value)" />
            <div class="btn-row">
              <button onclick="setPreset(25)">Left (25°)</button>
              <button onclick="setPreset(90)">Center (90°)</button>
              <button onclick="setPreset(155)">Right (155°)</button>
            </div>
          </div>
        </div>

        <div class="ctrl-group">
          <strong>3. Arduino Occupancy LED (Pin 13)</strong>
          <div class="btn-row">
            <button id="ledAuto" onclick="sendCtrl({led_mode: 'AUTO'})">Auto (Person Present)</button>
            <button id="ledOn" onclick="sendCtrl({led_mode: 'ON'})">Force ON</button>
            <button id="ledOff" onclick="sendCtrl({led_mode: 'OFF'})">Force OFF</button>
          </div>
        </div>

        <div class="ctrl-group">
          <strong>4. Tracked People &amp; Activity</strong>
          <table>
            <thead><tr><th>ID</th><th>Dwell Time</th><th>Status</th></tr></thead>
            <tbody id="peopleBody"><tr><td colspan="3" style="color:#9ca3af;">No one in frame</td></tr></tbody>
          </table>
        </div>
      </div>
    </div>
  </div>

  <script>
    let lastSliderSend = 0;
    function sendCtrl(payload) {
      fetch('/api/control', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
    }
    function reconnectSerial() {
      const port = document.getElementById('comInput').value.trim();
      const baud = parseInt(document.getElementById('baudSelect').value);
      sendCtrl({reconnect: {port, baud}});
    }
    function copyIno() {
      navigator.clipboard.writeText(document.getElementById('inoCode').innerText);
      document.getElementById('copyMsg').innerText = 'Copied!';
      setTimeout(() => document.getElementById('copyMsg').innerText = '', 2000);
    }
    function liveSlider(val) {
      document.getElementById('sliderLabel').innerText = val;
      const now = Date.now();
      if (now - lastSliderSend > 45) {
        lastSliderSend = now;
        sendCtrl({auto_track: false, manual_angle: parseInt(val)});
      }
    }
    function setPreset(deg) {
      document.getElementById('angleSlider').value = deg;
      document.getElementById('sliderLabel').innerText = deg;
      sendCtrl({auto_track: false, manual_angle: deg});
    }
    function refreshStatus() {
      fetch('/api/status').then(r => r.json()).then(d => {
        document.getElementById('devBadge').innerText = 'Engine: ' + d.device;
        const stEl = document.getElementById('arduinoStatus');
        stEl.innerText = 'Arduino: ' + d.arduino_status;
        stEl.className = 'badge ' + (d.arduino_connected ? 'ok' : 'err');
        document.getElementById('fpsVal').innerText = d.fps;
        document.getElementById('cntVal').innerText = d.people_count;
        document.getElementById('panVal').innerText = d.current_pan + '°';
        document.getElementById('ledVal').innerText = d.led_on ? 'ON' : 'OFF';

        document.getElementById('autoBtn').className = d.auto_track ? 'active' : '';
        document.getElementById('manBtn').className = !d.auto_track ? 'active' : '';
        document.getElementById('cam0Btn').className = d.camera_idx === 0 ? 'active' : '';
        document.getElementById('cam1Btn').className = d.camera_idx === 1 ? 'active' : '';
        document.getElementById('ledAuto').className = d.led_mode === 'AUTO' ? 'active' : '';
        document.getElementById('ledOn').className = d.led_mode === 'ON' ? 'active' : '';
        document.getElementById('ledOff').className = d.led_mode === 'OFF' ? 'active' : '';

        const tbody = document.getElementById('peopleBody');
        if (!d.people_list.length) {
          tbody.innerHTML = '<tr><td colspan="3" style="color:#9ca3af;">No one in frame</td></tr>';
        } else {
          tbody.innerHTML = d.people_list.map(p =>
            `<tr><td>ID #${p.id}</td><td>${p.dwell}</td><td><span class="pill ${p.status}">${p.status}</span></td></tr>`
          ).join('');
        }
      }).catch(() => {});
    }
    setInterval(refreshStatus, 200);
    refreshStatus();
  </script>
</body>
</html>
"""

@app.route("/")
def index():
    return render_template_string(HTML_PAGE, ino_code=ARDUINO_SKETCH, com_port=state["com_port"])

@app.route("/video_feed")
def video_feed():
    return Response(generate_mjpeg(), mimetype="multipart/x-mixed-replace; boundary=frame")

@app.route("/api/status")
def api_status():
    return jsonify(state)

@app.route("/api/control", methods=["POST"])
def api_control():
    global camera_switching
    data = request.get_json(force=True)
    if "reconnect" in data:
        connect_arduino(data["reconnect"]["port"], int(data["reconnect"]["baud"]))
    if "auto_track" in data:
        state["auto_track"] = bool(data["auto_track"])
        send_arduino("MODE:AUTO")
    if "manual_angle" in data:
        deg = max(10, min(170, int(data["manual_angle"])))
        state["manual_angle"] = deg
        state["current_pan"] = deg
        send_arduino("MODE:AUTO")
        send_arduino(f"PAN:{deg}")
    if "led_mode" in data:
        state["led_mode"] = data["led_mode"]
        if state["led_mode"] == "ON":
            send_arduino("LIGHT_ON")
            state["led_on"] = True
        elif state["led_mode"] == "OFF":
            send_arduino("LIGHT_OFF")
            state["led_on"] = False
    if "camera_idx" in data and int(data["camera_idx"]) != state["camera_idx"]:
        state["camera_idx"] = int(data["camera_idx"])
        camera_switching = True
    return jsonify({"ok": True})

if __name__ == "__main__":
    print("==========================================================")
    print(f" AI People Tracker Starting on http://127.0.0.1:5000")
    print(f" Inference Engine : {DEVICE_LABEL}")
    print(f" Arduino Status   : {state['arduino_status']}")
    print("==========================================================")
    threading.Thread(target=camera_reader_loop, daemon=True).start()
    threading.Thread(target=ai_tracking_loop, daemon=True).start()
    threading.Timer(1.2, lambda: webbrowser.open("http://127.0.0.1:5000")).start()
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
