"""CodeSurface — the code engine (Hermes), expressed in the unified contract.

DESIGN NOTE (learned by verification, not assumed):
Hermes's tools assume Hermes's OWN Python environment (its venv has pyyaml etc.;
the bridge venv does not). So we do NOT import Hermes's tool modules in-process —
that would force Hermes's whole dependency tree into the bridge (fragile, double-
maintained). Instead we call Hermes's headless "oneshot" mode as a SUBPROCESS in
its own venv:  ``python -m hermes_cli.main -z "<task>"``  -> runs Hermes as a
full agent (all its file/shell/search tools, its own env) on one task, prints the
result, exits 0. Verified working.

This is the honest "own the interface, rent the engine": the unified loop hands a
code TASK to the Hermes specialist (who edits/searches/runs on its own), and gets
the result back — the same shape the future "team of engineers" uses to delegate.

So CodeSurface exposes ONE high-level tool — ``code_task`` — rather than wrapping
each low-level file/shell verb. The Hermes agent does the low-level steps itself.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from .contract import ActionResult, Observation, Tool

_HERMES_ROOT = (Path(__file__).resolve().parents[2] / "hermes-agent")


def _hermes_python() -> str | None:
    """Locate Hermes's own venv python (it has Hermes's deps)."""
    for v in ("venv", ".venv"):
        cand = _HERMES_ROOT / v / "Scripts" / "python.exe"
        if cand.exists():
            return str(cand)
    return None


class CodeSurface:
    """Delegates a code task to Hermes (headless oneshot) as a SurfaceProvider.

    ``cwd`` is the directory Hermes runs in (so file paths resolve there).
    """

    name = "code"

    def __init__(self, cwd: str | None = None, timeout: int = 300) -> None:
        self._cwd = cwd or str(Path.cwd())
        self._timeout = timeout

    async def observe(self) -> Observation:
        # Lightweight workspace context; Hermes does its own deep inspection.
        entries: list[str] = []
        try:
            for p in sorted(Path(self._cwd).iterdir())[:40]:
                entries.append(("dir  " if p.is_dir() else "file ") + p.name)
        except Exception as e:
            return Observation(
                surface="code",
                summary_text=f"(could not list {self._cwd}: {e})",
                meta={"cwd": self._cwd},
                errors=[str(e)],
            )
        summary = f"Code workspace: {self._cwd}\n\nContents:\n" + "\n".join(entries)
        return Observation(surface="code", summary_text=summary, meta={"cwd": self._cwd})

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="code_task",
                description=(
                    'Delegate a coding/file/shell task to the Hermes code agent, '
                    'which reads/edits files, searches, and runs commands on its '
                    'own and returns the result. Params: {"task": "<plain-English '
                    'description of the code task>"}.'
                ),
                surface="code",
                handler=self._run_code_task,
                # The Hermes agent may run shell/edits, so the delegated task is
                # treated as destructive — gated by the loop's approval step.
                destructive=True,
                # One delegated code_task IS the whole job — finish on success
                # rather than looping for more steps.
                terminal=True,
            )
        ]

    async def _run_code_task(self, ctx, params: dict) -> ActionResult:
        task = (params or {}).get("task", "").strip()
        if not task:
            return ActionResult.error("code_task requires a 'task' description")

        # Anchor the task to the target directory explicitly. Hermes's oneshot
        # mode uses its own process cwd for relative file paths (verified), so we
        # state the absolute working directory in the task itself — making path
        # resolution unambiguous regardless of Hermes's internal cwd handling.
        task = (
            f"Your working directory for this task is: {self._cwd}\n"
            f"Resolve all relative file paths against that directory.\n\n"
            f"Task: {task}"
        )

        py = _hermes_python()
        if not py:
            return ActionResult.error(
                f"Hermes venv python not found under {_HERMES_ROOT}"
            )

        # Run from Hermes's own root so `python -m hermes_cli.main` resolves,
        # but point Hermes's working directory at the target dir via HERMES_CWD
        # so the TASK operates on files there (verified: PYTHONPATH=root +
        # HERMES_CWD=target is the combination that works cross-directory).
        env = os.environ.copy()
        env["PYTHONPATH"] = str(_HERMES_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        env["HERMES_CWD"] = str(self._cwd)
        try:
            proc = await asyncio.create_subprocess_exec(
                py, "-m", "hermes_cli.main", "-z", task,
                cwd=str(_HERMES_ROOT),
                env=env,
                stdin=asyncio.subprocess.DEVNULL,   # headless; never wait on a TTY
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
            return ActionResult.error(f"code_task timed out after {self._timeout}s")
        except Exception as e:
            return ActionResult.error(f"code_task launch failed: {e}")

        out = (stdout or b"").decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            err = (stderr or b"").decode("utf-8", errors="replace").strip()[:300]
            return ActionResult.error(f"Hermes exited {proc.returncode}: {err or out[:300]}")
        return ActionResult.ok(out or "(no output)", data={"raw": out})
