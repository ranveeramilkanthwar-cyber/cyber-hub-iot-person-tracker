@echo off
title Upload Pan Tracker Firmware to Arduino Uno (COM4)
cd /d "%~dp0"
cls
echo ==============================================================================
echo    ARDUINO UNO R3 HIGH-PERFORMANCE FIRMWARE UPLOADER
echo ==============================================================================
echo.

:: Automatically check if Python app is running and release COM4
set RESTART_SERVER=0
netstat -ano | findstr :5000 >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo [*] Active Cyber-Hub server detected on port 5000.
    echo [*] Temporarily releasing COM4 for clean firmware flash...
    powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 5000 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
    set RESTART_SERVER=1
    ping 127.0.0.1 -n 2 >nul
)

echo.
echo [*] Compiling sketch with arduino-cli...
"C:\Users\ranve\AppData\Local\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe" compile --fqbn arduino:avr:uno "%~dp0arduino\pan_tracker"
if %errorlevel% neq 0 (
    echo [ERROR] Compilation failed!
    pause
    exit /b %errorlevel%
)

echo.
echo [*] Uploading to Arduino Uno on COM4...
"C:\Users\ranve\AppData\Local\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe" upload -p COM4 --fqbn arduino:avr:uno "%~dp0arduino\pan_tracker"
if %errorlevel% equ 0 (
    echo.
    echo ==============================================================================
    echo    SUCCESS! Arduino Firmware Uploaded Successfully to COM4!
    echo    Servo horn centered at 90 degrees.
    echo    Zero-allocation non-blocking serial engine active.
    echo ==============================================================================
) else (
    echo.
    echo [FAILED] Upload failed. Please replug the Arduino USB cable and try again.
)

if "%RESTART_SERVER%"=="1" (
    echo.
    echo [*] Re-launching Cyber-Hub AI Engine...
    powershell -NoProfile -Command "Start-Process python -ArgumentList 'app.py' -WindowStyle Hidden -WorkingDirectory '%~dp0'"
    ping 127.0.0.1 -n 3 >nul
    echo [*] Cyber-Hub reconnected on http://127.0.0.1:5000
)

echo.
pause
