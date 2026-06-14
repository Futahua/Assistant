# Windows Window Manipulation Notes

## Finding Windows
- `win32gui.FindWindow(None, 'Exact Window Title')` — exact title match
- `win32gui.EnumWindows(callback, None)` — iterate all top-level windows
- `win32process.GetWindowThreadProcessId(hwnd)` — verify by PID

## Coordinate Translation
```python
# Target client coords → screen coords
screen_x, screen_y = win32gui.ClientToScreen(hwnd, (client_x, client_y))
# Screen coords → target client coords
client_x, client_y = win32gui.ScreenToClient(hwnd, (screen_x, screen_y))
```

## Reparenting (SetParent)
```python
import win32gui
child_hwnd = win32gui.FindWindow(None, 'CSP')
parent_hwnd = target_obsidian_pane_hwnd
win32gui.SetParent(child_hwnd, parent_hwnd)
```
- Returns immediately; OS reseats the window.
- Child retains its original message loop.
- `GetWindowLong` / `SetWindowLong` can change WS_CHILD style flags if the
  window complains about parenting.
- `MoveWindow` or `SetWindowPos` must be called after reparenting to fit.

## Input Events
| API | Character |
|-----|-----------|
| `SendInput` | Kernel-level, most reliable for full keyboard + mouse |
| `PostMessage(WM_*)` | Simpler, but async and sometimes swallowed |
| `SendMessage(WM_*)` | Synchronous, can deadlock if target is hung |

### WM_LBUTTONDOWN pattern
```python
lparam = win32api.MAKELONG(x, y)
win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lparam)
```

### Keyboard pattern
```python
# VK code + scan code
vk = ord('A')
scan = win32api.MapVirtualKey(vk, 0)
win32api.SendInput([
    win32structure.INPUT(type=win32con.INPUT_KEYBOARD, ki=win32structure.KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=0)),
    win32structure.INPUT(type=win32con.INPUT_KEYBOARD, ki=win32structure.KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=win32con.KEYEVENTF_KEYUP)),
])
```

## Capture
- **BitBlt**: oldest, copies visible window content including non-client chrome.
- **Desktop Duplication** (Windows 8+): GPU surface; fastest for full-screen,
  more setup, needs DXGI.
- **Graphics Capture** (Windows 10 1903+): per-window, respects occlusion/
  transparency, modern replacement for BitBlt in many cases.
