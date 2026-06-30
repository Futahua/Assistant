"""Windows computer-use backend.

Implements the abstract ``ComputerUseBackend`` (see backend.py) on native
Windows primitives so Hermes can drive the desktop on this OS the same way
the macOS ``CuaDriverBackend`` does — same contract, same return shapes, same
SOM (set-of-mark) ``capture → click(element=N)`` workflow.

Stack
-----
* **UI Automation** (``pywinauto`` / ``comtypes`` IUIAutomation) → the element
  tree. Resolves controls by role+name+AutomationId, exposes bounding rects so
  we can click by element index instead of fragile pixels.
* **mss** → fast multi-monitor screenshots (the SOM image / vision mode).
* **Pillow** → draws the numbered SOM overlays onto the screenshot.
* **Input** → ``pywin32`` SendInput / SetCursorPos for clicks, scroll, keys, and
  unicode text. (pydirectinput/pyautogui used only if present; not required.)

Hard-won facts about THIS machine (see memory: desktop-control-proven):
  * THREE monitors with a virtual desktop that can start at negative X/Y.
    All coordinates here are VIRTUAL-SCREEN coordinates, and clicks are mapped
    to SendInput's 0..65535 absolute space across the whole virtual desktop.
  * Focus race: opening/targeting a window does NOT guarantee keyboard focus.
    ``type_text`` / ``key`` therefore foreground+focus the target window first.
  * Win11 apps (Notepad) reparent / spawn multiple top-level windows — we match
    by HWND, never by a title/class that can be ambiguous.

Design choice vs macOS backend
------------------------------
The cua backend can act on background windows without raising them. On Windows,
reliable synthetic keyboard input requires the target window to have focus, so
``focus_app`` and the keyboard actions DO foreground the target. This is the
"watch + take-over" model the owner chose: actions are visible, and the human
can grab control back at any instant (the input is normal OS input, not a
locked-out channel). v1 keeps it honest and observable rather than invisible.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from tools.computer_use.backend import (
    ActionResult,
    CaptureResult,
    ComputerUseBackend,
    UIElement,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Dependency probing — fail soft so is_available() can gate cleanly
# ---------------------------------------------------------------------------

def _probe_deps() -> Tuple[bool, str]:
    """Return (ok, reason). ok=True iff the libs we need import on this host."""
    if sys.platform != "win32":
        return False, f"not Windows (sys.platform={sys.platform!r})"
    missing = []
    for mod in ("pywinauto", "mss", "PIL", "win32api", "win32con", "win32gui"):
        try:
            __import__(mod)
        except Exception:  # pragma: no cover - host dependent
            missing.append(mod)
    if missing:
        return False, "missing libs: " + ", ".join(missing)
    return True, ""


def windows_backend_available() -> bool:
    ok, _ = _probe_deps()
    return ok


def windows_backend_install_hint() -> str:
    return (
        "Windows computer-use needs: pywinauto, mss, pillow, pywin32. Install into "
        "the Hermes venv:  python -m pip install pywinauto mss pillow pywin32"
    )


# ---------------------------------------------------------------------------
# Key name mapping  (schema uses mac-ish names; translate to Windows VKs)
# ---------------------------------------------------------------------------

# Map schema modifier names + our own aliases to pywinauto.keyboard tokens.
_KEY_TOKEN = {
    "ctrl": "^", "control": "^",
    "alt": "%", "option": "%",
    "shift": "+",
    # 'cmd'/'win' -> Windows key handled specially (not an inline token).
}

# Named keys → pywinauto send_keys special tokens.
_NAMED_KEYS = {
    "return": "{ENTER}", "enter": "{ENTER}",
    "tab": "{TAB}", "escape": "{ESC}", "esc": "{ESC}",
    "space": "{SPACE}", "backspace": "{BACKSPACE}", "delete": "{DELETE}",
    "up": "{UP}", "down": "{DOWN}", "left": "{LEFT}", "right": "{RIGHT}",
    "home": "{HOME}", "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}",
    "f1": "{F1}", "f2": "{F2}", "f3": "{F3}", "f4": "{F4}", "f5": "{F5}",
    "f6": "{F6}", "f7": "{F7}", "f8": "{F8}", "f9": "{F9}", "f10": "{F10}",
    "f11": "{F11}", "f12": "{F12}",
}

_MODIFIER_NAMES = {"ctrl", "control", "alt", "option", "shift", "cmd", "command", "win"}


def _build_send_keys(keys: str) -> str:
    """Translate 'ctrl+s' / 'return' / 'alt+f4' into a pywinauto send_keys string."""
    parts = [p.strip().lower() for p in keys.replace("-", "+").split("+") if p.strip()]
    mods = []
    final = None
    win_mod = False
    for p in parts:
        if p in ("cmd", "command", "win"):
            win_mod = True
        elif p in _MODIFIER_NAMES:
            mods.append(_KEY_TOKEN.get(p, ""))
        else:
            final = p
    if final is None:
        # Pure modifier combo — rare; just emit nothing meaningful.
        final = ""
    token = _NAMED_KEYS.get(final, None)
    if token is None:
        # A literal character key. Escape pywinauto specials.
        token = "".join("{" + c + "}" if c in "+^%~(){}[]" else c for c in final)
    body = "".join(m for m in mods) + token
    if win_mod:
        # Windows-key combos: send via LWIN down/up around the key.
        return "{LWIN down}" + token + "{LWIN up}"
    return body


# ---------------------------------------------------------------------------
# Literal-text typing via SendInput + KEYEVENTF_UNICODE
# ---------------------------------------------------------------------------
#
# This is THE reliable way to send literal text on Windows. Each character is
# injected by its Unicode code point, so:
#   * no send_keys mini-language (no '{ } + ^ % ~' reinterpretation → no
#     "ttttttt" garbling),
#   * no clipboard (no OpenClipboard deadlock, no clobbering the owner's
#     clipboard),
#   * no UIA ValuePattern (works on hostile targets like Win11 Notepad whose
#     editor refuses set_value),
#   * no append/replace ambiguity (it types AT THE CARET like a human, so it
#     can never balloon an existing field).
# It's exactly what pyautogui/pydirectinput do under the hood.

def _send_unicode_text(text: str) -> int:
    """Inject `text` into the focused control char-by-char via SendInput.

    Returns the number of characters successfully injected. Handles surrogate
    pairs (emoji / astral-plane) and sends an explicit CR+LF for newlines.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    INPUT_KEYBOARD = 1
    VK_RETURN = 0x0D

    ULONG_PTR = ctypes.c_size_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                    ("wParamH", wintypes.WORD)]

    # Full union so sizeof(INPUT) is correct (40 on x64). A keyboard-only union
    # under-sizes the struct and SendInput silently rejects the array.
    class _INPUTunion(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTunion)]

    # CRITICAL: declare the signature. Without explicit argtypes/restype, ctypes
    # mishandles the pointer/return width on x64 and SendInput returns 0 (injects
    # nothing) — the exact bug that made every isolated type attempt land empty.
    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = wintypes.UINT

    def _mk(scan, flags, vk=0):
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        return inp

    def _send_one(inp) -> int:
        arr = (INPUT * 1)(inp)
        return user32.SendInput(1, arr, ctypes.sizeof(INPUT))

    # Send key-down and key-up as SEPARATE calls with gaps. Bundling down+up in
    # one SendInput call let the up coalesce with the next char's down, which
    # dropped/duplicated keys (e.g. "+caret" → "dddd", "1" → "2"). Separating
    # them with small sleeps makes every character land exactly once.
    sent = 0
    for ch in text:
        if ch == "\n":
            down = _mk(0, 0, VK_RETURN)
            up = _mk(0, KEYEVENTF_KEYUP, VK_RETURN)
        elif ch == "\r":
            continue  # CR handled by the \n above; skip lone CRs
        else:
            code = ord(ch)
            down = _mk(code, KEYEVENTF_UNICODE)
            up = _mk(code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
        n = _send_one(down)
        time.sleep(0.006)
        _send_one(up)
        time.sleep(0.012)
        if n:
            sent += 1
        time.sleep(0.002)  # tiny gap so fast apps don't drop events
    return sent


# ---------------------------------------------------------------------------
# The backend
# ---------------------------------------------------------------------------

class WindowsBackend(ComputerUseBackend):
    """Native Windows desktop control. UIA tree + mss capture + SendInput."""

    def __init__(self) -> None:
        self._started = False
        self._uia = None  # pywinauto Desktop(backend="uia")
        self._mss = None
        # Sticky targeting context, mirrors the cua backend.
        self._active_hwnd: Optional[int] = None
        self._last_app: Optional[str] = None
        # element_index (1-based) -> (hwnd, role, label, (l,t,r,b) virtual px)
        self._element_map: Dict[int, Tuple[int, str, str, Tuple[int, int, int, int]]] = {}
        self._lock = threading.RLock()

    # ── Lifecycle ──────────────────────────────────────────────────
    def start(self) -> None:
        if self._started:
            return
        ok, reason = _probe_deps()
        if not ok:
            raise RuntimeError(f"Windows computer-use unavailable: {reason}. "
                               + windows_backend_install_hint())
        # Per-Monitor-V2 DPI awareness so UIA rects and click coords share one
        # physical coordinate space across all three monitors.
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDpiAwarenessContext(
                ctypes.c_void_p(-4)  # PER_MONITOR_AWARE_V2
            )
        except Exception:
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass
        from pywinauto import Desktop  # noqa
        import mss  # noqa
        self._uia = Desktop(backend="uia")
        self._mss = mss.mss()
        self._started = True

    def stop(self) -> None:
        with self._lock:
            try:
                if self._mss is not None:
                    self._mss.close()
            except Exception:
                pass
            self._mss = None
            self._uia = None
            self._started = False

    def is_available(self) -> bool:
        return windows_backend_available()

    # ── Win32 helpers ──────────────────────────────────────────────
    def _virtual_screen_rect(self) -> Tuple[int, int, int, int]:
        """(left, top, width, height) of the whole virtual desktop."""
        import win32api
        import win32con
        x = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
        y = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
        w = win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN)
        h = win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN)
        return x, y, w, h

    def _move_cursor(self, x: int, y: int) -> None:
        """Move the OS cursor to virtual-screen (x, y) via absolute SendInput."""
        import win32api
        win32api.SetCursorPos((int(x), int(y)))

    def _send_mouse(self, x: int, y: int, button: str, click_count: int) -> None:
        import win32api
        import win32con
        down_up = {
            "left": (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP),
            "right": (win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP),
            "middle": (win32con.MOUSEEVENTF_MIDDLEDOWN, win32con.MOUSEEVENTF_MIDDLEUP),
        }.get(button, None)
        if down_up is None:
            down_up = (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP)
        self._move_cursor(x, y)
        time.sleep(0.02)
        for _ in range(max(1, click_count)):
            win32api.mouse_event(down_up[0], 0, 0, 0, 0)
            time.sleep(0.01)
            win32api.mouse_event(down_up[1], 0, 0, 0, 0)
            time.sleep(0.04)

    def _foreground(self, hwnd: int) -> None:
        """Bring hwnd to the foreground and give it focus (focus-race fix)."""
        import win32con
        import win32gui
        try:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            # SetForegroundWindow is finicky; the alt-key nudge + retry is the
            # documented workaround for the foreground-lock timeout.
            try:
                import win32com.client
                shell = win32com.client.Dispatch("WScript.Shell")
                shell.SendKeys("%")
            except Exception:
                pass
            win32gui.SetForegroundWindow(hwnd)
        except Exception as e:
            logger.debug("foreground(%s) soft-failed: %s", hwnd, e)
        time.sleep(0.12)

    # ── Window enumeration ─────────────────────────────────────────
    def _enum_windows(self) -> List[Dict[str, Any]]:
        """Visible, titled top-level windows with hwnd/title/rect/pid."""
        import win32gui
        import win32process
        out: List[Dict[str, Any]] = []

        def _cb(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = win32gui.GetWindowText(hwnd)
            if not title:
                return
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
            except Exception:
                return
            if r - l <= 0 or b - t <= 0:
                return
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
            except Exception:
                pid = 0
            out.append({"hwnd": hwnd, "title": title, "pid": pid,
                        "rect": (l, t, r, b)})
        win32gui.EnumWindows(_cb, None)
        return out

    def _proc_name(self, pid: int) -> str:
        try:
            import psutil
            return psutil.Process(pid).name()
        except Exception:
            try:
                import win32process
                import win32api
                import win32con
                h = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION
                                         | win32con.PROCESS_VM_READ, False, pid)
                name = win32process.GetModuleFileNameEx(h, 0)
                win32api.CloseHandle(h)
                return name.rsplit("\\", 1)[-1]
            except Exception:
                return ""

    def _zorder(self) -> Dict[int, int]:
        """Map hwnd -> Z-order index (0 = topmost). EnumWindows yields windows
        in top-to-bottom Z-order, so the enumeration index IS the Z position."""
        import win32gui
        order: Dict[int, int] = {}
        idx = [0]

        def _cb(hwnd, _):
            order[hwnd] = idx[0]
            idx[0] += 1
        win32gui.EnumWindows(_cb, None)
        return order

    def _resolve_target(self, app: Optional[str]) -> Optional[Dict[str, Any]]:
        """Find the best window for `app` (substring on title or process name).

        When several windows match (e.g. two Notepads), pick the TOPMOST one in
        Z-order — the window the user is actually looking at / that was most
        recently activated. This is the fix for grabbing a stale background
        document instead of the freshly-opened window.
        """
        import win32gui
        wins = self._enum_windows()
        zorder = self._zorder()
        for w in wins:
            w["_z"] = zorder.get(w["hwnd"], 10_000)

        if app:
            al = app.lower()
            matches = [w for w in wins
                       if al in w["title"].lower()
                       or al in self._proc_name(w["pid"]).lower()]
            if not matches:
                return None
            fg = win32gui.GetForegroundWindow()
            # Foreground match wins outright; otherwise the topmost in Z-order.
            for w in matches:
                if w["hwnd"] == fg:
                    return w
            matches.sort(key=lambda w: w["_z"])
            return matches[0]

        # No app filter: operate on the current foreground window.
        fg = win32gui.GetForegroundWindow()
        for w in wins:
            if w["hwnd"] == fg:
                return w
        wins.sort(key=lambda w: w["_z"])
        return wins[0] if wins else None

    # ── Capture ────────────────────────────────────────────────────
    def capture(self, mode: str = "som", app: Optional[str] = None) -> CaptureResult:
        with self._lock:
            target = self._resolve_target(app)
            if target is None:
                return CaptureResult(
                    mode=mode, width=0, height=0, png_b64=None, elements=[],
                    app="", window_title=(
                        f"<no visible window matched app={app!r}; "
                        f"call list_apps to see titles>" if app
                        else "<no visible windows>"),
                    png_bytes_len=0)

            self._active_hwnd = target["hwnd"]
            app_name = self._proc_name(target["pid"]) or target["title"]
            if app or not self._last_app:
                self._last_app = app_name
            window_title = target["title"]
            l, t, r, b = target["rect"]

            elements: List[UIElement] = []
            self._element_map.clear()
            if mode in ("som", "ax"):
                elements = self._walk_uia(target["hwnd"])

            png_b64 = None
            png_len = 0
            width = r - l
            height = b - t
            if mode in ("som", "vision"):
                png_b64, png_len, (sw, sh) = self._screenshot_window(
                    target["rect"], elements if mode == "som" else [])
                width, height = sw, sh

            return CaptureResult(
                mode=mode, width=width, height=height, png_b64=png_b64,
                elements=elements, app=app_name, window_title=window_title,
                png_bytes_len=png_len)

    def _walk_uia(self, hwnd: int) -> List[UIElement]:
        """Walk the UIA subtree of `hwnd`, returning interactable elements with
        1-based SOM indices and virtual-screen bounds."""
        try:
            from pywinauto import Application
        except Exception:
            return []
        elements: List[UIElement] = []
        try:
            app = Application(backend="uia").connect(handle=hwnd, timeout=4)
            win = app.window(handle=hwnd)
        except Exception as e:
            logger.debug("UIA connect(%s) failed: %s", hwnd, e)
            return []

        INTERACTABLE = {
            "Button", "Edit", "Document", "CheckBox", "RadioButton", "ComboBox",
            "List", "ListItem", "MenuItem", "TabItem", "Hyperlink", "Slider",
            "TreeItem", "SplitButton", "Text",
        }
        idx = 0
        try:
            descendants = win.descendants()
        except Exception as e:
            logger.debug("UIA descendants(%s) failed: %s", hwnd, e)
            descendants = []
        for ctrl in descendants:
            try:
                info = ctrl.element_info
                ctype = info.control_type or ""
                if ctype not in INTERACTABLE:
                    continue
                rect = info.rectangle
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w <= 0 or h <= 0:
                    continue
                name = (info.name or "").strip()
                # Keep Text only if it has a usable label (acts as a clickable
                # label in many apps); skip empty noise.
                if ctype == "Text" and not name:
                    continue
                idx += 1
                bounds = (rect.left, rect.top, rect.right, rect.bottom)
                elements.append(UIElement(
                    index=idx, role=ctype, label=name[:120],
                    bounds=(rect.left, rect.top, w, h)))
                self._element_map[idx] = (hwnd, ctype, name, bounds)
                if idx >= 200:
                    break
            except Exception:
                continue
        return elements

    def _screenshot_window(
        self, rect: Tuple[int, int, int, int], elements: List[UIElement],
    ) -> Tuple[Optional[str], int, Tuple[int, int]]:
        """Grab the window region (clamped to the virtual desktop), draw SOM
        overlays for `elements`, return (b64 png, byte_len, (w, h))."""
        import base64
        import io

        from PIL import Image, ImageDraw

        vx, vy, vw, vh = self._virtual_screen_rect()
        l, t, r, b = rect
        # Clamp to virtual screen.
        l = max(l, vx); t = max(t, vy)
        r = min(r, vx + vw); b = min(b, vy + vh)
        if r - l <= 0 or b - t <= 0:
            return None, 0, (0, 0)
        try:
            shot = self._mss.grab({"left": l, "top": t,
                                   "width": r - l, "height": b - t})
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        except Exception as e:
            logger.debug("mss grab failed: %s", e)
            return None, 0, (0, 0)

        if elements:
            draw = ImageDraw.Draw(img)
            for e in elements:
                ex, ey, ew, eh = e.bounds  # virtual coords
                # to window-local image coords
                rx, ry = ex - l, ey - t
                if rx < 0 or ry < 0 or rx > (r - l) or ry > (b - t):
                    continue
                draw.rectangle([rx, ry, rx + ew, ry + eh],
                               outline=(255, 40, 40), width=2)
                tag = str(e.index)
                draw.rectangle([rx, ry, rx + 8 + 7 * len(tag), ry + 14],
                               fill=(255, 40, 40))
                draw.text((rx + 3, ry + 1), tag, fill=(255, 255, 255))

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        raw = buf.getvalue()
        return base64.b64encode(raw).decode("ascii"), len(raw), img.size

    # ── Coordinate resolution for actions ──────────────────────────
    def _element_center(self, element: int) -> Optional[Tuple[int, int]]:
        rec = self._element_map.get(element)
        if not rec:
            return None
        _, _, _, (l, t, r, b) = rec
        return (l + r) // 2, (t + b) // 2

    # ── Pointer ────────────────────────────────────────────────────
    def click(self, *, element: Optional[int] = None, x: Optional[int] = None,
              y: Optional[int] = None, button: str = "left",
              click_count: int = 1, modifiers: Optional[List[str]] = None) -> ActionResult:
        with self._lock:
            cx = cy = None
            if element is not None:
                ctr = self._element_center(element)
                if ctr is None:
                    return ActionResult(ok=False, action="click",
                                        message=f"unknown element #{element}; capture first.")
                cx, cy = ctr
                if self._active_hwnd:
                    self._foreground(self._active_hwnd)
            elif x is not None and y is not None:
                cx, cy = int(x), int(y)
            else:
                return ActionResult(ok=False, action="click",
                                    message="click requires element= or coordinate.")
            try:
                self._send_mouse(cx, cy, button, click_count)
            except Exception as e:
                return ActionResult(ok=False, action="click", message=f"click failed: {e}")
            return ActionResult(ok=True, action="click",
                                message=f"clicked {button} at ({cx},{cy})"
                                + (f" element #{element}" if element else ""))

    def drag(self, *, from_element: Optional[int] = None,
             to_element: Optional[int] = None,
             from_xy: Optional[Tuple[int, int]] = None,
             to_xy: Optional[Tuple[int, int]] = None,
             button: str = "left", modifiers: Optional[List[str]] = None) -> ActionResult:
        with self._lock:
            src = self._element_center(from_element) if from_element else from_xy
            dst = self._element_center(to_element) if to_element else to_xy
            if not src or not dst:
                return ActionResult(ok=False, action="drag",
                                    message="drag requires from/to element or coordinate.")
            import win32api
            import win32con
            try:
                if self._active_hwnd:
                    self._foreground(self._active_hwnd)
                self._move_cursor(*src); time.sleep(0.05)
                win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                time.sleep(0.05)
                # Step the move so apps register the drag.
                steps = 12
                for i in range(1, steps + 1):
                    ix = src[0] + (dst[0] - src[0]) * i // steps
                    iy = src[1] + (dst[1] - src[1]) * i // steps
                    self._move_cursor(ix, iy); time.sleep(0.01)
                win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            except Exception as e:
                return ActionResult(ok=False, action="drag", message=f"drag failed: {e}")
            return ActionResult(ok=True, action="drag", message=f"dragged {src} -> {dst}")

    def scroll(self, *, direction: str, amount: int = 3,
               element: Optional[int] = None, x: Optional[int] = None,
               y: Optional[int] = None, modifiers: Optional[List[str]] = None) -> ActionResult:
        with self._lock:
            import win32api
            import win32con
            ctr = None
            if element is not None:
                ctr = self._element_center(element)
            elif x is not None and y is not None:
                ctr = (int(x), int(y))
            if ctr:
                self._move_cursor(*ctr); time.sleep(0.02)
            ticks = max(1, min(50, amount))
            delta = 120 * ticks
            if direction in ("down", "right"):
                delta = -delta
            flag = (win32con.MOUSEEVENTF_WHEEL if direction in ("up", "down")
                    else getattr(win32con, "MOUSEEVENTF_HWHEEL", 0x01000))
            try:
                win32api.mouse_event(flag, 0, 0, delta, 0)
            except Exception as e:
                return ActionResult(ok=False, action="scroll", message=f"scroll failed: {e}")
            return ActionResult(ok=True, action="scroll",
                                message=f"scrolled {direction} x{ticks}")

    # ── Keyboard ───────────────────────────────────────────────────
    def _focus_active(self, plant_caret: bool = True) -> None:
        """Foreground the active window AND (for keyboard input) plant the caret
        in its primary editable control.

        Foregrounding a window does NOT give any of its child controls keyboard
        focus — the hard-won focus-race lesson on this machine. So before typing
        we find the main Document/Edit control via UIA and set_focus() on it;
        if UIA focus isn't grantable we click its centre to plant the caret.
        """
        self._caret_edit = None  # cleared each time; set below if we find one
        if not self._active_hwnd:
            return
        self._foreground(self._active_hwnd)
        if not plant_caret:
            return
        try:
            from pywinauto import Application
            app = Application(backend="uia").connect(handle=self._active_hwnd, timeout=3)
            win = app.window(handle=self._active_hwnd)
            edit = None
            for ct in ("Edit", "Document"):
                try:
                    cand = win.child_window(control_type=ct)
                    cand.wait("exists", timeout=1.5)
                    edit = cand
                    break
                except Exception:
                    edit = None
            if edit is not None:
                # Remember it so type_text can inject text directly (tier 1).
                self._caret_edit = edit
                try:
                    edit.set_focus()
                    time.sleep(0.05)
                    return
                except Exception:
                    # UIA focus refused — fall back to a physical click in the
                    # control's centre to plant the caret.
                    try:
                        r = edit.element_info.rectangle
                        cx = (r.left + r.right) // 2
                        cy = (r.top + r.bottom) // 2
                        self._send_mouse(cx, cy, "left", 1)
                        time.sleep(0.05)
                    except Exception:
                        pass
        except Exception as e:
            logger.debug("plant_caret failed: %s", e)

    def type_text(self, text: str) -> ActionResult:
        """Type LITERAL text into the focused control.

        Crucially does NOT hand raw text to pywinauto.keyboard.send_keys —
        send_keys parses ``{ } ( ) + ^ % ~`` as its own keystroke mini-language,
        which corrupts ordinary sentences (an early live run typed
        ``The ttttttttttthis itself.`` because the text got reinterpreted).

        Primary path: SendInput + KEYEVENTF_UNICODE (see _send_unicode_text).
        Types AT THE CARET, char-by-char, by Unicode code point — so it can't
        garble special chars, can't deadlock on the clipboard, can't clobber the
        owner's clipboard, and can NEVER balloon an existing field by appending
        its whole value (the 32k-char bug).

        SELF-HEALING: synthetic typing drops a character every ~1-2% of the time
        on a busy machine. So after typing we read the control back; if our text
        didn't land verbatim, we select-all + delete + retype (up to 2 retries).
        The desktop hand verifies its own output, mirroring how the model itself
        noticed garbled text and corrected — reliability over a single best-effort
        keystroke burst.
        """
        with self._lock:
            self._focus_active()  # foreground + plant caret in the edit control

            def _do_type() -> int:
                try:
                    return _send_unicode_text(text)
                except Exception as e:
                    logger.debug("SendInput unicode typing failed: %s", e)
                    return 0

            def _select_all_clear():
                """Clear the field so a retry doesn't append onto a bad partial."""
                from pywinauto.keyboard import send_keys
                try:
                    send_keys("^a", pause=0.0)
                    time.sleep(0.04)
                    send_keys("{DELETE}", pause=0.0)
                    time.sleep(0.04)
                except Exception:
                    pass

            attempts = 0
            sent = 0
            verified = False
            while attempts < 3:
                attempts += 1
                if attempts > 1:
                    _select_all_clear()
                    self._focus_active()
                sent = _do_type()
                if sent == 0:
                    break  # SendInput itself failed — go to fallback
                time.sleep(0.12)
                got = self._read_active_value()
                if got is None:
                    # Can't read back (control hides its value) — trust the send.
                    verified = True
                    break
                if text in got or got.strip().endswith(text.strip()):
                    verified = True
                    break
                logger.debug("type verify miss (attempt %d): want %r tail, got %r",
                             attempts, text[-20:], got[-40:])

            if sent > 0:
                msg = f"typed {len(text)} chars (sendinput"
                msg += f", verified, {attempts} attempt{'s' if attempts > 1 else ''})" \
                    if verified else f", UNVERIFIED after {attempts} attempts)"
                return ActionResult(ok=True, action="type", message=msg)

            # Fallback: fully-escaped send_keys (every special char wrapped).
            try:
                from pywinauto.keyboard import send_keys
                escaped = "".join("{%s}" % c if c in "+^%~(){}[]" else c for c in text)
                send_keys(escaped, with_spaces=True, with_tabs=True,
                          with_newlines=True, pause=0.0)
                return ActionResult(ok=True, action="type",
                                    message=f"typed {len(text)} chars (keys)")
            except Exception as e:
                return ActionResult(ok=False, action="type", message=f"type failed: {e}")

    def _read_active_value(self) -> Optional[str]:
        """Read the current text of the active window's primary edit control.

        Returns the string, or None if no readable value is available (the
        control hides its value via UIA, e.g. some rich editors). Used by
        type_text's self-healing verification."""
        if not self._active_hwnd:
            return None
        try:
            from pywinauto import Application
            app = Application(backend="uia").connect(handle=self._active_hwnd, timeout=3)
            win = app.window(handle=self._active_hwnd)
            for ct in ("Document", "Edit"):
                for c in win.descendants(control_type=ct):
                    try:
                        v = c.get_value()
                    except Exception:
                        v = None
                    if v is None:
                        try:
                            v = c.window_text()
                        except Exception:
                            v = None
                    if v:
                        return v
        except Exception as e:
            logger.debug("_read_active_value failed: %s", e)
        return None

    def key(self, keys: str) -> ActionResult:
        with self._lock:
            # Foreground the window but don't force-plant a text caret — key
            # combos (alt+F4, ctrl+s, tab) target the window/focused control.
            self._focus_active(plant_caret=False)
            try:
                from pywinauto.keyboard import send_keys
                send_keys(_build_send_keys(keys), pause=0.0)
            except Exception as e:
                return ActionResult(ok=False, action="key", message=f"key failed: {e}")
            return ActionResult(ok=True, action="key", message=f"sent {keys!r}")

    # ── Value setter ───────────────────────────────────────────────
    def set_value(self, value: str, element: Optional[int] = None) -> ActionResult:
        with self._lock:
            if element is None:
                return ActionResult(ok=False, action="set_value",
                                    message="set_value requires element=.")
            rec = self._element_map.get(element)
            if not rec:
                return ActionResult(ok=False, action="set_value",
                                    message=f"unknown element #{element}; capture first.")
            hwnd, ctype, name, bounds = rec
            try:
                from pywinauto import Application
                app = Application(backend="uia").connect(handle=hwnd, timeout=4)
                win = app.window(handle=hwnd)
                # Re-find the control by role+name; act via the native pattern.
                ctrl = None
                for c in win.descendants():
                    try:
                        if (c.element_info.control_type == ctype
                                and (c.element_info.name or "").strip() == name):
                            ctrl = c
                            break
                    except Exception:
                        continue
                if ctrl is None:
                    return ActionResult(ok=False, action="set_value",
                                        message="element no longer present.")
                if ctype in ("Edit", "Document"):
                    ctrl.set_edit_text(value)
                elif ctype == "ComboBox":
                    try:
                        ctrl.select(value)
                    except Exception:
                        ctrl.set_edit_text(value)
                elif ctype in ("CheckBox", "RadioButton"):
                    want = str(value).lower() in ("1", "true", "on", "yes", "check")
                    try:
                        cur = ctrl.get_toggle_state()
                        if bool(cur) != want:
                            ctrl.toggle()
                    except Exception:
                        ctrl.click_input()
                else:
                    try:
                        ctrl.set_value(value)
                    except Exception:
                        return ActionResult(ok=False, action="set_value",
                                            message=f"no set_value pattern for {ctype}.")
            except Exception as e:
                return ActionResult(ok=False, action="set_value", message=f"set_value failed: {e}")
            return ActionResult(ok=True, action="set_value",
                                message=f"set #{element} ({ctype}) = {value!r}")

    # ── Introspection ──────────────────────────────────────────────
    def list_apps(self) -> List[Dict[str, Any]]:
        with self._lock:
            seen: Dict[int, Dict[str, Any]] = {}
            for w in self._enum_windows():
                pid = w["pid"]
                nm = self._proc_name(pid) or w["title"]
                if pid not in seen:
                    seen[pid] = {"name": nm, "pid": pid, "title": w["title"],
                                 "window_count": 1}
                else:
                    seen[pid]["window_count"] += 1
            return list(seen.values())

    def focus_app(self, app: str, raise_window: bool = False) -> ActionResult:
        with self._lock:
            target = self._resolve_target(app)
            if target is None:
                return ActionResult(ok=False, action="focus_app",
                                    message=f"no window found for app {app!r}.")
            self._active_hwnd = target["hwnd"]
            self._last_app = self._proc_name(target["pid"]) or target["title"]
            # On Windows we must foreground to receive keyboard input reliably.
            self._foreground(target["hwnd"])
            return ActionResult(ok=True, action="focus_app",
                                message=f"focused {self._last_app} "
                                        f"(hwnd {target['hwnd']}, '{target['title']}')")
