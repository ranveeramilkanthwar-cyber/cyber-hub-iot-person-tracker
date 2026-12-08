@echo off
title CYBER-HUB // ALL-IN-ONE LAUNCHER (Arduino + Camera + AI HUD)
cd /d "%~dp0"
cls
echo ==============================================================================
echo   CYBER-HUB // ALL-IN-ONE OFFLINE SYSTEM LAUNCHER
echo   Arduino Uno (Touch D2 + LEDs D5/D6 + Servo D9) + USB Camera + Web HUD
echo ==============================================================================
echo.

echo [1/5] Releasing any previous app.py background instance...
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*app.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
ping 127.0.0.1 -n 2 >nul

echo [2/5] Verifying Python packages (offline check)...
python -c "import cv2, ultralytics, serial, flask, torch" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [*] Installing missing Python packages from requirements.txt...
    python -m pip install -r requirements.txt
    if %ERRORLEVEL% NEQ 0 (
        echo [ERROR] Python dependency installation failed!
        pause
        exit /b 1
    )
)
echo [OK] Python vision ^& serial packages ready.
echo.

echo [3/5] Checking Arduino Uno connection ^& firmware...
python -c "import os, time, subprocess, serial, serial.tools.list_ports; ports = list(serial.tools.list_ports.comports()); uno = next((p.device for p in ports if any(k in (p.description + ' ' + p.hwid).upper() for k in ['VID_0403','ARDUINO','USB SERIAL','CH340','UNO'])), 'COM4' if any(p.device=='COM4' for p in ports) else (ports[0].device if ports else None)); print('[INFO] Detected serial ports:', [p.device for p in ports]); ok=False; s=None; exec('if uno:\n try:\n  s=serial.Serial(uno,9600,timeout=0.5); time.sleep(2.1); s.read_all(); s.write(b\"PING\\n\"); time.sleep(0.35); resp=s.read_all().decode(errors=\"ignore\"); ok=(\"PONG\" in resp or \"SYSTEM_READY\" in resp); s.close(); print(f\"[OK] Arduino responded on {uno}\" if ok else f\"[!] Arduino on {uno} needs pan_tracker firmware (resp={resp.strip()!r})\")\n except Exception as e:\n  print(f\"[!] Serial probe note on {uno}: {e}\")'); hex_p=r'arduino\pan_tracker\pan_tracker.hex'; avrd=os.path.expandvars(r'%LOCALAPPDATA%\Arduino15\packages\arduino\tools\avrdude\8.0.0-arduino1\bin\avrdude.exe'); avrc=os.path.expandvars(r'%LOCALAPPDATA%\Arduino15\packages\arduino\tools\avrdude\8.0.0-arduino1\etc\avrdude.conf'); exec('if uno and not ok and os.path.exists(hex_p) and os.path.exists(avrd):\n print(f\"[*] Flashing pan_tracker.hex onto {uno}...\"); subprocess.run([avrd,\"-C\",avrc,\"-p\",\"atmega328p\",\"-c\",\"arduino\",\"-P\",uno,\"-b\",\"115200\",\"-D\",\"-U\",f\"flash:w:{hex_p}:i\"], check=False)')"
echo.

echo [4/5] Starting Cyber-Hub AI Engine ^& Camera Tracker in background...
powershell -NoProfile -Command "Start-Process python -ArgumentList '-u','app.py' -WindowStyle Hidden -WorkingDirectory '%~dp0' -RedirectStandardOutput '%~dp0cyberhub.log' -RedirectStandardError '%~dp0cyberhub_err.log'"

python -c "import os, time, json, urllib.request; port='5000'; ready=False; data={}; deadline=time.time()+30; exec('while time.time()<deadline:\n try:\n  port=open(\"active_port.txt\").read().strip() if os.path.exists(\"active_port.txt\") else \"5000\"\n  with urllib.request.urlopen(f\"http://127.0.0.1:{port}/api/status\", timeout=1.5) as r:\n   data=json.loads(r.read().decode()); ready=True; break\n except Exception:\n  time.sleep(0.8)\nprint(f\"[OK] Server LIVE on http://127.0.0.1:{port}\" if ready else \"[ERROR] Server did not respond within 30s - check cyberhub_err.log\")\nif ready:\n print(f\"     Arduino : {data.get(\x27arduino_status\x27)}\")\n print(f\"     Camera  : Index {data.get(\x27camera_idx\x27)} ({data.get(\x27camera_name\x27)})\")\n print(f\"     Touch/AI: {data.get(\x27gesture_pattern\x27)}\")\n')"
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Startup check failed. Inspect cyberhub_err.log.
    pause
    exit /b 1
)

set PORT=5000
if exist active_port.txt set /p PORT=<active_port.txt

echo.
echo [5/5] Opening Live Web HUD: http://127.0.0.1:%PORT%
echo ==============================================================================
echo   ALL SYSTEMS RUNNING IN BACKGROUND (100%% OFFLINE)
echo   Touch D2 (1..9+ taps, 1.5s hold reset) + Camera (1..5 fingers) active!
echo ==============================================================================
start "" "http://127.0.0.1:%PORT%"
ping 127.0.0.1 -n 3 >nul
exit /b 0
