# CYBER-HUB // Offline Launcher for PowerShell
Set-Location -Path $PSScriptRoot

Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "  CYBER-HUB // AI PERSON TRACKER & ROOM IOT [100% OFFLINE]" -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host ""

$portActive = (Get-NetTCPConnection -LocalPort 5000 -ErrorAction SilentlyContinue)

if ($portActive) {
    Write-Host "[*] Cyber-Hub is ALREADY running in the background!" -ForegroundColor Green
} else {
    Write-Host "[*] Starting Cyber-Hub AI Engine in background..." -ForegroundColor Yellow
    Start-Process -FilePath "python" -ArgumentList "app.py" -WindowStyle Hidden
    Start-Sleep -Seconds 3
}

Write-Host ""
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "  [+] LOCALHOST DASHBOARD LINK:" -ForegroundColor Green
Write-Host "      http://127.0.0.1:5000" -ForegroundColor White
Write-Host ""
Write-Host "  [+] Hardware Auto-Detect:" -ForegroundColor Gray
Write-Host "      - USB HD Camera on SG90 Servo (Auto Hot-Plug)" -ForegroundColor Gray
Write-Host "      - Arduino Uno on COM Port (Auto-Connect)" -ForegroundColor Gray
Write-Host "  [+] Completely Offline (Zero internet required)" -ForegroundColor Gray
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host ""

Start-Process "http://127.0.0.1:5000"
