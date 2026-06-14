# Electron Input Relay Notes

## Obsidian-Specific Keyboard Quirks
- Obsidian is built on Electron, which captures keyboard events at the
  `webContents` layer before they reach a webview child.
- For Obsidian plugins hosting a webview:
  - `webview.on('did-navigate', ...)` — wait for load before scripting
  - `webview.executeJavaScript('document.body.focus()')` — ensure focus is in webview
  - `this.app.workspace.onLayoutChange` — detect pane resize to clean up/reinit streams

### before-input-event
```typescript
this.webview.webContents.on('before-input-event', (event, input) => {
  // Prevent Obsidian from consuming the keystroke if it matches a shortcut
  if (shouldRelay(input)) event.preventDefault();
});
```

## VS Code Webview Differences
- `vscode.postMessage({ type: 'relay-key', ... })` + nonce for untrusted
- VS Code extensions run in Extension Host; webviews run in separate isolated
  webview iframe. IPC is async serialized JSON only.

## General Electron Rules
1. Default focus: menu bar / command palette will steal keys.
2. Accelerators: `globalShortcut` can intercept even when Electron is hidden;
   avoid unless intentional.
3. Pointer lock: `webContents.debugger` can call `Page.setPointerLock` for FPS
   style input capture if the stream needs absolute coordinates across panes.
