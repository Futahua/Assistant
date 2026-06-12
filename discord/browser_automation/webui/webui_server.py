import asyncio
import json
import logging
import os
import re
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import websockets

logger = logging.getLogger(__name__)

# Bounded root path for file explorer
WORKSPACE_ROOT = Path("D:/LapSlop brotherhood/Programs/Assistant").resolve()
STATIC_DIR = Path(__file__).parent / "static"

# Global lock/state for active query concurrency
active_query_task = None
active_query_lock = asyncio.Lock()
clients = set()
last_state = {"step": "idle", "steps": {}, "logs": []}
shared_browser_mgr = None

HTTP_PORT = int(os.environ.get("WEBUI_HTTP_PORT", 5000))
WS_PORT = int(os.environ.get("WEBUI_WS_PORT", 5001))



def is_safe_path(path_str: str) -> bool:
    """Verify that the path resides strictly within the workspace root to prevent traversal."""
    try:
        resolved = Path(WORKSPACE_ROOT / path_str).resolve()
        return WORKSPACE_ROOT in resolved.parents or resolved == WORKSPACE_ROOT
    except Exception:
        return False

# ---------------------------------------------------------------------------
# HTTP Server: Serves static files and safe file explorer APIs
# ---------------------------------------------------------------------------

class WebUIHTTPHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        # Serve static files from the static directory
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        # 1. API: List Files in Workspace
        if path == "/api/files":
            subpath = query.get("path", [""])[0]
            if subpath and not is_safe_path(subpath):
                self.send_error(403, "Access Denied")
                return

            target_dir = (WORKSPACE_ROOT / subpath).resolve()
            if not target_dir.is_dir():
                self.send_error(404, "Directory Not Found")
                return

            entries = []
            try:
                for entry in os.scandir(target_dir):
                    # Skip hidden files
                    if entry.name.startswith("."):
                        continue
                    
                    rel_path = os.path.relpath(entry.path, WORKSPACE_ROOT).replace("\\", "/")
                    entries.append({
                        "name": entry.name,
                        "path": rel_path,
                        "isDir": entry.is_dir(),
                        "size": entry.stat().st_size if entry.is_file() else None
                    })
                # Sort: directories first, then alphabetically
                entries.sort(key=lambda x: (not x["isDir"], x["name"].lower()))
                
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps(entries).encode("utf-8"))
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # 2. API: Download / Preview File
        elif path == "/api/download":
            filepath_str = query.get("path", [""])[0]
            if not filepath_str or not is_safe_path(filepath_str):
                self.send_error(403, "Access Denied")
                return

            filepath = (WORKSPACE_ROOT / filepath_str).resolve()
            if not filepath.is_file():
                self.send_error(404, "File Not Found")
                return

            try:
                self.send_response(200)
                # Determine Content-Type
                ext = filepath.suffix.lower()
                if ext in (".txt", ".log", ".md"):
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                elif ext == ".csv":
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                elif ext == ".json":
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                else:
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", f'attachment; filename="{filepath.name}"')
                
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                
                with open(filepath, "rb") as f:
                    self.wfile.write(f.read())
            except Exception as e:
                self.send_error(500, f"Server Error: {e}")
            return

        # Serve static frontend files
        else:
            return super().do_GET()

def run_http_server():
    server = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), WebUIHTTPHandler)
    logger.info(f"Web UI HTTP Server running on http://0.0.0.0:{HTTP_PORT}")
    server.serve_forever()

# ---------------------------------------------------------------------------
# WebSocket Server: Handles queries, cancellation, and real-time streams
# ---------------------------------------------------------------------------

async def broadcast(message_dict):
    """Send a message to all connected WebSocket clients."""
    if not clients:
        return
    payload = json.dumps(message_dict)
    await asyncio.gather(*[client.send(payload) for client in clients], return_exceptions=True)

async def ws_handler(websocket):
    global active_query_task, last_state
    clients.add(websocket)
    logger.info(f"WebSocket client connected. Total clients: {len(clients)}")
    
    # Sync current state to newly connected client
    try:
        await websocket.send(json.dumps({
            "type": "sync",
            "state": last_state
        }))
        
        async for message in websocket:
            data = json.loads(message)
            msg_type = data.get("type")

            if msg_type == "query":
                prompt = data.get("prompt", "")
                research_mode = data.get("researchMode", True)
                await handle_query_request(prompt, research_mode)

            elif msg_type == "stop":
                await handle_stop_request()

    except websockets.exceptions.ConnectionClosed:
        pass
    finally:
        clients.remove(websocket)
        logger.info(f"WebSocket client disconnected. Remaining: {len(clients)}")

async def handle_query_request(prompt: str, research_mode: bool = True):
    global active_query_task, last_state
    if not prompt:
        return

    async with active_query_lock:
        if active_query_task and not active_query_task.done():
            # Query is already running
            await broadcast({
                "type": "error",
                "message": "An agent is already running a query. Please wait."
            })
            return

        # Reset state cache
        last_state = {
            "step": "starting",
            "steps": {},
            "logs": []
        }
        await broadcast({"type": "state", "state": last_state})

        # Spawn AgentRuntime in background task
        loop = asyncio.get_running_loop()
        active_query_task = loop.create_task(run_agent_workflow(prompt, research_mode))

async def handle_stop_request():
    global active_query_task, last_state
    async with active_query_lock:
        if active_query_task and not active_query_task.done():
            logger.info("Cancelling active query task...")
            active_query_task.cancel()
            
            last_state["step"] = "cancelled"
            last_state["logs"].append("Query cancelled by user.")
            await broadcast({
                "type": "state",
                "state": last_state
            })
            active_query_task = None
        else:
            await broadcast({
                "type": "error",
                "message": "No query is currently running."
            })

