Gateway startup (PowerShell, NOT Git Bash):
  Start-Process -FilePath "<venv>/Scripts/python.exe" -ArgumentList "-m","hermes_cli.main","gateway","run"
  HERMES_HOME is D:\LapSlop brotherhood\Programs\HermesAI\.hermes
§
Discord bridge: D:\LapSlop brotherhood\Local\discord-bridge\main.py (RoketPunchaBluu). Uses opencode/big-pickle. Start via PowerShell Start-Process for persistence. Bot token in .env as DISCORD_BOT_TOKEN. Never use write_file to edit .env — it masks secrets. Use terminal+Python or PowerShell instead.
§
2026-06-04: CRITICAL LESSON — killing ALL python.exe kills the gateway too.
When cleaning up zombie bridge processes, target by CommandLine (main.py), not blanket kill.
Gateway and bridge are both python.exe — Stop-Process -Force on all pythons kills the gateway.
Use targeted PID kills based on CommandLine matching instead.
§
Discord bridge slash commands: /opencode, /status, /session, /help, /stop. Persistent session. Hermes context on first msg. File-based IPC (.hermes_prompt watcher) for Hermes-to-channel injection. CHANNEL_ID in .env must be text channel ID, not guild ID.
§
2026-06-04: CRITICAL LESSON — load_dotenv() default override=False causes 401.
The parent PowerShell session had OPENCODE_SERVER_PASSWORD=a3d1c157-... set (from a previous server start). When Start-Process spawns the bridge, it inherits this wrong env var. load_dotenv() with default override=False skips .env values if the key already exists in os.environ. So the bridge used the wrong password and got 401 on every REST API call.
Fix: Changed to load_dotenv(override=True) in main.py so .env always wins. Also applied to opencode_helper.py.
Same pattern applies to any env var that bridge/env helper reads — .env must take precedence over inherited parent env.