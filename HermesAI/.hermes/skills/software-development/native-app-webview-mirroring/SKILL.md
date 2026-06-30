---
name: native-app-webview-mirroring
description: >
  Mirror a native desktop application inside an Electron/Chromium host (Obsidian,
  VS Code webview, custom shell) without modifying the app. Covers window capture,
  streaming, native reparenting, and input relay for Windows.
tags: [electron, windows, webview, window-management, input-relay, embedding]
related_skills: [closed-source-binary-safety]
---

# Native App Webview Mirroring

## Trigger
- User wants to embed a desktop app inside Obsidian (or other Electron host).
- User wants to display and control a native Windows app inside a webview/iframe.
- User says "mirror", "embed", "stream", "reparent", or similar for a GUI app.

## Core Constraint
**This is read-only wrapping, not modification.** The target app must remain
unpatched. No source recovery, no bypassing license/activation checks, no
binary modification. You are only intercepting display and input at the OS
level after the app is already running.

## Architecture Pattern
```
Target App (native .exe)
    │
    ▼
[ Windows HWND layer ]
    │
    ├── Display: BitBlt / Desktop Duplication / Graphics Capture
    │   ▼
    │   [Bridge: Python or Node]
    │     ├── MJPEG / WebRTC stream over localhost
    │     └── WebSocket for input events
    │         │
    │         ▼
    └── [Electron Host: Obsidian / VS Code / custom]
          └── webview pointing to localhost:<port>
                ├── Renders video/canvas from stream
                └── Captures mouse+keyboard → relays back to bridge
```

## Three Implementation Tiers
Choose based on complexity tolerance vs. fidelity.

### Tier 1: Local Stream (Recommended, Most Stable)
- **Capture**: `mss`, `pywin32`, or `ffmpeg` gdigrab on target window region
- **Encode**: MJPEG or H.264 via `av` (PyAV) or raw frames over WebSocket
- **Obsidian side**: webview loading `http://localhost:PORT`
- **Pros**: Stable resize, good latency on LAN, no focus fighting
- **Cons**: Small encoding overhead, slight quality loss
- **Best for**: First proof of concept, non-precision input

### Tier 2: WebRTC Stream (Lower Latency)
- **Capture + Encode**: GPU-backed Desktop Duplication API via `webrtc-streamer`
  or a custom Node addon using `@aspect-dev/win-d3d` or similar
- **Transport**: WebRTC peer connection to webview
- **Pros**: Lower latency, hardware encoding
- **Cons**: More complex signaling/latching, harder to debug
- **Best for**: Interaction-heavy workflows where input lag matters

### Tier 3: Native Reparenting (Highest Fidelity, Most Fragile)
- **Capture**: None needed; the app renders natively
- **Mechanism**: `SetParent(target_HWND, host_HWND)` via pywin32/node-win32-api
- **Pros**: Perfect 1:1 rendering, no encoding loss
- **Cons**: 
  - Keyboard focus wars between Electron and Win32
  - Resize often breaks layout (Electron clips, native doesn't reflow)
  - Menus/tooltips may render outside the reparented bounds
  - Accessibility tree breaks
  - Windows UI thread affinity issues
- **Best for**: Short-lived proof of concept, not shipping user-facing product

## Input Relay Patterns

### Mouse / Pointer
1. Listen for `mousemove`, `mousedown`, `mouseup`, `wheel` in webview
2. Translate webview-local coords → target HWND client coords using
   `ClientToScreen` + `ScreenToClient`
3. Send via OS-level synthesis:
   - `SendInput` (preferred, kernel-level)
   - `PostMessage(WM_MOUSEMOVE/... )` (simpler but less reliable)
4. For pen pressure: requires Windows Ink interop; not covered here.

### Keyboard
1. Capture `keydown`, `keyup`, `input`, `compositionstart` in webview
2. Suppress Electron handling via `webContents.on('before-input-event', e => e.preventDefault())`
3. Relay via `SendInput(INPUT_KEYBOARD)` to target window
4. Handle IME carefully — raw relay breaks composition in CJK input.

## Obsidian Plugin Skeleton
```typescript
export default class MirrorPlugin extends Plugin {
  async onload() {
    this.registerView('mirror', (leaf) => new MirrorView(leaf));
    this.addRibbonIcon('monitor', 'Mirror', () => {
      this.activateView();
    });
  }

  async activateView() {
    const leaf = this.getLeaf();
    await leaf.setViewState({ type: 'mirror' });
  }
}

class MirrorView extends ItemView {
  getViewType() { return 'mirror'; }
  getDisplayText() { return 'Mirrored App'; }
  async onOpen() {
    this.webview = this.addChild(new obsidian.WebviewView('mirror', 'Mirror', 'http://localhost:8765'));
  }
}
```

## Bridge Process (Python Skeleton)
```python
import asyncio, websockets, win32gui, win32api, win32con, mss, numpy, cv2

async def stream_capture(ws):
    with mss.mss() as sct:
        while True:
            # Capture target window region
            mon = sct.monitors[1]  # primary; refine to target HWND rect
            img = sct.grab(mon)
            frame = cv2.imencode('.jpg', np.array(img))[1].tobytes()
            await ws.send(frame)

async def handle_input(ws):
    async for msg in ws:
        data = json.loads(msg)
        if data['type'] == 'click':
            lparam = win32api.MAKELONG(data['x'], data['y'])
            hwnd = win32gui.FindWindow(None, 'Target Window Title')
            win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, 1, lparam)
            win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lparam)

async def main():
    async with websockets.serve(handle_input, 'localhost', 8765):
        await asyncio.Future()  # run forever
```

## When to Use Each Tier
- Prototyping immediately → Tier 1 (MJPEG via ffmpeg/mss)
- Smooth UX required → Tier 2 (WebRTC)
- Perfect fidelity non-negotiable → Tier 3, but warn heavily about breakage

## References
- `references/windows-window-manipulation.md` — HWND, SetParent, SendInput notes
- `references/electron-input-relay.md` — Obsidian/VSCode webview keyboard quirks