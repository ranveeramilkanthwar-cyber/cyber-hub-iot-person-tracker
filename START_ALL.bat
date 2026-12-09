@echo off
title CYBER-HUB // ALL-IN-ONE VERIFIER ^& LAUNCHER
cd /d "%~dp0"
cls
echo ==============================================================================
echo   CYBER-HUB // FULL HARDWARE CHECK + CAMERA DETECT + DASHBOARD LAUNCHER
echo   Arduino Uno (D2 Touch + D5/D6 LEDs + Servo D9) + USB Camera + Web HUD
echo ==============================================================================
echo.

echo [1/6] Locating verified Python interpreter and stopping stale app.py...
set "PY_EXE="
for %%P in ("%LOCALAPPDATA%\python\pythoncore-3.15-64\python.exe" "%LOCALAPPDATA%\Programs\Python\Python315\python.exe" "%LOCALAPPDATA%\Programs\Python\Python311\python.exe") do (
    if not defined PY_EXE if exist "%%~P" set "PY_EXE=%%~P"
)
if not defined PY_EXE (
    python -c "import sys" >nul 2>&1
    if %ERRORLEVEL% EQU 0 set "PY_EXE=python"
)
if not defined PY_EXE set "PY_EXE=py"
echo [INFO] Using Python: "%PY_EXE%"
"%PY_EXE%" "%~dp0hardware_preflight.py" stop
echo.

echo [2/6] Verifying Python environment ^& required packages...
"%PY_EXE%" -c "import cv2, ultralytics, serial, flask, torch, pygrabber, comtypes" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [*] Installing missing Python packages from requirements.txt...
    "%PY_EXE%" -m pip install -r requirements.txt pygrabber comtypes
    if %ERRORLEVEL% NEQ 0 (
        echo [ERROR] Python package installation failed!
        exit /b 1
    )
)
echo [OK] Python dependencies verified.
echo.

echo [3/6] Detecting USB Camera ^& DirectShow devices...
"%PY_EXE%" "%~dp0hardware_preflight.py" camera
echo.

echo [4/6] Checking Arduino Uno COM port, firmware ^& pin connections...
"%PY_EXE%" "%~dp0hardware_preflight.py" arduino
echo.

echo [5/6] Starting AI Tracker, Finger Gesture ^& Dashboard Server in background...
"%PY_EXE%" "%~dp0hardware_preflight.py" launch
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Server startup failed! Inspect cyberhub_err.log.
    exit /b 1
)

set PORT=5000
if exist active_port.txt set /p PORT=<active_port.txt

echo.
echo [6/6] Launching Live Dashboard automatically in browser: http://127.0.0.1:%PORT%
echo ==============================================================================
echo   ALL SYSTEMS CHECKED ^& RUNNING OFFLINE IN BACKGROUND
echo   Touch D2 (1..9+ taps, 1.5s reset) + Camera (1..5 fingers) active!
echo ==============================================================================
start "" "http://127.0.0.1:%PORT%"
ping 127.0.0.1 -n 3 >nul
exit /b 0
