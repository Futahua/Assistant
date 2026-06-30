> **STATUS: BUILT — reference doc (2026-06-21).** The watch-panel event pipeline described here
> is implemented (`plugins/observability/webui_relay/`, the JSONL sink, the tail loop in
> `webui_server.py`, the panel in `app.js`). The pipeline is verified (a real Hermes turn
> produced a correct event trace); live in-browser panel rendering is not yet captured. The
> "self-surgery health pane" and Codex/Cursor-feature sections are PROPOSALS, not built. STATUS.md
> is the source of truth for current state.

# Hermes Agent Observability — reference (BUILT)

> Goal (owner, 2026-06-20): give Hermes the "out-of-the-ordinary agent stuff" seen in
> Claude Code / Cursor / Codex — a live `/workflows`-style panel to watch parallel sub-agents,
> phase trees, per-agent tokens/time, drill into one agent's prompt+output, pause/stop/save.
> Triggered by the owner watching the `capability-selfdiag-map` workflow run (which was, in
> fact, THIS assistant's own workflow on the owner's machine — the thing admired is partly
> already theirs).

## The key reframe (do NOT build from zero)
Hermes ALREADY HAS every "primitive" the Claude-Code analysis says to build (verified
2026-06-20 by file inventory):
- Subagents / parallel delegation: `tools/delegate_tool.py` (`max_concurrent_children`,
  `max_spawn_depth` — the `delegation:` config block).
- Skills (SKILL.md, auto-apply): `skills_tool`/`skills_hub`/`skill_manager` (ingraining VERIFIED).
- Hooks: `gateway/hooks.py`, `agent/shell_hooks.py`.
- MCP: `mcp_oauth`, `managed_tool_gateway`.
- Checkpoints/undo: `checkpoint_manager.py`.
- Approval modes: `approval`/`write_approval`/`skills_guard`.
- Headless/oneshot: `hermes_cli/oneshot.py`. Cron: `cronjob_tools.py`.
- Constitution (CLAUDE.md equiv): `SOUL.md`.
So this is NOT a build-the-engine project. It's: (1) PROVE the engine actually fires,
(2) surface it in one panel. Following the analysis literally = re-implementing Hermes's guts.

## The genuine gap
A live **observability/control panel** over delegation that already runs. Hermes can spawn
parallel sub-agents but the owner can't WATCH them (phase tree, per-agent tokens/time, drill
into prompt+output, pause/stop/save). That's a read-surface over a working engine.

## Owner's two decisions (binding)
1. **Prove the guts BEFORE the panel.** A UI over silently-broken agents just makes the
   brokenness prettier. Hunt the classic agent failure modes: hooks wired to the wrong
   lifecycle point (never fire), sub-agents that spawn but never write results back to the
   parent (the most common silent failure), skills that auto-apply on ambiguous descriptions,
   checkpoints whose rewind leaves state inconsistent. Trust the LOG, not the config. For each
   primitive: a minimal test that emits unambiguous evidence it fired (hook writes a
   timestamped line; skill returns a known sentinel; sub-agent writes output to a path the
   parent reads back; checkpoint deliberately rolled back).
2. **ONE unified panel, not two systems.** Left pane = execution (phase tree, per-agent
   tokens/time, prompt/output drill-down, pause/stop/save). Right pane = capability health
   (one row per capability: last-checked status, smoke-test result, rollback history). Self-
   surgery is JUST ANOTHER run on the left whose gate result updates the right. The
   HERMES_HOME path bug stops being a memory note and becomes a visible RED ROW.

## The thing to nail FIRST: the event schema
Both halves write to ONE event stream. A union type with a `kind` discriminator so execution
events and health events are compatible and the two panes build/test independently.
Draft (refine against what Hermes actually emits — see the proving audit):
```
Event = {
  kind: 'run_start'|'phase_start'|'agent_start'|'agent_token'|'tool_call'|'agent_done'
       | 'run_done'|'health_check'|'gate_result'|'checkpoint'|'rollback',
  run_id, parent_id?, ts,
  // execution fields
  agent_label?, phase?, tokens?, tool_name?, prompt?, output?, status?,
  // health fields
  capability?, ok?, diagnostic?, gate_pass?, rolled_back_to?
}
```

