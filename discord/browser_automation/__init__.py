"""Browser automation package for accessing chat LLM web UIs."""

from __future__ import annotations

from .browser_manager import BrowserManager, BrowserQueryResult
from .config import BrowserConfig
from .session_manager import SessionManager

__all__ = [
    "BrowserManager",
    "BrowserConfig",
    "BrowserQueryResult",
    "SessionManager",
]
