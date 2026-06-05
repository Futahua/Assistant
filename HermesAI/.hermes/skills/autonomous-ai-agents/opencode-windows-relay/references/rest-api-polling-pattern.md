# REST API Polling Pattern for Headless OpenCode

## When to Use

- Your Python script / Discord bridge / service needs to send prompts to OpenCode
  and reliably capture the full model response
- `opencode run ...` is unreliable because it exits before the model finishes
- You cannot start an interactive TUI session (PTY)

## Root Cause

`opencode run --attach <url>` fires a prompt at the headless server and exits
**immediately**. The CLI client does not block for the model's response. The
response is stored server-side in the session's message log.

## Fix: REST API + Native Exe Hybrid

### Prerequisites

- `opencode serve --port 4099` running (the headless server)
- `OPENCODE_SERVER_PASSWORD` known (set in env or passed explicitly)
- Native Windows exe path (not the npm bin shim — see below)

### Full Flow

```
1. POST /session          →  session ID
2. opencode.exe run ...   →  prompt sent (exits immediately)
3. Loop: GET /session/{id}/message  →  poll until assistant step-finish
4. Extract text from assistant message parts
```

### Python Implementation

```python
import json
import base64
import urllib.request
import asyncio
import os

SERVER_URL = "http://localhost:4099"
SERVER_USER = "opencode"
SERVER_PASS = os.environ.get("OPENCODE_SERVER_PASSWORD", "")

# Path to native Windows exe — NOT the npm bin shim!
OPENCODE_EXE = os.path.join(
    os.environ.get("LOCALAPPDATA", "C:\\Users\\<user>\\AppData\\Local"),
    "..", "Roaming", "npm", "node_modules", "opencode-ai",
    "node_modules", "opencode-windows-x64", "bin", "opencode.exe",
)
OPENCODE_EXE = os.path.normpath(OPENCODE_EXE)


def _api(method, path, data=None):
    """Generic REST API call to the OpenCode headless server."""
    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(
        f"{SERVER_URL}{path}",
        data=body,
        method=method,
    )
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/plain, */*")
    if SERVER_PASS:
        encoded = base64.b64encode(f"{SERVER_USER}:{SERVER_PASS}".encode()).decode()
        req.add_header("Authorization", f"Basic {encoded}")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


def create_session(model="opencode/big-pickle"):
    """Create a new session. Returns session ID."""
    data = _api("POST", "/session", {"model": model})
    return data["id"]


def send_prompt(session_id, prompt, model="opencode/big-pickle"):
    """Send a prompt via the native OpenCode exe.
    Returns the subprocess's return code.
    This is fire-and-forget — the server holds the response."""
    proc = subprocess.run(
        [
            OPENCODE_EXE,
            "run", prompt,
            "--model", model,
            "--session", session_id,
            "--attach", SERVER_URL,
            "--password", SERVER_PASS,
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return proc.returncode


def get_messages(session_id):
    """Get all messages for a session."""
    return _api("GET", f"/session/{session_id}/message")


def extract_assistant_response(messages):
    """Return (text, finished) from the last assistant message.
    'finished' is True if step-finish part exists."""
    text = ""
    finished = False
    for msg in messages:
        info = msg.get("info", {})
        if info.get("role") != "assistant":
            continue
        for part in msg.get("parts", []):
            if part.get("type") == "text":
                text = part.get("text", "")
            if part.get("type") == "step-finish":
                finished = True
    return text, finished


async def main():
    """Example: create session, send prompt, poll for response."""
    session_id = await asyncio.to_thread(create_session)
    print(f"Session: {session_id}")

    returncode = await asyncio.to_thread(send_prompt, session_id, "Write a haiku")
    if returncode != 0:
        print(f"Prompt send failed with code {returncode}")
        return

    # Poll every 3s for up to 3 minutes
    for _ in range(60):
        await asyncio.sleep(3)
        msgs = await asyncio.to_thread(get_messages, session_id)
        text, finished = extract_assistant_response(msgs)
        if text and finished:
            print(f"Response: {text}")
            return

    print("Timeout waiting for response")
```

## API Endpoints Summary

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/session` | Create a new session with `{"model": "..."}` |
| GET  | `/session` | List all sessions |
| GET  | `/session/{id}` | Get session details |
| GET  | `/session/{id}/message` | Get conversation messages (user + assistant) |

All endpoints require HTTP Basic Auth using `OPENCODE_SERVER_USERNAME` / `OPENCODE_SERVER_PASSWORD`.

## Troubleshooting

**Server returns HTML instead of JSON**
→ The auth is wrong or the endpoint path is wrong. Ensure `Accept: application/json` header and valid Basic auth.

**`opencode.exe` not found**
→ Check if the platform-specific package was installed. The npm bin global shim at `%APPDATA%/npm/opencode` is a shell script, not a Windows exe. The real exe is always under the platform-specific optional dependency.

**`create_subprocess_exec` fails with WinError 193**
→ You're pointing at the shell script (npm bin shim). Change to the native exe path under `node_modules/opencode-ai/node_modules/opencode-windows-x64/bin/opencode.exe`.

**Polling never finds assistant response**
→ The model is slow or the prompt send didn't work. Verify the session exists (`GET /session`). Increase polling timeout.
