# Project Status — Self-Hosted Agent Stack

> The single source of truth for *what this system is and its current state*. Read this first.
> Last updated: 2026-06-21.
> Doc conventions: [DOCS_GUIDE.md](DOCS_GUIDE.md). This file is objective: what exists, where,
> what it does, and whether each claim is **verified** (observed working) or **configured**
> (present in code, not test-observed).

## 1. What the system is

A local multi-agent assistant stack on Windows. Six subsystems:

- **Hermes Agent** — the core LLM agent engine (Nous Research framework). 25 tool categories,
  multi-agent delegation, persistent memory, cron, cross-platform messaging, a skills/learning
  loop. Runs as a CLI and a gateway service. Under `HermesAI/.hermes/hermes-agent/`.
- **Web UI + chat routing** — a browser frontend plus an asyncio HTTP (`:5000`) / WebSocket
  (`:5001`) server (`webui_server.py`) routing chat to three bot personas (Gateway, OpenClaw,
  Bridge). The **Gateway** persona IS the real Hermes agent; it is force-routed through
  `stream_hermes`.
- **Approval flow** — a thread-safe, fail-closed dangerous-command gate inside Hermes
  (`tools/approval.py`), surfaced in the Web UI as an approval card.
- **Browser/research subsystem** — an intent-driven research orchestrator
  (`research_agent.py` / `agent_runtime.py`) that queries logged-in web-LLM UIs via browser
  automation. No longer the default chat path.
- **Watch panel + observability** — a `webui_relay` Hermes plugin that writes lifecycle events
  as JSONL; the Web UI tails the file and renders a live execution tree.
- **Bridge / bots / startup / recovery** — `start_all.ps1` starts and monitors all bots; a
  Guardian watchdog auto-restarts failures and writes a heartbeat.

**How they relate:** a browser talks to the Web UI server, which routes a Gateway message into
a per-turn Hermes subprocess via `stream_hermes`. Hermes streams reasoning/tool/answer events
back; dangerous commands trigger the approval flow (a card). The observability relay taps the
same run into a JSONL stream the watch panel renders. `start_all.ps1`/Guardian keep processes
alive. The research subsystem is invokable but bypassed for the Gateway path.

## 2. Component table

| Name | Location | What it does | Status |
|---|---|---|---|
| Hermes Agent (engine) | `HermesAI/.hermes/hermes-agent/` (entry `run_agent.py`); config `HermesAI/.hermes/config.yaml` | Core tool-calling agent; 25 tool categories; delegation; memory; cron; messaging; skills | Configured |
| Web UI + chat routing | `discord/browser_automation/webui/webui_server.py`, `static/app.js`, `static/index.html` | HTTP :5000 / WS :5001; routes Gateway→`stream_hermes`; approval cards; watch panel | Wired (Gateway force-route **verified**; panels unverified) |
| Approval flow | `hermes-agent/tools/approval.py`, `hermes_stream_runner.py` | Fail-closed dangerous-command gate; blocks thread on event; hardline floor; per-scope persist | **Verified** (logic); live UI round-trip **unverified** |
| Browser/research subsystem | `discord/browser_automation/research_agent.py`, `agent_runtime.py`, `browser_manager.py`, `*_adapter.py` | Intent-driven research over logged-in web-LLM UIs; budgeted state machine | Configured; **not default chat path**; runtime unverified |
| Watch panel + observability | `hermes-agent/plugins/observability/webui_relay/`; `HERMES_HOME/webui/agent_events.jsonl`; tail loop in `webui_server.py` | Normalizes Hermes lifecycle hooks to JSONL; server tails + broadcasts; browser renders tree | **Verified** (pipeline); live panel render unverified |
| Bridge/bots/startup/recovery | `discord/discord-bridge/start_all.ps1`, `main.py`; `discord/bot_config.json` | Starts/monitors bots; port+pattern liveness; Guardian 60s auto-restart + heartbeat | **Verified** |

## 3. The chat path (Web UI message → engine → back)

1. Browser sends WS message `{type:query, channel, prompt, history, researchMode, filePaths,
   injectContext}` to `webui_server.py` (`ws_handler`, WS `:5001`).