## PROVING-AUDIT VERDICT (2026-06-20) — the guts are NOT all firing
Ran `prove-the-guts` (prober→skeptic→verdict per primitive, 13 agents). **Nothing came back
"fires reliably." Two are SILENTLY BROKEN.** This is the trap the owner predicted, caught
before building a panel that would show green over a broken rollback spine.

| Primitive | Verdict | The dangerous part |
|---|---|---|
| Delegation | wired_but_unproven | spawn→write-back never tested through real `tool_executor.execute`; malformed child JSON → parent gets a "completed" tool result with garbage, LLM can't read summary |
| Skills | wired_but_unproven | telemetry/disk half confirmed; AUTO-APPLY half (new skill actually appears in assembled system prompt) unproven; **critical: skill_manage gate approval replay bypass** |
| Hooks | wired_but_unproven | registry unit-tested but runtime emit→dispatch unproven; **`agent:step` may never fire if event loop closed** (and that's the panel's own event source) |
| **Checkpoints** | 🔴 **SILENTLY BROKEN** | confirmed index drift — after `restore()`, `git status --porcelain` = `'A f.txt'` not `''`; **restore() always returns success=True even with dirty index**; pre-rollback snapshot can fail silently. **THIS IS THE SELF-SURGERY ROLLBACK SPINE.** |
| **Approval** | 🔴 **SILENTLY BROKEN** | confirmed: with HERMES_INTERACTIVE/GATEWAY_SESSION/CRON_SESSION all unset, `check_dangerous_command('rm -rf /tmp/x','local')` returns `{approved:True}` with only a logger.warning — gate silently passes destructive commands on the cron/background/script path |
| Headless/cron | wired_but_unproven | no disk-write-back proof of an unmocked cron tick through real AIAgent; **critical: cron runs in a thread with no completion confirmation** |

### THE ORDER-CHANGING CONSEQUENCE  →  ✅ BOTH GATING FIXES NOW DONE (2026-06-20)
**Self-surgery's "auto-fix with rollback" CANNOT be turned on until checkpoints are fixed.**
The whole safety model rests on `restore()` returning a known-good tree; it didn't (index
drift, success=True on failure). And approval silently auto-approving `rm -rf` on the
background path violated the zero-friction-but-SAFE directive.
- **B1 ✅ DONE+VERIFIED** — checkpoint_manager.restore() now requires a recovery point,
  read-tree's the index to the restored commit, and verifies via diff-index before claiming
  success. Proof passes incl. the index-drift reproduction; 9/9 restore tests green. The
  rollback spine is now trustworthy → self-surgery P1/P2/P3 are unblocked.
- **B2 ✅ DONE+VERIFIED** — approval bare-background path now denies dangerous-but-non-hardline
  commands by default; new `approvals.background_mode` opt-in (mirrors cron_mode). Proof 5/5;
  real yolo + hardline floor both intact.
Remaining before the panel: prove the other 4 primitives (Lane C) — delegation write-back,
skill auto-apply, hook runtime dispatch, cron disk write-back.

### ✅ LANE C COMPLETE (2026-06-20) — all 4 remaining primitives PROVEN
- **Delegation write-back** ✅ — child's final_response sentinel survives the real aggregation
  into the parent's JSON as results[0].summary=completed; missing final_response → status=failed
  (honest, not silently 'completed').
- **Skill auto-apply** ✅ — a fresh SKILL.md appears in build_skills_system_prompt() after a
  cache clear. (Combined with prior ingraining-verified = skills solid end-to-end.)
