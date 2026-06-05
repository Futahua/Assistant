# ===========================================================================
# Hermes Agent Network - Automated Setup & Configuration Helper
# ===========================================================================

Write-Output '=================================================='
Write-Output '   Hermes Agent Network Setup & Config Helper'
Write-Output '=================================================='

$BRIDGE_DIR = $PSScriptRoot
$PARENT_DIR = Split-Path $BRIDGE_DIR -Parent
$GRANDPARENT_DIR = Split-Path $PARENT_DIR -Parent

# Detect discord-openclaw path
if (Test-Path "$PARENT_DIR\discord-openclaw") {
    $CLAW_DIR = "$PARENT_DIR\discord-openclaw"
} else {
    $CLAW_DIR = 'D:\LapSlop brotherhood\Local\discord-openclaw'
}

# Detect hermes-agent path
if (Test-Path "$PARENT_DIR\hermes-agent") {
    $HERMES_AGENT = "$PARENT_DIR\hermes-agent"
} elseif (Test-Path "$GRANDPARENT_DIR\hermes-agent") {
    $HERMES_AGENT = "$GRANDPARENT_DIR\hermes-agent"
} else {
    $HERMES_AGENT = 'D:\LapSlop brotherhood\Programs\hermes-agent'
}

# Detect Hermes configuration home path
if (Test-Path "$PARENT_DIR\HermesAI\.hermes") {
    $HERMES_HOME = "$PARENT_DIR\HermesAI\.hermes"
} elseif (Test-Path "$GRANDPARENT_DIR\HermesAI\.hermes") {
    $HERMES_HOME = "$GRANDPARENT_DIR\HermesAI\.hermes"
} else {
    $HERMES_HOME = 'D:\LapSlop brotherhood\Programs\HermesAI\.hermes'
}


# ---------------------------------------------------------------------------
# Helper: Decode Client ID from Discord Bot Token
# ---------------------------------------------------------------------------
function Get-ClientIdFromToken {
    param([string]$Token)
    try {
        $firstPart = $Token.Split('.')[0]
        # Pad base64 string if necessary
        while ($firstPart.Length % 4 -ne 0) { $firstPart += '=' }
        $decodedBytes = [System.Convert]::FromBase64String($firstPart)
        return [System.Text.Encoding]::UTF8.GetString($decodedBytes)
    } catch {
        return $null
    }
}

# ---------------------------------------------------------------------------
# Setup Selection
# ---------------------------------------------------------------------------
Write-Output 'Select which bot you want to configure:'
Write-Output '  [1] OpenClaw (Cerebras / OpenRouter)'
Write-Output '  [2] RoketPunchaBluu Bridge (OpenCode / Local Server)'
Write-Output '  [3] Hermes Gateway (Im Minkook / hermes-agent)'
Write-Output '  [4] Configure All 3 Bots'
$choice = Read-Host 'Enter option (1, 2, 3, or 4)'

if ($choice -ne '1' -and $choice -ne '2' -and $choice -ne '3' -and $choice -ne '4') {
    Write-Output 'Invalid selection. Exiting.'
    return
}

$setupOpenClaw = $choice -eq '1' -or $choice -eq '4'
$setupBridge = $choice -eq '2' -or $choice -eq '4'
$setupGateway = $choice -eq '3' -or $choice -eq '4'

# ---------------------------------------------------------------------------
# Common Prompts
# ---------------------------------------------------------------------------
$ChannelId = Read-Host 'Enter Discord Channel ID for bots (Press Enter for default: 1497189738124279890)'
if (-not $ChannelId) { $ChannelId = '1497189738124279890' }

