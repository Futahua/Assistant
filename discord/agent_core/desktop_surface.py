"""DesktopSurface — the native Windows desktop, expressed in the unified contract.

This is the *third hand* on the spine: the same router+loop that drives web and
code can now route a plain-English request to the desktop, with no loop changes.

DESIGN NOTE (same constraint as CodeSurface, verified):
The desktop capability lives INSIDE Hermes's own venv — it's Hermes's
``computer_use`` toolset with the Windows backend
(``hermes-agent/tools/computer_use/windows_backend.py``: UIA element tree + mss
capture + SendInput, self-healing typing). That backend needs Hermes's
environment (pywinauto, mss, pywin32), which the bridge venv does not have. So,
exactly like CodeSurface, we do NOT import the desktop backend in-process —
we delegate the whole desktop task to Hermes as a headless oneshot SUBPROCESS in
its own venv. Hermes runs as a full agent and, as PROVEN on 2026-06-15, the model
autonomously picks ``computer_use`` to capture → open the app → click/type →
re-capture to verify.

So DesktopSurface exposes ONE high-level tool — ``desktop_task`` — and Hermes does
the low-level capture/click/type steps itself. "Own the interface, rent the engine."

Safety: ``desktop_task`` is marked ``destructive`` so the loop's approval step
gates it before the agent touches the real screen (the "watch + take-over" posture
the owner chose). It is ``terminal`` because one delegated desktop task IS the
whole job, mirroring code_task.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from .contract import ActionResult, Observation, Tool

# Two Hermes trees exist on this machine:
#   - Assistant/hermes-agent              = source mirror (code, but its venv may
#                                           lack runtime-only deps like pywinauto/mss)
#   - Assistant/HermesAI/.hermes/hermes-agent = the LIVE runtime (dep-complete; this
#                                           is where the proven computer_use Windows
#                                           backend + pywinauto/mss actually live)
# The desktop deps only exist in the runtime tree, so DesktopSurface must use it.
# We pick the first tree whose venv reports the desktop backend AVAILABLE, so this
# stays correct even if the trees are reorganized.
_ASSISTANT = Path(__file__).resolve().parents[2]
_HERMES_CANDIDATES = [
    _ASSISTANT / "HermesAI" / ".hermes" / "hermes-agent",  # runtime (preferred)
    _ASSISTANT / "hermes-agent",                            # source mirror
]


def _tree_python(root: Path) -> str | None:
    for v in ("venv", ".venv"):
        cand = root / v / "Scripts" / "python.exe"
        if cand.exists():
            return str(cand)
    return None


def _resolve_hermes_root() -> Path:
    """Pick the Hermes tree whose venv has the desktop deps. Falls back to the
    first candidate that at least has a venv, else the first candidate."""
    import subprocess
    for root in _HERMES_CANDIDATES:
        py = _tree_python(root)
        if not py:
            continue
        try:
            env = os.environ.copy()
            env["PYTHONPATH"] = str(root) + os.pathsep + env.get("PYTHONPATH", "")
            out = subprocess.run(
                [py, "-c",
                 "from tools.computer_use.windows_backend import windows_backend_available as a;"
                 "print('OK' if a() else 'NO')"],
                cwd=str(root), env=env, capture_output=True, text=True, timeout=30,
            )
            if "OK" in (out.stdout or ""):
                return root
        except Exception:
            continue
    # No tree reports available — return the first with a venv so errors are clear.
    for root in _HERMES_CANDIDATES:
        if _tree_python(root):
            return root
    return _HERMES_CANDIDATES[0]


_HERMES_ROOT = _resolve_hermes_root()


def _hermes_python() -> str | None:
    """Locate the resolved Hermes tree's venv python (it has the desktop deps)."""
    return _tree_python(_HERMES_ROOT)


