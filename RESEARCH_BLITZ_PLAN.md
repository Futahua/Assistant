> **STATUS: PROPOSED — NOT BUILT (as of 2026-06-21).** This is a design proposal for speeding
> up the browser/research subsystem. Nothing here is implemented. The research subsystem is
> currently NOT the default chat path (the Gateway bot forces `research_mode=False`), so this is
> low priority. For current state see [STATUS.md](STATUS.md).

# Research loop "mega blitz" — under 2 minutes, reliable (PROPOSAL)

> Owner (2026-06-21): "make the research loop reliable" + "make it mega blitz" + the hard
> target — **"I don't have to wait more than 2 min for a result."** So the goal is a measurable
> SLA: a research query returns in < 120s, every time, without the chatbox-rejection stalls.
> Keep the part that WORKS (clean web-LLM consults); fix the inside-out + slow parts.

## Where the time actually goes (verified in agent_runtime.py — not guessed)
- **Budget is 5 minutes / 15 steps** (`max_steps:15`, `max_runtime_seconds:300.0`, lines 42-43).
  That's 2.5× the owner's ceiling, by default.
- **The loop is SEQUENTIAL** (`while not budget.exhausted()`, line 288): each step = a LOCAL
  LLM planning call (`propose`, 60s timeout) + one tool (search/extract/web-LLM), one after
  another. 15 sequential steps × (plan + tool) = multi-minute crawl.
- **12,000-char context** dragged each step (`graph.to_context(max_chars=12000)`, line 357) —
  the "hundreds of lines" that also get dumped into consumer chatboxes (→ rejections).
- **CALL_PROVIDER** ships that big context into a consumer chat UI (gemini/chatgpt) — which
  rejects oversized pastes → stalls + the fallback chain tries the next provider sequentially.

## The 2-minute budget, allocated (design backward from 120s)
A hard wall-clock deadline of **110s** (10s safety margin under 120). Within it:
- **Plan once, act in parallel, synthesize once.** Replace the plan→act→reflect→plan ping-pong
  (N local LLM calls) with: ONE upfront plan (≤15s) → fan out ALL its sub-tasks CONCURRENTLY
  (≤70s, capped) → ONE synthesis (≤20s). 3 LLM calls total, not 15.
- Every external call gets a HARD per-call timeout well under the budget (e.g. search 15s,
  extract 20s, web-LLM 30s) so one slow site/provider can't eat the whole window.

## The fixes (each maps to a time sink)

### F-A — Tighten the budget to the SLA (config + loop)
`max_runtime_seconds: 300 → 110`; `max_steps: 15 → ~6`. Add a HARD asyncio deadline on the
whole `run()` so it ALWAYS returns by 110s with the best answer so far (partial > hang).
Wrap the loop in `asyncio.wait_for(..., timeout=110)` and on timeout, force a synthesize from
whatever evidence exists. **No query ever exceeds 2 min — guaranteed by the wall, not by luck.**

### F-B — Parallel tool execution (the big speed win)
Today tools run one-per-step sequentially. Change: when the planner recommends multiple intents
(it already returns `recommended_intents` as a LIST, 1-3), execute them CONCURRENTLY
(asyncio.gather) instead of looping. Fan out search + extract + a web-LLM consult at once; take
results as they land. Slowest single tool (capped at its timeout) sets the step latency, not the
sum. This alone collapses most of the multi-minute crawl.

### F-C — Fix the chatbox-rejection root cause (reliability)
CALL_PROVIDER must send a CLEAN, HUMAN-SIZED prompt — never the 12K-char graph dump. Before any
web-LLM call: summarize/scope the ask to a focused question (the local model can compress the
state into a 1-2 paragraph question in the same planning call it's already making). Consumer
Gemini/ChatGPT answer a normal question; they reject a 500-line paste. Cap the web-LLM prompt at
e.g. 1500 chars. This kills the "hilarious rejection" stalls.

### F-D — Fewer planning round-trips (cut LLM ping-pong)
Reflection currently runs as its own step between plans. Fold reflect INTO the single upfront
plan ("here's the query — give me the 1-3 things to do, in parallel, and the sufficiency bar").
Re-plan ONLY if the first parallel batch came back empty/insufficient (≤1 re-plan). Target: 2-3
total LLM calls per query, not 10-15.

### F-E — Cap + tier the provider fallback (no sequential 4-provider crawl)
Today: gemini→deepseek→chatgpt→claude tried SEQUENTIALLY on failure (each can be slow). Change:
fire the top-2 providers CONCURRENTLY, take the first success, cancel the rest. A rate-limited or
slow provider never blocks — its sibling answers. Respect the existing rate_limit_tracker
(skip cooling-down providers up front).

## Verification (the SLA is the test — measurable, not vibes)
- Time 5 representative research queries end-to-end. EVERY ONE must return < 120s.
- A query that names a provider ("ask gemini: X") returns Gemini's real answer < 120s with NO
  oversized-paste rejection in the logs.
- A deliberately-hard query (slow sites) STILL returns by the 110s wall with a partial answer +
  a note, never hangs.
- No regression: answers are still correct/cited; CALL_PROVIDER still reaches the real web LLMs.

## Build split
- PLANNER (off-bus, the loop internals): F-A budget/deadline wall, F-B parallel tool exec,
  F-C clean-prompt compression, F-D fold-reflect, F-E concurrent provider race. These are
  agent_runtime.py / research_agent.py changes — judgment-heavy concurrency work, mine.
- EXECUTOR: minimal — maybe surface a "research running… (Xs)" timer in the UI so the <2min is
  visible. Optional.

## NOT in scope / preserve
- The WORKING clean CALL_PROVIDER consult (just make its prompt clean + concurrent).
- Hermes's own stack — untouched (this is fixing the research path the owner wants to keep+love).
- Don't retire anything; this is making the kept thing FAST + RELIABLE, per the owner.
