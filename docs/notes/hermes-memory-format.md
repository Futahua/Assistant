---
name: hermes-memory-format
description: "Hermes shared memory file format (§ blocks), lock convention, and canonical context format all bots must share"
metadata: 
  node_type: memory
  type: reference
  originSessionId: dc9b914d-2180-4abf-b315-df58ab77b42f
---

`HermesAI/.hermes/memories/USER.md` and `MEMORY.md`: UTF-8 markdown, blocks separated by a line containing only `§`, joined with `\n§\n`. Zero-byte sidecar locks `USER.md.lock` / `MEMORY.md.lock` already exist — lock via msvcrt sidecar pattern from `hermes-agent/hermes_cli/auth.py:945-1018` (must write ≥1 byte to the lock file first; msvcrt.locking fails on empty files). Atomic writes: mkstemp+fsync+os.replace with PermissionError retry, per `discord/state_manager.py:93-114`.

Canonical context format (replicate, don't invent — defined in `discord-bridge/main.py:162-235`): `## Persistent Memory (Environment & Conventions)` + MEMORY.md, `## User Profile (Preferences & Identity)` + USER.md, `## Available Skills (Hermes Agent)` + `- [category] relpath: description` lines, joined with `\n\n`.

Skills: `skills/<category>/<skill>/SKILL.md` (99 files), frontmatter parsed with a naive line parser (NO PyYAML dependency); there is no `category:` key — category = parent dir name. Skip dot-entries (.curator_backups, .hub). Related: [[tri-agent-plan]], [[hermes-home-path-bug]].
