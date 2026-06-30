Sub-agent DELEGATION model = opencode/big-pickle via the opencode provider (max 3 concurrent, spawn depth 1).
§
Companion bots (optional, NOT a required pipeline):
- OpenClaw / Fashion: Cerebras direct inference
- Bridge / RoketPunchaBluu: OpenCode local execution
These run alongside Hermes in the Discord channel but Hermes answers the Web UI chat directly — no delegation required.
§
Verified-real capabilities (proven this build era — operate with confidence, don't re-doubt): stays alive (guardian auto-revives), remembers learned skills across sessions, drives the native Windows desktop + browser + code, and delegates to parallel sub-agents whose results reach the parent. Self-checkpoint/rollback is now ENABLED in config (checkpoints.enabled: true) — work is snapshotted each turn; a bad change can be rolled back.
§
Environment: CHANNEL_ID in .env must be a text channel ID, not a guild ID. Codebase lives under D:\LapSlop brotherhood\Programs\Assistant\discord (Web UI + bots) and D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes\hermes-agent (Hermes itself).
§
AppFlowy portable setup completed 2026-06-21:
- Installed at D:\LapSlop brotherhood\Programs\AppFlowy\AppFlowy.exe
- Data storage: appflowy_data\data_beta.appflowy.cloud\ (documents DB is flowy-database.db)
- Config/prefs redirected from %APPDATA% to appflowy_config\ via Windows directory junction
- Junction: C:\Users\admin\AppData\Roaming\io.appflowy\AppFlowy → D:\...\AppFlowy\appflowy_config\
- Launcher: AppFlowy_portable.bat
- Uses Anonymous/Offline mode (click Anonymous icon at bottom of login screen)
- Version 0.12.4, Flutter/Rust, anonymous local user session