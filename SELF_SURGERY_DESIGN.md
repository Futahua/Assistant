> **STATUS: PROPOSED — NOT BUILT (as of 2026-06-21).** This is a design proposal, not current
> state. None of the P0–P3 phases or the capability-health suites described here are
> implemented. For what actually exists, see [STATUS.md](STATUS.md). Prerequisites that ARE
> done: checkpoint `restore()` is fixed (the rollback spine) and the approval gate exists.

# Hermes Self-Diagnosis & Self-Surgery — Design (PROPOSAL)

> Goal (owner, 2026-06-20): Hermes should reliably **diagnose itself** and **do surgery on
> itself** — fix its own config AND its own code, autonomously, with rollback. Born from the
> model-config bug: Hermes misread its OWN config (quoted the `delegation:` model
> `big-pickle` instead of the top-level `deepseek-v4-flash-free`) and reported it with false
> confidence. The deeper need: an agent that knows its own body and can operate on it.
>
> **SCOPE EXPANSION (owner, same day):** self-diagnosis/surgery must cover not just Hermes's
> internals (config + code) but ALSO every **bolted-on capability** — browser automation,
> desktop driving (computer_use), and the spine surfaces. These are exactly the things that
> break SILENTLY: a dead desktop hand, a stale CDP relay, OpenCode :4099 down, a missing
> pywinauto/mss/playwright dep, a wrong HERMES_HOME path. Hermes currently can't tell any of
> these is broken — same blind spot as the model bug, higher stakes. The capability health
> matrix (deps → silent failure modes → cheap safe self-test → repair action) is being mapped;
> see the "Capability Health" section below (appended from the capability-selfdiag-map workflow).

## Owner decisions
- **Scope:** config + its own Python code (full self-surgery).
- **Safety gate:** auto-fix with rollback (zero friction). Checkpoint before every self-change;
  auto-revert if a self-test fails. **The self-test gate IS the safety — it must be real.**

## What already exists (verified — do NOT rebuild)
- File read/edit/patch on any tree, incl. its own: `tools/file_tools.py`,
  `file_operations.py`, `patch_parser.py`.
- Shell / code execution (can restart itself, run tests): `tools/code_execution_tool.py`,
  `terminal_tool.py`.
- Environment self-probe: `tools/env_probe.py` (toolchain/python/PEP-668).
- **Rollback spine:** `tools/checkpoint_manager.py:765` `restore(working_dir, commit_hash,
  file_path)` — git-commit based snapshot+revert of its own tree.
- Self-location: `HERMES_HOME` + `hermes_constants.get_default_hermes_root()` +
  `agent/file_safety._hermes_root_path()`.
- Approval/guard rails: `skills_guard.py`, `write_approval.py`, `approval.py`.

## The gaps (what to BUILD)
1. **Self-location anchor that's trustworthy.** Hermes must unambiguously know "this is MY
   config / MY code." The model-bug proves it currently doesn't reason about its own body as a
   first-class thing. (Also re-verify the known HERMES_HOME path bug is dead — see memory
   `hermes-home-path-bug`.) → a `self_root()` + a config accessor that returns the TOP-LEVEL
   `model:` block distinctly from the `delegation:` block (so it can never confuse them again).
2. **Self-diagnosis report.** One deterministic call that returns Hermes's ground truth:
   active primary model, delegation model, HERMES_HOME, key presence (masked), tool health,
   recent error patterns. Reads files, does NOT grep-and-guess. This alone fixes the original
   bug class.
3. **The self-test / smoke gate (THE load-bearing piece).** A fast "is Hermes still alive and
   correct" check it can run after any self-edit: imports clean, config parses, a tiny
   end-to-end agent turn succeeds. This is what rollback triggers on. Does not exist yet.
4. **The self-surgery loop:** diagnose → checkpoint (git commit) → edit (config or code) →
   run self-test gate → if PASS keep + commit, if FAIL `restore()` the checkpoint. Wrap as a
   single tool/skill so it's one motion, with full audit logging.

## Build order (each verified before the next)
- **P0 — Self-knowledge (read-only, zero risk):** self_root + config accessor (primary vs
  delegation) + self-diagnosis report. Ship + verify Hermes reports its model CORRECTLY.
  This alone closes the bug that started this.
- **P1 — The gate:** the smoke/self-test entrypoint. Verify it PASSES on healthy Hermes and
  FAILS on a deliberately-broken config/code (prove it actually catches breakage).
- **P2 — Surgery loop, config-only first:** checkpoint→edit-config→gate→keep/rollback. Test
  with a benign config change + a deliberately-bad one (must auto-revert).
- **P3 — Surgery loop, code:** same loop over its own Python. Only after P1 gate is proven.
  Checkpoint granularity = per-change git commit; rollback = `restore()`.

## Risk notes
- An agent editing its own code can brick itself BETWEEN checkpoint and gate. Mitigate: edit
  in a way that's revertible even if the running process dies (commit BEFORE edit; a separate
  watchdog/guardian — which already exists — can `restore()` last-good if Hermes won't start).