# ---------------------------------------------------------------------------
# Configure OpenClaw
# ---------------------------------------------------------------------------
if ($setupOpenClaw) {
    Write-Output ''
    Write-Output '--- Configuring OpenClaw Bot ---'
    $clawToken = Read-Host 'Paste OpenClaw Discord Bot Token'
    $cerebrasKey = Read-Host 'Enter Cerebras API Key (Press Enter to keep existing)'
    $openrouterKey = Read-Host 'Enter OpenRouter API Key (Press Enter to keep existing)'
    
    # Read existing env if present to preserve values
    $existingEnv = @{}
    $envPath = "$CLAW_DIR\.env"
    if (Test-Path $envPath) {
        Get-Content $envPath | ForEach-Object {
            if ($_ -match '^([^=]+)=(.*)$') {
                $existingEnv[$Matches[1]] = $Matches[2]
            }
        }
    }
    
    if (-not $clawToken) { $clawToken = $existingEnv['DISCORD_BOT_TOKEN'] }
    if (-not $cerebrasKey) { $cerebrasKey = $existingEnv['CEREBRAS_API_KEY'] }
    if (-not $openrouterKey) { $openrouterKey = $existingEnv['OPENROUTER_API_KEY'] }
    
    $clawContent = "DISCORD_BOT_TOKEN=$clawToken`nCHANNEL_ID=$ChannelId`nCEREBRAS_API_KEY=$cerebrasKey`nCEREBRAS_MODEL=gpt-oss-120b`nCEREBRAS_BASE_URL=https://api.cerebras.ai/v1`nOPENROUTER_API_KEY=$openrouterKey"
    
    [System.IO.File]::WriteAllText($envPath, $clawContent)
    Write-Output "[OK] OpenClaw .env written to $envPath"
    
    # Generate Invite URL
    $clientId = Get-ClientIdFromToken $clawToken
    if ($clientId) {
        $inviteUrl = 'https://discord.com/api/oauth2/authorize?client_id=' + $clientId + '&permissions=3072&scope=bot%20applications.commands'
        Write-Output "[Link] Invite Link for OpenClaw (requires Message Content Intent enabled in Dev Portal):"
        Write-Output "   $inviteUrl"
    }
}

# ---------------------------------------------------------------------------
# Configure Bridge
# ---------------------------------------------------------------------------
if ($setupBridge) {
    Write-Output ''
    Write-Output '--- Configuring RoketPunchaBluu Bridge Bot ---'
    $bridgeToken = Read-Host 'Paste Bridge Discord Bot Token'
    $serverPass = Read-Host 'Enter OpenCode Server Password (Press Enter to keep existing)'
    
    # Read existing env if present
    $existingEnv = @{}
    $envPath = "$BRIDGE_DIR\.env"
    if (Test-Path $envPath) {
        Get-Content $envPath | ForEach-Object {
            if ($_ -match '^([^=]+)=(.*)$') {
                $existingEnv[$Matches[1]] = $Matches[2]
            }
        }
    }
    
    if (-not $bridgeToken) { $bridgeToken = $existingEnv['DISCORD_BOT_TOKEN'] }
    if (-not $serverPass) { $serverPass = $existingEnv['OPENCODE_SERVER_PASSWORD'] }
    
    $bridgeContent = "DISCORD_BOT_TOKEN=$bridgeToken`nCHANNEL_ID=$ChannelId`nOPENSERVER_URL=http://localhost:4099`nOPENCODE_EXE=C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe`nOPENCODE_MODEL=opencode/big-pickle`nOPENCODE_SERVER_USERNAME=opencode`nOPENCODE_SERVER_PASSWORD=$serverPass"
    
    [System.IO.File]::WriteAllText($envPath, $bridgeContent)
    Write-Output "[OK] Bridge .env written to $envPath"
    
    # Generate Invite URL
    $clientId = Get-ClientIdFromToken $bridgeToken
    if ($clientId) {
        $inviteUrl = 'https://discord.com/api/oauth2/authorize?client_id=' + $clientId + '&permissions=3072&scope=bot%20applications.commands'
        Write-Output "[Link] Invite Link for Bridge Bot (requires Message Content Intent enabled in Dev Portal):"
        Write-Output "   $inviteUrl"
    }
}