2. `handle_query_request` → `run_collaborative_turn_loop` → `run_single_bot_turn(bot=channel)`.
   Channel `@minkook` maps to `bot_key="gateway"`.
3. **Gateway force-route** (`webui_server.py:3414-3415`): `if bot_key=="gateway": research_mode
   = False` — unconditionally bypasses the research planner; the Gateway path always goes to
   `stream_hermes` (real Hermes + approval gate). *Verified in code.*
4. `stream_hermes(prompt)` spawns a **fresh per-turn subprocess** `hermes_stream_runner.py`
   (`asyncio.create_subprocess_exec`, stdin/stdout PIPE), setting `HERMES_GATEWAY_SESSION =
   "webui-"+uuid` (makes the run an interactive approval context). The prompt is one NDJSON
   line on stdin; events stream back on stdout: `{ev: reasoning|thinking|tool_start|tool_done|
   answer_delta|answer|done|error|pending_approval}`. *Verified.*
5. The server registers `session_key` in `_approval_runs` so a later POST can reach *this*
   subprocess's stdin.
6. **Approval branch:** a dangerous command → `tools/approval.py:_await_gateway_decision`
   blocks the agent thread on `entry.event.wait(timeout=300s)` and emits `pending_approval` →
   frontend `renderApprovalCard()`. The user taps → `POST /api/gateway/approval
   {session_key, decision}` → `submit_approval_decision()` writes `{approval_response:{choice}}`
   to the subprocess stdin (`loop.call_soon_threadsafe`); the **child** calls
   `resolve_gateway_approval()` locally, unblocking the agent. Scope: `once` (no persist) /
   `session` / `always` (persists to `config.yaml command_allowlist`).
7. **Hardline floor:** ~12 unconditional patterns (`rm -rf /`, `mkfs`, `dd` raw device, fork
   bomb, etc.) block *before* any bypass — `--yolo` cannot override them.
8. **Answer back:** `answer_delta` streams live over WS; the final `answer` event finalizes the
   card. On approval timeout the gate fails **closed** (deny).
9. **Parallel observability:** the same run's hooks fire through `webui_relay` →
   `HERMES_HOME/webui/agent_events.jsonl` → `agent_events_tail_loop` (0.5s poll) → WS
   `{type:agent_event}` → `app.js:handleAgentEvent` renders the execution tree.

## 4. Verified vs configured

**Verified-working (observed/code-confirmed this build):**
- Approval flow logic (detection, gateway block, resolve-in-child, hardline floor, scope
  persistence) — `tools/approval.py`; proven via real-pipe + fail-closed-timeout tests.
- Gateway force-route to `stream_hermes` — `webui_server.py:3414-3415`.
- `stream_hermes` per-turn subprocess spawn with session key + pipes — `webui_server.py:406+`.
- Observability event pipeline (hook → JSONL → tail → WS) — sink writes to
  `webui/agent_events.jsonl`; produced a 10-event trace from a real Hermes turn.
- Checkpoint `restore()` index reconciliation (rollback spine) — `tools/checkpoint_manager.py`.
- Delegation write-back, skill auto-apply, hook dispatch, cron write-back — trust-the-log tests.
- Bridge/bots/startup/recovery (`start_all.ps1`, Guardian `-Monitor`, heartbeat).
- Web UI serves HTTP `:5000` / WS `:5001`.

**Configured-but-unverified (present in code, not end-to-end tested):**
- Hermes's 25 tool categories as a full-stack runtime (individual tools used; whole-engine
  behavior not test-harnessed).
- Live approval round-trip in the browser (logic verified; the UI→subprocess smoke not run).
- Watch-panel live render + automation viewer (CDP screencast) in the browser.
- Browser/research subsystem end-to-end (intent loop, provider fallback) — bypassed for Gateway.
- Identity files (`SOUL.md`/`USER.md`/`MEMORY.md`) loaded each turn; checkpoints `enabled: true`
  in config (gateway picks up config per fresh subprocess).

## 5. Open / incomplete items

- **Live approval smoke not yet run:** the full browser→card→decision→unblock round-trip is
  wired and code-verified but not exercised end-to-end in a captured run.
