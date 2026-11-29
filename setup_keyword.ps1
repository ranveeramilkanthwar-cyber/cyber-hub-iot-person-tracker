# Script to install global keywords for CYBER-HUB
$ErrorActionPreference = "SilentlyContinue"

$targetDir = "M:\ppl tracker IOT"
$scriptContent = @"
@echo off
cd /d "$targetDir"
call "$targetDir\run.bat"
"@

# 1. Place in Python Scripts (in PATH)
$pythonScripts = "C:\Users\ranve\AppData\Local\Programs\Python\Python311\Scripts"
if (Test-Path $pythonScripts) {
    Set-Content -Path "$pythonScripts\tracker.bat" -Value $scriptContent -Force
    Set-Content -Path "$pythonScripts\cyberhub.bat" -Value $scriptContent -Force
    Set-Content -Path "$pythonScripts\ppltracker.bat" -Value $scriptContent -Force
    Write-Host "[+] Created global commands in $pythonScripts" -ForegroundColor Green
}

# 2. Place in .local\bin (in PATH)
$localBin = "C:\Users\ranve\.local\bin"
if (!(Test-Path $localBin)) { New-Item -ItemType Directory -Path $localBin -Force | Out-Null }
Set-Content -Path "$localBin\tracker.bat" -Value $scriptContent -Force
Set-Content -Path "$localBin\cyberhub.bat" -Value $scriptContent -Force
Set-Content -Path "$localBin\ppltracker.bat" -Value $scriptContent -Force
Write-Host "[+] Created global commands in $localBin" -ForegroundColor Green

# 3. Add to PowerShell Profiles
$profileBlock = @"

# --- CYBER-HUB AI PERSON TRACKER KEYWORDS ---
function tracker {
    Set-Location '$targetDir'
    & '$targetDir\run.bat'
}
function cyberhub {
    Set-Location '$targetDir'
    & '$targetDir\run.bat'
}
function ppltracker {
    Set-Location '$targetDir'
    & '$targetDir\run.bat'
}
# --------------------------------------------
"@

$profilePaths = @(
    "C:\Users\ranve\OneDrive\Documents\WindowsPowerShell\Microsoft.PowerShell_profile.ps1",
    "C:\Users\ranve\Documents\WindowsPowerShell\Microsoft.PowerShell_profile.ps1",
    "C:\Users\ranve\OneDrive\Documents\PowerShell\Microsoft.PowerShell_profile.ps1",
    "C:\Users\ranve\Documents\PowerShell\Microsoft.PowerShell_profile.ps1"
)

foreach ($prof in $profilePaths) {
    $parent = Split-Path $prof -Parent
    if (!(Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    if (Test-Path $prof) {
        $existing = Get-Content $prof -Raw
        if ($existing -notmatch "CYBER-HUB") {
            Add-Content -Path $prof -Value $profileBlock
            Write-Host "[+] Appended keywords to profile: $prof" -ForegroundColor Green
        } else {
            Write-Host "[*] Keywords already present in profile: $prof" -ForegroundColor Yellow
        }
    } else {
        Set-Content -Path $prof -Value $profileBlock
        Write-Host "[+] Created profile with keywords: $prof" -ForegroundColor Green
    }
}

Write-Host ""
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "  GLOBAL KEYWORDS SUCCESSFULLY CONFIGURED!" -ForegroundColor Cyan
Write-Host "  You can now type any of these anywhere in PowerShell or CMD:" -ForegroundColor White
Write-Host "    -> tracker" -ForegroundColor Yellow
Write-Host "    -> cyberhub" -ForegroundColor Yellow
Write-Host "    -> ppltracker" -ForegroundColor Yellow
Write-Host "======================================================================" -ForegroundColor Cyan
