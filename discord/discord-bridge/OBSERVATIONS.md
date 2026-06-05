# Observations & Half-Baked Ideas From Working on This Setup

Things I noticed while fixing things. No idea which are real problems or who
should solve them. Just putting them here so someone smarter can decide.

---

## Process Reliability

- The bots kept dying silently when started the normal way. WMI fixed it but
  it's unclear if that's the "right" approach or just another patch.

- When they crash there's no notification — you only find out when you type
  something and nobody answers. Maybe a health check that DMs you?

- The monitor loop in start_all.ps1 checks every 60s. If a bot crashes and
  restarts between checks, ongoing messages get lost.

## Bot Collision in Channel

- OpenClaw and Roket both auto-respond to Im Minkook's messages. Sometimes
  that means 2 extra responses for every gateway message. On Cerebras'
  1M TPD free tier that's real waste.

- When I talk to one bot specifically (@mention), the others still trigger.
  Not sure if that's intended or just lazy filtering.

- The only thing preventing infinite loops is `message.author.bot` checks.
  If a bot somehow bypasses that (webhook, delayed response), all 3 could
  start replying to each other.

## Context & Memory

- Every bot reloads MEMORY.md and USER.md independently at startup.
  They're text files read at boot, so stale until restart. No shared
  in-memory cache across bots.

- When I change something in USER.md or MEMORY.md, each bot picks it up at
  different times (on next restart). No hot-reload.

- The gateway has a full Hermes memory system with SQLite. The other two
  just read flat files. They don't share session knowledge.

## Config Sprawl

- Settings are spread across: `.hermes/config.yaml`, `.hermes/.env`,
  `discord-bridge/.env`, `discord-openclaw/.env`, `hermes-webui/.env`,
  `hermes-agent/.env`. Changing one model means touching multiple files.

- Some keys are duplicated across files (GOOGLE_API_KEY in 2 places,
  OPENCODE_ZEN_API_KEY in 2 places). Rotating one means remembering all
  copies.

- The gateway reads config.yaml and .env. The bridges read only .env.
  Same concept, different mechanisms.

## Provider Fragility

- If Nous free tier goes down, the gateway is dead. No automatic fallback
  to another provider.

- If Cerebras hits rate limit (30 RPM / 1M TPD), OpenClaw shows a "try
  again" message instead of staying silent or routing to another bot.

- If the OpenCode server crashes, Roket is a corpse that appears online
  on Discord but never responds.

## Long Message Handling

- Discord has a 2000 char limit. _send_long was added to OpenClaw but
  it's unclear if the gateway and bridge handle it properly too.

- Error messages from failed API calls also get truncated. Debugging
  requires checking local log files.

## Startup & Restart

- Each bot spawns 2 processes (venv launcher + uv child). Process listing
  shows 6 entries for 3 bots. Killing python.exe by name kills everything.

- No "restart bot X" command. If one crashes you have to kill it manually
  or wait for the 60s monitor loop.

- The scheduled task runs start_all.ps1 which kills all 3 and restarts
  them. No way to restart just one.

## No Shared `/status`

- Each bot has its own `/status` command showing its own uptime. No way
  to see all 3 from a single message.

- The gateway manages the Discord channel config (allowed_channels,
  allow_bots). The bridges also have CHANNEL_ID. These are separate
  configs that could drift.

---

None of this may matter or be worth fixing. Just writing it down in case.


High Value
/network slash command — A common slash command across all 3 bots showing health, uptime, model of all 3. A single !status equivalent for the whole system.
Monitor as a Windows service — start_all.ps1 -Monitor needs a terminal window. A Windows service via NSSM (or scheduled task running headless) would auto-restart crashes without any window.
Unified log viewer — tail -q equivalent that merges bridge.log, openclaw.log, and gateway.log with timestamps sorted. Quick script to see what all 3 are doing.
Medium Value
Startup self-test — When all 3 start, have Im Minkook send a "✅ All 3 bots online" DM to you. Confirms they're alive without manual check.
Config validation script — .\check-config.ps1 that reads all 3 .env files + config.yaml and reports missing keys, mismatched paths, stale values. Catches drift before it causes failures.
Secrets backup — One-liner to zip all .env + auth.json to a timestamped archive. Because losing those tokens means re-creating bots.
Low Effort
Simplify process tree — Each bot spawning 2 processes (venv launcher + uv child) is noise. If possible, call uv python directly to skip the launcher layer.
Bridge no-prompt cooldown — Bridge still has the old 15s cooldown code in comments/code? Double-check it's actually removed or adjusted.

----
Triple context injection = token furnace
Every message, all 3 bots independently load MEMORY.md + USER.md + 80+ skill descriptions. That's 3x redundant context compute. OpenClaw alone burns Cerebras' 1M daily TPD on the same system prompt it doesn't even need — it's just a fast inference relay.
No routing — all 3 compete for every message
You say "write a script" → all 3 respond. 3 model calls, 3 responses. The gateway wastes its free tier on simple queries, OpenClaw burns rate-limited TPD, Roket duplicates effort.
OpenClaw daily budget incinerated on auto-responses
30 RPM / 1M TPD is tight. Every system prompt re-injection + auto-response to every message steals from that budget. If you have a long conversation with the gateway, OpenClaw silently burns through 1M tokens on messages nobody asked it to answer.
Conversation state fragmentation
Each bot has its own session history. If all 3 answer "what did we discuss yesterday?", they all give different answers because they each saw different subsets of the conversation.
Skill bloat — 80+ descriptions in every system prompt
Every session starts by listing all 80+ skills. Agent wastes context scanning irrelevant ones. Trim to maybe 5-10 you actually use, or organize by category with dynamic loading.

2. Redundant tool chains
Common pattern: search_files → read_file → edit → read_file to verify. That's 4 round-trips for one edit. grep + read then a separate edit then another read. A single edit that returns the diff would cut 50% of turns.

3. No explicit agent personality/guardrails
No personalities config, no prefill_messages_file. The agent wastes tokens figuring out its tone, approach, and what you want each time. A prefill like "user wants minimal verbosity, action over explanation, never summarize what you just did" would cut response length 30-50%.

4. Task completion guidance tax
task_completion_guidance: true + environment_probe: true adds a multi-tool sequence at the start of every session probing the environment. On a stable Windows dev machine, that's pure waste after the first time.

5. Kanban dispatcher + cron ticker = constant background drain
Both run every 60s. On a single-user setup with no kanban tasks and no cron jobs, that's dead cycles burning inference budget.