async def run_agent_workflow(prompt: str, research_mode: bool = True):
    global last_state, shared_browser_mgr
    from ..agent_runtime import AgentRuntime

    if shared_browser_mgr:
        browser_mgr = shared_browser_mgr
    else:
        from ..browser_manager import BrowserManager
        browser_mgr = BrowserManager()

    if not research_mode:
        # Research Mode OFF: Bypass browser automation entirely and query local OpenCode agent
        from ..opencode_client import OpenCodeClient
        try:
            last_state["logs"].append(f"Starting task (Research Mode: OFF) for: '{prompt}'")
            await broadcast({"type": "state", "state": last_state})

            # Task Board active step
            now = asyncio.get_event_loop().time()
            last_state["steps"]["LOCAL_AGENT"] = {
                "status": "active",
                "emoji": "🤖",
                "message": "querying local OpenCode agent...",
                "duration": 0.0
            }
            last_state["step"] = "running"
            await broadcast({"type": "state", "state": last_state})

            client = OpenCodeClient.from_config(browser_mgr.config)
            messages = await client.complete(
                prompt,
                timeout=60,
                poll_count=30,
                poll_interval=2.0,
            )

            answer = ""
            for msg in messages:
                info = msg.get("info", {})
                if info.get("role") != "assistant":
                    continue
                for part in msg.get("parts", []):
                    if part.get("type") == "text":
                        answer = part.get("text", "").strip()
                        break
                if answer:
                    break

            if not answer:
                answer = "Local agent returned an empty response."

            last_state["steps"]["LOCAL_AGENT"]["status"] = "success"
            last_state["steps"]["LOCAL_AGENT"]["duration"] = round(asyncio.get_event_loop().time() - now, 1)
            last_state["step"] = "complete"

            await broadcast({
                "type": "answer",
                "answer": answer,
                "state": last_state
            })
            return
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.exception("Local agent query failed")
            error_msg = f"Local agent error: {e}"
            last_state["step"] = "error"
            last_state["logs"].append(error_msg)
            await broadcast({
                "type": "error",
                "message": error_msg,
                "state": last_state
            })
            return

    runtime = AgentRuntime(browser_mgr, research_mode=research_mode)

    # 1. Custom progress callback to broadcast steps and timing
    step_start_times = {}

    async def progress_callback(emoji: str, message: str, intent=None):
        # Extract intent name to update the Task Board
        if intent:
            intent_label = intent.value if hasattr(intent, "value") else str(intent).upper()
        else:
            intent_match = re.match(r"^([a-z_ ]+):", message.lower())
            intent_label = intent_match.group(1).upper() if intent_match else "REFLECT"
        if "switch" in message.lower() or "fail" in message.lower():
            intent_label = "SYSTEM"

        now = asyncio.get_event_loop().time()
        elapsed = 0.0
        
        # Calculate time elapsed for the previous active step
        active_step = None
        for step_name, step_data in list(last_state["steps"].items()):
            if step_data.get("status") == "active":
                active_step = step_name
                break
        
        if active_step:
            prev_start = step_start_times.get(active_step, now)
            last_state["steps"][active_step]["status"] = "success"
            last_state["steps"][active_step]["duration"] = round(now - prev_start, 1)

        # Mark new step as active
        step_start_times[intent_label] = now
        last_state["steps"][intent_label] = {
            "status": "active",
            "emoji": emoji,
            "message": message,
            "duration": 0.0
        }
        
        log_line = f"{emoji} [{intent_label}] {message}"
        last_state["logs"].append(log_line)
        last_state["step"] = "running"
        
        await broadcast({
            "type": "state",
            "state": last_state
        })

    # 2. Execute the engine
    try:
        last_state["logs"].append(f"Starting task (Research Mode: {'ON' if research_mode else 'OFF'}) for: '{prompt}'")
        await broadcast({"type": "state", "state": last_state})
        
        answer = await runtime.run(prompt, progress_callback=progress_callback)
        
        # Finalize the last active step duration
        now = asyncio.get_event_loop().time()
        for step_name, step_data in list(last_state["steps"].items()):
            if step_data.get("status") == "active":
                prev_start = step_start_times.get(step_name, now)
                last_state["steps"][step_name]["status"] = "success"
                last_state["steps"][step_name]["duration"] = round(now - prev_start, 1)
        
        last_state["step"] = "complete"
        await broadcast({
            "type": "answer",
            "answer": answer,
            "state": last_state
        })
    except asyncio.CancelledError:
        # Handled in stop request
        pass
    except Exception as e:
        logger.exception("AgentRuntime execution failed")
        error_msg = f"Crash: {e}"
        last_state["step"] = "error"
        last_state["logs"].append(error_msg)
        await broadcast({
            "type": "error",
            "message": error_msg,
            "state": last_state
        })

# ---------------------------------------------------------------------------
# Main startup orchestration
# ---------------------------------------------------------------------------

async def start_webui_server(browser_mgr_instance=None):
    """Main Web UI entry point to be queued into the asyncio loop."""
    global shared_browser_mgr
    shared_browser_mgr = browser_mgr_instance
    logger.info("Initializing Web UI server...")
    
    # 1. Start HTTP Server thread
    http_thread = threading.Thread(target=run_http_server, daemon=True)
    http_thread.start()

    # 2. Start WebSocket Server
    async with websockets.serve(ws_handler, "0.0.0.0", WS_PORT):
        logger.info(f"Web UI WebSocket Server running on ws://0.0.0.0:{WS_PORT}")
        # Keep running
        await asyncio.Future()
