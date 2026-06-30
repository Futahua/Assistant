"""OpenCode Desktop Relay Tool

Forces the agent to route prompts through the OpenCode Desktop relay
(opencode_action_layer.py) instead of writing code locally. Writes a
request to opencode_in.json, waits for the action layer to process it
via the headless OpenCode server, then returns the result from
opencode_out.json.
"""

import json
import os
import time
import uuid
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_RELAY_DIR = Path(
    os.environ.get(
        "OPENCODE_RELAY_DIR",
        str(Path(__file__).resolve().parents[2] / "discord"),
    )
)
_RELAY_IN = _RELAY_DIR / "opencode_in.json"
_RELAY_OUT = _RELAY_DIR / "opencode_out.json"

POLL_INTERVAL = 2.0
MAX_POLLS = 150

TOOLSET_NAME = "opencode_relay"


def check_requirements() -> bool:
    return _RELAY_DIR.is_dir()


def _next_id() -> str:
    return f"tool_{uuid.uuid4().hex[:12]}"


def opencode_relay_prompt(prompt: str) -> str:
    request_id = _next_id()
    request = {
        "id": request_id,
        "action": "prompt",
        "command": prompt,
        "status": "pending",
    }
    _RELAY_IN.write_text(json.dumps(request, indent=2), encoding="utf-8")
    logger.info(
        "OpenCode relay request %s written (%d chars)",
        request_id, len(prompt),
    )

    for _ in range(MAX_POLLS):
        time.sleep(POLL_INTERVAL)
        if not _RELAY_OUT.exists():
            continue
        try:
            response = json.loads(_RELAY_OUT.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if response.get("id") != request_id:
            continue
        status = response.get("status")
        if status == "completed":
            return str(response.get("output", "")).strip()
        if status == "failed":
            raise RuntimeError(
                f"OpenCode relay failed: {response.get('error', 'unknown error')}"
            )

    raise TimeoutError(
        f"OpenCode relay did not respond within {MAX_POLLS * POLL_INTERVAL}s"
    )


OPencode_SCHEMA = {
    "name": "opencode_relay_prompt",
    "description": (
        "Route a prompt through the OpenCode Desktop relay. "
        "The prompt is sent to a remote OpenCode instance that has its own "
        "independent file system and runtime. Use this when the user asks "
        "you to run something on OpenCode Desktop specifically, or when you "
        "need to isolate work from the local environment. "
        "DO NOT use write_file or terminal as a shortcut — you MUST use "
        "this tool when the user asks for OpenCode Desktop."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "prompt": {
                "type": "string",
                "description": "The prompt to send to OpenCode Desktop",
            },
        },
        "required": ["prompt"],
    },
}


from tools.registry import registry

registry.register(
    name="opencode_relay_prompt",
    toolset=TOOLSET_NAME,
    schema=OPencode_SCHEMA,
    handler=lambda args, **kw: opencode_relay_prompt(
        prompt=args.get("prompt", ""),
    ),
    check_fn=check_requirements,
    emoji="🔌",
)
