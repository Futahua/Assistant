"""
bash_resolver.py
Centralized bash discovery for Windows (Git Bash / WSL) and POSIX systems.
Import ``_find_bash`` and ``windows_to_bash``; everything else is internal.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
from enum import Enum
from pathlib import Path


class BashFlavour(Enum):
    GIT_BASH = "git"   # MSYS2 / Git for Windows  ->  /d/some/path
    WSL      = "wsl"   # Windows Subsystem for Linux  ->  /mnt/d/some/path
    POSIX    = "posix" # Native Linux / macOS


# --------------------------------------------------------------------------- #
#  Internal helpers                                                            #
# --------------------------------------------------------------------------- #

def _wsl_bash_path() -> Path:
    """Canonical location of the WSL bash executable on Windows."""
    system_root = (
        os.environ.get("SystemRoot")
        or os.environ.get("SYSTEMROOT")
        or "C:\\Windows"
    )
    return Path(system_root) / "System32" / "bash.exe"


def _same_file(a: Path, b: Path) -> bool:
    """Case-insensitive samefile check on Windows; os.path.samefile elsewhere."""
    try:
        return a.resolve().samefile(b)
    except (OSError, ValueError, NotImplementedError):
        return str(a).lower() == str(b).lower()


def _is_wsl_bash(p: Path) -> bool:
    return _same_file(p, _wsl_bash_path())


# --------------------------------------------------------------------------- #
#  Cached resolution                                                           #
# --------------------------------------------------------------------------- #

_lock = threading.Lock()
_resolved_bash_path: str | None = None
_resolved_bash_flavour: BashFlavour | None = None


def _find_bash() -> tuple[str, BashFlavour]:
    """
    Locate bash and identify its flavour.  Result is cached after first call.

    Priority on Windows
    -------------------
    1. ``HERMES_GIT_BASH_PATH`` env var  (explicit override)
    2. First non-WSL ``bash.exe`` found in PATH
    3. Known Git for Windows install directories
    4. WSL bash (``%SystemRoot%\\System32\\bash.exe``) as last resort

    Non-Windows
    -----------
    Returns ``shutil.which("bash")`` or ``/bin/bash`` with ``POSIX`` flavour.

    Returns
    -------
    (absolute_path, BashFlavour)

    Raises
    ------
    RuntimeError  if no bash can be located at all.
    """
    global _resolved_bash_path, _resolved_bash_flavour

    with _lock:
        if _resolved_bash_path is not None:
            return _resolved_bash_path, _resolved_bash_flavour

        path, flavour = _resolve_bash()
        _resolved_bash_path = path
        _resolved_bash_flavour = flavour
        return path, flavour


def _resolve_bash() -> tuple[str, BashFlavour]:
    """Uncached resolution -- call only from within the lock."""

    # ------------------------------------------------------------------ POSIX
    if sys.platform != "win32":
        bash = shutil.which("bash") or "/bin/bash"
        return bash, BashFlavour.POSIX

    # --------------------------------------------------------------- Windows
    wsl_bash = _wsl_bash_path()

    # 1. Explicit env-var override
    explicit = os.environ.get("HERMES_GIT_BASH_PATH", "").strip()
    if explicit:
        p = Path(explicit)
        if p.is_file():
            flavour = BashFlavour.WSL if _is_wsl_bash(p) else BashFlavour.GIT_BASH
            return str(p), flavour

    # 2. Scan PATH -- probe each candidate with MSYSTEM detection.
    #    Git Bash always exports MSYSTEM (MINGW64/UCRT64/CLANG64/etc.);
    #    WSL-style bash does not.  This catches WindowsApps bash shims
    #    that are WSL binaries hiding in the user PATH.
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(directory) / "bash.exe"
        if not candidate.is_file():
            continue
        if _is_wsl_bash(candidate):
            # System32 bash.exe is definitely WSL
            continue
        # Probe MSYSTEM -- Git Bash always exports MSYSTEM
        # (MINGW64/UCRT64/CLANG64/…).  WSL-style bash does not.
        # Any non-empty value for $MSYSTEM confirms Git Bash.
        try:
            probe = subprocess.run(
                [str(candidate), "-c",
                 # Print literal markers around $MSYSTEM value so we can
                 # distinguish "empty" from "not set" vs "set to something".
                 'm="X${MSYSTEM}X"; echo "${m}"'],
                capture_output=True, text=True, timeout=3,
            )
            m = probe.stdout.strip()
            if m.startswith("X") and m.endswith("X") and len(m) > 2:
                return str(candidate), BashFlavour.GIT_BASH
        except Exception:
            pass

    # 2b. Last attempt: resort to the explicitly-listed Git for Windows
    #     install directories (below) rather than falling through to WSL.

    # 3. Well-known Git for Windows locations
    candidate_roots: list[str] = [
        "C:\\Program Files",
        "C:\\Program Files (x86)",
        os.environ.get("LOCALAPPDATA", ""),
        str(Path(os.environ.get("APPDATA", "C:\\")).parent / "Local"),
    ]
    for root in candidate_roots:
        if not root:
            continue
        for rel in ("Git\\bin\\bash.exe", "Git\\usr\\bin\\bash.exe"):
            candidate = Path(root) / rel
            if candidate.is_file() and not _is_wsl_bash(candidate):
                return str(candidate), BashFlavour.GIT_BASH

    # 4. WSL bash -- last resort
    if wsl_bash.is_file():
        return str(wsl_bash), BashFlavour.WSL

    raise RuntimeError(
        "No bash found. Install Git for Windows "
        "(https://git-scm.com/download/win) or enable WSL."
    )


# --------------------------------------------------------------------------- #
#  Path translation                                                            #
# --------------------------------------------------------------------------- #

def windows_to_bash(win_path: str, flavour: BashFlavour) -> str:
    """
    Convert an absolute Windows path to the correct bash path for *flavour*.

    Examples (Git Bash)::

        D:\\LapSlop brotherhood\\Programs  ->  /d/LapSlop brotherhood/Programs

    Examples (WSL)::

        D:\\LapSlop brotherhood\\Programs  ->  /mnt/d/LapSlop brotherhood/Programs

    Relative paths, UNC paths, and non-Windows calls are returned unchanged.
    """
    if flavour is BashFlavour.POSIX or sys.platform != "win32":
        return win_path

    normalised = win_path.replace("\\", "/").rstrip("/")

    m = re.match(r"^([A-Za-z]):(/.*)$", normalised)
    if not m:
        return win_path

    drive = m.group(1).lower()
    rest = m.group(2)

    if flavour is BashFlavour.WSL:
        return f"/mnt/{drive}{rest}"
    return f"/{drive}{rest}"
