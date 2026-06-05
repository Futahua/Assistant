# install.ps1 - Browser Automation Installer & Setup

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

# 1. Directories setup
Write-Host "Creating session profiles and screenshot directories..." -ForegroundColor Cyan
$profilesDir = Join-Path $scriptDir "profiles"
$sessionsDir = Join-Path $scriptDir "sessions"
$screenshotsDir = Join-Path $scriptDir "screenshots"

New-Item -ItemType Directory -Force -Path $profilesDir | Out-Null
New-Item -ItemType Directory -Force -Path $sessionsDir | Out-Null
New-Item -ItemType Directory -Force -Path $screenshotsDir | Out-Null

# Add directories to gitignore if not already present
$parentDir = Split-Path -Parent $scriptDir
$grandParentDir = Split-Path -Parent $parentDir
$gitignorePath = Join-Path $grandParentDir ".gitignore"

if (Test-Path $gitignorePath) {
    Write-Host "Updating root .gitignore for session/profile data..." -ForegroundColor Cyan
    $ignores = @(
        "discord/browser-automation/profiles/*",
        "discord/browser-automation/sessions/*.json",
        "discord/browser-automation/screenshots/*.png",
        "discord/browser-automation/session_health.json"
    )
    $currentContent = Get-Content $gitignorePath
    foreach ($ignore in $ignores) {
        if ($currentContent -notcontains $ignore) {
            Add-Content $gitignorePath "`n$ignore"
        }
    }
}

# 2. Install dependencies for Discord Bridge
$bridgeDir = Join-Path $parentDir "discord-bridge"
$bridgeVenv = Join-Path $bridgeDir ".venv"
Write-Host "Installing dependencies in discord-bridge virtual environment..." -ForegroundColor Cyan
if (Test-Path $bridgeVenv) {
    $bridgePip = Join-Path $bridgeVenv "Scripts\pip.exe"
    $bridgePython = Join-Path $bridgeVenv "Scripts\python.exe"
    & $bridgePip install -r (Join-Path $bridgeDir "requirements.txt")
    Write-Host "Downloading Playwright Chromium binary for discord-bridge..." -ForegroundColor Cyan
    & $bridgePython -m playwright install chromium
} else {
    Write-Warning "discord-bridge venv not found at $bridgeVenv!"
}

# 3. Install dependencies for Discord OpenClaw
$openclawDir = Join-Path $parentDir "discord-openclaw"
$openclawVenv = Join-Path $openclawDir ".venv"
Write-Host "Installing dependencies in discord-openclaw virtual environment..." -ForegroundColor Cyan
if (Test-Path $openclawVenv) {
    $openclawPip = Join-Path $openclawVenv "Scripts\pip.exe"
    $openclawPython = Join-Path $openclawVenv "Scripts\python.exe"
    
    # Update requirements.txt of openclaw to also match
    $openclawReq = Join-Path $openclawDir "requirements.txt"
    $reqContent = Get-Content $openclawReq
    if ($reqContent -notcontains "playwright") {
        Add-Content $openclawReq "`nplaywright>=1.42.0"
        Add-Content $openclawReq "`naiofiles>=24.1.0"
    }
    
    & $openclawPip install -r $openclawReq
    Write-Host "Downloading Playwright Chromium binary for discord-openclaw..." -ForegroundColor Cyan
    & $openclawPython -m playwright install chromium
} else {
    Write-Warning "discord-openclaw venv not found at $openclawVenv!"
}

# 4. Smoke Test
Write-Host "Running Playwright smoke test..." -ForegroundColor Cyan
if (Test-Path $bridgeVenv) {
    $bridgePython = Join-Path $bridgeVenv "Scripts\python.exe"
    $testScript = @"
import asyncio
from playwright.async_api import async_playwright

async def main():
    print("Launching headless Chromium...")
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        print("Navigating to google.com...")
        await page.goto("https://www.google.com")
        title = await page.title()
        print(f"SUCCESS: Page title is '{title}'")
        await browser.close()

if __name__ == '__main__':
    asyncio.run(main())
"@
    $tempFile = Join-Path $scriptDir "smoke_test_temp.py"
    Set-Content -Path $tempFile -Value $testScript
    try {
        & $bridgePython $tempFile
        Write-Host "Playwright setup is verified and WORKING!" -ForegroundColor Green
    } catch {
        Write-Error "Playwright smoke test failed: $_"
    } finally {
        if (Test-Path $tempFile) {
            Remove-Item $tempFile
        }
    }
}
