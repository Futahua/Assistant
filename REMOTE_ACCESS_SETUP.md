# Remote Access Setup Guide — Research Assistant Web UI

How to reach the Web UI (ports 5000 HTTP / 5001 WebSocket) from your phone when away from home.
Written 2026-06-12 against the current code. Zero-friction rules apply: PIN once per device, ever.

## Readiness status (audited)

| Component | Status |
|---|---|
| WS host | ✅ `app.js` builds the WS URL from `window.location.hostname` — any IP/hostname works |
| WS port | ⚠️ Hardcoded `:5001` (app.js:958) — fine for Tailscale, **breaks Cloudflare** (see Option B patch) |
| CORS | ✅ `_apply_cors` allows same-host origins dynamically + `WEBUI_ALLOWED_ORIGINS` env allowlist |
| Auth | ✅ PIN → year-long persisted cookie; per-IP lockout uses `CF-Connecting-IP` when behind Cloudflare |
| Sessions | ✅ Survive server restarts (`.hermes/webui/auth_tokens.json`) — verified live |

---

## Option A — Tailscale (RECOMMENDED: works today, zero code changes)

Private mesh VPN; your phone and PC get stable `100.x.y.z` addresses on an encrypted WireGuard network. Nothing is exposed to the public internet.

1. **PC** (one time):
   ```powershell
   winget install tailscale.tailscale
   ```
   Launch Tailscale, sign in (Google/GitHub/etc.). Then get your address:
   ```powershell
   tailscale ip -4        # e.g. 100.101.102.103
   tailscale status       # shows your MagicDNS name, e.g. lapslop-pc.tailXXXX.ts.net
   ```
2. **Phone**: install the Tailscale app (iOS/Android), sign in to the **same account**, toggle the VPN on.
3. **Use it**: open `http://100.101.102.103:5000` (or `http://lapslop-pc:5000` with MagicDNS) in the phone browser. Enter the PIN once — never again on that device.
   - The WebSocket connects automatically to `ws://<same-host>:5001` — both ports are reachable over the tailnet, so chat streaming works with no configuration.
4. **Keep-alive**: in the Tailscale admin console (login.tailscale.com → Machines), disable key expiry for the PC so it never drops off the tailnet.

Notes:
- Traffic is end-to-end encrypted by WireGuard even though the URL says `http://` — no TLS setup needed.
- Caveat: PWA "Install to home screen" requires HTTPS, so over Tailscale use it as a browser tab (or keep the PWA installed from home use; it will still load).
- The login lockout keys on the tailnet IP — only your own devices can even reach the port, so it will never fire.

## Option B — Cloudflare Tunnel (public HTTPS hostname; needs one small patch)

Exposes the UI at `https://assistant.<your-domain>` through Cloudflare's edge. Requires a domain on Cloudflare (free plan is fine).

> ⚠️ **Blocking caveat found in the audit:** the frontend hardcodes WS port `:5001`. Cloudflare's edge does not proxy port 5001, so `wss://assistant.example.com:5001` can never connect. Apply the patch in step 5 (or have the execution agent do it) before relying on Option B.

1. **Install + authenticate** (PC):
   ```powershell
   winget install Cloudflare.cloudflared
   cloudflared tunnel login
   cloudflared tunnel create assistant
   ```
2. **Config** — `C:\Users\admin\.cloudflared\config.yml` (two hostnames: one per port):
   ```yaml
   tunnel: <TUNNEL_ID from create>
   credentials-file: C:\Users\admin\.cloudflared\<TUNNEL_ID>.json
   ingress:
     - hostname: assistant.example.com
       service: http://localhost:5000
     - hostname: assistant-ws.example.com
       service: http://localhost:5001
     - service: http_status:404
   ```
3. **DNS** (one time):
   ```powershell
   cloudflared tunnel route dns assistant assistant.example.com
   cloudflared tunnel route dns assistant assistant-ws.example.com
   ```
4. **Run it as a service** so it survives reboots:
   ```powershell
   cloudflared service install
   ```
5. **Patch the WS URL** (one-time code change in `app.js` `connectWebSocket()`):
   ```javascript
   const wsOverride = (settings.wsUrl || localStorage.getItem('webui_ws_url') || '').trim();
   const wsUrl = wsOverride || `${wsProto}//${wsHost}:5001`;
   ```
   Then on each device (or add a settings field for it):
   ```javascript
   localStorage.setItem('webui_ws_url', 'wss://assistant-ws.example.com')
   ```
6. **Server env** — add to `discord-bridge/.env`:
   ```
   WEBUI_ALLOWED_ORIGINS=https://assistant.example.com
   ```
7. Open `https://assistant.example.com`, enter the PIN once. The per-IP lockout reads `CF-Connecting-IP`, so internet brute-forcers lock only themselves out — never you.

## Which one?

| | Tailscale | Cloudflare Tunnel |
|---|---|---|
| Works right now | ✅ yes | ⚠️ after the WS patch |
| Exposure | private mesh only | public hostname (PIN is the only gate) |
| Setup effort | ~10 min | ~30 min + domain |
| HTTPS / PWA install | no (http over tailnet) | yes |
| Speed | direct WireGuard, usually faster | via Cloudflare edge |

**Recommendation:** start with Tailscale today (safer posture for a full-machine file explorer, zero code changes). Add Cloudflare later if you want the public HTTPS/PWA experience — apply the WS patch first.
