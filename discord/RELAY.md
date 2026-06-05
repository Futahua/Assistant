# Collaborative Bot Network & Antigravity Command Relay: Technical Specification

This document provides a detailed architectural specification of the 3-bot Discord collaborative agent network, the turn-based state machine, and the Antigravity command relay. It is prepared for technical and architectural review.

---

## 1. Network Topology & Components

The network runs three distinct bot/gateway instances on a Windows host machine:

1. **Im Minkook (Gateway Bot)**:
   - **Role**: Entrypoint gateway.
   - **Framework**: Built on the Hermes gateway platform.
   - **Function**: Handles primary platform routing, relays messages to/from the local Hermes agent, and triggers when mentioned or in DMs.
   - **Turn ID**: `gateway`

2. **FASHION (OpenClaw Bot)**:
   - **Role**: Agent execution bot.
   - **Framework**: OpenClaw.
   - **Function**: Performs specialized agent-based reasoning and tasks.
   - **Turn ID**: `fashion`

3. **RoketPunchaBluu (Bridge Bot)**:
   - **Role**: Execution bridge.
   - **Framework**: Integrates with local headless OpenCode servers.
   - **Function**: Runs local Python scripts and commands on the host machine. Intercepts the `antigravity` command prefix to route requests to the Antigravity relay.
   - **Turn ID**: `bridge`

---

## 2. Hardened Turn State Machine (`state_manager.py`)

To prevent multiple bots from replying simultaneously, causing race conditions or infinite conversational loops, the network is governed by a file-based state machine implemented in `discord/state_manager.py`.

### Key Design Pillars:
* **Atomic Writes**: State updates write to a temporary file (`state_*.tmp`) in the same directory, which is flushed to disk via `os.fsync()` and atomically renamed to `network_state.json`. This prevents file corruption.
* **Transient File Lock Retries**: File operations employ exponential backoff with jitter to handle read/write conflicts gracefully.
* **Turn Expiry**: Active turns expire after **3 minutes** (180 seconds). If expired, the state machine resets the turn back to `"user"`, unblocking the network.
* **Strict Mention Parsing**: Handoffs are only triggered using exact regex parsing for Discord numeric mentions: `<@!?(\d+)>`. Literal text (e.g. `@FASHION`) is ignored to prevent false handoffs.
* **Self-Mention Guard**: A bot cannot hand off a turn to itself.
* **Loop Breaker**: A hop-counter is attached to the state. If the turn passes between bots more than **4 times** without a human user message, the turn is automatically locked back to `"user"`.

### State Schema (`network_state.json`):
```json
{
  "active_turn": "user",
  "requester": "user",
  "last_updated": 1780630069.8042717,
  "hop_count": 0
}
```

---

## 3. Antigravity Command Relay

The command relay is a bridge between the Discord chat interface (RoketPunchaBluu) and the Antigravity AI coding assistant executing on the host machine.

### Complete Sequence Diagram:

```
[ Discord Channel ]           [ RoketPunchaBluu ]          [ Shared Disk ]         [ Antigravity Agent ]
        │                             │                           │                          │
        │─── User sends command ─────>│                           │                          │
        │    "antigravity git status" │                           │                          │
        │                             │─── Write input JSON ─────>│                          │
        │                             │    (antigravity_in.json)  │                          │
        │<── Acknowledge with ID ─────│                           │                          │
        │                             │                           │                          │
        │                             │                           │── Polled every 1m ──────>│
        │                             │                           │   (status: "pending")    │
        │                             │                           │                          │
        │                             │                           │                          │── Execute command
        │                             │                           │                          │   ("git status")
        │                             │                           │                          │
        │                             │                           │<── Write output JSON ────│
        │                             │                           │    (antigravity_out.json)│
        │                             │                           │                          │
        │                             │                           │── Mark input status ────>│
        │                             │                           │   "completed"            │
        │                             │                           │                          │
        │                             │◄── Polls every 2s ────────│                          │
        │                             │    (detects output)       │                          │
        │                             │                           │                          │
        │◄── Send formatted output ───│                           │                          │
        │                             │                           │                          │
```

### 4. Relay File Schemas

1. **Input File** (`antigravity_in.json`):
   ```json
   {
     "id": "1780630358.979185",
     "status": "pending",
     "command": "document the relay system so I can ask a sota if its really good enough",
     "timestamp": 1780630358.9797928
   }
   ```
   *Note: Upon successful execution, Antigravity updates the `"status"` key to `"completed"`.*

2. **Output File** (`antigravity_out.json`):
   ```json
   {
     "id": "1780630358.979185",
     "status": "completed",
     "output": "<command stdout / stderr or answer text>",
     "timestamp": 1780630412.35
   }
   ```

---

## 5. Potential Bottlenecks, Risks, & Edge Cases

When submitting this architecture to a SOTA LLM for review, ask them to evaluate the following potential improvements:

1. **Single-Item Queue Bottleneck**:
   - `antigravity_in.json` behaves as a single-item queue. If two users send `antigravity <command>` concurrently, the second command will overwrite the first, resulting in lost execution requests.
   - *Alternative*: Convert the JSON file into a append-only log/list queue or use file directories (`/requests/*.json`) to handle concurrent requests.

2. **Polling Latency**:
   - The Antigravity cron runs on a `*/1 * * * *` (1 minute) schedule. A user command may wait up to 59 seconds before the agent wakes up to process it.
   - *Alternative*: Run a persistent background watcher process utilizing `watchdog` to detect modifications on `antigravity_in.json` instantly.

3. **Security Boundary / Remote Code Execution (RCE)**:
   - Antigravity possesses `run_command` privileges. Executing arbitrary commands sent via Discord could allow full control over the host machine if Discord credentials or access permissions are compromised.
   - *Alternative*: Add an command allowlist, restrict execution directory, or run the command execution inside an isolated container sandbox.

4. **Error Propagation**:
   - If a shell command blocks infinitely (e.g. waits for user input `[Y/n]`), both the cron execution and the Discord polling loops will time out.
   - *Alternative*: Enforce a strict command execution timeout inside the agent's shell runner.
