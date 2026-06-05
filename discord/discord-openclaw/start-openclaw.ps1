$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $ScriptDir

# Find Python
$Python = if (Get-Command "python3" -ErrorAction SilentlyContinue) { "python3" } else { "python" }

# Create venv if missing
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "[start-openclaw.ps1] Creating venv..."
    & $Python -m venv .venv
    if (-not $?) { throw "Failed to create venv" }
}

# Install deps
Write-Host "[start-openclaw.ps1] Installing dependencies..."
& ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
if (-not $?) { throw "Failed to install dependencies" }

# Start bot
Write-Host "[start-openclaw.ps1] Starting OpenClaw..."
& ".venv\Scripts\python.exe" main.py