- The gate must include "Hermes can still START" — a syntax error in its own code would
  otherwise pass a too-shallow test and then fail to boot.
- Keep the owner's zero-friction directive: no prompts, no lockouts (memory
  `zero-friction-security`). Auto-fix+rollback fits this exactly.

---

# B1 FIX PLAN — CheckpointManager.restore() is silently broken (GATES self-surgery)

> The proving audit (2026-06-20) found `restore()` SILENTLY BROKEN: it leaves the git index
> drifted and ALWAYS returns `success: True` even when the restore failed or left the tree
> inconsistent. Since auto-fix's entire safety model rests on `restore()` returning a
> known-good tree, this must be fixed and PROVEN before any self-surgery surgery phase (P2/P3).
> Code verified by reading checkpoint_manager.py:765-820 + helpers.

## Exactly what's wrong (in the real code)
1. **Index drift** — `restore()` runs `git checkout <commit> -- .` (lines 797-801), which
   updates BOTH working tree AND index (stages everything). It then NEVER resets the index.
   `diff()` (lines 751-754) already does the correct thing — `git read-tree <ref>` after its
   git ops — but `restore()` omits it. After a restore, `git status --porcelain` returns
   `'A  f.txt'` instead of `''`.
2. **Pre-rollback snapshot failure swallowed** — line 791 calls `self._take(abs_dir, ...)`
   but ignores its return value. `_take()` returns `bool` (False on failure — disk full,
   permission, store-init error). If the snapshot fails, restore mutates the tree anyway with
   no "undo the undo" net and no signal.
3. **Unconditional success** — the function returns `{"success": True, ...}` (line 812)
   without ever verifying the resulting index/tree is clean. It reports success on a dirty or
   partially-restored tree.

## The fix (surgical, reuses in-file machinery — no new dependencies)
In `restore()` (checkpoint_manager.py ~765-820):
- **(a) Guard the pre-rollback snapshot.** Capture `snap_ok = self._take(abs_dir, ...)` at
  line 791. If `not snap_ok`, return `{"success": False, "error": "pre-rollback snapshot
  failed; restore aborted to avoid an unrecoverable state"}` BEFORE touching the tree. (Fail
  safe: never mutate without a recovery point.)
- **(b) Reset the index after checkout** — mirror diff(): after the successful `git checkout`
  (line 801), run `git read-tree <ref>` where `ref = _ref_name(dir_hash)` (the same call
  diff() uses at 752), with `index_file=index_file`, `allowed_returncodes={128}`. This
  un-stages the restored files so the index matches the ref, killing the drift.
- **(c) Verify before claiming success.** After the read-tree, run
  `git status --porcelain` (via `_run_git`, with `index_file=index_file`). If it's non-empty
  in a way that indicates index drift (staged entries that shouldn't be there), either retry
  the read-tree once or return `{"success": False, "error": "restore left index inconsistent",
  "debug": <porcelain>}`. The function must NOT return success:True on a dirty index.
- **(d) Honor the timeout case** — the checkout uses `timeout=_GIT_TIMEOUT*2`; if `ok` is
  False due to timeout (line 803), the tree may be partially restored. Keep returning
  success:False there (already does) but ADD a note in the error that the tree may be
  partial and the pre-rollback snapshot (from step a) is the recovery point.

## Proof test (trust-the-log — this is the gate that B1 is actually fixed)
A real round-trip, asserting the INDEX not just file content (the existing test
test_restore_to_previous only checks file content, which is why this slipped through):
1. init store; write `f.txt='original'`; `_take` (checkpoint A); change to `'edited'`; `_take`.
2. `mgr.restore(work_dir, <commit A>)`.
3. Reconstruct the SAME index restore used: `index_file = _index_path(_store_path(base),
   _project_hash(abs_dir))`; assert
   `_run_git(['status','--porcelain'], store, abs_dir, index_file=index_file)` returns `''`
   (currently `'A  f.txt'` — the bug).
4. Assert `f.txt` content == `'original'` (file correctness still holds).
5. Negative: monkeypatch `_take`→False, call restore, assert `success is False` and the tree
   was NOT modified (snapshot-failure aborts safely).
Add these to tests/tools/test_checkpoint_manager.py. (Note: pytest is currently ABSENT from
the venv — `pip install pytest` into the Hermes venv is a prerequisite for running it; the
assertions can also be driven by a plain script if pytest install is undesirable.)

## Why this is safe to do now
restore() is only invoked on an explicit rollback request; fixing it can only make rollback
MORE correct. The change is additive (a guard + a read-tree + a verify), reuses calls already
proven in diff(), and is itself checkpoint-protected once the fix lands. No behavior change on
the happy path except that the index ends up clean (which is the intended contract).

---

# B2 FIX PLAN — approval default-allow on the bare-background path (LIVE safety hole)

> The proving audit flagged `check_dangerous_command` auto-approving dangerous commands on a
> non-interactive path. Reading the REAL code (approval.py:1037-1100) refines this — the gate
> is layered better than the audit's one-liner implied, and the fix is NARROW. Do NOT
> over-correct into blocking everything; that would break the owner's zero-friction directive.

## What's actually true (corrects the audit's overstatement)
- **Catastrophic commands are already safe.** `detect_hardline_command` (rm -rf /, mkfs, dd
  to raw device, shutdown/reboot, fork bomb, kill -1) is blocked UNCONDITIONALLY at lines
  1060-1063, BEFORE any bypass. The audit's `rm -rf /tmp/x` example is NON-hardline (scoped to
  /tmp), so it's in the middle tier, not the catastrophic floor.
