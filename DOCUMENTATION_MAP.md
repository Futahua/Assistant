# Assistant Bot Network — Documentation Map

This is a master index of all documentation, manuals, setup instructions, and specifications across the collaborative agent network and its components. Use this map to quickly locate the right documentation.

---

## 🗺️ 0. Current Master Roadmap

*   **[docs/MASTER_ROADMAP.txt](file:///d:/LapSlop%20brotherhood/Programs/Assistant/docs/MASTER_ROADMAP.txt)** — **Master Roadmap (current)**. Covers both systems (Discord bridge bot + Hermes desktop app), architecture, build plans P0–P3, status, environment, and file index. Supersedes all other index docs.
*   **[docs/revised_architecture_plan.txt](file:///d:/LapSlop%20brotherhood/Programs/Assistant/docs/revised_architecture_plan.txt)** — **Full architecture spec (current)**. Complete project record including all fixes, agent-loop engine, auditor feedback, Deep Research pivot, and 7-layer target architecture.
*   **[docs/code_examples.txt](file:///d:/LapSlop%20brotherhood/Programs/Assistant/docs/code_examples.txt)** — Concrete Python patterns for P0 refactor (state machine, structured context, result ranker, events).
*   **[docs/full_codebase.txt](file:///d:/LapSlop%20brotherhood/Programs/Assistant/docs/full_codebase.txt)** — Raw source dump of all modified/new files for auditing.

---

## 📖 1. Core Manuals & Guides

*   **[CURRENT-WORKFLOW.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/CURRENT-WORKFLOW.md)** — **Code-Verified Source of Truth**. Current runtime topology, command flows, browser automation providers, Antigravity desktop action layer, turn-state behavior, and known doc/code drift.
*   **[assistant_manual.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/assistant_manual.md)** — **Primary User Guide**. Introduces the bots, explains how to start/stop the network via scripts, lists slash commands, and provides basic troubleshooting steps.
*   **[replication.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/replication.md)** — **Replication & Setup Guide**. Step-by-step instructions to clone the assistant ecosystem, recreate virtual environments, download Playwright, copy directories, and verify session keys on a new machine.

---

## 🤖 2. Bot Architecture & Specifications

### Bridge Bot & Gateway Coordination
*   **[discord/discord-bridge/ARCHITECTURE.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/discord-bridge/ARCHITECTURE.md)** — **Architecture & Operations**. Details the roles, directories, credentials, bot triggers, and WMI-based persistence mechanism for the gateway, bridge, and OpenClaw bots.
*   **[discord/discord-bridge/SETUP.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/discord-bridge/SETUP.md)** — **Bridge Setup Guide**. In-depth setup guide for RoketPunchaBluu, detailing headless OpenCode REST APIs, environment variables, startup/shutdown scripts, and Windows Task Scheduler integration.
*   **[discord/discord-bridge/README.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/discord-bridge/README.md)** — Short summary of the bridge bot's files and requirements.
*   **[discord/discord-bridge/OBSERVATIONS.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/discord-bridge/OBSERVATIONS.md)** — Core design observations, pitfalls, and learnings during bridge development.

### State & Relay Management
*   **[discord/RELAY.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/RELAY.md)** — **Collaborative Network & Command Relay**. Technical specification of the turn-based state machine (`state_manager.py`) and current Antigravity relay path through `desktop_action_layer.py`.

### Browser Automation
*   **[discord/browser_automation/browser_manager.py](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/browser_automation/browser_manager.py)** — Provider registry and query orchestration for ChatGPT, Claude, Gemini, and DeepSeek browser automation.
*   **[discord/browser_automation/deepseek_adapter.py](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/browser_automation/deepseek_adapter.py)** — DeepSeek web UI adapter, including authentication checks, DeepThink toggle, response extraction, and history extraction.

---

## 🧠 3. Hermes Agent Setup & Memory

### Installation & Configuration
*   **[HERMES-SETUP.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/HERMES-SETUP.md)** — Detailed environment setup, dependency checklists, and credentials for the Hermes agent.
*   **[HERMES-PIPELINE.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/HERMES-PIPELINE.md)** — Execution pipeline specifications for Hermes agent tasks.
*   **[HERMES-ZEN-MODEL-ISSUE.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/HERMES-ZEN-MODEL-ISSUE.md)** / **[HERMES-ZEN-SOLUTION.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/HERMES-ZEN-SOLUTION.md)** — Documentation mapping routing issues and their respective solutions for Zen/OpenCode models.

### Active Soul & Memories
*   **[HermesAI/.hermes/SOUL.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/HermesAI/.hermes/SOUL.md)** — The active personality and behavioral model used by the Hermes Gateway bot.
*   **[HermesAI/.hermes/memories/MEMORY.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/HermesAI/.hermes/memories/MEMORY.md)** — Persistent environment memory, common conventions, and system settings.
*   **[HermesAI/.hermes/memories/USER.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/HermesAI/.hermes/memories/USER.md)** — User preferences, profile details, and style expectations.

### Specialized Agent Skills
*   **[opencode/SKILL.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/HermesAI/.hermes/skills/autonomous-ai-agents/opencode/SKILL.md)** — OpenCode CLI autonomous agent control instructions (one-shot, background sessions, REST API usage, and command parameters).
*   **[opencode-windows-relay/SKILL.md](file:///d:/LapSlop%20brotherhood/Programs/Assistant/HermesAI/.hermes/skills/autonomous-ai-agents/opencode-windows-relay/SKILL.md)** — Windows-specific environment patches, env unset scripts, sidecar autodiscovery workarounds, and command wrappers.

---

## 🦞 4. OpenClaw Autonomous Agent (Local Files)

These files configure the local, Node-based OpenClaw gateway and its workspace rules on the host:
*   **[openclaw.json](file:///C:/Users/admin/.openclaw/openclaw.json)** — Global configuration mapping providers (Ollama), model options, and local web search tools.
*   **[gateway.cmd](file:///C:/Users/admin/.openclaw/gateway.cmd)** — The local Windows launcher script that boots the Node.js OpenClaw gateway on port 18789.
*   **[workspace/AGENTS.md](file:///C:/Users/admin/.openclaw/workspace/AGENTS.md)** — Operational workspace guidelines, memory management policies, group chat contribution limits, and heartbeats.
*   **[workspace/SOUL.md](file:///C:/Users/admin/.openclaw/workspace/SOUL.md)** — Personality rules (direct feedback, resourcefulness, earning trust, boundaries) of the OpenClaw agent.
*   **[workspace/TOOLS.md](file:///C:/Users/admin/.openclaw/workspace/TOOLS.md)** — Nicknames, camera locations, SSH hosts, and voice preferences customized for the local setup.
*   **[workspace/IDENTITY.md](file:///C:/Users/admin/.openclaw/workspace/IDENTITY.md)** — Workspace identity blueprint.