- **Research-loop performance:** subprocess overhead (~8.4s/step) dominates; default budget is
  `max_steps:15`, `max_runtime:300s` (`agent_runtime.py`). Not the Gateway path; runtime
  unverified.
- **Watch-panel live capture** + the **automation viewer** frame capture not observed in a run.
- **`HERMES_HOME` path fragility:** resolved independently by `start_all.ps1` (cascading
  `Test-Path`) and by the observability sink. A mismatch silently disables context injection /
  event writes. Both must point at `HermesAI/.hermes`.
- **Research subsystem is dormant for Gateway** by design (`research_mode=False`); reachable
  only for non-Gateway bots or explicit calls.

## 6. How to run it

**Ports:** Web UI HTTP `:5000`, WS `:5001`, OpenCode server `:4099`.

**Key paths:**
- Startup dir: `discord\discord-bridge\`
- Web UI server: `discord\browser_automation\webui\webui_server.py`
- `HERMES_HOME`: `HermesAI\.hermes` · Agent root: `HermesAI\.hermes\hermes-agent`
- Gateway venv python: `…\hermes-agent\venv\Scripts\python.exe`
- Bot config: `discord\bot_config.json` · Event stream: `HERMES_HOME\webui\agent_events.jsonl`

**Start everything:**
```
powershell -NoProfile -ExecutionPolicy Bypass -File "discord\discord-bridge\start_all.ps1"
```
Starts OCServer (:4099), Gateway, Bridge (hosts the Web UI :5000/:5001), OpenClaw, ActionLayers.

**With auto-restart watchdog (recommended):** append `-Monitor` (60s poll, single-instance
mutex, 2-strike Bridge debounce, writes `guardian_heartbeat.txt`).

**Single bot:** `start_all.ps1 -Bot Gateway` (or `Bridge|OCServer|OpenClaw|ActionLayer|OCActionLayer`).
**Stop all:** `start_all.ps1 -Stop`.

**Use:** open `http://localhost:5000`, select the `@minkook` (Gateway) channel = real Hermes.
Dangerous commands surface an approval card. Each Gateway turn spawns a fresh
`hermes_stream_runner.py` subprocess — there is no persistent gateway chat process for the Web
UI path. Env overrides: `WEBUI_HTTP_PORT`, `WEBUI_WS_PORT`, `HERMES_WEBUI_EVENTS_DISABLE`,
`HERMES_WEBUI_EVENTS_FILE`.

## 7. Doc map (the only index — see [DOCS_GUIDE.md](DOCS_GUIDE.md))

| Doc | Scope |
|-----|-------|
| [STATUS.md](STATUS.md) | **Current state. The source of truth.** (this file) |
| [DOCS_GUIDE.md](DOCS_GUIDE.md) | Doc conventions |
| [UNIFIED_SPINE_DESIGN.md](UNIFIED_SPINE_DESIGN.md) | `discord/agent_core/` spine spec (additive; not the chat path) |
| [CURRENT-WORKFLOW.md](CURRENT-WORKFLOW.md) | Operational reference: start/stop/monitor, message flow |
| [HERMES-SETUP.md](HERMES-SETUP.md) | Windows install + troubleshooting |
| [replication.md](replication.md) | Bring the stack up on a new machine |
| [REMOTE_ACCESS_SETUP.md](REMOTE_ACCESS_SETUP.md) | Reach the Web UI from a phone |

Proposal docs (designs not yet built — clearly labelled, NOT current state):
[APPROVAL_FLOW_DESIGN.md](APPROVAL_FLOW_DESIGN.md) (built; retained as the approval reference),
[AGENT_OBSERVABILITY_DESIGN.md](AGENT_OBSERVABILITY_DESIGN.md) (watch panel; built),
[SELF_SURGERY_DESIGN.md](SELF_SURGERY_DESIGN.md) (proposed, unbuilt),
[RESEARCH_BLITZ_PLAN.md](RESEARCH_BLITZ_PLAN.md) (proposed, unbuilt),
[UNIFY_CHAT_PATH_PLAN.md](UNIFY_CHAT_PATH_PLAN.md) (partially applied — BUG-1 force-route done).