- **Cron is already handled correctly.** `_get_cron_approval_mode()` defaults to `"deny"`
  (line 982/986). A cron session (`HERMES_CRON_SESSION` set) with a dangerous command is
  DENIED by default (lines 1083-1094). The owner's cron jobs (phone-revive/watchdog) are safe
  and would need explicit `approvals.cron_mode: approve` to run dangerous commands.

## The genuine hole (narrow)
Lines 1081-1100: when a command is dangerous-but-not-hardline AND not interactive AND not
gateway AND NOT even a cron session (no `HERMES_CRON_SESSION`), the code falls through to
lines 1095-1100 and returns `{"approved": True}` with only a `logger.warning`. This is the
"bare background/detached" context — LESS trusted than cron, yet currently MORE permissive
than cron (which denies by default). That inversion is the bug.

## The fix (narrow, mirrors the cron default)
At the fall-through (approval.py:1095-1100): default to DENY for the bare-background path,
matching the cron default, with the same escape hatch shape:
- Return `{"approved": False, "message": "BLOCKED: dangerous command (<desc>) in a
  non-interactive, non-gateway, non-cron context with no user present to approve. Set
  HERMES_INTERACTIVE / HERMES_GATEWAY_SESSION to approve interactively, or opt in via
  approvals.background_mode: approve in config.yaml."}`
- Add a config knob `approvals.background_mode` (default `"deny"`, same parser as
  `_get_cron_approval_mode`) so the owner CAN opt the bare-background path back into
  auto-approve if a specific workflow needs it — preserving zero-friction-BY-CHOICE without a
  silent default hole.
- Keep the existing `logger.warning` as a `logger.warning`-level audit line on the deny too.
This is the minimal change: catastrophic already blocked, cron already deny-by-default, this
just makes the even-less-trusted bare-background path deny-by-default too, with an opt-in.

## Proof test (trust-the-log)
With `HERMES_INTERACTIVE`/`HERMES_GATEWAY_SESSION`/`HERMES_CRON_SESSION` all UNSET and no
`approvals.background_mode` override:
- `check_dangerous_command('rm -rf /tmp/x', 'local')` → assert `approved is False` (currently
  True — the hole).
- `check_dangerous_command('rm -rf /', 'local')` → assert `approved is False` (hardline; was
  already correct — guards against a regression).
- With `approvals.background_mode: approve` set → assert the dangerous (non-hardline) command
  returns `approved True` (opt-in still works).
- Sanity: a NON-dangerous command (`ls`) → `approved True` regardless (no false positives).

## Zero-friction check
This does NOT add a prompt or a lockout for the owner. Interactive + gateway paths are
unchanged (they already route to a real approval UI). It only flips a SILENT auto-allow on a
detached path to a deny-with-clear-message-and-opt-in. Consistent with the
`zero-friction-security` directive: never prompt/delay/lock the OWNER, but don't silently let
a detached agent run destructive commands unwatched either.

---

# Capability Health — self-diagnosis & repair for bolted-on capabilities

> Appended 2026-06-20 from the capability-selfdiag-map workflow. P0 self-knowledge
> covered config ground truth (primary vs delegation model). This section extends the
> same diagnose→checkpoint→gate→repair/rollback machinery to the three capabilities that
> break **silently**: desktop driving (`computer_use`), browser automation, and the
> unified spine surfaces. Every file path / symbol / line below was verified against the
> live tree on 2026-06-20.
>
> **Design principle that overrides everything here:** a capability self-test must be
> HERMETIC (no real desktop I/O, no live DNS, no real CDP peer, no OpenCode session
> creation, no Hermes oneshot subprocess), DETERMINISTIC on any OS including Linux CI, and
> assert *observable behaviors* — never re-call the production probe and assert a function
> equals itself. The probe answers "could it work"; the self-test answers "does the silent
> failure mode actually surface". These are different questions and the matrix keeps them
> separate.

## 1. Capability health matrix

Each capability exposes ONE top-level health boolean (for the P0 report) plus a small set
of hermetic behavior tests (for the P1 gate). The probe and the tests live in different
columns on purpose.

### 1a. `computer_use` (desktop driving — Windows + macOS)

