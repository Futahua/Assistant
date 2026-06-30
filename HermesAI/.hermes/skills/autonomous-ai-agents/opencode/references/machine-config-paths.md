# Windows Machine Config Paths

## Hermes Installation

- Source repo: `D:\LapSlop brotherhood\Programs\HermesAI\hermes-agent\`
- Live HERMES_HOME: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\`
- Gateway wrapper: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\gateway-service\Hermes_Gateway.cmd`
- Config: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\config.yaml`
- Env: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\.env`
- Logs: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\logs\gateway.log`
- Memory: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\memories\MEMORY.md`
- Auth state: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\gateway_state.json`
- Skills: `D:\LapSlop brotherhood\Programs\HermesAI\.hermes\skills\`

## OpenCode Installation

- OpenCode binary (npm): `C:\Users\admin\AppData\Roaming\npm\opencode`
- Native Windows exe: `C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe`
- Discord bridge: `D:\LapSlop brotherhood\Local\discord-bridge\`
- Bridge venv: `D:\LapSlop brotherhood\Local\discord-bridge\.venv\`
- Bridge main: `D:\LapSlop brotherhood\Local\discord-bridge\main.py`

## Provider State

- Primary: opencode-zen / opencode/deepseek-v4-flash-free
- Delegation: google / google/gemini-2.5-flash (via delegation config)
- Zen API key stored in both `.env` files

## Common Operations

```powershell
# Restart Hermes Gateway
Start-Process -FilePath "D:\LapSlop brotherhood\Programs\HermesAI\hermes-agent\venv\Scripts\python.exe" `
  -ArgumentList "-m","hermes_cli.main","gateway","run"

# Restart Discord Bridge
Start-Process -FilePath "pwsh" -ArgumentList "-ExecutionPolicy","Bypass","-Command","& 'D:\LapSlop brotherhood\Local\discord-bridge\.venv\Scripts\python.exe' -u 'D:\LapSlop brotherhood\Local\discord-bridge\main.py'"
```
