# Project Status — Self-Hosted Agent Stack

> The single source of truth for *where this project is*. Read this first.
> Last updated: 2026-06-14.

## What this is (the vision)

A **self-hosted, model-agnostic agent that fuses browser + native desktop + code
under one loop**, controlled from a phone (via Discord), fully owned — not rented
from a cloud. The defensible value is the *fusion*: no off-the-shelf product
(Cowork, Cursor, Codex) is self-hosted, model-agnostic, AND spans browser +
desktop + code from one place.

**North star:** a real "team of engineers" — multiple agents that genuinely
collaborate (shared goal, shared memory, shared ways to act). The work below
builds the foundation that makes that real instead of theatrical.

## The three layers (what you actually have)

| Layer | Where | What it is |
|-------|-------|-----------|
| **Hermes** | `hermes-agent/` (own venv) | A full native coding harness — file edit/patch, ripgrep, shell, sub-agent delegation, context compression, cross-session memory, MCP, approval gates, undo. Has a toolset architecture. Runs in its own environment. |
| **Browser agent** | `discord/browser_automation/` | Real logged-in Playwright web automation: navigate/click/type/extract + skills, loop-detection, per-domain SQLite memory. Reasons via the fast model-agnostic `reason()` core. |
| **OpenCode** | local server :4099 | The reasoning backend the browser agent calls. (Coding via OpenCode is being retired in favor of Hermes.) |
| **Bridge + bots** | `discord/discord-bridge/`, `discord/discord-openclaw/` | Discord control (phone), the Web UI (PWA), bot orchestration. |

These were three *islands*. The current work (the "spine") unifies them.

## The unified spine — `discord/agent_core/` (the current work)

One contract + one loop so the same model-agnostic brain drives every surface.
Full design: [UNIFIED_SPINE_DESIGN.md](UNIFIED_SPINE_DESIGN.md).

| File | Role |
|------|------|
| `contract.py` | The shared vocabulary: `Tool`, `ActionResult`, `Observation`, `SurfaceProvider`. |
| `loop.py` | `run_agent()` — surface-agnostic perceive → reason → act → observe loop. |
| `router.py` | `route_and_run()` — picks the right surface for a plain-English request ("one door"). |
| `web_surface.py` | Wraps the browser agent into the contract (additive; browser untouched). |
| `code_surface.py` | Delegates whole code tasks to Hermes via subprocess oneshot. |

**MILESTONE REACHED (2026-06-14): "one agent, any surface."** Verified: the same
router+loop+`reason()` handled *"create a file…"* → routed to **code** → Hermes
made it on disk (content verified), AND *"look up X on the website"* → routed to
**web** → returned the answer. One agent, one door, plain English, each landing
on the right surface. Ran fully isolated — the live system was not touched.

## What's done (this build era)

- **Startup hardening**: socket-probe + zombie-kill in `start_all.ps1` (no more port races).
- **Web agent fixed + made fast**: found a `opencode.exe` stdin hang (60s→3.7s) and
  replaced subprocess-per-step with HTTP-direct (`reason()`): **~12.5s→7.7s/step,
  119s→70s/run (~41% faster)**. Telemetry: `discord/browser_automation/analyze_telemetry.py`.
- **Loop detection + backtracking**, **SQLite task memory** (few-shot), **services
  dashboard** + live auth, **custom OpenAI-compatible endpoint config** (hot-reloads,
  no restart), **interactive screencast** (click-to-steer).
- **The spine** (above) — contract, loop, router, web + code surfaces. Milestone reached.
- **Reliability skeleton — FIXED & VERIFIED.** Root cause of "agents kept dying" found:
  multiple competing auto-restart keepers + accumulating immortal `start_all -Monitor`
  instances colliding on the single Discord token (a restart storm). Fixes: a
  single-instance mutex on `-Monitor` (gated *before* the stop+start), a 2-strike
  bridge-restart debounce, redundant boot launcher retired. Verified stable over
  multiple 7-min watches.
- **Guardian health light — the safety net is now VISIBLE.** The monitor writes
  `guardian_heartbeat.txt` each cycle; the services dashboard shows a green/red
  "Guardian" row so the owner can *see* auto-recovery is alive, not trust that it is.
- **Skill-ingraining VERIFIED real.** Confirmed end-to-end that Hermes genuinely
  learns → persists a skill to disk → recalls it in a *fresh* session (zero re-learn).
  The keystone of the vision ("learn once, keep forever") is real, not aspirational.

## The North Star (the owner's actual vision)

> *Prompt once. It researches its own path, leverages every system and mind it has,
> does the real multi-step work, learns the skill, and ingrains it so the second time
> costs nothing. The owner supplies intent; the system supplies capability. "Prompt →
> done → sleep" — where the complexity happens invisibly, NOT dumbed down.*

The earlier "team of agents" the owner hand-built (3 bots pinging each other) was the
right dream missing its foundation. The work below is that foundation made automatic.

## What's verified-real and ready to build on

- **It stays alive** (guardian, fixed + visible) ✅
- **It remembers what it learns** (skill-ingraining, verified) ✅
- **One agent, any surface** (spine milestone) ✅
- A home for the owner's **approve-once gate** already exists: Hermes `skills_guard`
  (`skills.guard_agent_created`) can gate a new agent-created skill before it's trusted.

## What's next (toward the vision, all additive)

1. **Approve-once skill flow** — wire the owner's "approve a new skill the first time,
   then it's permanent" decision onto Hermes's `skills_guard`. The least involvement
   the finished system should ever need from the owner.
2. **Automatic research/collaboration loop** — make the agent consult other agents/web
   LLMs and self-correct on its own (what the owner did by hand with 3 bots).
3. **Connectors it learns once** — calendar, smart home, etc.: wire a connector once,
   it learns and keeps the skill forever.
4. **DesktopSurface** — UIA tree + Win32 tools + input lock, a *third hand* on the same
   loop (no loop changes). The headline differentiator, sequenced after the above.

## Useful knobs (how the owner controls it)

- **Recovery is automatic** — the Guardian (watchdog) revives any dead bot every ~60s
  and is now visible on the dashboard. Manual override: `!revive` in Discord, or run
  `start_all.ps1`.
- **`/spine <request>`** in the Web UI chat routes a request to web/code automatically
  and streams each step (early; talking to Hermes directly is still the proven path).

## Explicitly NOT building (keeps it finishable)

Native multi-file planner / autonomous-PR engine (Hermes owns it), editor/IDE/LSP-
rename/inline-completion/embeddings-index (no editor here), bespoke vision for web
element-mapping (the accessibility tree works; vision is a fallback only), parallel
browser pools (until a real multi-task need appears).

## Recovery (how to bring the stack back)

```
powershell -NoProfile -ExecutionPolicy Bypass -File `
  "discord\discord-bridge\start_all.ps1" -Bot All
```
Or, from your phone, post `!revive` in the bot Discord channel. Auto-recovery
(watchdog + revive watcher) is registered as Scheduled Tasks via
`discord/discord-bridge/register_autostart.ps1`.

## Doc map

- [STATUS.md](STATUS.md) — this file (current state).
- [UNIFIED_SPINE_DESIGN.md](UNIFIED_SPINE_DESIGN.md) — the spine design + build order.
- [REMOTE_ACCESS_SETUP.md](REMOTE_ACCESS_SETUP.md) — Tailscale / remote reach.
- `docs/` — architecture references and the master roadmap.
- `docs/archive/` — superseded plans (kept for history).
