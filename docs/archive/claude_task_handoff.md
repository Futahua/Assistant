# Handoff & Architectural Transition: Tri-Agent Unified Workspace

Welcome, Claude! You are taking over a personal pair-programming development workspace on a Windows host. Below is the full environmental context, completed work details, and the architectural/design specs for the next phase.

---

## 1. Environment & Codebase Context
- **Root Directory**: `D:\LapSlop brotherhood\Programs\Assistant`
- **Active Stack**:
  - **Discord Bridge / Web UI Server**: [main.py](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/discord-bridge/main.py) (starts the HTTP/WS server on ports `5000` and `5001`).
  - **OpenCode Model Server**: Running locally on port `4099` (uses `opencode/big-pickle`).
  - **Gateway / OpenClaw**: Active bot clients in the collaborative network.
- **Orchestration**:
  - Stop all processes: [stop-bridge.ps1](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/discord-bridge/stop-bridge.ps1)
  - Start/Restart processes: [start_all.ps1](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/discord-bridge/start_all.ps1) (e.g. `powershell -File .\start_all.ps1 -Bot Bridge`).
  - *Process Rule*: To run background servers persistently without being terminated by parent shells, spawn them detached via WMI (handled natively by `start_all.ps1`).
- **Security PIN**: `140308` (configured as `WEBUI_PIN` in `.env`).

---

## 2. Completed Work (Session Walkthrough)
- **Full-Machine File Explorer**: Removed the containment boundaries. Users can now view, traverse, and download files from any drive letter (e.g. `C:/`, `D:/`).
- **Hidden/System Filtering**: Programs like `$RECYCLE.BIN` and `$AV_ASW` are programmatically skipped using `ctypes` attribute checks.
- **API Cache Prevention**: Added `Cache-Control: no-store, no-cache, must-revalidate` headers to all Web UI API responses in `webui_server.py`.
- **Service Worker Eviction**: Bumped the PWA cache version (`research-assistant-v2`) in `sw.js` to force the browser to invalidate stale assets and load the updated interface.

---

## 3. The Vision: Tri-Agent Unified Workspace
The user has 3 active bots that must be controlled centrally and **share the same skills and memories**:
1. **Im Minkook** (Gateway Bot)
2. **FASHION** (OpenClaw - Web Browser Automation Agent)
3. **RoketPunchaBluu** (Bridge Bot - Local Execution)

### Target Tasks for Claude:
- **Shared Config Directory**: Ensure the `.env` settings for all 3 bots (`hermes-agent`, `discord-openclaw`, and `discord-bridge`) point to the exact same absolute path: `D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes`.
- **Concurrency Locking**: Build file locks or synchronization for `USER.md` and `MEMORY.md` since all 3 bots read/write to them.
- **Context Injection**: Prepend Hermes' system context (memories + skills) to all Web UI chat queries, so the Web UI agent behaves with the same memories and rules as the Discord bot.
- **Memories API & Editor**: Expose GET/POST endpoints at `/api/memories` in `webui_server.py`. Create an interactive visual editor in the Web UI Settings panel to view, add, edit, or delete `§`-separated blocks of memories.
- **Skills Catalog**: Expose a `/api/skills` endpoint to list available `SKILL.md` documents. Render a filterable, searchable skills list in the Settings panel.
- **Bot Network Status**: Add a settings view showing the live health, active PIDs, and running models of all 3 bots.

---

## 4. Visual Overhaul Specification (Brutalist Pop-Zine Style)

The user has prepared the layout templates and styling boilerplate under `D:\botanical-zine-assistant`. You must port these directly into the main Web UI workspace:

- **Styling Boilerplate**: Port the desaturated Risograph zine stylesheet from [style.css](file:///D:/botanical-zine-assistant/src/style.css) into the main workspace's stylesheet at [style.css](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/browser_automation/webui/static/style.css).
- **React Layout / Component Structure**: Use the layout structure, specimen details, and custom icon setup from [App.tsx](file:///D:/botanical-zine-assistant/src/App.tsx) as the structural guide. Translate this layout from React into the vanilla HTML/JS codebase in the main workspace's [index.html](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/browser_automation/webui/static/index.html) and [app.js](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/browser_automation/webui/static/app.js).

### Styling Directives & Theme:
- **Desaturated Risograph Pop-Zine**: Warm off-white/parchment background (`#f0ead8`), soot/charcoal ink blacks (`#1a1a18`), dusty rose accents (`#c97b8a`), and turmeric saffron highlights (`#d4a853`).
- **Tactile Details**:
  - Raw, square-jawed brutalist edges (`border-radius: 0px !important`).
  - No synthetic shadows or glows.
  - A double-grain parchment overlay texture (inline SVG noise filter).
  - Outlined title blocks with monospace markers and offset borders.
- **Specimen Excerpt Layout**: Integrate the botanical specimens lists, chemical details, console logs, and dynamic interactive decals.
- **Dark Mode**: Support the inverse ink mode (`body.dark-mode` switching to charcoal `#1c1c1e` and warm cream `#eee5cf`).
