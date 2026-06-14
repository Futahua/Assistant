# Unified Agent Spine — Design (review before build)

**Goal (owner-chosen):** *One agent, any surface.* The same loop drives **web**, **code**, and
(later) **desktop** through the model-agnostic `reason()` core, routed from one command. Spine first;
desktop is a future plug-in, not a parallel build.

**Why this and not features:** The capability ceiling is set by the *absence of a shared spine*, not by
missing features. Today there are 3+ incompatible action vocabularies, so every cross-cutting concern
(approval, cancel, memory, HITL steering, telemetry) is built 1–3× or not at all. Build the spine and
each becomes write-once, inherit-everywhere — and the uniquely-yours pieces (desktop, vision fallback,
unified phone control) become cheap plug-ins instead of 3× rebuilds.

---

## Key finding that shapes the design

**Hermes already has a toolset architecture** (`hermes-agent/toolsets.py`): named toolsets (`file`,
`terminal`, `todo`, `memory`, `subagent`, `mcp`, **`browser`**, …) of tools with descriptions + schemas.
It is not just a coding agent — it is a *general* agent whose tool model is ~80% of the spine we need.

**Therefore the spine is convergence, not invention.** We do NOT design a brand-new abstraction and bolt
three surfaces onto it. We promote the *intersection* of (Hermes toolset model) ∪ (web `ToolDefinition`)
to a single canonical contract, then make web_do and the future DesktopAgent register into it.

The three real shapes today:
- **Web** (`agent_controller.py:133`): `ToolDefinition{name, description, handler, schema, requires_page}`
  + observation = `extract_accessibility_tree()` text + `data-agent-ref` `e1..eN` element refs.
- **Hermes** (`toolsets.py`): named toolsets → tools with `{name, description, input_schema, handler}`.
- **`reason()`** (`opencode_client.py`): `(system_text, user_text) -> raw_text`, model-agnostic,
  perception-agnostic. Already the spine's load-bearing primitive; its docstring already anticipates a
  desktop/UIA caller.

---

## The contract (two small types)

### 1. `Action` / `Tool` — the unified action vocabulary

```python
@dataclass
class Tool:
    name: str                       # "click", "edit_file", "uia_invoke", "shell"
    description: str                # what it does + a one-line params spec (drives the prompt)
    params_schema: dict | None      # JSON-schema of params (validation + prompt hint)
    handler: Callable               # async (ctx: SurfaceContext, params: dict) -> ActionResult
    surface: str                    # "web" | "code" | "desktop"  (for routing + telemetry)
    destructive: bool = False       # gates HITL approval (see cross-cutting §)

@dataclass
class ActionResult:
    status: Literal["ok", "error", "blocked", "cancelled", "needs_approval"]
    summary: str                    # human/log line
    data: dict | None = None        # tool-specific payload (extracted text, file diff, …)
    ref: str | None = None          # element/file/symbol this acted on (for grounding/memory)
    last_good_state: dict | None = None  # for recovery
```

`ActionResult` is the promoted, generalized form of web's `classify_failure`/`build_failure_report`
(`agent_controller.py:560/599`) — every surface returns the *same* structured result, so retries,
logging, memory, and HITL all read one shape.

### 2. `Observation` — the unified perception vocabulary

```python
@dataclass
class Observation:
    surface: str                    # "web" | "code" | "desktop"
    summary_text: str               # the textual tree the model reasons over
    elements: dict[str, str]        # ref -> human description ("e7" -> "Search button")
    meta: dict                      # url/title (web), cwd/file (code), window/app (desktop)
    errors: list[str]               # console errors, diagnostics, blocked reasons
    image: bytes | None = None      # OPTIONAL screenshot, only when text is insufficient (§ vision)
```

The web `extract_accessibility_tree()` already produces ~90% of this — we *name* it and reuse it.
The `ref` scheme is the unifier: web `data-agent-ref e1..eN`  ≅  desktop UIA `AutomationId`  ≅  code
file/symbol handles. One addressing scheme across all surfaces.

### 3. `SurfaceProvider` — what each surface implements

```python
class SurfaceProvider(Protocol):
    name: str                              # "web" | "code" | "desktop"
    async def observe(self) -> Observation: ...
    def tools(self) -> list[Tool]: ...     # the ToolSet this surface registers
```

- **WebSurface**: wraps the Playwright page; `observe()` = ax-tree; `tools()` = navigate/click/type/…
- **CodeSurface**: wraps Hermes (or OpenCode); `observe()` = cwd/file/diagnostics summary;
  `tools()` = read_file/edit/shell/grep — **delegating to Hermes's existing handlers** (own the
  interface, rent the engine — do NOT reimplement diff-apply/search).
- **DesktopSurface** (future): wraps pywinauto; `observe()` = UIA tree; `tools()` = uia click/type/key.

### 4. `agent_loop` — the single loop (replaces the 2–3 separate loops)

```python
async def agent_loop(objective, surface: SurfaceProvider, *, budget, reason, hitl, memory):
    # perceive -> reason -> act -> observe, parameterized by the surface.
    while not done and budget.ok():
        obs = await surface.observe()
        prompt = build_prompt(objective, obs, history, memory)      # ONE prompt builder
        raw = await reason(prompt.system, prompt.user)              # the fast model-agnostic core
        action = parse_action(raw, surface.tools())
        if action.tool.destructive: await hitl.approve(action)      # cross-cutting, write-once
        result = await dispatch(action, surface)                    # ActionResult
        history.append((action, result)); memory.record(result)    # cross-cutting, write-once
```

