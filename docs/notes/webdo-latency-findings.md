---
name: webdo-latency-findings
description: "Measured /web-do agent pain points — opencode.exe stdin hang (fixed), 8.4s/step subprocess overhead; local vision (literal Task 8) is the wrong fix"
metadata: 
  node_type: memory
  type: project
  originSessionId: a276fe74-4710-4763-afde-1c98ff581d9e
---

Telemetry investigation (2026-06-14) of the /web-do agent loop (agent_controller.py web_do + call_llm), to decide whether Task 8 (local GPU vision) is worth building. Added a zero-overhead telemetry layer gated by env AGENT_TELEMETRY=1, writing JSONL to discord/browser_automation/downloads/agent_telemetry.jsonl; analyze with discord/browser_automation/analyze_telemetry.py. Harness: discord/browser_automation/_telemetry_harness.py (drives web_do standalone against live OCServer :4099 with an isolated browser profile on port 9228).

**ROOT-CAUSE BUG FOUND & FIXED:** call_llm spawned `opencode.exe run` via create_subprocess_exec WITHOUT redirecting stdin, so the CLI blocked on a TTY and timed out after 60s on EVERY reasoning step — the agent was effectively non-functional (0% real task success, ~155s of garbage per task, falling through to expired browser providers). Fix = add `stdin=asyncio.subprocess.DEVNULL` to the create_subprocess_exec call. Verified: same call went 60s-hang → 3.7s working ("pong"). The model `opencode/big-pickle` is REAL (server's custom `opencode` provider has it) — model was never the problem, stdin was. **Must restart the bridge** for the fix to reach the live agent (bridge runs web_do, via /web-do slash + message handler).

**MEASURED LATENCY (3 working multi-step runs, 24 LLM calls):** ~12.5s per remote reasoning step, of which subprocess (spawn opencode.exe + create REST session) = **8.4s (67%)**, polling (>=2s floor) = 4.1s, actual inference is the small remainder. 71% of each run's wall-clock is LLM round-trips. A 12-step task ~150s.

**VERDICT on Task 8:** Literal Task 8 (local vision / Florence-2 / Moondream for element mapping) = WRONG fix — 0% of observed failures were perception/element-mapping; they were reasoning/navigation. The real cost was the **subprocess-per-step architecture**, not remote-vs-local and not vision. See [[desktop-vision-arch-decisions]] (vision belongs to the future DesktopAgent, not web).

**DONE (2026-06-14): HTTP-direct fast path SHIPPED.** Replaced the per-step `opencode.exe run` subprocess with a direct `POST /session/{id}/message` (body MUST nest model as `{"model":{"providerID","modelID"},"parts":[{type:text,text}]}` or it misroutes to google→no key). New methods in opencode_client.py: `_post_message_inline`, `reason(system_text,user_text)->raw_text`, `_model_obj` (guards bare model id). New typed errors: `ProviderAuthError` (empty/unparseable 200 OR missing step-finish marker = provider dead → skip subprocess, go A/B; do NOT retry same provider), `EmptyResponseError`. call_llm tries C0 (HTTP-direct) first, falls to C (subprocess) only on transient OpenCodeClientError. **Measured: 12.5s→7.7s per LLM call (subprocess overhead 8.4s→0), run wall-time 119s→70s (~41% faster).** The remaining ~7.7s/call is genuine inference (where a faster/local model would help next, if ever). **Task 9/10 reuse PROVEN:** `reason()` drove a desktop UIA-tree (Notepad, AutomationId menu items) → returned `{"tool":"click","params":{"target":"Settings"}}` with zero browser involvement — the transport/perception-agnostic reasoning core the DesktopAgent will call with a pywinauto UIA tree instead of a Playwright AX tree.

Still open: 2/3 runs hit step budget without confidently finishing (reasoning quality, not speed). Secondary config note: OpenCode server's `google` provider has no GOOGLE_GENERATIVE_AI_API_KEY; authed providers are openrouter + ollama-cloud + the custom `opencode` one (big-pickle works). Telemetry: AGENT_TELEMETRY=1, analyze_telemetry.py now also reports inference_s for the C0 path. Relates to [[phone-revive-recovery]].
