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
- **Phone-revive recovery**: post `!revive` in Discord to rebuild the dead stack;
  Task Scheduler watchdog + `revive_watcher.ps1` (no window flashing, never stays dead).
- **The spine** (above) — contract, loop, router, web + code surfaces. Milestone reached.

## What's next (all additive — no rebuilds)

1. **HITL as loop properties** — approve-before-act for destructive actions + clean
   structured errors (partly built: the approver + `destructive`/`terminal` flags exist).
2. **Wire the one-door router into the Discord bridge** — so the owner uses it from the phone.
3. **DesktopSurface** — UIA tree + Win32 tools + input lock, as a *third hand* that
   plugs into the same loop (no loop changes). The headline differentiator.
4. **The team of engineers** — a coordinator that spawns Hermes sub-agents, each able
   to act on any surface, all sharing memory.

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
