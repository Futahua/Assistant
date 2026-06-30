---
name: unified-spine-plan
description: The vision-development plan — unify web/code/desktop agents under one Action/Observation contract + loop driven by reason(); design at Assistant/UNIFIED_SPINE_DESIGN.md
metadata: 
  node_type: memory
  type: project
  originSessionId: a276fe74-4710-4763-afde-1c98ff581d9e
---

Owner's strategic direction (2026-06-14): stop chasing "as capable as Claude Code/Cursor/Codex" as a feature race (Hermes already IS a Claude-Code-class coding harness natively — see below) and instead develop the OWNER VISION so it can't be replaced by an off-the-shelf alternative. The moat is the FUSION no product offers: a self-hosted, model-agnostic agent driving **browser + native desktop + code** under ONE loop, controlled from a phone, fully owned.

**Key reality correction:** the stack has THREE agent layers, not one — (1) Hermes (`hermes-agent/`, 9000+ files) = a full native coding harness (patch/diff edit, ripgrep, shell, sub-agent delegation, context compression, cross-session memory, MCP, approval gates, undo) AND a toolset architecture (`toolsets.py`); (2) browser_automation web agent (Playwright + the fast `reason()` core); (3) OpenCode server. They are ISLANDS — no shared action/observation contract. The capability ceiling is the missing spine, NOT missing features.

**Owner decisions:** spine FIRST (correct order — desktop before spine = 3x integration). Milestone = "one agent, any surface" (same loop drives web + code from one command). Code engine = **Hermes** (retire OpenCode's coding-relay). Verify boundaries before building (done).

**The plan (full design: `Assistant/UNIFIED_SPINE_DESIGN.md`):** Convergence not invention — Hermes's toolset model is ~80% of the spine. Define one `Tool{name,description,params_schema,handler,surface,destructive}` + `ActionResult{status,summary,data,ref}` + `Observation{surface,summary_text,elements,meta,errors,image?}` + `SurfaceProvider.observe()/tools()`, and ONE `agent_loop(objective, surface, budget, reason, hitl, memory)` (base = web_do's machinery, fold in AgentRuntime's budget/reflection). Build order: 0) HERMES_HOME fix; 1) contract types; 2) WebSurface; 3) CodeSurface; 4) router → MILESTONE; 5) HITL/cancel/structured-errors/memory as loop properties; later) DesktopSurface (UIA observe + Win32 tools + input lock) as a clean plug-in.

**BUILT & VERIFIED (2026-06-14) — Steps 1-4 DONE, MILESTONE REACHED.** Module `discord/agent_core/`:
- `contract.py`: `Tool{name,description,surface,handler,params_schema,destructive,terminal}`, `ActionResult{status,summary,data,ref}`, `Observation{surface,summary_text,elements,meta,errors,image}`, `SurfaceProvider` Protocol(observe/tools). Pure types, no behavior.
- `loop.py`: `run_agent(objective, surface, reason, max_steps, approve, on_step)` — surface-agnostic perceive→reason→parse-JSON-action→dispatch→re-observe. Destructive tools gated via approver (default auto-approve = owner trust). `terminal=True` tools finish the objective on success (for delegated whole-task surfaces).
- `router.py`: `route_and_run(request, surfaces, reason, ...)` — keyword fast-path then reason()-classification picks web/code/desktop, runs the loop. The "one door".
- `web_surface.py`: WebSurface wraps existing TOOLS + extract_accessibility_tree (additive; web agent untouched). 9 tools.
- `code_surface.py`: CodeSurface delegates a whole code task to Hermes via SUBPROCESS oneshot (`python -m hermes_cli.main -z "<task>"`) in Hermes's OWN venv. ONE `code_task` tool (terminal+destructive).

**CodeSurface boundary facts (learned by verifying, not assumed):** Do NOT import Hermes tools in-process — Hermes tools need Hermes's venv (has pyyaml etc.; bridge venv doesn't). Use oneshot subprocess. Hermes venv = `hermes-agent/venv/Scripts/python.exe`. Must set env PYTHONPATH=hermes-root + HERMES_CWD=target, cwd=hermes-root, stdin=DEVNULL. Hermes oneshot ignores cwd for file ops, so ALSO state the absolute working dir IN the task text. The clean registry.dispatch seam exists but the oneshot-whole-task path is better — it matches the team-of-engineers delegation shape.

**MILESTONE PROVEN:** one router+loop+reason() handled "create a file..." → routed to CODE → Hermes created it on disk (verified content) AND "look up X on the website" → routed to WEB → returned the answer. Same agent, one door, plain English, each landing on the right surface. MILESTONE_PASS True. Nothing in the live system touched (ran isolated).

**NEXT:** Step 5 (HITL approve/cancel/structured-errors + narrow destructive gate as loop properties — partly there: approver + destructive flag exist). Then wire the router into the Discord bridge so the owner uses it from the phone. Then DesktopSurface (UIA observe + Win32 tools + input lock) as a 3rd surface — pure plug-in, no loop changes. Then the team-of-engineers (Hermes sub-agent delegation, each specialist acting on any surface).

**Explicitly NOT building:** native multi-file planner / autonomous-PR engine (Hermes owns it), editor/IDE/LSP-rename/inline-completion/embeddings-index (Cursor product-shape cargo-cult, no editor here), bespoke vision for web element-mapping (ax-tree works; vision is fallback only), parallel browser pools (until a real multi-task need appears).

**THE NORTH STAR (the owner's actual dream):** a real "TEAM OF ENGINEERS" — multiple agents that genuinely collaborate (delegate to + check each other) with SHARED goal, SHARED memory, and SHARED ways to act, in one place. The owner already attempted this (Hermes+OpenCode+OpenClaw in one channel, pinging each other) but it felt "too tactful" — it was collaboration theater because the bots had the conversation layer but NOT the substance layer (shared goal/memory/action). The spine IS that missing substance layer. Build order toward the dream: (1) one-brain-many-hands via the spine [current work] → this gives the shared-action + shared-memory + one-loop-one-goal foundation; (2) THEN the team-of-engineers becomes a natural upgrade, NOT a separate build — Hermes already has sub-agent delegation; a coordinating agent spins up specialists, each able to act on ANY surface, all sharing memory. NEVER build the spine in a way that forecloses the multi-agent team. "One agent, any surface" is the engine that makes the team dream real instead of theatrical. The earlier attempt wasn't wrong — it was the right dream built before its foundation existed.

Relates to [[webdo-latency-findings]] (the reason() core this spine hangs on), [[desktop-vision-arch-decisions]] (DesktopSurface = UIA-first, deferred until spine exists), [[zero-friction-security]] (HITL gate must never nag owner).
