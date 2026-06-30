> **STATUS: PARTIALLY APPLIED (2026-06-21).** The core decision IS done: the Gateway bot now
> forces `research_mode=False` so the Web UI chat always runs real Hermes (webui_server.py:3414).
> The research subsystem is retained (not retired) and remains invokable for non-Gateway bots.
> The remaining items here (porting research's web-LLM panel into Hermes, retiring code) are
> NOT done and are proposals. For current state see [STATUS.md](STATUS.md).

# Unify the Web UI chat onto ONE engine (real Hermes) (PARTIALLY APPLIED)

> Owner decision (2026-06-21): "I want it to work seamlessly. Hermes already has built-in
> browser automation; I slapped on yet another mode to play around with but it's hugely
> inconsistent with no real use. I want the correctly-developed version."
>
> So: RETIRE the bolted-on "Research Mode" (the AgentRuntime browser-research engine) as a
> separate chat path. Make the REAL Hermes (stream_hermes → hermes_stream_runner, with the
> approval gate + full toolset INCLUDING its own browser automation) the ONE chat engine.
> Nothing to toggle, nothing inconsistent. This ALSO fixes both live-smoke bugs at the root.

## Why this is the right call (verified, not assumed)
- **Hermes already has browser tools** (verified): browser_tool.py, browser_cdp_tool.py,
  web_tools.py, session_search_tool.py, browser_camofox, browser_supervisor. So retiring the
  research-mode browser agent loses NO web capability — Hermes can browse/search itself.
- **The two paths are redundant.** Research Mode ON = AgentRuntime (PLANNING→SEARCH→FINISH web
  research, no real tools, no approvals — "plan & describe"). Research Mode OFF = real Hermes
  (shell/file/desktop/browser/delegation + the approval gate). The owner only ever wanted the
  latter; the former was an experiment that didn't pan out.
- **It fixes BUG-1 + BUG-2 at the root:** BUG-1 (card never fires) was because the default
  (Research ON) path never runs Hermes's tools or the gate. BUG-2 (orphan loading-dots after
  cancel) is the research path's separate placeholder rendering. Remove the research path →
  both gone.

## The ONE thing that genuinely depends on the research path (must be handled)
The `shared_browser_mgr` + the **live CDP screencast / automation-viewer** in the UI are driven
by the research/browser-automation subsystem. If AgentRuntime is retired, decide:
- (a) Point the screencast/automation-viewer at HERMES's browser session (its browser_cdp_tool
  exposes a CDP endpoint), so "watch the browser" still works while Hermes browses; OR
- (b) Accept the automation-viewer goes idle unless a browser task is running, and feed it from
  Hermes's browser when it IS. Either way the viewer should reflect HERMES's browsing, not a
  separate agent's.
This is the only capability to preserve; everything else the research path did, Hermes does.

## Plan (phased; each verifiable; PLANNER owns the routing, EXECUTOR owns UI cleanup)

### P1 — Make real Hermes the default+only chat engine (PLANNER — webui_server.py)
- In `run_single_bot_turn`: for the gateway bot, ALWAYS take the stream_hermes path (the real
  Hermes runner with approvals), regardless of research_mode. Stop branching to AgentRuntime
  for gateway. (Keep OpenClaw/Bridge companions on their own backends — don't touch those.)
- Decide what `researchMode` means now: either ignore it for gateway, OR repurpose it as a
  HINT passed into Hermes's prompt ("you may browse the web to research this") rather than a
  different engine. Recommend: ignore the separate engine; optionally pass a "research-friendly"
  hint. VERIFY: a gateway chat with the toggle ON and OFF both go through stream_hermes (check
  the spawned subprocess + that the approval gate is reachable).

### P2 — Fix BUG-2 (orphan loading bubble) — may be MOOT after P1
Once the research path is gone, the orphan ■■■ placeholder it rendered is gone too. But
harden anyway: on step==='cancelled' (and on 'error'/'done'), clear ANY element in
messagesContainer with dataset.streaming==='1' or a .typing-dots child, not just
liveAgentMessageElement. (Defensive — a stuck loading bubble should be impossible.) EXECUTOR.

### P3 — Preserve the automation-viewer (PLANNER decides wiring, per "the ONE thing" above)
Wire the screencast/automation-viewer to Hermes's browser CDP endpoint so "watch it browse"
still works under the unified path. If non-trivial, stage it: ship P1/P2 first (chat works),
then reconnect the viewer.

### P4 — UI cleanup: retire the Research toggle (EXECUTOR — app.js/index.html/style.css)
- Remove the navbar `research-toggle` + the `setting-research-default` settings row + the
  `researchModeDefault` setting + the `researchMode` WS param (or hardcode it). The chat is
  just "Hermes" now — no mode switch. (If P1 repurposes researchMode as a hint, keep a
  renamed toggle like "Let Hermes browse the web" instead — owner picks.)
- Rename leftover "RESEARCH_ASSISTANT" cosmetics if desired (owner taste).

## ⭐ THE DECIDING FRAME (owner, 2026-06-21): "agents do my work for me, on any website,
## on any desktop app. viewing it live is optional. I want REAL CAPABILITY."
Against THIS bar the two paths are not peers:
- Research Mode = browse + REPORT. Cannot act on the machine, cannot drive desktop apps, cannot
  chain find→do. It is a research READER, not a worker. A dead end for the dream by design.
- Hermes = the ONLY engine that aims at the dream: browser + DESKTOP control (verified: drove
  Notepad) + shell + files + delegation, chainable in one agent. "Log into the site, pull the
  number, write it to the file, open the app" is possible ONLY on the Hermes path.
So unifying onto Hermes removes the thing that CAN'T do the work, not a competing capability.
The screencast/live-view question is now DEMOTED: owner says viewing is OPTIONAL. So P3 (rewire
the viewer to Hermes) is a nice-to-have, NOT a blocker — do P1/P2 (unify + bug) without it.

## ⚠️ THE REAL GAP (separate from this cleanup): the dream is UNPROVEN.
Hermes HAS the tools (browser via agent-browser, desktop via computer_use, shell, files). What
is NOT proven: that it can RELIABLY (a) log into a real logged-in website and complete a
multi-step task, and (b) drive a real third-party desktop app end-to-end. Desktop was proven
only on Notepad (a trivial app). Web was proven only on read/lookup, not logged-in multi-step
action. THIS — reliable real-work on arbitrary sites/apps — is the actual frontier of the
owner's dream and deserves its own focused proving track AFTER the cleanup. Do not conflate
"unified the chat onto Hermes" with "the dream works."

## Open decision for the owner (surfaced, not assumed)
Does the `researchMode` toggle DISAPPEAR entirely (pure one-engine seamless), or become a
soft HINT ("allow web browsing")? Recommend: disappear — Hermes decides when to browse, which
is the "seamless, it just does the right thing" the owner asked for. Keep a toggle only if the
owner wants explicit control over whether it's allowed to go online.

## NOT in scope / don't break
- OpenClaw (Fashion/Cerebras) + Bridge (OpenCode) companion bots — leave on their backends.
- The approval system (just built + verified) — P1 makes it actually REACHABLE on the default
  path, which is the whole point.
- Checkpoints, the watch panel, identity files — all done; untouched.