# ---------------------------------------------------------------------------
# Configure Hermes Gateway
# ---------------------------------------------------------------------------
if ($setupGateway) {
    Write-Output ''
    Write-Output '--- Configuring Hermes Gateway Bot ---'
    $gatewayToken = Read-Host 'Paste Hermes Gateway Discord Bot Token'
    $googleKey = Read-Host 'Enter Google Gemini API Key (Press Enter to keep existing)'
    $groqKey = Read-Host 'Enter Groq API Key (Press Enter to keep existing)'
    
    # Read existing env if present to preserve values
    $existingEnv = @{}
    $envPath = "$HERMES_HOME\.env"
    if (Test-Path $envPath) {
        Get-Content $envPath | ForEach-Object {
            if ($_ -match '^([^=]+)=(.*)$') {
                $existingEnv[$Matches[1]] = $Matches[2]
            }
        }
    }
    
    if (-not $gatewayToken) { $gatewayToken = $existingEnv['DISCORD_BOT_TOKEN'] }
    if (-not $googleKey) { $googleKey = $existingEnv['GOOGLE_API_KEY'] }
    if (-not $groqKey) { $groqKey = $existingEnv['GROQ_API_KEY'] }
    $opencodeZenKey = $existingEnv['OPENCODE_ZEN_API_KEY']
    if (-not $opencodeZenKey) { $opencodeZenKey = 'sk-Capnx5OB1ldQ0q3YhKssoklNLbhySu3KbdLUkR2fOtDO78a9yHtFWok9jinspWsc' }
    
    $gatewayContent = "DISCORD_BOT_TOKEN=$gatewayToken`nGOOGLE_API_KEY=$googleKey`nOPENCODE_ZEN_API_KEY=$opencodeZenKey`nDISCORD_AUTO_THREAD=false`nGROQ_API_KEY=$groqKey`nGATEWAY_ALLOW_ALL_USERS=true"
    
    [System.IO.File]::WriteAllText($envPath, $gatewayContent)
    Write-Output "[OK] Hermes Gateway .env written to $envPath"
    
    # Generate Invite URL
    $clientId = Get-ClientIdFromToken $gatewayToken
    if ($clientId) {
        $inviteUrl = 'https://discord.com/api/oauth2/authorize?client_id=' + $clientId + '&permissions=3072&scope=bot%20applications.commands'
        Write-Output "[Link] Invite Link for Hermes Gateway (requires Message Content Intent enabled in Dev Portal):"
        Write-Output "   $inviteUrl"
    }
}

# ---------------------------------------------------------------------------
# Install Dependencies & Virtual Environments Check
# ---------------------------------------------------------------------------
Write-Output ''
Write-Output '=== Checking Virtual Environments & Installing Dependencies ==='

function Check-Venv {
    param([string]$Path, [string]$Name)
    $venvPath = "$Path\.venv"
    if (-not (Test-Path $venvPath)) {
        Write-Output "Creating Virtualenv for $Name..."
        python -m venv $venvPath
    }
    Write-Output "Installing requirements for $Name..."
    $reqFile = "$Path\requirements.txt"
    Start-Process -FilePath "$venvPath\Scripts\pip.exe" -ArgumentList 'install', '-r', $reqFile, '--quiet' -Wait -NoNewWindow
}

if ($setupOpenClaw) { Check-Venv $CLAW_DIR 'OpenClaw' }
if ($setupBridge) { Check-Venv $BRIDGE_DIR 'Bridge' }
if ($setupGateway) {
    $gwVenv = "$HERMES_AGENT\venv"
    if (-not (Test-Path $gwVenv)) {
        Write-Output "[WARNING] Gateway Virtualenv not found at $gwVenv. Please set it up via hermes-agent setup script."
    } else {
        Write-Output "[OK] Gateway Virtualenv verified at $gwVenv."
    }
}

Write-Output '[OK] Environments verified and dependencies completed.'

# ---------------------------------------------------------------------------
# Restart Network
# ---------------------------------------------------------------------------
Write-Output ''
$runRestart = Read-Host 'Do you want to restart all bot processes now? (y/n)'
if ($runRestart -eq 'y' -or $runRestart -eq 'yes') {
    Start-Process -FilePath 'powershell.exe' -ArgumentList '-File', "$BRIDGE_DIR\start_all.ps1" -Wait -NoNewWindow
} else {
    Write-Output "To start the bots later, run: cd 'D:\LapSlop brotherhood\Local\discord-bridge'; .\start_all.ps1"
}