class DesktopSurface:
    """Delegates a desktop task to Hermes (headless oneshot) as a SurfaceProvider.

    The Hermes agent uses its ``computer_use`` Windows backend to operate native
    apps. Observation is intentionally light — Hermes captures the real screen
    itself once the task runs; the spine only needs to know the surface is there.
    """

    name = "desktop"

    def __init__(self, timeout: int = 300) -> None:
        self._timeout = timeout

    async def observe(self) -> Observation:
        # The desktop's real perception (the live screen + UIA tree) is captured
        # by Hermes's computer_use tool when the task runs. At the spine level we
        # report readiness and which apps are reachable, without driving the
        # screen on every observe (that would steal focus). A lightweight probe:
        # confirm the desktop backend is importable in Hermes's venv.
        ready, detail = await self._probe_backend()
        summary = (
            "Native Windows desktop surface (driven by Hermes computer_use).\n"
            + ("READY — the agent can capture the screen, open apps, click and type."
               if ready else f"NOT READY — {detail}")
        )
        return Observation(
            surface="desktop",
            summary_text=summary,
            meta={"backend": "computer_use/windows", "ready": ready},
            errors=[] if ready else [detail],
        )

    async def _probe_backend(self) -> tuple[bool, str]:
        py = _hermes_python()
        if not py:
            return False, f"Hermes venv python not found under {_HERMES_ROOT}"
        env = os.environ.copy()
        env["PYTHONPATH"] = str(_HERMES_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        code = (
            "from tools.computer_use.windows_backend import windows_backend_available;"
            "print('OK' if windows_backend_available() else 'NO')"
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                py, "-c", code,
                cwd=str(_HERMES_ROOT), env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        except Exception as e:
            return False, f"probe failed: {e}"
        out = (stdout or b"").decode("utf-8", errors="replace").strip()
        if "OK" in out:
            return True, "ready"
        err = (stderr or b"").decode("utf-8", errors="replace").strip()[:200]
        return False, f"computer_use backend unavailable ({out or err or 'no deps'})"

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="desktop_task",
                description=(
                    'Delegate a native-desktop task to the Hermes agent, which '
                    'sees the screen and operates Windows apps (open programs, '
                    'click, type, read UI) via computer_use, then returns the '
                    'result. Use for anything OUTSIDE the browser/files — native '
                    'apps, system UI, cross-app workflows. '
                    'Params: {"task": "<plain-English description of the desktop '
                    'task, e.g. \'open Notepad and write a haiku\'>"}.'
                ),
                surface="desktop",
                handler=self._run_desktop_task,
                # Operates the real screen/keyboard — gate via the loop's approval
                # step ("watch + take-over") before touching the owner's desktop.
                destructive=True,
                # One delegated desktop task IS the whole job — finish on success.
                terminal=True,
            )
        ]

    async def _run_desktop_task(self, ctx, params: dict) -> ActionResult:
        task = (params or {}).get("task", "").strip()
        if not task:
            return ActionResult.error("desktop_task requires a 'task' description")

        py = _hermes_python()
        if not py:
            return ActionResult.error(
                f"Hermes venv python not found under {_HERMES_ROOT}"
            )

        # Frame the task so Hermes uses computer_use and verifies its own work —
        # the proven flow (capture → act → re-capture to confirm).
        framed = (
            "Use the computer_use tool to do this on the native Windows desktop. "
            "Capture the screen to see it, perform the action, then capture again "
            "to verify the result before finishing.\n\n"
            f"Task: {task}"
        )

        env = os.environ.copy()
        env["PYTHONPATH"] = str(_HERMES_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        # Make sure Hermes selects the desktop toolset for this delegated task.
        env.setdefault("HERMES_ENABLED_TOOLSETS", "computer_use")
        try:
            proc = await asyncio.create_subprocess_exec(
                py, "-m", "hermes_cli.main", "-z", framed,
                cwd=str(_HERMES_ROOT),
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=self._timeout
            )
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            return ActionResult.error(f"desktop_task timed out after {self._timeout}s")
        except Exception as e:
            return ActionResult.error(f"desktop_task launch failed: {e}")

        out = (stdout or b"").decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            err = (stderr or b"").decode("utf-8", errors="replace").strip()[:300]
            return ActionResult.error(f"Hermes exited {proc.returncode}: {err or out[:300]}")
        return ActionResult.ok(out or "(no output)", data={"raw": out})
