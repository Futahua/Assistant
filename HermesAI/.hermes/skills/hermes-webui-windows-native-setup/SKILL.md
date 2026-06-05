---
name: hermes-webui-windows-native-setup
description: "Native Windows install of Hermes WebUI from a cloned repo. Covers prerequisite checks, venv or fallback dependency paths, and starting the local server."
version: 0.1.0
author: Hermes Agent
license: MIT
platforms: [windows]
metadata:
  hermes:
    tags: [webui, windows, python, native-install, devops]
---

# Hermes WebUI — Native Windows Setup

Use this when the user needs to run Hermes WebUI directly on Windows without WSL or Docker.
The repo's `python3 bootstrap.py` path is unsupported on native Windows, so this documents the manual Windows install flow that succeeded: repo dependency install + direct server launch.

## When to Use

- User has a cloned `hermes-webui` repo on Windows
- Docker / WSL setup is not desired or unavailable
- The bootstrap launcher reports the platform block: `Native Windows is not supported for this bootstrap yet`

## Prerequisites

- Python 3.14 (the repo Dockerfile targets 3.12; 3.14 worked here; 3.11–3.13 also fit the project tooling config)
- Git-Bash/MSYS shell for *nix-style paths (present with Git Bash installed)
- No repo-local `ensure_supported_platform()` override needed when bypassing bootstrap

## Step 1 — Pick the Python

```bash
# Example: working Python 3.14 install on this machine
PY="C:/Users/admin/AppData/Local/Python/pythoncore-3.14-64/python.exe"
```

Important: if the shell environment injects `PYTHONHOME` at a venv/cpython 3.11 site tree (uv-managed PythonManager runs often do), unset it before using another interpreter or creating a venv, or you will hit `AssertionError: SRE module mismatch`.

```bash
env -u PYTHONHOME -u PYTHONPATH "$PY" -V
```

## Step 2 — Create a project venv

From the repo root with Git Bash/MSYS:

```bash
cd "$REPO_ROOT"
unset PYTHONHOME
env -u PYTHONHOME -u PYTHONPATH "$PY" -m venv .venv
```

Windows venv layout: `.venv/Scripts/python.exe`

## Step 3 — Install dependencies

Install only the WebUI deps from the repo requirements, keeping env clean so pip uses the venv stdlib:

```bash
cd "$REPO_ROOT"
".venv/Scripts/python.exe" -m pip install --quiet -r requirements.txt
```

Pitfall: if `PYTHONHOME` leaks into the launcher, importing `runpy` fails before pip runs.

## Step 4 — Prepare Hermes home

Create or confirm Hermes state dirs exist:

```bash
mkdir -p ~/.hermes/webui
```

## Step 5 — Launch the server

Start the server with the venv Python; do not launch via bootstrap since it blocks native Windows.

```bash
cd "$REPO_ROOT"
HERMES_HOME="$HOME/.hermes" HERMES_WEBUI_STATE_DIR="$HOME/.hermes/webui" \
  .venv/Scripts/python.exe -u server.py
```

This mirrors the Dockerflow: state dir mounted at ~/.hermes, server listens on `http://127.0.0.1:8787` by default.

## Step 6 — Verify

```bash
curl -s http://127.0.0.1:8787/health
```

Expected JSON with `"status": "ok"`.

## Troubleshooting

### SRE module mismatch
Looks like CPython 3.11 stdlib mismatch from uv-managed paths.
Fix: `env -u PYTHONHOME -u PYTHONPATH <python> ...`

### Permission issues on first start
If native-Windows permissions affect `~/.hermes`, set:
- `HERMES_HOME_MODE=0640`
- or `HERMES_SKIP_CHMOD=1`

Known limitation: WebUI imports `run_agent.AIAgent` from a Hermes Agent install when present; otherwise it serves the "AIAgent not available" diagnostic. The base WebUI dependencies alone are enough for a healthy `/health`.

## Integration with Other Skills

- `requesting-code-review` — checks the kind of Python dependency/workaround changes that commonly appear when porting install flows
- `systematic-debugging` — use when `server.py` fails to import or bind
- `coding-cli-workflow` — same Python environment hygiene applies
