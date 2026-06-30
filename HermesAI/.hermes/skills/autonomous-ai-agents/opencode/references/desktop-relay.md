# OpenCode Desktop Relay

OpenCode Desktop is controlled exclusively through the `opencode_relay_prompt`
tool.

- Do **not** use `write_file`, `terminal`, or `patch` to talk to OpenCode Desktop.
- The relay watches `opencode_in.json` → runs `opencode_action_layer.py` →
  writes result to `opencode_out.json`.
- Prerequisites: `opencode serve --port 4099` running, action layer running.
  Verify layer: PowerShell `Get-CimInstance Win32_Process | Where-Object
  { $_.CommandLine -like '*opencode_action_layer.py*' }`.
- Timeout: 300 s. Concurrent requests overwrite each other (single queue).
