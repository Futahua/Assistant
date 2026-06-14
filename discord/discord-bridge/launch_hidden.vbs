' Windowless PowerShell launcher for the recovery scheduled tasks.
'
' Why this exists: a Scheduled Task whose action is powershell.exe flashes a
' console window every time it launches, even with -WindowStyle Hidden and the
' task's Hidden=true flag (both hide too late -- conhost has already drawn the
' window). WScript.Shell.Run(cmd, 0, False) applies SW_HIDE at process creation,
' so the console is never visible. Same proven idiom as scrcpy-noconsole.vbs.
'
' Usage (from the task action):
'   wscript.exe "<dir>\launch_hidden.vbs" <script.ps1> [extra args...]
' The target .ps1 is resolved relative to THIS .vbs file's directory.

Set shell = CreateObject("WScript.Shell")
scriptDir = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))

If WScript.Arguments.Count < 1 Then
    WScript.Quit 1
End If

ps1 = WScript.Arguments(0)
extra = ""
For i = 1 To WScript.Arguments.Count - 1
    extra = extra & " " & WScript.Arguments(i)
Next

cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & scriptDir & ps1 & """" & extra

' 0 = hidden window (SW_HIDE at creation), False = don't wait (fire-and-forget).
shell.Run cmd, 0, False
