import os
import sys
import time
import json
import asyncio
import urllib.request
import urllib.error
import base64
import subprocess
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent

RELAY_IN = _SCRIPT_DIR / "opencode_in.json"
RELAY_OUT = _SCRIPT_DIR / "opencode_out.json"
SESSION_FILE = _SCRIPT_DIR / ".oc_session_id"

_BRIDGE_DIR = _SCRIPT_DIR / "discord-bridge"
_ENV_PATH = _BRIDGE_DIR / ".env"

def _load_env():
    env = {}
    if _ENV_PATH.exists():
        for line in _ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip().strip("\"'")
    return env

_ENV = _load_env()

OPENSERVER_URL = _ENV.get("OPENSERVER_URL", "http://localhost:4099")
SERVER_USER = _ENV.get("OPENCODE_SERVER_USERNAME", "opencode")
SERVER_PASS = _ENV.get("OPENCODE_SERVER_PASSWORD", "")
OPENCODE_EXE = _ENV.get("OPENCODE_EXE", "")
MODEL_NAME = _ENV.get("OPENCODE_MODEL", "opencode/big-pickle")
POLL_INTERVAL = 2
MAX_POLLS = 90

def log(msg):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [OpenCodeActionLayer] {msg}")
    sys.stdout.flush()

def _load_session() -> str | None:
    try:
        sid = SESSION_FILE.read_text(encoding="utf-8").strip()
        return sid if sid else None
    except OSError:
        return None

def _save_session(session_id: str):
    try:
        SESSION_FILE.write_text(session_id.strip(), encoding="utf-8")
    except OSError:
        pass

def _clear_session():
    try:
        SESSION_FILE.unlink(missing_ok=True)
    except OSError:
        pass

def _session_alive(session_id: str) -> bool:
    try:
        _api_get(f"/session/{session_id}/message")
        return True
    except Exception:
        return False

def _auth_header():
    if not SERVER_PASS:
        return {}
    enc = base64.b64encode(f"{SERVER_USER}:{SERVER_PASS}".encode()).decode()
    return {"Authorization": f"Basic {enc}"}

def _api_post(path, data_dict):
    url = f"{OPENSERVER_URL}{path}"
    body = json.dumps(data_dict).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in _auth_header().items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())

def _api_get(path):
    url = f"{OPENSERVER_URL}{path}"
    req = urllib.request.Request(url, method="GET")
    for k, v in _auth_header().items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())

def create_session():
    data = _api_post("/session", {"model": MODEL_NAME})
    sid = data.get("id")
    if not sid:
        raise RuntimeError(f"POST /session returned no id: {data}")
    return sid

def _write_relay_out(req_id: str, status: str, output: str):
    payload = {"id": req_id, "status": status, "output": output, "timestamp": time.time()}
    try:
        RELAY_OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except OSError:
        pass

def extract_response(messages):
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

def send_prompt_via_cli(prompt, session_id):
    args = [
        OPENCODE_EXE, "run", prompt,
        "--model", MODEL_NAME,
        "--session", session_id,
        "--attach", OPENSERVER_URL,
    ]
    if SERVER_PASS:
        args += ["--password", SERVER_PASS]
    env = os.environ.copy()
    if SERVER_PASS:
        env.pop("OPENCODE_SERVER_PASSWORD", None)
    result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError(f"opencode.exe exited {result.returncode}: {result.stderr.strip()[:300]}")
    return result

async def process_request(action, command, req_id):
    if action == "status":
        try:
            sid = _load_session()
            if not sid or not _session_alive(sid):
                sid = create_session()
                _save_session(sid)
            return f"OpenCode server is online.\n- URL: {OPENSERVER_URL}\n- Model: {MODEL_NAME}\n- Session: {sid}"
        except Exception as e:
            return f"OpenCode server: ERROR — {e}"

    elif action == "new-chat":
        _clear_session()
        try:
            sid = create_session()
            _save_session(sid)
            return f"OpenCode: new conversation context ready (session {sid})."
        except Exception as e:
            return f"OpenCode: failed to create new session — {e}"

    elif action == "history":
        return "OpenCode: history not available via headless API."

    else:
        session_id = _load_session()
        if not session_id or not _session_alive(session_id):
            session_id = create_session()
            _save_session(session_id)
            log(f"Session {session_id} created for request {req_id}")
        else:
            log(f"Reusing session {session_id} for request {req_id}")

        send_prompt_via_cli(command, session_id)
        text = ""
        last_streamed = ""
        for _ in range(MAX_POLLS):
            await asyncio.sleep(POLL_INTERVAL)
            msgs = _api_get(f"/session/{session_id}/message")
            text, finished = extract_response(msgs)
            if text and text != last_streamed:
                last_streamed = text
                _write_relay_out(req_id, "streaming", text)
            if text and finished:
                break
        if not text:
            raise RuntimeError("Empty response from OpenCode")
        final = text.strip()
        _write_relay_out(req_id, "completed", final)
        return final

async def poll_queue():
    log("OpenCode Action Layer initialized. Monitoring queue...")
    while True:
        await asyncio.sleep(1.0)
        if not RELAY_IN.exists():
            continue
        try:
            data = json.loads(RELAY_IN.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if data.get("status") != "pending":
            continue
        req_id = data.get("id")
        action = data.get("action", "prompt")
        command = data.get("command", "")
        log(f"Request {req_id} ({action}): '{command[:80]}'")
        try:
            data["status"] = "running"
            RELAY_IN.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError:
            continue
        try:
            output = await process_request(action, command, req_id)
            status = "completed"
            payload = {"id": req_id, "status": status, "output": output, "timestamp": time.time()}
            RELAY_OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            data["status"] = status
            RELAY_IN.write_text(json.dumps(data, indent=2), encoding="utf-8")
            log(f"Completed request {req_id}")
        except Exception as err:
            log(f"Failed request {req_id}: {err}")
            payload = {"id": req_id, "status": "failed", "error": str(err), "timestamp": time.time()}
            RELAY_OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            data["status"] = "failed"
            RELAY_IN.write_text(json.dumps(data, indent=2), encoding="utf-8")

if __name__ == "__main__":
    try:
        asyncio.run(poll_queue())
    except KeyboardInterrupt:
        log("Stopped.")
