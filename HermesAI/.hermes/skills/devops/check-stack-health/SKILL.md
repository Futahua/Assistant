---
name: check-stack-health
description: Check whether bot stack services are listening on their expected Windows ports. Returns pass/fail per port plus PID and state.
---

# check-stack-health

Quick health check for the Windows bot stack: web UI on port 5000, OpenCode on port 4099.

## Command

```powershell
netstat -ano | findstr ':5000' ; netstat -ano | findstr ':4099'
```

Or as a bat one-liner:

```bat
netstat -ano | findstr ":5000" & netstat -ano | findstr ":4099"
```

## What to look for

| Service | Expected | Healthy output |
|---------|----------|----------------|
| Web UI  | port 5000, typically `127.0.0.1:5000` or `0.0.0.0:5000` | line containing `0.0.0.0:5000 ... LISTENING` |
| OpenCode| port 4099, typically `127.0.0.1:4099` | line containing `127.0.0.1:4099 ... LISTENING` |

## Example healthy output

```
  TCP    0.0.0.0:5000           0.0.0.0:0              LISTENING       56172
  TCP    127.0.0.1:4099         0.0.0.0:0              LISTENING       67756
```

Both services report `LISTENING` with a non-zero PID on the right.

## Common failure patterns

- **No output at all** for a port → service is not running.
- `TIME_WAIT` only (no `LISTENING`) → recently closed or crashed.
- Duplicate `LISTENING` lines → fine on Windows, same port can show from various connections.
- State is `ESTABLISHED` without `LISTENING` on the expected addr → likely a client connection, not the server.
