> **STATUS: BUILT — reference doc (2026-06-21).** The approval flow described here is
> implemented (`tools/approval.py`, `hermes_stream_runner.py`, the `/api/gateway/approval`
> route, and the card in `app.js`). Approval *logic* is verified; the live browser round-trip
> is not yet smoke-tested (see [STATUS.md](STATUS.md) §5). This doc is the design reference for
> that subsystem; STATUS.md is the source of truth for current state. F1 (approve-once class
> rule) and F3 (push notification) are noted but NOT built.

# Web UI Approval Flow — reference (BUILT)

> The gap (found 2026-06-21): the Web UI CHAT path runs via hermes_stream_runner.py →
> oneshot.py, which AUTO-APPROVES everything (HERMES_YOLO_MODE=1, HERMES_ACCEPT_HOOKS=1,
> oneshot.py:169,354-356). So today the owner CANNOT approve a dangerous action from the Web
> UI — it never asks. Meanwhile a proper gateway approval path DOES exist
> (gateway/platforms/api_server.py:3789 register_gateway_notify → run_conversation → waits for
> response), and the SKILL approve-once gate already works (.pending markers + Web UI sidebar
> [LEARNED — APPROVE?], webui_server.py:762-832). We must bridge the real approval path into the
> Web UI chat — but in the RIGHT ORDER.

## Owner's sequencing principle (binding — this is the key insight)
**Reduce the noise BEFORE building the signal.** If the in-chat card is built before
approve-once, the card fires constantly for routine actions → owner approves blindly or denies
reflexively → the card becomes wallpaper. So: filter routine approvals first, THEN make the
rare remaining ones a real interruption.

## Stage 0 — Auto-deny + report (the FALLBACK MODE — exists from day one, in parallel)
NOT the primary UX; the safety net for when the owner is unreachable (phone off, no
connection). Already half-true post-B2: dangerous-but-non-hardline commands on the unattended
path are DENIED by default. Make it complete:
- On a denied action, Hermes logs it WITH FULL CONTEXT and surfaces it in the watch panel as
  "would have done X, needs approval to proceed."
- Owner re-prompts when back. This mode runs regardless of what else is built.

## ⚙️ VERIFIED BUILD PLAN (F1+F2 are ONE piece — the CARD). From approval-card-design workflow.
> The approve-once ENGINE already exists and FAILS CLOSED (timeout 300s→DENY, unreachable→DENY,
> missing-context→DENY; no fail-open). The gap is purely: (a) the Web UI chat subprocess isn't a
> gateway-approval context, (b) no card. The adversarial pass caught a 100% DEADLOCK in the
> naive design: resolve_gateway_approval mutates a MODULE-GLOBAL `_gateway_queues` that is
> per-PROCESS — calling it from the parent webui_server sets an Event in the wrong process; the
> subprocess agent blocks forever. THE FIX: resolve must run INSIDE the child.

### End-to-end flow (each step names the real function)
spawn (parent gens session_key="webui-"+uuid4, env HERMES_GATEWAY_SESSION, prompt as ONE json
line, stdin kept OPEN) → child set_current_session_key + register_gateway_notify + start a
stdin-reader thread → dangerous cmd → _await_gateway_decision (approval.py:1217) blocks on the
_ApprovalEntry.threading.Event (300s deadline, fail-closed) → notify writes
{"ev":"pending_approval",...} to stdout → parent relays as WS {type:"approval_request"} +
flips run to waiting_for_approval (idle-reaper exempt) → card renders → user taps → POST
/api/gateway/approval → parent writes {"approval_response":{request_id,choice}} to the child's
STDIN → child reader calls resolve_gateway_approval(session_key,choice) LOCALLY → Event set →
agent unblocks → choice applied (once / session / always→approve_permanent+save).

### Cross-process transport (DECIDED): reuse the two pipes webui already owns.
- Request OUT: child notify → stdout NDJSON (the existing relay channel).
- Response IN: parent → child STDIN one json line → child-local resolve. (Never resolve in parent.)

### Mandatory runner changes (hermes_stream_runner.py — NOT "set an env var"):
- R1: replace `sys.stdin.read()` (line 51) with readline() of the prompt line, keep stdin open,
  `for line in sys.stdin:` reader thread consumes approval responses.
- R2: read HERMES_GATEWAY_SESSION → set_current_session_key before building the agent.
- R3: register_gateway_notify(session_key,_approval_notify) + start reader thread BEFORE chat;
  reader maps approval_response → resolve_gateway_approval(session_key,choice).
- R4: lock-guard _emit (line 34) — agent thread + notify path both write stdout; torn NDJSON
  line breaks the parent parser.
- finally: unregister_gateway_notify(session_key) (sets all blocked events → no 300s hang on exit).

