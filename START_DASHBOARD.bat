@echo off
title AI People-Tracking ^& Smart Room IoT Hub (Zero-Lag)
cd /d "%~dp0"
cls
echo ==============================================================================
echo    AI PEOPLE-TRACKING, SAFETY ^& SMART ROOM IOT HUB
echo    Brain: YOLOv11 + Multi-Threaded OpenCV Engine + Flask HUD Dashboard
echo    Muscle: Arduino Uno R3 (COM4) + SG90 Servo + Pin 13 LED + D7 Buzzer + D8 Relay
echo ==============================================================================
echo.
echo [1/2] Verifying Python Environment ^& Dependencies...
python -m pip install -q -r requirements.txt

echo.
echo [2/2] Launching AI People-Tracking IoT Engine...
python app.py

pause