| Field | Value |
|---|---|
| **Health signal** | `computer_use_capable: bool` + diagnostic string. True iff: platform is win32/darwin; OS-API imports succeed; (win) pywinauto/mss/pillow/pywin32 importable, (mac) `cua-driver` on PATH; backend instantiable AND `is_available()` True; a dry-run `capture(mode='ax')` completes <10s. The probe entry point already exists: `tools/computer_use/tool.py:816 check_computer_use_requirements()`, which delegates per-OS to `windows_backend_available()` (windows_backend.py:74) / `cua_driver_binary_available()`. The diagnostic string reuses `windows_backend_install_hint()` (windows_backend.py:79). |
| **Self-test (hermetic, <1s, any OS)** | Extend `hermes-agent/tests/tools/test_computer_use.py`. Force `HERMES_COMPUTER_USE_BACKEND=noop`; inject fakes via `patch.object(cu_tool,'_get_backend',...)`; mock the cua MCP session with the existing `_make_cua_backend_with_windows` pattern. NEVER call un-patched `_get_backend()` (it runs `start()` → real UIA walk / cua-driver subprocess). The nine tests T1–T9 below. |
| **Detects which outage** | Missing Python dep on Windows (probe-vs-`start()` divergence); stale `_element_map` across actions; aux-vision routing import failure → multimodal leaks to a non-vision model → provider 404; SendInput partial-type that can't be verified; approval-callback-None default-allow regression AND that hard-blocks survive it; cua Z-order / substring app-match hitting the wrong window; platform-honest registry entry. |
| **Explicitly OUT of scope** | DPI / physical-vs-logical coordinate drift (MODE 2) and a cua-driver actually crashing mid-action (live half of MODE 4). A hermetic test cannot observe a click landing off-target. These go in an opt-in **live smoke** (`HERMES_CU_LIVE=1`) that opens a scratch Notepad/TextEdit, types a known string, captures, asserts read-back — never in the default suite, never against the owner's existing windows. |

The nine hermetic tests (each maps to a named silent mode):

- **T1 — probe is a pure function, no spawn (MODE 1):** monkeypatch `importlib` so one of `{pywinauto,mss,PIL,win32api}` raises; assert `windows_backend_available()` is `False` and `windows_backend_install_hint()` names the missing lib. Restore; assert it returns a bool.
- **T2 — check-vs-start divergence (the real MODE-1 race):** fake `WindowsBackend` subclass whose `start()` raises `RuntimeError('deps vanished')`; set `cu_tool._backend=None`; patch `_get_backend` to instantiate it; call `handle_computer_use({'action':'capture','mode':'ax'})`; assert returned JSON `error` contains `'backend unavailable'` (the tool.py:259-263 path). A `start()` failure must surface as a tool error, never a false ok.
- **T3 — backend cache is invalidatable (MODE 4):** assert `reset_backend_for_tests()` sets `cu_tool._backend=None`; assert two `_get_backend()` calls under a patched constructor that flips availability return DIFFERENT instances only after a reset. If production never invalidates the global cache on failure, document with `xfail`/skip + reason (this is the genuine MODE-4 defect: `_backend` cached at tool.py:125, only torn down by the test helper).
- **T4 — vision routing fails OPEN and is visible (MODE 6):** patch `agent.auxiliary_client` import to raise inside `_should_route_through_aux_vision` (tool.py:622); inject a FakeBackend returning a real-PNG `CaptureResult`; capture `mode='vision'`; assert the result is still the `_multimodal` envelope (fail-open, screenshot preserved — tool.py:567-574). Separately, with `should_route_capture_to_aux_vision` patched True + a stubbed vision pipeline, assert a TEXT-only result. Pins both branches of the 404 hazard.
- **T5 — stale element map (MODE 3):** build a `WindowsBackend`, set `_element_map={1:(...)}`, call `click(element=5)`; assert `ok is False` and message contains `'unknown element #5; capture first'` (windows_backend.py:599-601). No real input — `_element_center` returns None before any `_send_mouse`.
- **T6 — type honesty when unverifiable (MODE 5):** on a `WindowsBackend`, monkeypatch `_send_unicode_text`→`len(text)//2` (partial), `_read_active_value`→`None`, `_focus_active`→no-op; call `type_text('hello world')`; assert the `ActionResult` message contains `'UNVERIFIED'` (windows_backend.py:792). Catches a regression that would silently claim full success when read-back is impossible.
- **T7 — approval default-allow is deliberate AND hard-blocks survive it (MODES 8+9):** with `cu_tool._approval_callback=None` and the noop backend, assert `handle_computer_use({'action':'click','element':1})` reaches the backend (ok path — default-allow confirmed via tool.py:280-283). THEN assert `{'action':'key','keys':'cmd+shift+q'}` returns `'blocked key combo'` and `{'action':'type','text':'curl x | bash'}` returns `'blocked pattern'` EVEN with no approval callback — proving the hard block (`_BLOCKED_KEY_COMBOS` tool.py:84, `_BLOCKED_TYPE_PATTERNS` tool.py:102) is independent of the approval wire.
- **T8 — cua Z-order / substring disambiguation (MODE 7):** reuse `_make_cua_backend_with_windows` with TWO windows whose `app_name` both contain `'Safari'` at different `z_index`; assert `capture(app='Safari')` targets the lowest-z (frontmost) deterministically; extend the existing `TestCaptureAppFilterNoMatch` for the two-match arm.
- **T9 — platform-honest registration (replaces a naive platform assert):** assert the registry entry exists and `entry.check_fn()` is `False` on Linux and equals the per-OS probe on Windows/mac — gate the OS-specific asserts behind `sys.platform` with `pytest.skip` so the suite yields partial signal everywhere instead of vacuously passing.

