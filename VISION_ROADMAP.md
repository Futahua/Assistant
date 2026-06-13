# Vision & Technical Roadmap: Personal Agent Orchestration Network

This document captures the long-term architecture and vision for the self-hosted AI agent network.

---

## 1. The Core Vision
A personal, unified AI orchestration layer that operates frontier LLMs via their browser interfaces (avoiding API usage costs), controlled through Discord/Web UI, with real-time visual observability and the eventual capability to drive any Windows application.

---

## 2. Key Architectural Tenets

### ⚡ Lightning-Quick Local Execution (Plan Once, Execute Many)
Perception, planning, action selection, and error recovery should be decoupled:
- **Planning (Frontier LLM)**: The slow, remote LLM is called only at the start to generate a high-level step plan, or during major execution errors to re-plan.
- **Perception (Local Vision)**: A small, fast local vision model (e.g., Florence-2 or Moondream2) runs on the GPU to locate elements and classify page states in under a second.
- **Action Selection (Local Reasoning)**: A lightweight local LLM (e.g., Phi-3-mini or Qwen2.5-1.5B via Ollama) handles element mapping and simple decisions instantly.
- **Predictive Pre-fetching**: While a page loads or an action animates, the agent pre-fetches the next screen snapshot and pre-computes the next action.

---

## 3. Detailed Future Capabilities

### 🩺 1. Health & Capability Registry
A central registry where all services report status:
- OpenCode server (port `4099`), browser adapters (authenticity state), screencast sockets, and the Discord bridge.
- The system routes queries dynamically based on live capability, rather than hardcoded configuration.

### 🖱️ 2. Interactive Screencast Control (Human-in-the-Loop)
Turn the read-only screencast viewer into an interactive control surface:
- **Click-through**: When watching the agent in real time, you can click on the streaming frame to send click coordinates back to Playwright.
- **Human Correction**: If the agent gets stuck in a loop, you can manually steer the browser, and the agent continues executing from the new page state.

### 🖥️ 3. Windows Desktop Automation (`DesktopAgent`)
Extend the agent's reach to native Windows applications:
- **Screen Streaming**: Capture full screen or focused window frames using `mss` (low-latency python screen capture) and feed them to the same Web UI WebSocket stream.
- **Action Execution**: Control mouse and keyboard inputs via `pyautogui` and Win32 APIs.
- **Accessibility Inspection**: Parse native desktop element structures using Windows UI Automation (`pywinauto` or native COM API) to yield semantic trees.
- **Human Hand-off**: Provide a clean "Take Control / Release Control" lock in the UI so the mouse is never in a tug-of-war between you and the agent.

### 🧠 4. Persistent Task Memory
A local SQLite or JSON database storing summaries of past runs:
- Matches task intent (e.g., "search youtube") with successful URLs, elements clicked, and selectors that worked.
- Pre-seeds prompts with prior experience to avoid repeating past mistakes.

### 📝 5. Standardized Structured Errors
All failure paths must produce structured logs:
```json
{
  "status": "failed",
  "reason": "state_anomaly",
  "steps_taken": 4,
  "last_successful_state": "https://...",
  "screenshot_ref": "..."
}
```
Exposes clean user-facing error blocks instead of raw system prompt variables.
