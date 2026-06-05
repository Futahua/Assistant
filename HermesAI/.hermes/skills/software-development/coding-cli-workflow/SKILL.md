---
name: coding-cli-workflow
description: "Preferred local interactive coding agent experience (OpenCode/Codex/Claude Code style) on top of Hermes Agent."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [coding, cli, interactive, opencode, codex, claude-code, terminal, workflow, dev-experience]
    related_skills: [spike, writing-plans, subagent-driven-development, hermes-agent]
---

# Coding CLI Workflow

Use this skill when the user wants a **local interactive coding agent** experience comparable to OpenCode, Codex, or Claude Code — not Discord chat, not a web dashboard.

Trigger phrases: "opencode/codex style", "launch interactive", "local coding agent", "terminal UI for coding", "I want a better dev experience", "open a CLI", "not on discord".

## Why this workflow

Discord/web/UIs are fine for:
- status/monitoring
- long-running background tasks
- ephemeral queries

They are bad for coding because:
- no real terminal fidelity
- slow tool round-trips
- noisy chat history
- hard to review diffs/sessions inline

## Preferred launcher

Use the in-repo Hermes CLI instead of the installed entrypoint when possible:

```bash
cd <hermes-repo>
./venv/Scripts/python.exe cli.py   # Windows
./venv/bin/python cli.py           # POSIX
```

This gives:
- the full interactive REPL
- tool/skill surface in TUI
- `/help` and slash commands
- session history locally

## Windows caveats

- `tmux` may be unavailable; launch in foreground or with `pty=true` for background
- `Alt+Enter` is intercepted by Windows Terminal; use `Ctrl+Enter` for newlines
- If the Hermes CLI detaches from the console, prefer foreground launch unless you attach via `start`/ConPTY aware terminal
- Use `cli.py` directly when `hermes` is not on PATH

## Delegation from the CLI

From inside the interactive session, coding tasks should default to:
- `delegate_task(...)` for parallel subtasks
- one-shot `terminal(...)` for deterministic commands
- spawning another `hermes chat -q '...'` for long independent work

Do NOT route heavy coding loops through Discord. Keep the local loop local.

## Skill flagging

If coding CLI behavior changes or a provider config affects subagents, patch this skill with the new default provider/model and expected terminal output.