### Safety invariants (NO fail-open — verified):
I1 timeout→DENY (gateway_timeout=300 default). I2 unreachable (notify raises / parent dies /
stdin EOF)→DENY. I3 missing gateway context→non-gateway fallback→DENY (never auto-allow).
I4 hardline floor (rm -rf /, mkfs, dd, forkbomb) blocked UNCONDITIONALLY before any prompt —
never routed to the card. I5 resolve ONLY in child. I6 _emit atomic. I7 save_config honors the
msvcrt sidecar lock (verify before ship).

### 'Always' semantics:
Immediate for current run (approve_permanent → in-memory _permanent_approved in the SAME
subprocess → next is_approved check passes). Persisted (save_permanent_allowlist → config
command_allowlist; fresh runs rehydrate at import). SCOPE = the PATTERN not the literal command
— the card MUST state this in plain language ("Always allow recursive-delete commands, forever")
so one tap can't silently fail-open. Persists EVERY key in pattern_keys, not just the primary.

### Stacked cards: resolve_gateway_approval is FIFO-only → an out-of-order tap resolves the
WRONG command. DECISION: serialize — child emits one card at a time, parent queues the rest
(no engine change). Card always echoes its OWN request_id (don't assume FIFO on the UI side).

### Split: PLANNER owns the runner rewrite (R1-R4) + parent webui wiring + the
/api/gateway/approval route + the serialize decision + I7 verify. EXECUTOR owns ONLY the card
UI (render on approval_request WS msg, Once/Always/Deny buttons, POST the decision, dark-mode-
safe, responsive, no timed auto-dismiss). Full executor task spec is in the workflow result.

---

## Stage 1 — Approve-once, then trust (SHIP FIRST — nearly free)
The skill gate already persists approvals via .pending markers. Generalize that to action
CLASSES: the first time Hermes wants to do a class of action (read_file, run_tests,
edit_config, a given shell-command pattern), the owner approves it ONCE; thereafter it's a
standing rule and never asks again.
- Reuse the existing approve-once machinery (skills_guard / write_approval / the .pending +
  sidebar pattern) — extend it to dangerous-command pattern_keys, not just skills.
- Persist class approvals (e.g. approvals.session_approved → a durable per-owner allowlist).
- EFFECT: eliminates the majority of interruptions (the routine ones). Unattended runs get far
  further with zero owner involvement. This is the baseline that makes Stage 2 worth building.

## Stage 2 — In-chat approve/deny card (BUILD SECOND)
Now the only approvals left are the rare, genuinely-decision-worthy ones. Wire the EXISTING
gateway approval path (api_server.py register_gateway_notify) into the WEB UI CHAT path
(currently hermes_stream_runner/oneshot, which must stop force-auto-approving and instead
register a notify callback that pushes a pending-approval event to the Web UI over WS).
- Hermes PAUSES the task; an Approve/Deny card renders in the chat (works on phone); the task
  WAITS for the tap; then continues (approve) or takes the deny path (report + pause).
- **THE CARD MUST CARRY ENOUGH CONTEXT TO DECIDE WITHOUT OPENING THE FULL AGENT VIEW** (owner
  emphasized this as much as the mechanism). Minimum fields:
  - WHAT action (e.g. `git push origin main`)
  - WHAT target (the prod remote / which file / which host)
  - ONE-LINE REASON Hermes wants it ("completes the deployment task")
  - CONSEQUENCE if denied ("denial pauses the workflow")
  Bad card: "Hermes wants to run a shell command — approve?" → blind approve / reflexive deny.
  Good card: "Run `git push origin main` on the prod remote — completes the deploy; denial
  pauses the workflow." → a real decision. Context design matters AS MUCH AS the mechanism.

## Stage 3 — Push notification (BUILD THIRD — small once Stage 2 exists)
Stage 2 + a wake-up. When the approval card renders, ALSO fire a phone push so the owner
doesn't have to be watching the UI. Same event, additional output. ~a day of work on top of
Stage 2. This is the true "walk away, get pinged only when it needs you" — the north star.

## Why this maps to "prompt → done → sleep"
- Stage 1 means most runs never need the owner at all.
- Stage 2 means when one DOES, it's a rare, well-contextualized tap.
- Stage 3 means he doesn't even have to be looking.
- Stage 0 means if he's truly gone, nothing dangerous happens and it's all waiting + explained
  when he's back.

## Build ownership
- Stage 1: mostly Hermes-internal (approval persistence) + a Web UI list — planner-owned
  design, parts may go to executor.
- Stage 2: the card UI is executor-grade once the event/pause mechanism (planner: wire
  oneshot→notify→WS) is done. Split at that seam.
- Stage 3: executor-grade (push on an existing event) once Stage 2 lands.
- SOUL.md (Hermes's constitution draft) should describe THIS model so Hermes knows it can ask
  the owner via the card and should write GOOD card context, not just "approve?".
