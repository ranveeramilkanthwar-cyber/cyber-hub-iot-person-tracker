"""
CYBER-HUB Hardware & Server Pre-Flight Verifier
Handles clean process stop, DirectShow USB Camera verification,
Arduino Uno (COM port + firmware auto-flash + pin check), background launch,
and live dashboard/stream readiness polling.
"""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _co_init():
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass


def _port_open(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.2)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def stop_existing():
    my_pid = os.getpid()
    ps_cmd = (
        f"Get-CimInstance Win32_Process | Where-Object {{ $_.ProcessId -ne {my_pid} -and "
        "$_.Name -match 'python' -and $_.CommandLine -like '*app.py*' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    for p in (5000, 5001, 5002):
        ps_port = (
            f"Get-NetTCPConnection -LocalPort {p} -State Listen -ErrorAction SilentlyContinue | "
            "ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_port], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    deadline = time.time() + 4.0
    while time.time() < deadline:
        if not any(_port_open(p) for p in (5000, 5001)):
            break
        time.sleep(0.25)
    time.sleep(0.5)
    print("[OK] Previous instances stopped and COM/Camera/Ports released.")


def check_camera() -> bool:
    import cv2

    devices = []
    _co_init()
    try:
        from pygrabber.dshow_graph import FilterGraph
        devices = FilterGraph().get_input_devices()
        print(f"[INFO] DirectShow Cameras: {list(enumerate(devices))}")
    except Exception as e:
        print(f"[WARN] DirectShow enumeration note: {e}")

    excluded = (
        "moto", "phone", "virtual", "obs", "snap", "droid",
        "iriun", "epoc", "splitcam", "manycam", "smart connect",
    )
    usb_idx = None
    for i, name in enumerate(devices):
        low = name.lower()
        if any(bad in low for bad in excluded):
            continue
        if "hd" in low or "usb" in low:
            usb_idx = i
            break
    if usb_idx is None:
        for i, name in enumerate(devices):
            if not any(bad in name.lower() for bad in excluded) and i > 0:
                usb_idx = i
                break
    if usb_idx is None:
        usb_idx = 0 if devices else 1

    usb_name = devices[usb_idx] if 0 <= usb_idx < len(devices) else f"Index {usb_idx}"
    cap = cv2.VideoCapture(usb_idx, cv2.CAP_DSHOW)
    ok, frame = (cap.read() if cap.isOpened() else (False, None))
    cap.release()
    time.sleep(0.35)

    if ok and frame is not None:
        print(f"[OK] Camera Detected & Verified: Index {usb_idx} ('{usb_name}') -> {frame.shape[1]}x{frame.shape[0]}")
        return True

    print(f"[WARN] Camera Index {usb_idx} ('{usb_name}') busy/absent; server watchdog will retry.")
    return False


def check_arduino() -> bool:
    import serial
    import serial.tools.list_ports

    ports = list(serial.tools.list_ports.comports())
    print(f"[INFO] Serial Ports: {[p.device for p in ports]}")

    uno_port = None
    for p in ports:
        desc = (p.description + " " + p.hwid).upper()
        if any(k in desc for k in ("VID_0403", "ARDUINO", "USB SERIAL", "CH340", "UNO")):
            uno_port = p.device
            break
    if uno_port is None and any(p.device == "COM4" for p in ports):
        uno_port = "COM4"
    elif uno_port is None and ports:
        uno_port = ports[0].device

    if not uno_port:
        print("[WARN] No Arduino COM port found; server watchdog will auto-connect on plug-in.")
        return False

    ok = False
    try:
        s = serial.Serial(uno_port, 9600, timeout=0.5)
        time.sleep(2.1)
        s.read_all()
        s.write(b"PING\n")
        time.sleep(0.25)
        resp = s.read_all().decode(errors="ignore")
        ok = ("PONG" in resp) or ("SYSTEM_READY" in resp)
        if ok:
            s.write(b"CHECK\n")
            time.sleep(0.25)
            chk = s.read_all().decode(errors="ignore").strip()
            print(f"[OK] Arduino Ready on {uno_port} -> {chk}")
        else:
            print(f"[!] Unexpected firmware on {uno_port} (resp={resp.strip()!r})")
        s.close()
        time.sleep(0.6)
    except Exception as e:
        print(f"[WARN] Serial probe on {uno_port}: {e}")

    if not ok:
        hex_p = os.path.join(BASE_DIR, "arduino", "pan_tracker", "pan_tracker.hex")
        avrd = os.path.expandvars(r"%LOCALAPPDATA%\Arduino15\packages\arduino\tools\avrdude\8.0.0-arduino1\bin\avrdude.exe")
        avrc = os.path.expandvars(r"%LOCALAPPDATA%\Arduino15\packages\arduino\tools\avrdude\8.0.0-arduino1\etc\avrdude.conf")
        if os.path.exists(hex_p) and os.path.exists(avrd):
            print(f"[*] Flashing pan_tracker.hex onto {uno_port}...")
            res = subprocess.run(
                [avrd, "-C", avrc, "-p", "atmega328p", "-c", "arduino", "-P", uno_port, "-b", "115200", "-D", "-U", f"flash:w:{hex_p}:i"],
                check=False,
            )
            ok = (res.returncode == 0)
            time.sleep(0.6)

    return ok


def launch_server():
    out_log = open(os.path.join(BASE_DIR, "cyberhub.log"), "w", encoding="utf-8")
    err_log = open(os.path.join(BASE_DIR, "cyberhub_err.log"), "w", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    proc = subprocess.Popen(
        [sys.executable, "-u", "app.py"],
        cwd=BASE_DIR,
        stdout=out_log,
        stderr=err_log,
        stdin=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )
    print(f"[OK] Launched app.py in background (PID {proc.pid})")


def wait_for_server(timeout_sec: int = 55) -> bool:
    port_file = os.path.join(BASE_DIR, "active_port.txt")
    port = "5000"
    data = {}
    start_t = time.time()
    deadline = start_t + timeout_sec
    last_good = False

    while time.time() < deadline:
        try:
            if os.path.exists(port_file):
                port = open(port_file, encoding="utf-8").read().strip() or "5000"
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1.5) as r:
                data = json.loads(r.read().decode())
            last_good = True
            cam_ready = int(data.get("fps", 0)) > 0
            ard_ready = bool(data.get("arduino_connected", False))
            if cam_ready and (ard_ready or (time.time() - start_t) > 12.0):
                break
        except Exception:
            pass
        time.sleep(0.8)

    if not last_good:
        print("[ERROR] Server did not respond within 35s. Inspect cyberhub_err.log.")
        return False

    print(f"[OK] Dashboard LIVE  : http://127.0.0.1:{port}")
    print(f"     Arduino Status  : {data.get('arduino_status')}")
    print(f"     Detected Camera : Index {data.get('camera_idx')} ({data.get('camera_name')}) @ {data.get('fps')} FPS")
    print(f"     Input Mode      : {data.get('gesture_pattern')}")
    return True


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode == "stop":
        stop_existing()
    elif mode == "camera":
        check_camera()
    elif mode == "arduino":
        check_arduino()
    elif mode == "launch":
        launch_server()
        sys.exit(0 if wait_for_server() else 1)
    elif mode == "wait":
        sys.exit(0 if wait_for_server() else 1)
    else:
        stop_existing()
        check_camera()
        check_arduino()