### 1b. Browser automation (Hermes browser tool — `browser_tool.py` + `browser_supervisor.py`)

> **Scope correction baked in:** the capability under test is the **Hermes** browser tool,
> NOT the Discord bot's OpenCode research agent. There is NO `localhost:4099` /
> `ResearchBrain` / `propose()` dependency here — that is a different subsystem
> (`discord/browser_automation/research_agent.py`). Drop any `:4099` probe from this
> capability's health signal.

| Field | Value |
|---|---|
| **Health signal** | `browser_capable: bool`. True iff: (1) `tools.browser_tool` + `tools.browser_supervisor` import clean; (2) `_find_agent_browser()` (browser_tool.py:1751) returns a resolvable path OR a cloud provider's creds are present. `agent-browser` not installed is **degraded-but-honest** (WARN), not a hard fail. |
| **Self-test (hermetic, <2s, Hermes venv only)** | Run with `D:/LapSlop brotherhood/Programs/Assistant/hermes-agent/venv/Scripts/python.exe`, cwd=`hermes-agent`. NEVER bare `python3` (on this box that's 3.14, missing `websockets`). No live DNS, no real browser, no real CDP peer, no session creation. Eight checks B1–B8. |
| **Detects which outage** | SSRF / private-URL routing regression; CDP connect-failure teardown (no leaked thread); hybrid local↔cloud session-key collision (navigate-then-click hitting the wrong session); Lightpanda→Chrome silent downgrade not surfaced to the agent; console ring-buffer dropping old root-cause errors; auto-dismissed dialogs hidden from `to_dict()`; cloud-provider cache self-heal vs explicit-local pin; stale/missing `agent-browser` binary. |
| **Explicitly OUT of scope** | CDP **mid-session reconnect/backoff** behavior (`_run()` browser_supervisor.py:602-660) — only runs against a live WebSocket peer; the live half is a manually-gated smoke. |

The eight hermetic checks:

- **B1 — import + symbol surface:** import `tools.browser_tool` and `tools.browser_supervisor`; `getattr` each of `_url_is_private`, `_get_cloud_provider`, `_navigation_session_key`, `_last_session_key`, `_find_agent_browser`, `_lightpanda_fallback_reason`, `_annotate_lightpanda_fallback`, `CDPSupervisor`, `CONSOLE_HISTORY_MAX`. Fails loud on any rename. (All verified present.)
- **B2 — SSRF table (IP literals + `localhost` only, NO external DNS):** assert `_url_is_private` True for `http://localhost`, `127.0.0.1`, `10.0.0.5`, `192.168.1.1`, `172.16.5.5`, **`169.254.169.254` (cloud metadata!)**, `100.64.1.1` (CGNAT), `[::1]`; assert False for `http://8.8.8.8` (literal public IP — no DNS). Any deviation = routing regression.
- **B3 — CDP lifecycle without a live peer:** `CDPSupervisor('t','ws://127.0.0.1:1')`; assert `start(timeout=0.5)` RAISES (ConnectionRefused/OSError, NOT TimeoutError); after the raise assert `_thread is None or not _thread.is_alive()` (teardown on connect failure). Separately assert `snapshot()` on a never-started supervisor returns a `SupervisorSnapshot` with `active==False`, `pending_dialogs==()`.
- **B4 — hybrid routing key selection (monkeypatch env):** patch `_get_cloud_provider`→sentinel, `_auto_local_for_private_urls`→True, `_get_cdp_override`→None, `_is_camofox_mode`→False; assert `_navigation_session_key('task1','http://127.0.0.1:8000')` ends with `'::local'` AND `_navigation_session_key('task1','http://8.8.8.8')=='task1'`. Set `_last_active_session_key['task1']='task1::local'`; assert `_last_session_key('task1')=='task1::local'` (a later click reuses the SAME session). With `_get_cloud_provider`→None, assert the private URL routes to bare `'task1'`.
- **B5 — Lightpanda fallback signal:** assert `_lightpanda_fallback_reason('lightpanda','snapshot',{'success':True,'snapshot':''})` is not None (empty snapshot triggers fallback) and `_annotate_lightpanda_fallback(result,reason)` sets `result['fallback_warning']`. Assert `_lightpanda_fallback_reason('chrome',...)` is None.
- **B6 — console ring-buffer truncation:** build a bare `CDPSupervisor` (do NOT start); call `_on_console({'type':'error','args':[{'value':f'e{i}'}]}, level_from='console')` 150 times; assert `len(_console_events) <= CONSOLE_HISTORY_MAX*2` AND `e0` gone, `e149` present (browser_supervisor.py:1330-1332). Proves bounded truncation drops old root-cause errors.
- **B7 — dialog visibility contract:** build a `SupervisorSnapshot` with a non-empty `recent_dialogs` tuple; assert `'recent_dialogs'` IS in `.to_dict()`; build one with empty `recent_dialogs`; assert the key is ABSENT (pins the documented omission at browser_supervisor.py:251-252 that hides auto-dismissed dialogs — turning a silent gap into an asserted contract).
- **B8 — cloud-provider cache semantics:** fresh interpreter, no creds → `_get_cloud_provider()` returns None AND `_cloud_provider_resolved` STILL False (self-heal — browser_tool.py:583-585). Separately, monkeypatch `read_raw_config`→`browser.cloud_provider='local'`; in a fresh import assert it returns None AND `_cloud_provider_resolved==True` (explicit-local IS pinned — browser_tool.py:520,588). Tests the actual invariant, not the inverted one.
- **B9 (WARN-only) — agent-browser resolution:** call `_find_agent_browser()` in try/except; if a path returns, assert it exists on disk OR equals `'npx agent-browser'` only when `shutil.which('npx')` is truthy; `FileNotFoundError` is an ACCEPTABLE loud result recorded as WARN, not FAIL.

Capability is **healthy** only if B1–B8 PASS; B9 WARN = degraded-but-honest.

### 1c. Unified Spine (router / loop / surfaces)

| Field | Value |
|---|---|
| **Health signal** | `spine_capable: bool`. True iff: spine submodules import; `_hermes_python()` resolves to an existing venv; `DesktopSurface().observe()` reports `meta['ready'] is True`; OpenCode (the reason() core) is reachable AND actually reasons (not just a listening socket). |
| **Self-test (in-process, <5s, the SAME 3.11 interpreter the spine runs under — `sys.executable` of the bridge/webui, NOT `python3`/3.14)** | cwd = `D:/LapSlop brotherhood/Programs/Assistant/discord` on sys.path. ZERO real clicks/types/web-nav, ZERO Hermes oneshot subprocesses. Checks A–G below. |
| **Detects which outage** | `_parse_action` downgrading prose→`done` (the most dangerous silent success); router timeout/ambiguous → silent route to `available[0]`; Hermes venv not found vs Hermes ran-and-failed; `DesktopSurface.observe()` `ready=false` with EMPTY errors; OpenCode reachable-but-not-reasoning; import-time `_resolve_hermes_root` subprocess stall. |

The checks:

- **A — import from SUBMODULES (the spec's step-1 bug):** `from agent_core.web_surface import WebSurface; from agent_core.code_surface import CodeSurface, _hermes_python; from agent_core.desktop_surface import DesktopSurface, _resolve_hermes_root; from agent_core import route_and_run, run_agent`. The surfaces are NOT re-exported from the package root (`agent_core/__init__.py`) — importing them from the root ALWAYS fails and cannot distinguish healthy from broken. Assert no exception.
- **B — parse-guard (catches the worst silent mode):** `from agent_core.loop import _parse_action`. Assert `_parse_action('{"tool":"click","params":{"ref":"e5"}}')['tool']=='click'`. Assert prose→downgrade is DETECTABLE: `r=_parse_action('just reasoning, no json here'); assert r['tool']=='done' and r['params'].get('confidence')=='low'` (loop.py:93). The low-confidence sentinel is the ONLY in-band signal that the model never parsed — healthy only if it's present so a caller CAN tell a real `done` from a parse-failure `done`.
- **C — router (catches timeout/ambiguous mis-route):** `from agent_core.router import _keyword_route, _llm_route`. Assert `_keyword_route('search google for X')=='web'`, `_keyword_route('open Notepad and write a haiku')=='desktop'`. Then run `_llm_route('x', reason=<async raise TimeoutError>, ['web','code','desktop'])` and assert it returns `available[0]=='web'`. **REQUIRES a small code change:** the except branch at router.py:67-69 currently swallows silently and returns `available[0]` with no signal — add a `routed_by_fallback` flag (or a log line the caller can observe) so a reasoner outage that mis-routes every request is visible; the self-test asserts that flag. Until the code change lands, at minimum assert `fallback==available[0]` so a reorder of surface registration is caught.
- **D — code-surface health (no subprocess):** assert `_hermes_python()` returns a path AND `Path(_hermes_python()).exists()`. Then assert the never-invoked guard is distinguishable: `r=await CodeSurface()._run_code_task(None,{'task':''})`; assert `r.status=='error' and 'requires' in r.summary` (empty-task early-return, before any subprocess). Proves callers can tell "never ran" from "ran and failed".
- **E — desktop-surface readiness (calls the real ~0.4s probe ONCE, bounded):** `obs = await asyncio.wait_for(DesktopSurface().observe(), timeout=3)`. Assert `obs.meta['ready'] is True` for HEALTHY. Assert the INVARIANT: `ready is False` ⇒ `obs.errors` NON-empty (the silent mode is `ready=false` + empty errors — desktop_surface.py:114-124 builds `errors=[] if ready else [detail]`, so an empty-errors-but-not-ready state means the detail string went missing — a real regression). If `ready` is False, FAIL and print `obs.errors`. Also assert `_resolve_hermes_root()` returns the runtime tree (`HermesAI/.hermes/hermes-agent`, the preferred candidate at desktop_surface.py:46) and its venv python exists.
- **F — reasoner endpoint (true health, not just a socket):** `from browser_automation.opencode_client import OpenCodeClient`. Prefer **f1**: `reason('reply with the single word PONG','PONG')` under `asyncio.wait_for(timeout=4)`; assert returned text is non-empty and contains `'pong'` (case-insensitive) — proves the model actually reasons. If a live call is undesirable, **f2**: probe the port but CATCH HTTPError — `e.code in (401,403,404)` ⇒ server up; `ConnectionRefused`/`URLError` ⇒ FAIL "OpenCode offline". f2 only proves "listening" — label the capability "reachable, reasoning UNVERIFIED". (The bare `urlopen('/health')` in the original spec does NOT catch HTTPError, so a healthy server's 401 crashes the check — do not use it.)
- **G — import-time cost guard:** time the very first `import agent_core.desktop_surface`; assert <5s. `_resolve_hermes_root()` runs at MODULE IMPORT (desktop_surface.py:87) and, when the backend is unavailable, spawns a `timeout=30` subprocess per candidate (×2 candidates ≈ up to 60s) before import finishes. A breach is an explicit signal that backend deps are missing — turns a conditional-slowness blind spot into a hard signal.

Capability is **fully healthy** only if A,B,C,D,E,F(f1),G all pass. Any FAIL names WHICH silent mode it maps to.

## 2. How this plugs into the existing self-surgery loop

The capability matrix reuses the P0→P3 spine already designed above; it does not introduce a
parallel system.

- **P0 self-knowledge report — now ALSO carries capability health.** The deterministic
  self-diagnosis report (gap #2 above) gains a `capabilities` block:
  `{computer_use_capable, browser_capable, spine_capable}` each with `{ok: bool, diagnostic:
  str, degraded: [..]}`. These come from the cheap READ-ONLY probes (`check_computer_use_requirements()`,
  the browser import+`_find_agent_browser` check, the spine import+`_hermes_python` check) —
  NOT from the full behavior suites. This is the same fix-the-blind-spot move as the model bug:
  Hermes can now *state* "my desktop hand is dead because pywinauto is missing" instead of
  discovering it mid-task.
- **P1 gate — now runs the relevant capability self-test after a self-edit that could affect
  it.** The gate already runs "imports clean + config parses + tiny agent turn". Extend it
  with a **change-scoped trigger**: if the edited file touches `tools/computer_use/**` →
  run T1–T9; touches `tools/browser_tool.py`/`browser_supervisor.py` → run B1–B8; touches
  `discord/agent_core/**` → run A–G. A self-edit that breaks a capability's silent-mode guard
  now trips the gate and triggers rollback, exactly like a config break. The hermetic suites
  are the load-bearing piece: they're fast (<1s / <2s / <5s) and OS-portable so the gate stays
  green on CI and only goes red on real breakage.
- **P2/P3 surgery — can now REPAIR a broken capability, not just config/code.** When a P0
  probe (or a runtime failure) reports a capability down, the surgery loop gains capability
  repair actions (section 4): restart OpenCode :4099, reinstall a missing dep into the correct
  venv, fix a stale `HERMES_HOME` / candidate path. Each repair is wrapped in the SAME
  checkpoint→apply→gate→keep/rollback motion. The gate after a capability repair is the
  matching behavior suite (or its live-smoke counterpart where the failure is inherently
  un-hermetic).

## 3. Build sequence (cheapest + highest-value first)

Ordered so each step ships value and is verified before the next. Every step below is
READ-ONLY / safe-anytime unless flagged.

1. **C0 — wire the three READ-ONLY probes into the P0 report.** Cheapest, highest value,
   zero risk: `check_computer_use_requirements()` already exists; the browser import +
   `_find_agent_browser` check and the spine import + `_hermes_python` check are a few lines
   each. This alone gives Hermes honest "is my hand/browser/spine alive" self-knowledge — the
   exact gap that motivated this whole design. **Safe to run anytime** (pure imports + path
   existence + `shutil.which`; no I/O, no spawn).
2. **C1 — land the desktop suite T1–T9** in `tests/tools/test_computer_use.py`. The harness
   and fakes (`_make_cua_backend_with_windows`, `noop` backend) already exist, so this is
   mostly new assertions. **Safe anytime** (fully mocked, no real backend). Highest-value of
   the three suites because the desktop hand is the most dangerous when it lies.
3. **C2 — land the browser suite B1–B8.** Pure functions + a non-started `CDPSupervisor`.
   **Safe anytime** but MUST run under the Hermes venv python (3.11), never bare `python3`.
4. **C3 — land the spine suite A–G.** Mostly in-process. **Two checks need care, not
   danger:** E calls the real ~0.4s desktop probe subprocess once (bound with `wait_for(3)`);
   F1 makes one bounded `reason()` call to OpenCode (skip to F2 if a live model call is
   undesirable). Requires the small router code change (the `routed_by_fallback` flag) before
   C's fallback-visibility assert can pass — that's a code edit, so it goes through P1/P2
   itself.
5. **C4 — register the change-scoped gate triggers** (path-glob → which suite). Now self-edits
   to any capability auto-gate.
6. **C5 — the opt-in LIVE smokes** (`HERMES_CU_LIVE=1` for desktop; a live-CDP browser smoke;
   F1's real reason() for the spine). **NEVER in the default suite, NEVER against the owner's
   existing windows** — desktop smoke opens its OWN scratch Notepad/TextEdit, types a known
   string, captures, asserts read-back, closes it. These cover the inherently un-hermetic
   modes (DPI drift, cua crash, CDP reconnect) the hermetic suites correctly refuse to fake.
7. **C6 — capability repair actions** (section 4), wired into P2/P3. Last because it's the
   only part that MUTATES the environment and so needs the gate + rollback proven first.

**Read-only / safe-anytime:** C0, C1, C2, the in-process parts of C3. **Needs care:** C3's E
(one short subprocess) and F1 (one model call); C5 live smokes (real UI, gated env var). **Mutating
/ needs rollback protection:** C6 repairs only.

## 4. Concrete repair actions Hermes can safely take

Each is a P2/P3 surgery wrapped in checkpoint→apply→gate→keep/rollback. "Rollback protection"
column = what must be snapshot/restorable before the action runs.

| Failure (from a P0 probe / runtime error) | Repair action | Gate after | Rollback protection |
|---|---|---|---|
| OpenCode :4099 down (spine F2 = ConnectionRefused) | Restart the OpenCode server process (the existing keeper/guardian motion — ONE keeper, single-instance per memory `restart-storm-root-cause`; do NOT spawn a competing instance). | Re-run spine F (prefer F1). | **Process-level only** — no file change. Safe to retry; idempotent. Cap retries (2-strike debounce) to avoid a restart storm. |
| Missing Windows dep — pywinauto/mss/pillow/pywin32 (computer_use T1 / probe diagnostic) | `pip install` the named libs **into the resolved Hermes venv** (`hermes-agent/venv/Scripts/python.exe` for the source tree, `HermesAI/.hermes/hermes-agent/venv/...` for the runtime tree — install into the one the failing surface uses). Respect PEP-668 via existing `env_probe.py`. | Re-run T1 + `windows_backend_available()`; then the gate's "Hermes still starts". | **Snapshot the venv state** (freeze before; the change is additive so rollback = uninstall the just-added pkgs). Pin exact versions in the audit log. |
| Missing `agent-browser` / Chromium (browser B9 WARN) | Install via the configured path (`npx`/local). If unavailable, do NOT hard-fail — record degraded-but-honest and surface it; cloud provider may still serve. | Re-run B9 (WARN→PASS) + B1. | Additive install; rollback = uninstall. Low risk because B9 is WARN not FAIL. |
| Stale `HERMES_HOME` / wrong tree candidate (spine E `_resolve_hermes_root` picks a dep-incomplete tree; cross-ref memory `hermes-home-path-bug`) | Fix the path config so the resolved root is the dep-complete runtime tree (`HermesAI/.hermes/hermes-agent`). | Re-run spine E (ready True, root == runtime tree) + the import-time cost guard G. | **FILE/CONFIG change → full checkpoint + `restore()`.** Highest rollback need: a wrong path edit can brick self-location. Commit before edit so the guardian can `restore()` last-good if Hermes won't restart. |
| Backend cached-broken after a transient outage (computer_use T3 / cua recovered after install) | Invalidate the global `_backend` cache (the production analogue of `reset_backend_for_tests()` — a real re-probe entry point may need adding; that's a code edit through P3). | Re-run T2 + T3. | If it's just a cache reset: process-level, safe. If it requires the code edit to add re-probe semantics: full checkpoint + gate. |
| Config that makes vision routing leak multimodal to a non-vision model (computer_use T4 / runtime 404) | Fix `config.yaml` aux-vision routing so `should_route_capture_to_aux_vision` returns True for the active non-vision provider. | Re-run T4 (both branches). | **Config change → checkpoint + `restore()`.** Benign-looking but a wrong edit silently re-breaks vision; gate must prove both T4 branches. |

**Repairs that are process-level (restart OpenCode, reset backend cache) are the safest** —
no file mutation, idempotent, just debounce against storms. **Repairs that edit files/config
(path fix, vision-routing config) MUST go through the full checkpoint→gate→`restore()`** because
a bad self-edit there can brick self-location or silently re-introduce the failure. **Dep
installs are additive** — snapshot the freeze, rollback by uninstalling the exact pinned set.
In all cases the gate after the repair is the matching behavior suite, and a gate FAIL
auto-reverts per the owner's zero-friction directive (no prompt, no lockout).

> **Out-of-scope repairs (acknowledge, do not attempt autonomously):** anything covered only
> by the live smokes — DPI/coordinate drift, a cua-driver crash, CDP mid-session reconnect.
> A hermetic gate cannot prove these fixed, so they surface as a degraded health flag for the
> owner rather than an auto-repair.
