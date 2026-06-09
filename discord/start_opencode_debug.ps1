$DebugPort = 9229
$OpenCodeExe = "C:\Users\admin\AppData\Local\Programs\@opencode-aidesktop\OpenCode.exe"

Write-Output "Stopping existing OpenCode desktop processes..."
Get-CimInstance -ClassName Win32_Process -Filter "Name='OpenCode.exe'" | Where-Object {
    $_.CommandLine -notmatch "crashpad-handler"
} | ForEach-Object { 
    Write-Output "  Stopping PID $($_.ProcessId)..."
    Stop-Process -Id $_.ProcessId -Force
}

Start-Sleep -Seconds 2

Write-Output "Starting OpenCode desktop with remote debugging on port $DebugPort..."
$cmdLine = "`"$OpenCodeExe`" --remote-debugging-port=$DebugPort"
Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = $cmdLine
    CurrentDirectory = "C:\Users\admin\AppData\Local\Programs\@opencode-aidesktop"
}

Start-Sleep -Seconds 3

# Verify
$listening = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object LocalPort -eq $DebugPort
if ($listening) {
    Write-Output "OpenCode desktop is running with remote debugging on port $DebugPort (PID $($listening.OwningProcess))."
} else {
    Write-Output "WARNING: Port $DebugPort is not yet listening. Waiting 5 more seconds..."
    Start-Sleep -Seconds 5
    $listening = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object LocalPort -eq $DebugPort
    if ($listening) {
        Write-Output "OpenCode desktop is running with remote debugging on port $DebugPort (PID $($listening.OwningProcess))."
    } else {
        Write-Output "ERROR: Port $DebugPort is still not listening. Something went wrong."
    }
}