- **Hook runtime dispatch** ✅ — register→has_hook→invoke_hook all fire; callback runs, gets
  kwargs, return collected. BONUS: hook payloads already carry
  `telemetry_schema_version: hermes.observer.v1` — a VERSIONED OBSERVER SCHEMA ALREADY EXISTS
  (this should anchor the Lane E event schema below — don't invent a new one, extend this).
  CAVEAT: proved the dispatch mechanism; a LIVE gateway run (on_session_start/agent-step events
  end-to-end) is still a deferred live smoke.
- **Cron write-back** ✅ — real save_job_output writes the .md; mark_job_run persists
  last_status='ok'+last_run_at; 402 cron tests pass.

**STATE: the guts are now PROVEN (not just configured).** Both silently-broken primitives fixed
(B1/B2), all four wired-but-unproven primitives verified (Lane C). The foundation the owner
insisted on ("prove first") is done. The watch panel (Lane E) is now building over a known-good
system, not a suspect one. Next: the event schema — anchor it on the EXISTING
`hermes.observer.v1` telemetry schema discovered in the hook payloads, not a fresh invention.

### 🔑 MAJOR FIND (2026-06-20): Hermes already CAPTURES the execution telemetry
`hermes.observer.v1` is defined in `hermes_cli/middleware.py:17` (OBSERVER_SCHEMA_VERSION) and
stamped onto hook/middleware payloads. More importantly, there is a full observability plugin:
**`plugins/observability/nemo_relay/`**. It already tracks, per session:
- `llm_spans` (per-LLM-call spans) + `tool_spans` (per-tool-call spans) — the execution timeline
  the panel's LEFT pane needs.
- subagent parent/child hierarchy (`_SubagentParent`, `parent_session_id`,
  `is_embedded_subagent`) — the phase/delegation TREE the panel visualizes.
- an ATIF/ATOF export pipeline to an EXTERNAL backend (NeMo Relay).

**Consequence for Lane E:** the watch panel is NOT a from-scratch instrumentation job. Hermes
ALREADY captures spans + the subagent tree + session state. The gap is only that it exports to
an *external* observability tool, not to the OWNER'S OWN Web UI. So Lane E = "tap the existing
observer event stream (hermes.observer.v1 / the span data nemo_relay consumes) and render it in
the local panel" — a much smaller, lower-risk build than instrumenting from zero. The event
schema should be the existing span/observer shape, surfaced locally.
NEXT INVESTIGATION before building: read nemo_relay end-to-end to extract the exact span event
shape + the local seam to subscribe to it without the external NeMo dependency.  ← DONE, below.

---

# THE EVENT SCHEMA + PANEL BUILD PLAN (gate cleared 2026-06-20)

## The seam (from nemo_relay, verified)
`plugins/observability/nemo_relay/__init__.py:404-415` shows the EXACT pattern the watch panel
copies. A `register(ctx)` hooks callbacks onto Hermes lifecycle hooks — all PROVEN-firing in
Lane C:
```
ctx.register_hook("on_session_start", ...)   ctx.register_hook("on_session_end", ...)
ctx.register_hook("pre_llm_call", ...)        ctx.register_hook("post_llm_call", ...)
ctx.register_hook("pre_api_request", ...)     ctx.register_hook("post_api_request", ...)
ctx.register_hook("api_request_error", ...)   ctx.register_hook("pre_tool_call", ...)
ctx.register_hook("post_tool_call", ...)
```
plus `subagent_start` / `subagent_stop` (mark_subagent_start/stop, lines 252-273) which carry
`parent_session_id` + `child_session_id` → the delegation TREE for free.

The panel plugin does the SAME registration but, instead of nemo_relay's external ATIF/ATOF
exporter, it pushes each event onto the Web UI WebSocket. No external NeMo dependency.

## The event schema (discriminated union — derived from real hook kwargs, not invented)
Every event carries: `kind`, `session_id`, `ts`, and (when present) `parent_session_id`.
`telemetry_schema_version: "hermes.observer.v1"` is already stamped by middleware — reuse it.

| kind | from hook | key fields (all present in the real kwargs) |
|------|-----------|---------------------------------------------|
| `session.start` | on_session_start | session_id, platform |
| `session.end` | on_session_end | session_id, status |
| `turn.start` | pre_llm_call | session_id, turn_id |
| `turn.end` | post_llm_call | session_id, turn_id |
| `api.start` | pre_api_request | session_id, turn_id, api_request_id, provider, model |
| `api.end` | post_api_request | session_id, api_request_id, tokens?, duration? |
| `api.error` | api_request_error | session_id, api_request_id, error |
| `tool.start` | pre_tool_call | session_id, tool_name, args |
| `tool.end` | post_tool_call | session_id, tool_name, result, is_error |
| `subagent.start` | mark_subagent_start | parent_session_id, child_session_id, goal |
| `subagent.stop` | mark_subagent_stop | parent_session_id, child_session_id, summary, status |

HEALTH events (right pane) come from the self-diagnosis report (Lane D-P0/C0), NOT hooks —
same envelope, distinct kinds: `health.capability` {capability, ok, diagnostic}, `gate.result`
{pass, reason}, `checkpoint.event` {action, restored_to}, `rollback.event` {to}. They share the
stream so the panel renders execution (left, from hooks) + health (right, from P0) uniformly.

## Build plan (each step shippable + verifiable; mine to sequence)
- **E1 — the local observer plugin.** New `plugins/observability/webui_relay/` mirroring
  nemo_relay's register() but emitting the schema above onto a process-local queue / callback
  (no external dep). Reuse nemo_relay's subagent parent/child tracking verbatim. VERIFY:
  register it, drive a real tool call, assert the queue receives tool.start/tool.end with the
  right session_id (same trust-the-log style as Lane C).
- **E2 — bridge the queue to the Web UI WebSocket.** webui_server.py broadcasts each observer
  event to connected clients as `{type:'agent_event', ...}`. VERIFY: events arrive over WS.
- **E3 — panel shell (Web UI, EXECUTOR-appropriate once schema is frozen).** Two-pane:
  left = live execution tree (session→turn→api/tool, subagents nested via parent_session_id);
  right = capability health rows (from health.* events). Drill-down on a node shows its
  prompt/result. This is the grunt-work that goes to the bus once E1/E2 prove the stream.
- **E4 — pause/stop/save controls** wired to the existing interrupt + cron-save primitives.

E1/E2 are mine (plugin + server wiring, judgment-heavy). E3 is the executor's once the event
stream is real and the schema frozen. That's the natural hand-off line.

### The prioritized proving/fix tests (highest blast-radius first)
1. **Checkpoint rewind index-drift** (silently_broken; blocks ALL self-surgery). After
   `mgr.restore()`, rebuild the SAME index via `_index_path(_store_path(base),
   _project_hash(abs_dir))` for `GIT_INDEX_FILE`; assert `_run_git(['status','--porcelain'])
   == ''`. Currently `'A f.txt'`. FIX: `restore()` must `git read-tree` to reset the index
   (diff() at line 752-754 already does this — restore() at 797-801 doesn't), check `_take()`
   return value, and not return success=True on a dirty/failed restore.
2. **Delegation spawn→write-back** through real `tool_executor.execute` (mock ONLY child
   `run_conversation`→sentinel); assert parent `messages` has a `role='tool'` msg whose
   `tool_call_id` == the delegate_task id and JSON parses to `results[0].summary==sentinel`.
3. **Dangerous-command auto-approve on the silent path** (silently_broken; confirmed). FIX:
   the non-interactive/non-gateway/non-cron branch (approval.py:1081-1100) must NOT default to
   `approved:True` for hardline-dangerous commands — deny or require explicit opt-in env.
4. **Cron end-to-end disk write-back** via unmocked `tick(sync=True)` through real AIAgent;
   assert `~/.hermes/cron/output/{job_id}/{ts}.md` + `last_status=='ok'`. (Needs `pip install
   pytest` into the venv — currently absent.)
5. **Lifecycle hook runtime dispatch** — on-disk hook appends `{event_type,session_id,epoch}`
   for [gateway:startup, session:start, agent:start, agent:step, agent:end]; restart gateway;
   one real message; assert all five in order, shared session_id, agent:step present. (Also
   validates the PANEL'S OWN event source.)
6. **Skill auto-apply into system prompt** — `skill_manage(create)` then assert the new skill
   appears in `build_skills_system_prompt` after `clear_skills_system_prompt_cache`.

## EVENT VOCABULARY (derived from what Hermes ACTUALLY emits — this IS the panel schema)
The audit extracted the real emitted events. The watch-panel event stream's `kind` discriminator
is this union (not guessed). `*.warning`/`*.error` carry a `level` field.
- **Lifecycle (panel spine, emit first):** `gateway.startup` · `session.start|end|reset`
  (note: end/reset only on explicit /new, NOT idle-expiry — known gap) · `agent.start|step|end`
  ({session_id,iteration,tool_names,message,response}; agent.step firing gated on test #5) ·
  `command.dispatch|dispatch_failed` · `hook.loaded` · `hook.handler_error`
- **Delegation:** `subagent.complete` ({status,summary}) · `subagent.stop` · `subagent.timeout`
  · `subagent.approval_decided` · `tool.result_written` ({tool_call_id,is_error} — the
  write-back event; currently message-history-only, needs promoting to a real event)
- **Skills:** `skill.view` · `skill.use` · `skill.mutate` · `skill.prompt_cache_cleared` ·
  `skill.usage_persist` · `skill.usage_mutate_failed`
- **Checkpoint:** `checkpoint.taken` · `checkpoint.git_failed` · `checkpoint.restore_returned`
  ({success} — ALWAYS True, the swallowed-failure event; do NOT trust as health signal until fixed)
- **Approval:** `approval.hardline_block` · `approval.auto_approved_dangerous` (surface LOUDLY —
  the silently_broken path) · `approval.gateway_notify_failed` · `approval.smart_auto_approved` ·
  `approval.skill_blocked` · `approval.stage_write_failed` · `approval.inline_prompt_failed` ·
  `approval.pre_request` · `approval.post_response`
- **Cron/Headless:** `cron.job_start` · `cron.job_completed` · `cron.job_error` · `cron.job_silent`
  · `cron.prompt_sanitized` · `cron.profile_fallback`

The two HEALTH-pane red rows fall straight out: `checkpoint.restore_returned` can't be trusted,
and `approval.auto_approved_dangerous` firing = a live safety hole.

## Sequencing (the dissolve)
P0 self-knowledge (already queued) IS the data the health pane displays → panel shell + health
pane can read P0's output the moment it lands. P1 (smoke gate) → health pane shows pass/fail.
P2 (config surgery) → shows rollback history. Each self-surgery phase enriches the panel
without blocking it.
1. **Proving audit** — evidence each primitive fires (defines the real event vocabulary). ← NEXT
2. **Event schema** — finalize the union type from what the audit shows Hermes emits.
3. **Panel shell** — left/right two-pane, reads the event stream; health pane reads P0.
4. P1/P2/P3 self-surgery fill the health pane as they ship.

## Codex/Cursor features worth stealing (owner flagged option 3) — map each to Hermes
- **PR babysitting** (agent on own branch, iterates to merge-ready): maps to delegate_tool +
  git worktree isolation. CHECK: does Hermes have worktree isolation for sub-agents?
- **/in-cloud per-agent env**: if Hermes sub-agents share env state, isolated-env-per-agent is
  worth adding. CHECK during audit.
- **Quality gate BETWEEN phases** (verifier before next phase spawns, not just at end): the
  self-surgery P1 gate IS this pattern; generalize it to workflow phases.
- **Reflection hook** (after a skill runs, a hook asks "did it help?" and proposes a SKILL.md
  edit): this is self-surgery in the skill sense. CHECK: does any Hermes hook already do this?
Several may already exist under different names — the proving audit's second job is to find them.
