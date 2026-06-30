"""Browser automation configuration with environment variable overrides."""

from __future__ import annotations

import os
import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_SCRIPT_DIR = Path(__file__).resolve().parent


@dataclass
class BrowserConfig:
    """Configuration for the browser automation system.

    Each field can be overridden by a corresponding environment variable
    with the ``BROWSER_`` prefix. Use :meth:`load_from_env` to construct
    a config populated from the environment.
    """

    headless: bool = False
    """Run the browser without a visible window.  ``BROWSER_HEADLESS``"""

    prewarm: bool = True
    """Pre-initialize persistent browser contexts on startup.  ``BROWSER_PREWARM``"""

    slow_mo: int = 50
    """Milliseconds to wait between Playwright actions.  ``BROWSER_SLOW_MO``"""

    default_timeout: float = 120.0
    """Default timeout in seconds for high-level operations.  ``BROWSER_TIMEOUT``"""

    typing_delay_min: int = 30
    """Minimum per-character typing delay in ms.  ``BROWSER_TYPE_DELAY_MIN``"""

    typing_delay_max: int = 80
    """Maximum per-character typing delay in ms.  ``BROWSER_TYPE_DELAY_MAX``"""

    viewport_width: int = 1920
    """Browser viewport width in pixels.  ``BROWSER_VIEWPORT_W``"""

    viewport_height: int = 1080
    """Browser viewport height in pixels.  ``BROWSER_VIEWPORT_H``"""

    screenshot_on_error: bool = True
    """Capture a screenshot whenever an error is detected.  ``BROWSER_SCREENSHOT_ON_ERROR``"""

    max_retries: int = 2
    """Maximum number of retries for recoverable operations.  ``BROWSER_MAX_RETRIES``"""

    response_poll_interval: float = 0.2
    """Seconds between polls when waiting for a chat response.  ``BROWSER_POLL_INTERVAL``"""

    idle_tab_timeout: float = 300.0
    """Seconds of inactivity before a tab is considered idle.  ``BROWSER_IDLE_TIMEOUT``"""

    provider_priority: list[str] = field(
        default_factory=lambda: ["gemini", "deepseek", "chatgpt", "claude"],
    )
    """Ordered list of providers to try when sending prompts."""

    profiles_dir: Path = field(default_factory=lambda: _SCRIPT_DIR / "profiles")
    """Directory for per-provider Chromium user-data profiles."""

    sessions_dir: Path = field(default_factory=lambda: _SCRIPT_DIR / "sessions")
    """Directory for exported session / storage-state JSON files."""

    screenshots_dir: Path = field(default_factory=lambda: _SCRIPT_DIR / "screenshots")
    """Directory for error screenshots."""

    downloads_dir: Path = field(default_factory=lambda: _SCRIPT_DIR / "downloads")
    """Directory for downloaded files."""

    agent_max_steps: int = 20
    """Maximum step iterations per /web-do task.  BROWSER_AGENT_MAX_STEPS"""

    agent_time_budget: float = 300.0
    """Wall-clock seconds before agent is forcibly stopped.  BROWSER_AGENT_TIME_BUDGET"""

    agent_llm_api_key: str = ""
    """API key for direct LLM HTTP calls.  If empty, falls back to browser_mgr.query().
    AGENT_LLM_API_KEY"""

    agent_llm_api_url: str = ""
    """Full endpoint URL for direct LLM HTTP calls.  AGENT_LLM_API_URL"""

    agent_llm_model: str = ""
    """Model string sent in request body.  Leave empty to let endpoint use default.
    AGENT_LLM_MODEL"""

    # ── Agent OpenCode / memory / screenshots ────────────────────────────
    agent_opencode_url: str = "http://localhost:4099"
    """OpenCode server URL for agent LLM decisions. AGENT_OPENCODE_URL"""

    agent_opencode_model: str = ""
    """Model for agent decisions via OpenCode. Empty = use MODEL_NAME from main.py.
    AGENT_OPENCODE_MODEL"""

    agent_notebook_path: Path = field(
        default_factory=lambda: _SCRIPT_DIR / "sessions" / "agent_notebook.json",
    )
    """Path to persistent memory notebook for the agent. AGENT_NOTEBOOK_PATH"""

    agent_save_cookies: bool = True
    """Auto-save agent context cookies after every web_do() run. AGENT_SAVE_COOKIES"""

    agent_screenshots_enabled: bool = True
    """Take screenshot on agent error/block and include path in report. AGENT_SCREENSHOTS"""

    agent_browse_mode_enabled: bool = True
    """When True, the bot auto-decides whether to answer or browse for each user
    message, without requiring /web-do. AGENT_BROWSE_MODE"""

    agent_browse_mode_model: str = ""
    """Model for the browse-vs-answer decision call. Empty = same as model_name.
    AGENT_BROWSE_MODE_MODEL"""

    # ── Search / Extract tier fields ────────────────────────────────
    agent_search_provider: str = "duckduckgo"
    """Search backend: duckduckgo | serpapi | google_cse. AGENT_SEARCH_PROVIDER"""

    agent_search_api_key: str = ""
    """API key for SerpAPI or Google CSE. AGENT_SEARCH_API_KEY"""

    agent_search_cse_id: str = ""
    """Google Custom Search engine ID. AGENT_SEARCH_CSE_ID"""

    agent_search_max_results: int = 5
    """Max search results per query. AGENT_SEARCH_MAX_RESULTS"""

    agent_extract_max_chars: int = 5000
    """Max characters for extract tier output. AGENT_EXTRACT_MAX_CHARS"""

    # ── Research Engine Budget ────────────────────────────────────────
    research_max_steps: int = 15
    """Max tool execution steps per research workflow. RESEARCH_MAX_STEPS"""

    research_max_runtime: float = 300.0
    """Max wall-clock seconds per research workflow. RESEARCH_MAX_RUNTIME"""

    research_max_llm_calls: int = 30
    """Max total LLM calls (propose + reflect + synthesize) per workflow.
    RESEARCH_MAX_LLM_CALLS"""

    research_event_log: Path = field(
        default_factory=lambda: _SCRIPT_DIR / "sessions" / "workflow_events.jsonl",
    )
    """JSONL event log path for research workflow observability.
    RESEARCH_EVENT_LOG"""

    # ------------------------------------------------------------------
    # Construction helpers
    # ------------------------------------------------------------------

    @classmethod
    def load_from_env(cls) -> BrowserConfig:
        """Create a :class:`BrowserConfig` populated from ``os.environ``.

        Environment variables use the ``BROWSER_`` prefix.  Missing variables
        fall back to the dataclass defaults.
        """

        def _bool(key: str, default: bool) -> bool:
            raw = os.environ.get(key, "")
            if not raw:
                return default
            return raw.strip().lower() in ("1", "true", "yes")

        def _int(key: str, default: int) -> int:
            raw = os.environ.get(key, "")
            if not raw:
                return default
            try:
                return int(raw)
            except ValueError:
                logger.warning("Invalid int for %s=%r, using default %d", key, raw, default)
                return default

        def _float(key: str, default: float) -> float:
            raw = os.environ.get(key, "")
            if not raw:
                return default
            try:
                return float(raw)
            except ValueError:
                logger.warning("Invalid float for %s=%r, using default %s", key, raw, default)
                return default

        def _path(key: str, default: Path) -> Path:
            raw = os.environ.get(key, "")
            return Path(raw) if raw else default

        def _str_list(key: str, default: list[str]) -> list[str]:
            raw = os.environ.get(key, "")
            if not raw:
                return default
            return [s.strip() for s in raw.split(",") if s.strip()]

        config = cls(
            headless=_bool("BROWSER_HEADLESS", cls.headless),
            prewarm=_bool("BROWSER_PREWARM", cls.prewarm),
            slow_mo=_int("BROWSER_SLOW_MO", cls.slow_mo),
            default_timeout=_float("BROWSER_TIMEOUT", cls.default_timeout),
            typing_delay_min=_int("BROWSER_TYPE_DELAY_MIN", cls.typing_delay_min),
            typing_delay_max=_int("BROWSER_TYPE_DELAY_MAX", cls.typing_delay_max),
            viewport_width=_int("BROWSER_VIEWPORT_W", cls.viewport_width),
            viewport_height=_int("BROWSER_VIEWPORT_H", cls.viewport_height),
            screenshot_on_error=_bool("BROWSER_SCREENSHOT_ON_ERROR", cls.screenshot_on_error),
            max_retries=_int("BROWSER_MAX_RETRIES", cls.max_retries),
            response_poll_interval=_float("BROWSER_POLL_INTERVAL", cls.response_poll_interval),
            idle_tab_timeout=_float("BROWSER_IDLE_TIMEOUT", cls.idle_tab_timeout),
            provider_priority=_str_list(
                "BROWSER_PROVIDER_PRIORITY", ["gemini", "deepseek", "chatgpt", "claude"],
            ),
            profiles_dir=_path("BROWSER_PROFILES_DIR", _SCRIPT_DIR / "profiles"),
            sessions_dir=_path("BROWSER_SESSIONS_DIR", _SCRIPT_DIR / "sessions"),
            screenshots_dir=_path("BROWSER_SCREENSHOTS_DIR", _SCRIPT_DIR / "screenshots"),
            downloads_dir=_path("BROWSER_DOWNLOADS_DIR", _SCRIPT_DIR / "downloads"),
            agent_max_steps=_int("BROWSER_AGENT_MAX_STEPS", cls.agent_max_steps),
            agent_time_budget=_float("BROWSER_AGENT_TIME_BUDGET", cls.agent_time_budget),
            agent_llm_api_key=os.environ.get("AGENT_LLM_API_KEY", ""),
            agent_llm_api_url=os.environ.get("AGENT_LLM_API_URL", ""),
            agent_llm_model=os.environ.get("AGENT_LLM_MODEL", ""),
            agent_opencode_url=os.environ.get("AGENT_OPENCODE_URL", cls.agent_opencode_url),
            agent_opencode_model=os.environ.get("AGENT_OPENCODE_MODEL", cls.agent_opencode_model),
            agent_notebook_path=_path("AGENT_NOTEBOOK_PATH", _SCRIPT_DIR / "sessions" / "agent_notebook.json"),
            agent_save_cookies=_bool("AGENT_SAVE_COOKIES", cls.agent_save_cookies),
            agent_screenshots_enabled=_bool("AGENT_SCREENSHOTS", cls.agent_screenshots_enabled),
            agent_browse_mode_enabled=_bool("AGENT_BROWSE_MODE", cls.agent_browse_mode_enabled),
            agent_browse_mode_model=os.environ.get("AGENT_BROWSE_MODE_MODEL", cls.agent_browse_mode_model),
            agent_search_provider=os.environ.get("AGENT_SEARCH_PROVIDER", cls.agent_search_provider),
            agent_search_api_key=os.environ.get("AGENT_SEARCH_API_KEY", cls.agent_search_api_key),
            agent_search_cse_id=os.environ.get("AGENT_SEARCH_CSE_ID", cls.agent_search_cse_id),
            agent_search_max_results=_int("AGENT_SEARCH_MAX_RESULTS", cls.agent_search_max_results),
            agent_extract_max_chars=_int("AGENT_EXTRACT_MAX_CHARS", cls.agent_extract_max_chars),
            research_max_steps=_int("RESEARCH_MAX_STEPS", cls.research_max_steps),
            research_max_runtime=_float("RESEARCH_MAX_RUNTIME", cls.research_max_runtime),
            research_max_llm_calls=_int("RESEARCH_MAX_LLM_CALLS", cls.research_max_llm_calls),
            research_event_log=_path("RESEARCH_EVENT_LOG", _SCRIPT_DIR / "sessions" / "workflow_events.jsonl"),
        )

        logger.debug("Loaded BrowserConfig from environment: %s", config)
        return config

    # ------------------------------------------------------------------
    # Directory management
    # ------------------------------------------------------------------

    def ensure_dirs(self) -> None:
        """Create :attr:`profiles_dir`, :attr:`sessions_dir`, :attr:`screenshots_dir`,
        and :attr:`downloads_dir` if they do not already exist."""
        for directory in (self.profiles_dir, self.sessions_dir, self.screenshots_dir, self.downloads_dir):
            directory.mkdir(parents=True, exist_ok=True)
            logger.debug("Ensured directory exists: %s", directory)

