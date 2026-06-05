# Discord ↔ OpenCode Bridge Bot

Minimal Discord bot that watches for `@opencode` mentions or `/opencode` commands and runs them through [OpenCode](https://opencode.ai).

## Setup

1. Create a Discord bot at https://discord.com/developers/applications, enable **Message Content Intent**.

2. Install deps:
   ```
   pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env` and fill in:
   - `DISCORD_BOT_TOKEN` — your bot token
   - `CHANNEL_ID` — (optional) restrict to a single channel

4. Run:
   ```
   set -a && source .env && set +a
   python main.py
   ```

## Usage

In any channel the bot can see (or the restricted channel if `CHANNEL_ID` is set):

- `@opencode write a python fibonacci function` — mention the bot with a task
- `/opencode explain how git rebase works` — slash-prefixed command

The bot replies with OpenCode's output. All tasks use the free model (`opencode/deepseek-v4-flash-free`).

## Environment

The bot unsets `OPENCODE_CLIENT`, `OPENCODE_SERVER_USERNAME`, and `OPENCODE_SERVER_PASSWORD` before each invocation so OpenCode runs in local-only mode.

## Notes

- 5-minute timeout per task.
- Output is split at 2000 chars (Discord message limit).
- No auto-commit, no auto-push.
