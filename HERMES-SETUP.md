# Hermes WebUI + Agent — Windows Syncthing Setup

## Layout
- `D:\LapSlop brotherhood\Programs\hermes-webui\` — WebUI
- `D:\LapSlop brotherhood\Programs\hermes-agent\` — Agent (sibling, auto-discovered)
- Syncthing syncs `D:\LapSlop brotherhood\` across devices

## Per-Device Setup
1. `D:\LapSlop brotherhood\Programs\hermes-webui\start.ps1` — starts webui with `.venv`
2. Git Bash at `C:\Program Files\Git\bin\bash.exe` (standard install)
3. `~/.bashrc` and `~/.bash_profile` configured for PATH exports
4. `C:\Users\admin\.local\bin\rg.exe` — ripgrep 14.1.1 (in Windows PATH + Git Bash PATH)
5. Config: `%LOCALAPPDATA%\hermes\` (= `C:\Users\admin\AppData\Local\hermes\`)
6. Agent deps installed into webui's `.venv`

## Architecture — Four Layers

### Layer 1: `bash_resolver.py` *(new — 197 lines)*
Centralized bash discovery with flavour awareness.

**Problem:** `shutil.which("bash")` on Windows returns `C:\WINDOWS\system32\bash.exe` (WSL) when WSL is installed. WSL bash doesn't understand MSYS2 paths (`/d/...`). Git Bash apps installed via Windows Store also appear as `WindowsApps\bash.exe` without MSYS support.

**Solution:** `BashFlavour` enum (`GIT_BASH`, `WSL`, `POSIX`). The resolver probes each `bash.exe` in PATH via `echo $MSYSTEM` — Git Bash always exports `MSYSTEM=MINGW64` (or `UCRT64`/`CLANG64`); WSL/WindowsApps bash does not. Falls back to well-known Git install dirs, then WSL as last resort. Result is cached thread-safely after first call.

**File:** `tools/environments/bash_resolver.py`
- `_find_bash()` → `(path: str, flavour: BashFlavour)` — cached singleton
- `windows_to_bash(win_path, flavour)` → `D:\...` → `/d/...` (Git Bash) or `/mnt/d/...` (WSL)

### Layer 2: `base.py` — Flavour-Aware Path Quoting
**Problem:** `_quote_cwd_for_cd()` was a `@staticmethod` that shell-quoted the raw Windows path. Instead of `'D:\path with spaces\...'` which works in Git Bash, the cd command silently broke on certain shells.

**Solution:** Converted to instance method using `self._bash_flavour` (set during `__init__` via `_find_bash()`). Delegates to `windows_to_bash()` before `shlex.quote()`. Container backends (Docker/SSH) default to `POSIX` flavour which returns paths unchanged.

**File:** `tools/environments/base.py` lines 406-421

### Layer 3: `file_operations.py` — `_has_command` With Login Shell
**Problem:** `bash -c "command -v rg"` runs in a non-login shell that doesn't source `.bash_profile`, so PATH additions from `~/.bashrc` are invisible. Fails to find `rg.exe` in `~/.local/bin`.

**Solution:** Two-pass check: (1) `shutil.which()` catches anything in Windows PATH instantly, (2) `bash -lc "command -v …"` with the resolved bash path — login shell loads `~/.bash_profile` / `~/.profile`.

**File:** `tools/file_operations.py` lines 675-707

### Layer 4: `start.ps1` — Bash Environment (Optional)
**Problem:** The previous workaround set `$env:HERMES_GIT_BASH_PATH` to force Git Bash.

**Solution:** Now commented out. The resolver handles everything automatically. Keep it as an optional power-user escape hatch for non-default bash paths.

## Quirks
- **Agent session persists across webui restarts** (SQLite DB) — if workspace is stale, `/new` clears it. If a restored session's workspace doesn't exist on disk, `streaming.py` now falls back to the webui directory before setting `TERMINAL_CWD` (so shell tools don't inherit a non-existent cwd).
- **Python bytecode cache** must be cleared after patching any `tools/environments/` file — old `.pyc` files silently shadow new code. This was the #1 cause of "fix works on retry but not first try."
- **WindowsApps bash shims** in `%LOCALAPPDATA%\Microsoft\WindowsApps\` are WSL-compatible GNU bash binaries that lack MSYS2 path translation — the resolver filters them via `$MSYSTEM` probe.
- **`start.ps1` launches server.py directly** — bypasses `bootstrap.py` which refuses to run on `platform.system() == 'Windows'`. If upstream `bootstrap.py` adds Windows support, switch to the standard bootstrap path. The bypass comment in `start.ps1` flags this. Also means patch-level updates to `bootstrap.py` are silently skipped on Windows.

## Remaining Friction Points

### 1. Shell tools inherit webui dir as cwd
The session workspace from a previous session (before the `TERMINAL_CWD` health check was added) can be stale. The workspace health check in `streaming.py` now validates `s.workspace` exists before injecting `TERMINAL_CWD`. If a session was created before this fix, run `/new` to start a fresh session with a valid workspace.

### 2. `rg.exe` detection in file ops
`shutil.which()` fallback + login-shell `bash -lc "command -v"` in `_has_command()` handles this. If `rg` is still not found on a new machine, check that:
- `~/.local/bin/rg.exe` exists (or wherever `rg.exe` is placed)
- The directory containing `rg.exe` is in the Windows process PATH (not just Git Bash PATH)
- If using a non-default install, `HERMES_GIT_BASH_PATH` can force bash resolution

### 3. Paths with spaces in shell commands
Our infrastructure paths (cwd, snapshot, cwd-file) are all properly escaped via `windows_to_bash()` + `shlex.quote()`. The remaining risk is model-generated commands where the model fails to quote a path with spaces in the command body — that's a model behavior issue, not an escaping bug. If you see `cd: too many arguments` or similar, it means the model's command had an unquoted path.
