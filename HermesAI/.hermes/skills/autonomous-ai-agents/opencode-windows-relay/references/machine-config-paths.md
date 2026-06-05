# Machine Config Paths (Windows Admin Machine)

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
- Venv: `D:\LapSlop brotherhood\Programs\HermesAI\hermes-agent\venv\`

## OpenCode Installation
- OpenCode binary: `C:\Users\admin\AppData\Roaming\npm\opencode` (npm global)
- Discord bridge: `D:\LapSlop brotherhood\Local\discord-bridge\`
- Bridge venv: `D:\LapSlop brotherhood\Local\discord-bridge\.venv\`
- Bridge main: `D:\LapSlop brotherhood\Local\discord-bridge\main.py`
- Bridge .env: `D:\LapSlop brotherhood\Local\discord-bridge\.env`

## Provider State
- Primary: opencode-zen / opencode/deepseek-v4-flash-free
- Delegation: google / google/gemini-2.5-flash (via delegation config)
- Zen API key stored in both `.env` files
- Discord gateway bot: Im Minkook#3981

## Common Fix Operations

### Restart Hermes Gateway (PowerShell)
```powershell
Start-Process -FilePath "D:\LapSlop brotherhood\Programs\HermesAI\hermes-agent\venv\Scripts\python.exe" -ArgumentList "-m","hermes_cli.main","gateway","run"
```

### Restart Discord Bridge (PowerShell)
```powershell
Start-Process -FilePath "pwsh" -ArgumentList "-ExecutionPolicy","Bypass","-Command","& 'D:\LapSlop brotherhood\Local\discord-bridge\.venv\Scripts\python.exe' -u 'D:\LapSlop brotherhood\Local\discord-bridge\main.py'"
```

### Update Live Config Model Block
```bash
cd 'D:/LapSlop brotherhood/Programs/HermesAI/.hermes' && sed -i 's|^  provider:.*|  provider: opencode-zen|' config.yaml && sed -i 's|^  base_url:.*|  base_url: https://opencode.ai/zen/v1|' config.yaml && sed -i 's|^  default:.*|  default: opencode/deepseek-v4-flash-free|' config.yaml
```
