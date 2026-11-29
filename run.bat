@echo off
title CYBER-HUB // AI Person Tracker ^& Counter
cd /d "%~dp0"

echo ======================================================================
echo   CYBER-HUB // AI PERSON TRACKER ^& ROOM IOT [100%% OFFLINE]
echo ======================================================================
echo.

set PORT=5000
if exist active_port.txt set /p PORT=<active_port.txt

:: Check if server is already running on the active port
netstat -ano | findstr :%PORT% >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo [*] Cyber-Hub is ALREADY running in the background!
) else (
    echo [*] Starting Cyber-Hub AI Engine in background...
    powershell -NoProfile -Command "Start-Process python -ArgumentList 'app.py' -WindowStyle Hidden -WorkingDirectory '%~dp0'"
    ping 127.0.0.1 -n 4 >nul
    if exist active_port.txt set /p PORT=<active_port.txt
)

echo.
echo ======================================================================
echo   [+] LOCALHOST DASHBOARD LINK:
echo       http://127.0.0.1:%PORT%
echo.
echo   [+] Hardware Auto-Detect:
echo       - USB HD Camera on SG90 Servo (Active)
echo       - Arduino Uno Auto-Detect on COM port (Active)
echo   [+] Completely Offline (Zero internet required)
echo ======================================================================
echo.

:: Automatically open default web browser
start http://127.0.0.1:%PORT%

exit /b 0
