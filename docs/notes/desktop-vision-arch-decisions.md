---
name: desktop-vision-arch-decisions
description: Decided architecture for Tasks 8 (local vision/reasoning) and 9/10 (Windows DesktopAgent) — route through Ollama not bespoke PyTorch; UIA-first hybrid with in-process input lock
metadata: 
  node_type: memory
  type: project
  originSessionId: a276fe74-4710-4763-afde-1c98ff581d9e
---

Architectural decisions from the Task 6/7 review (2026-06-13), to guide Tasks 8–10 of the VISION_ROADMAP.

**Task 8 (local GPU vision/reasoning):** Build nothing yet. DOM/Accessibility-Tree first handles ~95% of web tasks at 0 VRAM. When vision is genuinely needed (canvas/WebGL, pixel-only widgets, image-baked text), route a screenshot through **one warm Ollama service** (`qwen2.5-vl:7b`) via the EXISTING OpenAI-compatible `query_direct_provider` client at `http://127.0.0.1:11434/v1` — a routing decision, not new code. Do NOT inline PyTorch/Transformers (Florence-2/Moondream) into agent processes (cold-load per call, VRAM contention with Chromium on WDDM, fragile Windows CUDA). Bespoke PyTorch only ever justified for grounding boxes/masks, as a separate microservice, earned by latency logs. First concrete step: instrument the "DOM/AX yielded no actionable target" branch and log it before provisioning any model.

**Tasks 9/10 (Windows DesktopAgent):** UIA-first hybrid. Tier 1 = pywinauto `backend="uia"` resolving by AutomationId > ControlType+Name > Name, acting via control patterns (Invoke/SetValue/Toggle) — **prefer message-based actuation over global cursor input** (kills focus-steal, DPI drift, occlusion, human-contention at once). Tier 2 = native `Windows.Media.Ocr` + OpenCV template (scoped to window rect). Tier 3 = vision/pixel + pydirectinput. Cache winning tier per (app, element). Planner sees semantic intent only, never coordinates.

Capture: `mss` for on-demand agent state screenshots; Desktop Duplication API (DXGI) + HW encode for the live web-UI screencast; `PrintWindow(PW_RENDERFULLCONTENT)` → `Windows.Graphics.Capture` for occluded/minimized windows. Set Per-Monitor-V2 DPI awareness at process start; one physical/virtual-desktop coordinate space.

Input lock: authoritative state lives **in the agent process** (same process that calls SendInput), NOT the web server. Single `Arbiter.inject()` choke-point — the only SendInput call site. State machine IDLE→AGENT_CONTROL→HUMAN_OVERRIDE/HUMAN_CONTROL, latched KILLED. Heartbeated lease, default-to-human on expiry, re-check token + injected-flag human-activity (WH_*_LL hooks, LLMHF_INJECTED) immediately before every injection, instant preemptive abort, global-hotkey kill-switch. Confine all UIA/COM to one STA worker thread/process. v1 scope: allowlisted non-elevated apps only, refuse password fields, human-confirm destructive actions, treat screen text as untrusted data. Aligns with Microsoft UFO² Desktop AgentOS.

Relates to [[zero-friction-security]] (the input lock must never lock out the owner) and [[tri-agent-plan]].
