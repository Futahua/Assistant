# Implementation Plan: Hermes UI Visual Overhaul & Memory Integration

We will upgrade the Research Assistant Web UI to act as a direct, deeply integrated portal for **Hermes**. Rather than just wrapping OpenCode, the Web UI will now load and inject Hermes' persistent memories, display available skills, and provide an interactive memories editor in a tabbed settings dashboard. We will overhaul the styling using the desaturated Risograph zine aesthetic and component layout provided in `D:\botanical-zine-assistant`.

---

## User Review Required

> [!IMPORTANT]
> **Dynamic Context Injection**: The Web UI agent will now read and prepend memories from `USER.md` (user preferences) and `MEMORY.md` (system constraints) along with the active skills list from your `HermesAI/.hermes` folder. This ensures the Web UI behaves with the exact same personality and rules as the Discord bot.

> [!TIP]
> **Interactive Memory Editing**: You will be able to edit, add, or delete memory blocks directly from the settings panel. Changes will write back to `USER.md` and `MEMORY.md` on disk.

---

## Open Questions

> [!NOTE]
> All design theme questions have been resolved. The layout and styles will be ported from the template files at `D:\botanical-zine-assistant`.

---

## Proposed Changes

### 1. Backend: memories API, skills API & context injection (webui_server.py)

#### [MODIFY] [webui_server.py](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/browser_automation/webui/webui_server.py)
* **API: `/api/memories` (GET / POST):**
  * Read `USER.md` and `MEMORY.md` from `HermesAI/.hermes/memories/` and split them by the section separator symbol (`§`) to return lists of blocks.
  * Accept updates, join blocks with `\n§\n`, and save them securely back to disk using file locks.
* **API: `/api/skills` (GET):**
  * Walk the `skills/` directory, find all `SKILL.md` files, parse description and category metadata from the YAML frontmatter, and return them as a catalog list.
* **Context Injection**:
  * Implement `build_hermes_context()` to construct the prompt prefix.
  * In `run_agent_workflow()`, load the system context and prepend it to the query prompt so the agent behaves as Hermes.

---

### 2. Frontend: Tabs, Memories Editor & Skills Catalog (app.js, index.html, style.css)

#### [MODIFY] [index.html](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/browser_automation/webui/static/index.html)
* Load the typography fonts from Google Fonts: `Playfair Display`, `Lora`, `Space Grotesk`, `DM Sans`, and `JetBrains Mono` / `iA Writer Mono`.
* Incorporate the zine grid structure, decorative stamps/decals, and botanical drawings structure from [App.tsx](file:///D:/botanical-zine-assistant/src/App.tsx).
* Expand the settings overlay into a tabbed interface with four panels:
  - **General Settings**: Theme (Soot Dark / Warm Parchment Light), default research toggle, priority.
  - **User Profile (USER.md)**: Dynamic editor showing sections of preferences with edit/delete/add actions.
  - **System Learnings (MEMORY.md)**: Dynamic editor showing system memories and rules with edit/delete/add actions.
  - **Installed Skills**: A filterable catalog of all skills showing category badges, descriptions, and collapsible documentation.

#### [MODIFY] [app.js](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/browser_automation/webui/static/app.js)
* Port the tab switching, specimens selection, and logging state logic from [App.tsx](file:///D:/botanical-zine-assistant/src/App.tsx).
* Load memories and skills dynamically when the Settings modal opens.
* Bind actions to save edited memory blocks, create new blocks, and delete blocks through POST requests to `/api/memories`.
* Implement search/filter logic for the skills catalog.

#### [MODIFY] [style.css](file:///d:/LapSlop%20brotherhood/Programs/Assistant/discord/browser_automation/webui/static/style.css)
* **Desaturated Risograph Pop-Zine Style**:
  * Port the color palette variables (parchment `#f0ead8`, ink black `#1a1a18`, dusty rose `#c97b8a`, turmeric saffron `#d4a853`, and periwinkle `#7b85b0`).
  * Force raw, square-jawed brutalist edges (`border-radius: 0px !important`) and remove glowing styles or synthetic drop-shadows.
  * Apply the custom double-grain paper background texture overlay (inline SVG noise).
  * Port styles for key components including outline title markers, console blocks, tabs, and layout grids from [D:\botanical-zine-assistant\src\style.css](file:///D:/botanical-zine-assistant/src/style.css).

---

## Verification Plan

### Automated Tests
- Run `python -m unittest` or equivalent test suite if exists.
- Run a verification script that logs in, reads memories via `/api/memories`, runs edits, saves them, and validates the file changes on disk.

### Manual Verification
1. Open settings, switch tabs, and verify the UI transitions smoothly.
2. Edit a preference block in "User Profile", click save, and check `USER.md` on disk to verify the file was updated.
3. Search for a skill in the "Installed Skills" tab, expand it, and verify the full description displays cleanly.
4. Run a Web UI query and verify (via logs) that the Hermes system context is successfully injected into the prompt.
