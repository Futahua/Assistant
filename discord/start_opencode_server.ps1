$env:OPENCODE_SERVER_PASSWORD = "568a12da-e5ed-40b1-8e56-1445ede64799"
$exe = "C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe"
$args = "serve --port 4099 --print-logs"

Write-Output "Starting OpenCode headless server on port 4099..."
Start-Process -FilePath $exe -ArgumentList $args -WindowStyle Hidden -Wait
