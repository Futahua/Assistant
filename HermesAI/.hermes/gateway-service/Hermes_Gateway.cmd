@echo off
rem Hermes Agent Gateway - Messaging Platform Integration
cd /d "D:\LapSlop brotherhood\Programs\HermesAI\hermes-agent"
set "HERMES_HOME=D:\LapSlop brotherhood\Programs\HermesAI\.hermes"
set "PYTHONIOENCODING=utf-8"
set "HERMES_GATEWAY_DETACHED=1"
set "VIRTUAL_ENV=D:\LapSlop brotherhood\Programs\HermesAI\hermes-agent\venv"
"D:\LapSlop brotherhood\Programs\HermesAI\hermes-agent\venv\Scripts\pythonw.exe" -m hermes_cli.main gateway run
exit /b 0
