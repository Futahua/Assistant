$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvFile = Join-Path $ScriptRoot ".env"

# Load .env into process environment
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        if ($_ -match "^\s*([^#=]+)=(.*)$") {
            $key = $matches[1].Trim()
            $val = $matches[2].Trim()
            if ($val -match '^"(.*)"$' -or $val -match "^'(.*)'$") {
                $val = $matches[1]
            }
            [Environment]::SetEnvironmentVariable($key, $val, "Process")
        }
    }
}

$exe = "C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe"
$logDir = Join-Path $ScriptRoot "logs"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$dateTag = Get-Date -Format "yyyy-MM-dd_HH-mm-ss"
$outLog = Join-Path $logDir "opencode-server-out_$dateTag.log"
$errLog = Join-Path $logDir "opencode-server-err_$dateTag.log"

$p = Start-Process -FilePath $exe -ArgumentList "serve", "--port", "4099" -WindowStyle Hidden -PassThru -RedirectStandardOutput $outLog -RedirectStandardError $errLog
$pidFile = Join-Path $logDir "opencode-server.pid"
$p.Id | Out-File -FilePath $pidFile -Force