web_do's battle-tested machinery (loop-detection, backtracking, deterministic fast-path,
checkpoint/resume) becomes the *base* of this loop; AgentRuntime's budget+reflection fold in as policies.

---

## Cross-cutting concerns — write ONCE, every surface inherits

- **HITL approval / interrupt**: any `Tool.destructive` action routes through `hitl.approve()` before
  dispatch. Honors zero-friction-security: the gate fires for buy/send/delete/money-movement only and
  NEVER nags the owner on routine steps.
- **Cancellation**: one `cancel_token` checked in the loop + passed to handlers (already exists in
  reason()/web_do — generalize).
- **Structured errors**: the `ActionResult` shape IS the "standardized structured errors" goal.
- **Memory**: re-key the per-domain SQLite few-shot from `domain` → `surface+target` — works for web
  domains, desktop apps, AND repos for free.
- **Telemetry**: the existing harness/analyzer attach to the one loop, covering every surface.
- **Routing (phone/Discord)**: one dispatcher maps intent → (surface, toolset), replacing hardcoded
  `web:` / `gemini:` / `oc-desktop` prefixes. The user-facing half of the contract.

---

## Build order to the "one agent, any surface" milestone

| # | Step | Proves | Effort |
|---|------|--------|--------|
| 0 | Land `HERMES_HOME` path fix (context injection currently silently dead) | correctness | ~1 line |
| 1 | Define `Tool` / `ActionResult` / `Observation` / `SurfaceProvider` (one module, no behavior change) | the contract compiles | low |
| 2 | **WebSurface**: wrap existing web_do tools + ax-tree into the contract; run web_do through `agent_loop` | web works through the new spine, unchanged behavior | medium |
| 3 | **CodeSurface**: wrap Hermes's file/shell/grep tools as a ToolSet behind the contract | a *code* task runs through the SAME loop | medium |
| 4 | **Router**: one Discord command dispatches a task to web OR code via the loop | **MILESTONE: one agent, two surfaces, one command** | low |
| 5 | Promote HITL/cancel/structured-errors/memory to loop properties | unwatched-trust | low–med |
| — | (later) **DesktopSurface** = UIA observe + Win32 tools + input lock — a clean plug-in | the headline differentiator | high |

Milestone reached at **#4**: the same loop, driven by one command, handles a web task and a code task —
provably one harness, not three. Desktop then slots in as step "—" without touching 1–5.

## Explicitly NOT building (keeps it finishable)

- Native multi-file planner / autonomous-PR engine — Hermes/OpenCode own it; wrap, don't rebuild.
- Editor/IDE surface, inline completion, LSP-rename, embeddings index — Cursor product-shape cargo-cult; no editor here.
- Bespoke vision for web element-mapping — ax-tree works; vision is a *fallback channel* only.
- Parallel multi-browser pools — real ceiling, but not until a concrete multi-task need appears.

---

## Resolved design questions

1. **Code engine = Hermes** (owner-confirmed). Retire the redundant OpenCode coding-relay.
2. **One process or several?** Loop in one process; surfaces in-process where safe, typed RPC where
   isolation is required (desktop input lock). Not a milestone blocker.
3. **Where does the loop live?** New top-level `agent_core/` under `discord/` — signals surface-agnostic.

## VERIFIED integration boundary (the de-risking pass)

Mapped the real Hermes interface (owner asked to verify before building). Findings:

- **Clean standalone seam EXISTS** — `hermes-agent/tools/registry.py:390`
  `ToolRegistry.dispatch(name: str, args: dict, **kwargs) -> str`: executes a tool handler by name,
  auto-bridges async, returns `{"error": ...}` on failure. **This is the `(name, args) -> result`
  interface the CodeSurface needs — no full Hermes agent instance required.**
- **`ToolEntry{name, toolset, schema, handler, check_fn, max_result_size_chars}`** maps ~1:1 onto our
  proposed `Tool` contract. Introspection ready: `get_tool_names_for_toolset("file")`,
  `get_schema(name)`, `get_definitions(names)`, `get_all_tool_names()`.
- **The tools CodeSurface needs are PURE/dispatchable** — `file` toolset (`read_file`, `write_file`,
  `patch`(fuzzy), `search_files`(ripgrep)) and `terminal` register handlers as `_handle_X(args, **kw)`
  taking a plain args dict + ignorable kwargs (real work keys off `task_id="default"`). No agent context
  needed. Verified at `tools/file_tools.py:1478-1533`, `tools/terminal_tool.py:2576-2593`.
- **Two paths exist; use the low one.** The HIGH path (`agent/tool_executor.py`
  `execute_tool_calls_concurrent(agent, …)`) is deeply agent-coupled (context engine, valid_tool_names,
  registry-generation) — do NOT use it for CodeSurface. The LOW path (`registry.dispatch`) is the seam.
- **CAVEAT to confirm during build:** agent-coupled tools (memory, subagent, todo, context-engine) are
  NOT cleanly dispatchable standalone — they need the agent. CodeSurface should expose ONLY the pure
  toolsets (file, terminal, + ripgrep search) in v1; the loop's OWN memory/HITL/budget replace Hermes's
  agent-coupled equivalents. This keeps the wrap clean and avoids importing Hermes's whole agent runtime.

**Net: CodeSurface = a thin adapter over `registry.dispatch` for the `file`+`terminal` toolsets. Low
risk, no surprises. The boundary is mapped; ready to build step 1 (the contract types) when you are.**
