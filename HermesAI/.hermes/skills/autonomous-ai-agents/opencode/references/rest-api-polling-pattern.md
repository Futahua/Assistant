# REST API Polling Pattern — Headless OpenCode

`opencode run --attach <url>` fires the prompt and exits **immediately**; it
does not block for the model response. To reliably capture output in a Python
script or Discord bridge, poll the REST API.

## Process

```
1. POST /session            → session ID
2. opencode.exe run "prompt" --session <id> --attach http://localhost:4099 --password <pass>
   (exits immediately; response queues server-side)
3. Loop: GET /session/<id>/message  until assistant message has a step-finish part
4. Extract text
```

## Endpoints

| Method | Path | Auth |
|--------|------|------|
| POST | `/session` | HTTP Basic Auth (OPENCODE_SERVER_USERNAME / OPENCODE_SERVER_PASSWORD) |
| GET  | `/session` | same |
| GET  | `/session/{id}` | same |
| GET  | `/session/{id}/message` | same |

## Common Failures

- Browser / HTML response → wrong path or auth
- `WinError 193` → calling the npm shell-script shim instead of native exe
- No assistant part found → model is slow; increase polling timeout
- 422 on thinking param → `deepseek-v4-flash-free` rejects thinking; the relay
  patches `_is_deepseek_thinking_model` to exclude flash/free names.
