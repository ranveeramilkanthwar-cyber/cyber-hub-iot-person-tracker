@echo off
title Upload Pan Tracker Firmware to Arduino Uno (COM4)
cd /d "%~dp0"
cls
echo ==============================================================================
echo    ARDUINO UNO R3 FIRMWARE UPLOADER (Pan Tracker Servo Hub)
echo ==============================================================================
echo.
echo [NOTE] If you see "Access is denied" on COM4:
echo 1. Unplug the Arduino USB cable from your PC for 2 seconds.
echo 2. Plug it back into the USB port.
echo 3. Press any key in this window to upload!
echo.
pause

echo.
echo Compiling sketch...
"C:\Users\ranve\AppData\Local\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe" compile --fqbn arduino:avr:uno "%~dp0arduino\pan_tracker"
if %errorlevel% neq 0 (
    echo [ERROR] Compilation failed!
    pause
    exit /b %errorlevel%
)

echo.
echo Uploading to Arduino Uno on COM4...
"C:\Users\ranve\AppData\Local\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe" upload -p COM4 --fqbn arduino:avr:uno "%~dp0arduino\pan_tracker"
if %errorlevel% equ 0 (
    echo.
    echo ==============================================================================
    echo    SUCCESS! Arduino Firmware Uploaded Successfully to COM4!
    echo    Servo horn will center at 90 degrees.
    echo ==============================================================================
) else (
    echo.
    echo [FAILED] Upload failed. Please replug the Arduino USB cable and try again.
)

pause
