#!/usr/bin/env python3
"""
OpenCode Helper — Hermes-to-OpenCode bridge.

Usage:
  python opencode_helper.py "your coding prompt here"
  echo "multi-line prompt" | python opencode_helper.py

Reads config from .env in the same directory (same as the Discord bridge).
Prints the response to stdout and exits with 0 on success.

This is designed to be called from Hermes Agent's terminal tool so Hermes
can delegate code generation to OpenCode's model (big-pickle) while keeping
planning, research, and tool orchestration in Hermes.
"""

import os
import sys
import json
import urllib.request
import urllib.error
import base64
import subprocess
import time

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# Load .env (same file the Discord bridge uses)
_env_path = os.path.join(_SCRIPT_DIR, ".env")
if os.path.exists(_env_path):
    with open(_env_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip()
            # Strip surrounding quotes
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            os.environ[key] = val  # always override

# --- Config (same defaults as bridge) ---
OPENCODE_EXE = os.environ.get(
    "OPENCODE_EXE",
    r"C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe",
)
OPENSERVER_URL = os.environ.get("OPENSERVER_URL", "http://localhost:4099")
SERVER_USER = os.environ.get("OPENCODE_SERVER_USERNAME", "opencode")
SERVER_PASS = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
MODEL_NAME = os.environ.get("OPENCODE_MODEL", "opencode/big-pickle")
POLL_INTERVAL = 2
MAX_POLLS = 45  # 90s max wait


def _auth_header():
    if not SERVER_PASS:
        return {}
    encoded = base64.b64encode(f"{SERVER_USER}:{SERVER_PASS}".encode()).decode()
    return {"Authorization": f"Basic {encoded}"}


def _api_post(path, data_dict):
    url = f"{OPENSERVER_URL}{path}"
    body = json.dumps(data_dict).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in _auth_header().items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        print(f"FATAL: POST {path} failed: HTTP {e.code} {e.reason}", file=sys.stderr)
        if e.code == 401:
            print("  -> Server password mismatch or not set.", file=sys.stderr)
            print("  -> Check OPENCODE_SERVER_PASSWORD in .env", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as e:
        print(f"FATAL: POST {path} failed: {e.reason}", file=sys.stderr)
        if "Connection refused" in str(e.reason):
            print("  -> Is the OpenCode server running on port 4099?", file=sys.stderr)
        sys.exit(1)


def _api_get(path):
    url = f"{OPENSERVER_URL}{path}"
    req = urllib.request.Request(url, method="GET")
    for k, v in _auth_header().items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        print(f"FATAL: GET {path} failed: HTTP {e.code}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as e:
        print(f"FATAL: GET {path} failed: {e.reason}", file=sys.stderr)
        sys.exit(1)


def create_session():
    data = _api_post("/session", {"model": MODEL_NAME})
    sid = data.get("id")
    if not sid:
        print(f"FATAL: POST /session returned no id: {data}", file=sys.stderr)
        sys.exit(1)
    return sid


def extract_assistant_text(messages):
    last_text = ""
    finished = False
    for msg in messages:
        info = msg.get("info", {})
        if info.get("role") != "assistant":
            continue
        for part in msg.get("parts", []):
            if part.get("type") == "text":
                last_text = part.get("text", "")
            if part.get("type") == "step-finish":
                finished = True
    return last_text, finished


def main():
    # Get prompt from args or stdin
    if len(sys.argv) > 1:
        prompt = " ".join(sys.argv[1:])
    else:
        prompt = sys.stdin.read().strip()

    if not prompt:
        print("Usage: python opencode_helper.py <prompt>", file=sys.stderr)
        print("   or: echo 'prompt' | python opencode_helper.py", file=sys.stderr)
        sys.exit(1)

    # 1. Create session
    session_id = create_session()

    # 2. Dispatch via native exe
    proc_args = [
        OPENCODE_EXE,
        "run",
        prompt,
        "--model", MODEL_NAME,
        "--session", session_id,
        "--attach", OPENSERVER_URL,
    ]
    if SERVER_PASS:
        proc_args += ["--password", SERVER_PASS]

    env = os.environ.copy()
    if SERVER_PASS:
        env.pop("OPENCODE_SERVER_PASSWORD", None)

    result = subprocess.run(
        proc_args,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )

    if result.returncode != 0:
        err = result.stderr.strip()[:500]
        out = result.stdout.strip()[:500]
        print(f"OpenCode exited with code {result.returncode}", file=sys.stderr)
        if err:
            print(f"Stderr: {err}", file=sys.stderr)
        if out:
            print(f"Stdout: {out}", file=sys.stderr)
        sys.exit(1)

    # 3. Poll for response
    text = ""
    for attempt in range(1, MAX_POLLS + 1):
        time.sleep(POLL_INTERVAL)
        msgs = _api_get(f"/session/{session_id}/message")
        text, finished = extract_assistant_text(msgs)
        if text and finished:
            break

    if not text:
        print("(empty response — no assistant text found)", file=sys.stderr)
        sys.exit(1)

    print(text.strip())


if __name__ == "__main__":
    main()
