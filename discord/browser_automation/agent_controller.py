"""Agentic browser controller — AX-tree-driven web agent for /web-do."""

from __future__ import annotations

import asyncio
import base64
import difflib
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import urllib.request
import urllib.error
from datetime import datetime
from pathlib import Path
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

logger = logging.getLogger(__name__)


# -- Security: secret redaction + structure-aware truncation --
#
# redact_secrets()  - scrub anything that looks like a credential BEFORE
# the text is sent to a third-party model endpoint.  Applied to AX-tree
# snapshots, page content, and markdown extracted from pages.
#
# truncate_structure_aware()  - slice on newline boundaries so element
# refs like [ref=e12] always remain intact; append a visible note so the
# LLM knows more content exists.

_SECRET_PATTERNS: list = [
    # Generic bearer / authorization header values
    (re.compile(r'(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*'), r'\1<REDACTED>'),
    # OpenAI-style sk- keys  (sk-... or sk-proj-...)
    (re.compile(r'\bsk-[A-Za-z0-9_\-]{20,}\b'), '<REDACTED>'),
    # OpenRouter or- keys
    (re.compile(r'\bor-v[0-9]+-[A-Za-z0-9_\-]{20,}\b'), '<REDACTED>'),
    # JWT tokens  (three base64url segments separated by dots)
    (re.compile(r'\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\b'), '<REDACTED>'),
    # Generic long hex API keys (32+ hex chars, standalone word)
    (re.compile(r'\b[0-9a-fA-F]{32,}\b'), '<REDACTED>'),
    # Generic long alphanumeric keys (40+ chars)
    (re.compile(r'\b[A-Za-z0-9_\-]{40,}\b'), '<REDACTED>'),
    # password= / token= / secret= / api_key= etc. in query-strings or forms
    (re.compile(
        r'(?i)(password|passwd|token|secret|api_key|apikey|access_token|auth)'
        r'(=|%3D)[^&\s"\x27<>]{4,}'
    ), r'\1=<REDACTED>'),
    # Visa/MC/Amex card-like digit groups
    (re.compile(r'\b(?:\d[ \-]?){13,16}\b'), '<REDACTED>'),
    # Email addresses
    (re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b'), '<REDACTED>'),
]


def redact_secrets(text: str) -> str:
    """Scrub credentials/PII from *text* before sending to a remote model.

    Applies _SECRET_PATTERNS in order; each hit is replaced with the
    literal token <REDACTED>.  Never raises -- on any unexpected error
    the original text is returned so the agent loop is never broken.
    """
    if not text:
        return text
    try:
        for pattern, replacement in _SECRET_PATTERNS:
            text = pattern.sub(replacement, text)
    except Exception as exc:
        logger.warning("redact_secrets encountered an error (returning original): %s", exc)
    return text


def truncate_structure_aware(text: str, max_chars: int) -> str:
    """Truncate *text* to at most *max_chars* on a newline boundary.

    Unlike a raw slice, this ensures that structured tokens such as
    [ref=e12] or [role=button] are never split mid-token.  A human-
    readable note is appended so the LLM understands content was cut.
    Returns the original string unchanged when it fits within max_chars.
    """
    if not text or len(text) <= max_chars:
        return text
    cut = text.rfind('\n', 0, max_chars)
    if cut <= 0:
        logger.debug(
            "truncate_structure_aware: no newline in first %d chars; hard-cutting",
            max_chars,
        )
        cut = max_chars
    return text[:cut] + '\n[...content truncated -- scroll to see more]'


# ---------------------------------------------------------------------------
# Pain-point telemetry (Task 8 investigation).
#
# Before deciding whether a local triage model is worth it, we measure where
# the web_do loop actually spends wall-clock and how many steps pay the remote
# LLM cost vs the fast deterministic path. Writes one JSONL line per step and
# one summary line per run to AGENT_TELEMETRY_FILE. Disabled by default (env
# AGENT_TELEMETRY=1 turns it on) and wrapped so it can NEVER affect the agent.
# ---------------------------------------------------------------------------
AGENT_TELEMETRY_ENABLED = os.environ.get("AGENT_TELEMETRY", "") not in ("", "0", "false", "False")
AGENT_TELEMETRY_FILE = Path(
    os.environ.get(
        "AGENT_TELEMETRY_FILE",
        str(Path(__file__).resolve().parent / "downloads" / "agent_telemetry.jsonl"),
    )
)


def _telemetry_emit(record: dict) -> None:
    """Append one JSON record. Best-effort; swallows all errors."""
    if not AGENT_TELEMETRY_ENABLED:
        return
    try:
        AGENT_TELEMETRY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(AGENT_TELEMETRY_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
    except Exception:
        pass


async def _async_urlopen(req: urllib.request.Request, timeout: int = 5) -> object:
    """Non-blocking wrapper around urllib.request.urlopen."""
    return await asyncio.to_thread(urllib.request.urlopen, req, timeout=timeout)


# ── AgentContext ──────────────────────────────────────────────────────

@dataclass
class AgentContext:
    """Bundles agent execution state to avoid growing parameter lists."""
    page: Any
    objective: str
    history: list
    notebook: dict
    config: Any
    screenshots_dir: str
    console_capture: 'ConsoleCapture | None' = None
    cancel_token: 'asyncio.Event | None' = None
    trace_entries: list = field(default_factory=list)
    what_succeeded: list = field(default_factory=list)
    last_extract: str = ""
    seen_states: list = field(default_factory=list)


class ConsoleCapture:
    """Captures browser console logs with bounded storage."""

    def __init__(self, page: Any, maxlen: int = 500):
        self._logs: deque = deque(maxlen=maxlen)
        self._page = page
        self._handler = None
        self._attach()

    def _attach(self):
        async def _on_console(msg):
            self._logs.append({
                "type": msg.type,
                "text": msg.text,
                "time": time.time(),
            })
        self._handler = _on_console
        self._page.on("console", _on_console)

    def detach(self):
        if self._handler and self._page:
            try:
                self._page.remove_listener("console", self._handler)
            except Exception:
                pass
        self._handler = None

    def tail(self, n: int = 20) -> list[dict]:
        return list(self._logs)[-n:]

    async def evaluate(self, js: str) -> str:
        result = await self._page.evaluate(js)
        return str(result)

    def __del__(self):
        self.detach()


# ── State constants ───────────────────────────────────────────────────

STATE_STARTING = "Starting"
STATE_NAVIGATING = "Navigating"
STATE_SEARCHING = "Searching"
STATE_READING = "Reading page"
STATE_EXTRACTING = "Extracting content"
STATE_THINKING = "Planning next step"
STATE_BLOCKED = "Blocked"
STATE_COMPLETED = "Completed"
STATE_FAILED = "Failed"
STATE_CANCELLED = "Cancelled"

# ── Tool / Skill registry definitions ─────────────────────────────────

@dataclass
class ToolDefinition:
    name: str
    description: str
    handler: Any = None
    requires_page: bool = True
    schema: dict | None = None


@dataclass
class BrowseDecision:
    """Structured routing decision from the browse-mode router."""
    mode: Literal["answer", "search", "extract", "browse", "workflow"]
    confidence: float
    reason: str


# ── Experience note helpers ───────────────────────────────────────────

def load_experience(path: Path, domain: str) -> dict | None:
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get(domain)
    except Exception:
        return None

def save_experience(path: Path, domain: str, outcome: str, block_type: str | None) -> None:
    if outcome not in ("success", "blocked", "failed", "cancelled"):
        return
    try:
        data = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        entry = data.get(domain, {
            "success_count": 0, "failure_count": 0,
            "block_types": [], "last_seen": "",
        })
        if outcome == "success":
            entry["success_count"] = entry.get("success_count", 0) + 1
        else:
            entry["failure_count"] = entry.get("failure_count", 0) + 1
        if block_type and block_type not in entry.get("block_types", []):
            entry.setdefault("block_types", []).append(block_type)
        entry["last_seen"] = time.strftime("%Y-%m-%d")
        entry["last_outcome"] = outcome
        data[domain] = entry
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning("Failed to save experience notes: %s", e)

# ── Persistent SQLite task memory (Task 6) ─────────────────────────────
# Site-specific learning: every /web-do run records (domain, query, plan,
# outcome, duration). At the start of a new run we pull the most similar past
# *successful* plans for the same domain and inject them as few-shot examples,
# so the agent gets better at sites it has seen before.
#
# Path precedence: HERMES_MEMORY_DB env → <HERMES_HOME>/memory.db (if HERMES_HOME
# set) → the blueprint default C:\Users\admin\.hermes\memory.db. sqlite3 is a
# blocking C-extension, so every DB call below is invoked via asyncio.to_thread
# from the async web_do loop to keep the event loop responsive. Connections are
# opened per-call (never shared across threads — sqlite3 objects are thread-
# affine) with a busy_timeout so concurrent web_do runs don't error on a lock.

def _memory_db_path() -> Path:
    # Precedence: explicit HERMES_MEMORY_DB → <HERMES_HOME>/memory.db → the
    # stack's real Hermes home (where kanban.db / state.db already live). The
    # bot processes don't reliably export HERMES_HOME, so the literal fallback
    # must point at the actual stack location, NOT C:\Users\admin\.hermes
    # (which the rest of the Hermes tooling never uses).
    env = os.environ.get("HERMES_MEMORY_DB")
    if env:
        return Path(env)
    home = os.environ.get("HERMES_HOME")
    if home:
        return Path(home) / "memory.db"
    return Path(r"D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes") / "memory.db"


# Cap the injected few-shot block so a domain with many long historical plans
# can't blow the prompt budget.
_MEMORY_FEWSHOT_MAX_CHARS = 4000


def _memory_connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT,
            query TEXT,
            plan TEXT,
            outcome TEXT,
            duration REAL,
            timestamp REAL
        )
        """
    )
    # Domain is the hot lookup key for few-shot retrieval.
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_domain ON tasks(domain, outcome)")
    return conn


def _record_task_run_sync(domain: str, query: str, plan_steps: list,
                          outcome: str, duration: float, ts: float) -> None:
    """Blocking insert. Call via asyncio.to_thread from the agent loop."""
    db_path = _memory_db_path()
    try:
        conn = _memory_connect(db_path)
        try:
            conn.execute(
                "INSERT INTO tasks (domain, query, plan, outcome, duration, timestamp) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (domain or "", query or "", json.dumps(plan_steps or []),
                 outcome or "", float(duration), float(ts)),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        logger.warning("Failed to record task run to memory.db: %s", e)


def _fetch_similar_plans_sync(domain: str, objective: str, top_n: int = 3) -> list:
    """Blocking read. Returns up to top_n (query, plan_steps) for the most
    similar past *successful* runs in this domain. Empty list on any problem."""
    if not domain:
        return []
    db_path = _memory_db_path()
    if not db_path.exists():
        return []
    try:
        conn = _memory_connect(db_path)
        try:
            rows = conn.execute(
                "SELECT query, plan FROM tasks WHERE domain = ? AND outcome = 'success' "
                "ORDER BY timestamp DESC LIMIT 200",
                (domain,),
            ).fetchall()
        finally:
            conn.close()
    except Exception as e:
        logger.warning("Failed to read memory.db: %s", e)
        return []

    # Dedupe by query text, keeping the most recent (rows already DESC by ts).
    seen: set[str] = set()
    unique = []
    for query, plan_json in rows:
        q = (query or "").strip()
        if not q or q in seen:
            continue
        seen.add(q)
        try:
            plan = json.loads(plan_json) if plan_json else []
        except Exception:
            plan = []
        if plan:
            unique.append((q, plan))

    if not unique:
        return []

    obj = (objective or "").lower()
    ranked = sorted(
        unique,
        key=lambda qp: difflib.SequenceMatcher(None, obj, qp[0].lower()).ratio(),
        reverse=True,
    )
    return ranked[:top_n]


def _format_fewshot_block(similar: list) -> str:
    """Render retrieved plans into a prompt block, bounded by the char cap."""
    if not similar:
        return ""
    lines = ["\n\nHere are successful plans executed in the past for this domain:"]
    for query, plan in similar:
        lines.append(f"Query: {query}")
        lines.append("Plan:")
        for step in plan:
            lines.append(f"- {step}")
        lines.append("")
    block = "\n".join(lines)
    if len(block) > _MEMORY_FEWSHOT_MAX_CHARS:
        block = block[:_MEMORY_FEWSHOT_MAX_CHARS] + "\n…(truncated)"
    return block


async def record_task_run(domain: str, query: str, plan_steps: list,
                          outcome: str, duration: float) -> None:
    """Async wrapper: persist a completed run without blocking the event loop."""
    await asyncio.to_thread(
        _record_task_run_sync, domain, query, plan_steps, outcome, duration, time.time()
    )


async def fetch_memory_fewshot(domain: str, objective: str) -> str:
    """Async wrapper: build the few-shot block from past successful plans."""
    similar = await asyncio.to_thread(_fetch_similar_plans_sync, domain, objective)
    return _format_fewshot_block(similar)


# ── Checkpoint helpers ────────────────────────────────────────────────

def save_checkpoint(path: Path, state: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, default=str), encoding="utf-8")
        logger.debug("Checkpoint saved: step %s", state.get("step"))
    except Exception as e:
        logger.warning("Failed to save checkpoint: %s", e)

def load_checkpoint(path: Path) -> dict | None:
    try:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None

def clear_checkpoint(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except Exception as e:
        logger.warning("Failed to clear checkpoint: %s", e)

# ── Trace helpers ─────────────────────────────────────────────────────

def save_trace(traces_dir: Path, trace_entries: list[str], objective: str, outcome: str) -> str:
    try:
        traces_dir.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        filename = f"agent_trace_{timestamp}.txt"
        path = traces_dir / filename
        lines = [
            f"OBJECTIVE: {objective}",
            f"OUTCOME: {outcome}",
            f"TIMESTAMP: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"STEPS: {len(trace_entries)}",
            "=" * 60,
            "",
        ]
        lines.extend(trace_entries)
        path.write_text("\n".join(lines), encoding="utf-8")
        logger.info("Trace saved to %s", path)
        return str(path)
    except Exception as e:
        logger.warning("Failed to save trace: %s", e)
        return ""

# ── inject_refs ───────────────────────────────────────────────────────

async def inject_refs(page: Any) -> None:
    """Stamp data-agent-ref=\"eN\" on every visible interactive DOM element."""
    js = """
    const selectors = [
      'button', 'a[href]', 'input:not([type="hidden"])', 'textarea', 'select',
      '[role="button"]', '[role="link"]', '[role="textbox"]', '[role="combobox"]',
      '[role="searchbox"]', '[role="checkbox"]', '[role="radio"]', '[role="tab"]',
      '[role="menuitem"]', '[role="switch"]'
    ];
    let counter = 1;
    const seen = new Set();
    for (const sel of selectors) {
      for (const el of document.querySelectorAll(sel)) {
        if (seen.has(el)) continue;
        seen.add(el);
        const rect = el.getBoundingClientRect();
        if (rect.width > 0 && rect.height > 0) {
          el.setAttribute('data-agent-ref', 'e' + counter);
          counter++;
        }
      }
    }
    """
    await page.evaluate(js)

# ── extract_accessibility_tree ────────────────────────────────────────

async def extract_accessibility_tree(page: Any) -> str:
    """Return compact page representation for LLM decision."""
    element_data = await page.evaluate("""
        () => Array.from(document.querySelectorAll('[data-agent-ref]')).map(el => ({
            ref: el.getAttribute('data-agent-ref'),
            tag: el.tagName.toLowerCase(),
            role: el.getAttribute('role') || el.tagName.toLowerCase(),
            name: (el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 80),
            placeholder: el.getAttribute('placeholder') || '',
            value: (el.value || '').slice(0, 40),
        }))
    """)
    heading_data = await page.evaluate("""
        () => Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,h6')).map(h => ({
            level: h.tagName,
            text: h.textContent.trim().slice(0, 100)
        }))
    """)
    title = await page.title()
    url = page.url
    lines = [f"URL: {url}", f"Title: {title}", ""]
    for h in heading_data:
        lines.append(f"heading: {h['text']}")
    count = 0
    for el in element_data:
        name = el.get("name", "")
        placeholder = el.get("placeholder", "")
        value = el.get("value", "")
        if not name and not placeholder and not value:
            continue
        if count >= 150:
            remaining = len(element_data) - count
            lines.append(f"[...{remaining} more elements not shown]")
            break
        label = name or placeholder or value
        lines.append(f"[{el['ref']}] {el['role']}: {label}")
        count += 1
    raw = "\n".join(lines)
    # Redact any credentials that ended up in element labels/values, then
    # cap at 8000 chars on a line boundary so element refs stay intact.
    return truncate_structure_aware(redact_secrets(raw), 8000)

# ── extract_page_content ──────────────────────────────────────────────

async def extract_page_content(page: Any) -> str:
    """Pull readable article/product/result text."""
    url = page.url
    text = ""
    try:
        text = await page.locator("main, article, [role='main']").first.inner_text(timeout=5000)
    except Exception:
        try:
            text = await page.locator("body").inner_text(timeout=5000)
        except Exception:
            text = "[Could not extract page content]"
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    # Redact secrets then truncate on a line boundary (never mid-ref).
    text = truncate_structure_aware(redact_secrets(text), 4000)
    return f"URL: {url}\n\n{text}"

# ── build_decision_prompt ─────────────────────────────────────────────

def build_decision_prompt(
    objective: str,
    url: str,
    title: str,
    ax_snapshot: str,
    history: list[str],
    step: int,
    max_steps: int,
    plan_steps: list[str] | None = None,
    current_plan_step: int = 0,
    site_notes: str = "",
    extra_context: str = "",
) -> list[dict]:
    # Build tool listing from registries
    tool_lines = []
    for t_name, t_def in TOOLS.items():
        tool_lines.append(f'  {{"tool": "{t_name}", "params": {t_def.description.split("Params: ", 1)[1] if "Params: " in t_def.description else "..."}}}')
    skill_lines = []
    for s_name, s_def in SKILLS.items():
        desc = s_def.description
        args_part = desc.split("Args: ", 1)[1] if "Args: " in desc else "{}"
        skill_lines.append(f'  {{"tool": "skill", "params": {{"name": "{s_name}", "args": {args_part}}}}}')

    system = (
        "You are a web navigation agent controlling a real browser via Playwright.\n"
        "Complete the objective by issuing one action at a time.\n\n"
        "Rules:\n"
        "- Respond with ONLY a JSON object. No explanation, no markdown, no extra text.\n"
        "- Every response must be exactly one JSON object.\n\n"
        "Available browser actions:\n"
        + "\n".join(tool_lines) + "\n\n"
        "Available skills (pre-built reliable workflows \u2014 prefer over raw actions for these tasks):\n"
        + "\n".join(skill_lines) + "\n\n"
        "Rules:\n"
        "- Use type_and_submit for search boxes.\n"
        "- Use skill search_google instead of manually navigating Google and typing.\n"
        "- Use skill extract_product_info on product pages instead of raw extract.\n"
        "- Use done when objective is met. Set confidence: high (direct source), medium (inferred), low (blocked/partial).\n"
        "- If blocked (CAPTCHA, login wall, error page), use done immediately.\n"
        "- If the same page state repeats twice, use done.\n"
        "- Use step_complete only when instructed by a plan step above.\n"
    )
    if site_notes:
        system += f"\nKnown about the target site: {site_notes}\n"
    if extra_context:
        system += extra_context

    history_formatted = "\n".join(
        f"{i+1}. {entry}" for i, entry in enumerate(history[-10:])
    ) or "None yet."

    plan_section = ""
    if plan_steps:
        arrow = "\u2192 "
        plan_section = (
            f"\nTask plan:\n"
            + "\n".join(f"  {arrow if i == current_plan_step else '  '}{i+1}. {s}"
                        for i, s in enumerate(plan_steps))
            + f"\nCurrently on step {current_plan_step + 1}. "
            f"Issue step_complete when this plan step is done.\n"
        )

    user = (
        f"Objective: {objective}\n"
        f"\nStep {step} of {max_steps}"
        f"{plan_section}"
        f"\nCurrent URL: {url}"
        f"\nPage title: {title}"
        f"\n\nPage elements:\n{ax_snapshot}"
        f"\n\nPrevious actions:\n{history_formatted}"
        f"\n\nWhat is the next action?"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]

# ── classify_failure ──────────────────────────────────────────────────

def classify_failure(error_str: str, page_url: str) -> tuple[str, str, bool]:
    url_lower = page_url.lower()
    err_lower = error_str.lower()

    if "cloudflare" in url_lower or "cf-chl" in url_lower:
        return ("Cloudflare bot protection blocked access",
                "Try again in 30\u201360 seconds \u2014 Cloudflare challenges often clear on retry", True)
    if "captcha" in url_lower or "captcha" in err_lower:
        return ("CAPTCHA challenge detected \u2014 human verification required",
                "Cannot proceed automatically", False)
    if "challenge" in url_lower:
        return ("Browser challenge page (anti-bot)",
                "Retry once \u2014 if persistent this site actively blocks automation", True)
    if "login" in url_lower or "signin" in url_lower or "auth" in url_lower:
        return ("Page requires login",
                "Use /web-do-login <url> to save credentials first", False)
    if "timeout" in err_lower:
        return ("Page took too long to respond",
                "Retry \u2014 this is likely a temporary slowdown", True)
    if "404" in page_url or "not found" in err_lower:
        return ("Page not found",
                "Check the URL or try a different search query", False)
    if "ref" in err_lower and "not found" in err_lower:
        return ("Target element disappeared from page mid-interaction",
                "Retry \u2014 the page likely updated or navigated unexpectedly", True)
    if "stuck" in err_lower or "loop" in err_lower:
        return ("Agent stuck \u2014 same page state repeated",
                "Retry with a more specific objective or a direct starting URL", True)
    if "max" in err_lower and "step" in err_lower:
        return ("Task too complex for step budget",
                "Break the objective into smaller sub-tasks", True)
    if "time budget" in err_lower:
        return ("Time budget exceeded",
                "Retry on a faster network or increase BROWSER_AGENT_TIME_BUDGET", True)
    return ("Unexpected error during browsing",
            "Retry once \u2014 if it persists the site may be unsupported", True)

# ── build_failure_report ──────────────────────────────────────────────

def build_failure_report(what_succeeded: list[str], failure: str, page_url: str) -> str:
    reason, recommendation, retry = classify_failure(failure, page_url)
    succeeded_text = (
        "\n".join(f"  \u2022 {s}" for s in what_succeeded)
        if what_succeeded
        else "  Nothing \u2014 failed before completing any step"
    )
    retry_text = (
        f"**Yes** \u2014 {recommendation}" if retry
        else f"**No** \u2014 {recommendation}"
    )
    return (
        f"**What worked:**\n{succeeded_text}\n\n"
        f"**What failed:**\n  {failure}\n\n"
        f"**Why:**\n  {reason}\n\n"
        f"**Worth retrying?**\n  {retry_text}"
    )

# ── detect_block ──────────────────────────────────────────────────────

async def detect_block(page: Any) -> str | None:
    try:
        url = page.url.lower()
    except Exception:
        return None
    if "cloudflare" in url or "cf-chl" in url:
        return "Cloudflare bot protection"
    if "captcha" in url:
        return "CAPTCHA challenge"
    if "challenge" in url:
        return "Browser challenge page"
    block_selectors = {
        "#challenge-running": "Cloudflare challenge (JS)",
        "#challenge-stage": "Cloudflare challenge (stage)",
        "text=Verify you are human": "Human verification prompt",
        "text=Access denied": "Access denied",
        "text=Please enable JavaScript": "JavaScript required page",
    }
    for selector, label in block_selectors.items():
        try:
            if await page.locator(selector).count() > 0:
                return label
        except Exception:
            continue
    if any(kw in url for kw in ("login", "signin", "accounts.google.com")):
        try:
            if await page.locator("[data-agent-ref]").count() == 0:
                return "Login wall with no visible form elements"
        except Exception:
            pass
    return None

# ── Notebook (persistent memory) ──────────────────────────────────────

def load_notebook(notebook_path) -> dict:
    try:
        p = Path(notebook_path)
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        logger.warning("Failed to load agent notebook: %s", e)
    return {}

def save_notebook(notebook_path, notebook) -> None:
    try:
        p = Path(notebook_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(notebook, f, indent=2, ensure_ascii=False)
        tmp.replace(p)
    except Exception as e:
        logger.warning("Failed to save agent notebook: %s", e)

def extract_domains_from_objective(objective: str) -> list:
    if not objective:
        return []
    domains = []
    lower = objective.lower()
    matches = re.findall(r'([a-zA-Z0-9-]+\.[a-zA-Z]{2,})', objective)
    for m in matches:
        domains.append(m.lower())
    site_names = {
        "wikipedia": "wikipedia.org", "amazon": "amazon.com",
        "google": "google.com", "youtube": "youtube.com",
        "github": "github.com", "reddit": "reddit.com",
        "twitter": "twitter.com", "x.com": "x.com",
        "facebook": "facebook.com", "instagram": "instagram.com",
        "linkedin": "linkedin.com", "stackoverflow": "stackoverflow.com",
        "stack overflow": "stackoverflow.com", "discord": "discord.com",
        "chatgpt": "chatgpt.com", "openai": "openai.com",
        "netflix": "netflix.com", "spotify": "spotify.com",
        "ebay": "ebay.com", "walmart": "walmart.com",
        "bestbuy": "bestbuy.com", "target": "target.com",
    }
    for name, domain in site_names.items():
        if name in lower and domain not in domains:
            domains.append(domain)
    return domains

def notebook_lookup(notebook, objective, current_url="") -> dict | None:
    if not notebook:
        return None
    candidate_domains = extract_domains_from_objective(objective)
    if current_url:
        m = re.search(r'https?://([^/]+)', current_url)
        if m and m.group(1) not in candidate_domains:
            candidate_domains.append(m.group(1))
    now = time.time()
    for domain in candidate_domains:
        entry = notebook.get(domain)
        if isinstance(entry, dict):
            ts = entry.get("timestamp", 0)
            age_days = (now - ts) / 86400
            if age_days <= 7:
                logger.info("Notebook domain match: %s (%.0f days old)", domain, age_days)
                return entry
    return None

# ── Screenshot helper ─────────────────────────────────────────────────

async def take_error_screenshot(page, screenshots_dir, label="error") -> str | None:
    try:
        Path(screenshots_dir).mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"agent_{label}_{ts}.png"
        filepath = Path(screenshots_dir) / filename
        await page.screenshot(path=str(filepath), full_page=False)
        logger.info("Agent screenshot saved: %s", filepath)
        return str(filepath)
    except Exception as e:
        logger.warning("Failed to take agent screenshot: %s", e)
        return None

# ── Browse decision ───────────────────────────────────────────────────

async def _browse_decision(
    user_message: str,
    browser_mgr: Any,
    model_name: str | None = None,
) -> BrowseDecision:
    """Structured router: returns BrowseDecision with mode/confidence/reason.

    Uses OpenCodeClient for the create-session / dispatch / poll flow.
    Falls back to BrowseDecision(mode="answer", confidence=0.0, ...) on error.
    """
    if not user_message or not user_message.strip():
        return BrowseDecision(mode="answer", confidence=0.0, reason="empty message")
    try:
        cfg = browser_mgr.config
        if not getattr(cfg, "agent_browse_mode_enabled", True):
            return BrowseDecision(mode="answer", confidence=0.0, reason="browse-mode disabled")
    except Exception:
        return BrowseDecision(mode="answer", confidence=0.0, reason="config error")

    decision_prompt = (
        "You are a routing engine. A user sent a message to an AI assistant.\n"
        "Your ONLY job is to decide how to handle this message.\n\n"
        "Reply with ONLY a JSON object — no explanation, no markdown.\n\n"
        'Possible modes:\n'
        '- "search": needs current information a search engine can find (news, prices, recent events)\n'
        '- "extract": user provided a URL and just wants its content extracted\n'
        '- "browse": needs interactive browser (login, forms, multi-page navigation)\n'
        '- "workflow": needs MULTIPLE dependent capabilities — e.g. search THEN extract a result THEN analyze, or compare across sources, or research then summarize. Only use this if no single mode would suffice.\n'
        '- "answer": assistant can answer from its training data without live web access\n\n'
        'Important: if a single capability (search/extract/browse) can complete the request, use that mode instead of "workflow".\n\n'
        'Response format:\n'
        '{"mode": "search|extract|browse|workflow|answer", "confidence": 0.0-1.0, "reason": "short explanation"}\n\n'
        f"User message: {user_message}"
    )

    try:
        from .opencode_client import OpenCodeClient
        client = OpenCodeClient.from_config(cfg, model_name)
        messages = await client.complete(
            decision_prompt,
            timeout=30,
            poll_count=15,
            poll_interval=1.0,
        )
    except Exception as e:
        logger.warning("Browse decision LLM call failed: %s", e)
        return BrowseDecision(mode="answer", confidence=0.0, reason=f"LLM error: {e}")

    try:
        for msg in messages:
            info = msg.get("info", {})
            if info.get("role") != "assistant":
                continue
            for part in msg.get("parts", []):
                if part.get("type") != "text":
                    continue
                text = part.get("text", "").strip()
                # Try JSON parse
                import re as _re
                json_match = _re.search(r"\{.*\}", text, _re.DOTALL)
                if json_match:
                    parsed = json.loads(json_match.group())
                    mode = parsed.get("mode", "answer")
                    if mode not in ("answer", "search", "extract", "browse", "workflow"):
                        mode = "answer"
                    return BrowseDecision(
                        mode=mode,
                        confidence=float(parsed.get("confidence", 0.5)),
                        reason=str(parsed.get("reason", "")),
                    )
                # Fallback: keyword match
                lower = text.lower()
                if "browse" in lower:
                    return BrowseDecision(mode="browse", confidence=0.7, reason="keyword match")
                if "search" in lower:
                    return BrowseDecision(mode="search", confidence=0.7, reason="keyword match")
                if "extract" in lower:
                    return BrowseDecision(mode="extract", confidence=0.7, reason="keyword match")
    except Exception as e:
        logger.warning("Browse decision parse failed: %s", e)

    return BrowseDecision(mode="answer", confidence=0.0, reason="no parseable response")


async def browse_mode_decision(
    user_message: str,
    browser_mgr: Any,
    model_name: str | None = None,
) -> bool:
    """Compatibility wrapper: returns True if browsing is appropriate.

    Uses _browse_decision() internally, then applies routing policy:
      browse/search/extract with confidence >= 0.6 -> True
      answer or low confidence -> False
    NEVER raises — returns False on any failure.
    """
    try:
        decision = await _browse_decision(user_message, browser_mgr, model_name)
        if decision.mode == "answer":
            return False
        if decision.confidence >= 0.6:
            return True
        return False
    except Exception:
        return False

# ── call_llm ──────────────────────────────────────────────────────────

def _parse_llm_response(raw: str) -> dict:
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip())
    raw = re.sub(r"\s*```$", "", raw.strip())
    raw = raw.strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and "tool" in parsed:
            return parsed
    except Exception:
        pass
    match = re.search(r"\{.*?\}", raw, re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group())
            if isinstance(parsed, dict) and "tool" in parsed:
                return parsed
        except Exception:
            pass
    return {"tool": "done", "params": {
        "result": f"Agent received unparseable response: {raw[:300]}",
        "confidence": "low",
    }}

async def call_llm(
    messages: list[dict],
    browser_mgr: Any,
    cancel_token: asyncio.Event | None = None,
    model_name: str | None = None,
) -> dict:
    if cancel_token and cancel_token.is_set():
        return {"tool": "done", "params": {"result": "Cancelled by operator.", "confidence": "low"}}

    cfg = browser_mgr.config
    combined = messages[0]["content"] + "\n\n---\n\n" + messages[1]["content"]
    raw = None

    # Telemetry timers (Task 8): measure where call_llm's wall-time goes.
    _t_call_start = time.time()
    _t_subproc = None   # seconds spent in session-create + subprocess run
    _t_poll = None      # seconds spent polling for the response
    _t_inference = None # seconds for the inline HTTP-direct round-trip (C0)
    _llm_path = None    # which path produced the answer (C0/C/A/B)
    _prompt_chars = len(combined)

    # ── PATH C0: OpenCode HTTP-direct (FAST PRIMARY) ──────────────────
    # POST /session/{id}/message returns the assistant text inline in ~3-5s with
    # NO opencode.exe subprocess and NO >=2s poll loop — ~3-4x faster than the
    # legacy subprocess path (measured: 12.5s/step -> ~4s/step). On a transient
    # transport error we fall through to the subprocess path below; on a
    # ProviderAuthError (dead provider / no key) we skip straight to A/B since
    # the subprocess would fail identically.
    opencode_url = getattr(cfg, "agent_opencode_url", "http://localhost:4099")
    _skip_subprocess = False
    try:
        from .opencode_client import OpenCodeClient, ProviderAuthError, OpenCodeClientError
        _client = OpenCodeClient.from_config(cfg, model_name)
        raw = await _client.reason(messages[0]["content"], messages[1]["content"], timeout=45)
        # HTTP-direct: no subprocess, no poll loop. The whole call IS one inline
        # POST round-trip (model inference), so attribute it to inference, not
        # the legacy subproc/poll buckets (which are 0 on this path).
        _t_subproc = 0.0
        _t_poll = 0.0
        _t_inference = time.time() - _t_call_start
        _llm_path = "C0"
    except ProviderAuthError as e:
        logger.warning("OpenCode HTTP-direct provider failure (%s) — skipping to fallback LLM.", e)
        raw = None
        _skip_subprocess = True  # subprocess uses the same provider; don't retry it
    except OpenCodeClientError as e:
        logger.info("OpenCode HTTP-direct unavailable (%s) — trying subprocess path.", e)
        raw = None
    except Exception as e:
        logger.info("OpenCode HTTP-direct error (%s) — trying subprocess path.", e)
        raw = None

    # ── PATH C: OpenCode subprocess (FALLBACK) ────────────────────────
    # Legacy path: create session via REST, dispatch via opencode.exe run
    # subprocess, then poll REST. Slow (~8.4s spawn overhead) — only used if the
    # fast HTTP-direct path above didn't produce an answer.
    _try_subprocess = raw is None and not _skip_subprocess
    if _try_subprocess:
      try:
        active_model = model_name or getattr(cfg, "agent_opencode_model", "") or "opencode/big-pickle"
        server_pass = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
        opencode_exe = os.environ.get(
            "OPENCODE_EXE",
            r"C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai\node_modules\opencode-windows-x64\bin\opencode.exe",
        )

        # Step C1: Create session via REST
        session_payload = json.dumps({"model": active_model}).encode("utf-8")
        session_req = urllib.request.Request(
            f"{opencode_url}/session",
            data=session_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if server_pass:
            auth_bytes = base64.b64encode(f"opencode:{server_pass}".encode()).decode()
            session_req.add_header("Authorization", f"Basic {auth_bytes}")
        resp = await _async_urlopen(session_req, timeout=5)
        with resp:
            session_data = json.loads(resp.read())
        session_id = session_data.get("id")
        if not session_id:
            raise RuntimeError(f"OpenCode /session returned no id: {session_data}")

        # Step C2: Dispatch via opencode.exe run subprocess
        import asyncio as _asyncio
        proc_args = [
            opencode_exe, "run", combined,
            "--model", active_model,
            "--session", session_id,
            "--attach", opencode_url,
        ]
        if server_pass:
            proc_args += ["--password", server_pass]

        env = os.environ.copy()
        if server_pass:
            env.pop("OPENCODE_SERVER_PASSWORD", None)

        proc = await _asyncio.create_subprocess_exec(
            *proc_args,
            env=env,
            stdin=_asyncio.subprocess.DEVNULL,  # else opencode.exe blocks on a TTY/stdin
            stdout=_asyncio.subprocess.PIPE,
            stderr=_asyncio.subprocess.PIPE,
        )

        try:
            if cancel_token:
                async def _wait_proc():
                    return await proc.communicate()
                async def _wait_cancel():
                    await cancel_token.wait()
                    return None, None
                done_tasks, pending_tasks = await _asyncio.wait(
                    [_asyncio.create_task(_wait_proc()),
                     _asyncio.create_task(_wait_cancel())],
                    timeout=60,
                    return_when=_asyncio.FIRST_COMPLETED,
                )
                for t in pending_tasks:
                    t.cancel()
                    try: await t
                    except _asyncio.CancelledError: pass
                if cancel_token.is_set():
                    try: proc.kill()
                    except Exception: pass
                    return {"tool": "done", "params": {
                        "result": "Cancelled by operator.", "confidence": "low"}}
                stdout, stderr = None, None
                for task in done_tasks:
                    result = task.result()
                    if result is not None:
                        stdout, stderr = result
                        break
                if stdout is None:
                    raise _asyncio.TimeoutError()
            else:
                stdout, stderr = await _asyncio.wait_for(proc.communicate(), timeout=60)
        except _asyncio.TimeoutError:
            try: proc.kill()
            except Exception: pass
            raise RuntimeError("OpenCode subprocess timed out after 60s")

        if proc.returncode != 0:
            err_text = stderr.decode("utf-8", errors="replace").strip()[:200] if stderr else ""
            raise RuntimeError(f"OpenCode subprocess exited {proc.returncode}: {err_text}")

        _t_subproc = time.time() - _t_call_start   # session-create + subprocess
        _t_poll_start = time.time()

        # Step C3: Poll GET /session/{id}/message for response
        get_req = urllib.request.Request(
            f"{opencode_url}/session/{session_id}/message",
            method="GET",
        )
        if server_pass:
            auth_bytes = base64.b64encode(f"opencode:{server_pass}".encode()).decode()
            get_req.add_header("Authorization", f"Basic {auth_bytes}")

        MAX_AGENT_POLLS = 30
        AGENT_POLL_INTERVAL = 2.0
        for poll_attempt in range(1, MAX_AGENT_POLLS + 1):
            await asyncio.sleep(AGENT_POLL_INTERVAL)
            if cancel_token and cancel_token.is_set():
                return {"tool": "done", "params": {
                    "result": "Cancelled by operator.", "confidence": "low"}}
            resp = await _async_urlopen(get_req, timeout=5)
            with resp:
                msgs = json.loads(resp.read())
            last_text = ""
            finished = False
            for msg in msgs:
                info = msg.get("info", {})
                if info.get("role") != "assistant":
                    continue
                for part in msg.get("parts", []):
                    if part.get("type") == "text":
                        last_text = part.get("text", "")
                    if part.get("type") == "step-finish":
                        finished = True
            if last_text and finished:
                raw = last_text
                _t_poll = time.time() - _t_poll_start
                _llm_path = "C"
                logger.debug("OpenCode agent decision received after %ds", poll_attempt * AGENT_POLL_INTERVAL)
                break
            if poll_attempt == MAX_AGENT_POLLS:
                raise RuntimeError(f"OpenCode polling timed out after {MAX_AGENT_POLLS * AGENT_POLL_INTERVAL}s")
      except Exception as path_c_err:
        logger.warning("Path C (OpenCode subprocess) failed: %s. Trying Path A.", path_c_err)
        raw = None

    # ── PATH A: Direct API key ────────────────────────────────────────
    if raw is None and hasattr(cfg, "agent_llm_api_key") and cfg.agent_llm_api_key and \
       hasattr(cfg, "agent_llm_api_url") and cfg.agent_llm_api_url:
        try:
            payload = {"messages": messages, "max_tokens": 512, "temperature": 0}
            if cfg.agent_llm_model:
                payload["model"] = cfg.agent_llm_model
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                cfg.agent_llm_api_url, data=body,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {cfg.agent_llm_api_key}",
                },
                method="POST",
            )
            resp = await _async_urlopen(req, timeout=30)
            with resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw = data["choices"][0]["message"]["content"]
        except Exception as path_a_err:
            logger.warning("Path A (direct API) failed: %s. Falling back to browser LLM.", path_a_err)
            raw = None

    # ── PATH B: Browser-automated LLM (fallback) ──────────────────────
    if raw is None:
        from .browser_manager import BrowserManager  # noqa: avoid circular import
        try:
            result = await browser_mgr.query("auto", combined)
            if not result.success:
                return {"tool": "done", "params": {
                    "result": f"LLM unavailable: {result.error}", "confidence": "low"}}
            raw = re.sub(r"\n\n\*Session:.*$", "", result.response, flags=re.DOTALL).strip()
        except Exception as e:
            return {"tool": "done", "params": {
                "result": f"LLM call failed: {e}", "confidence": "low"}}

    # ── Parse response ────────────────────────────────────────────────
    if _llm_path is None and raw is not None:
        _llm_path = "A_or_B"  # answered by a fallback path, not OpenCode
    _telemetry_emit({
        "kind": "llm_call",
        "ts": _t_call_start,
        "total_s": round(time.time() - _t_call_start, 3),
        "subproc_s": round(_t_subproc, 3) if _t_subproc is not None else None,
        "poll_s": round(_t_poll, 3) if _t_poll is not None else None,
        "inference_s": round(_t_inference, 3) if _t_inference is not None else None,
        "path": _llm_path,
        "prompt_chars": _prompt_chars,
        "ok": raw is not None,
    })
    return _parse_llm_response(raw or "")

# ── Tool handler functions ────────────────────────────────────────────

async def _tool_navigate(page: Any, params: dict) -> str:
    url = params.get("url", "")
    if not url:
        return "ERROR: navigate missing url param"
    await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(1.5)
    return f"navigated to {url}"

async def _tool_click(page: Any, params: dict) -> str:
    ref = params.get("ref", "")
    if not ref:
        return "ERROR: click missing ref param"
    locator = page.locator(f'[data-agent-ref="{ref}"]')
    count = await locator.count()
    if count == 0:
        return f"ERROR: ref {ref} not found \u2014 page may have changed, re-snapshot needed"
    await locator.first.scroll_into_view_if_needed()
    await locator.first.click()
    await asyncio.sleep(0.8)
    return f"clicked {ref}"

async def _tool_type(page: Any, params: dict) -> str:
    ref = params.get("ref", "")
    text = params.get("text", "")
    if not ref:
        return "ERROR: type missing ref param"
    locator = page.locator(f'[data-agent-ref="{ref}"]')
    count = await locator.count()
    if count == 0:
        return f"ERROR: ref {ref} not found"
    await locator.first.click()
    await locator.first.fill("")
    await page.keyboard.insert_text(text)
    await asyncio.sleep(0.5)
    return f"typed into {ref}"

async def _tool_type_and_submit(page: Any, params: dict) -> str:
    ref = params.get("ref", "")
    text = params.get("text", "")
    if not ref:
        return "ERROR: type missing ref param"
    locator = page.locator(f'[data-agent-ref="{ref}"]')
    count = await locator.count()
    if count == 0:
        return f"ERROR: ref {ref} not found"
    await locator.first.click()
    await locator.first.fill("")
    await page.keyboard.insert_text(text)
    await asyncio.sleep(0.5)
    await page.keyboard.press("Enter")
    await asyncio.sleep(1.5)
    return f"typed and submitted in {ref}"

async def _tool_scroll(page: Any, params: dict) -> str:
    direction = params.get("direction", "down")
    amount = int(params.get("amount", 500))
    px = -abs(amount) if direction == "up" else abs(amount)
    await page.evaluate(f"window.scrollBy(0, {px})")
    await asyncio.sleep(0.5)
    return f"scrolled {direction} {amount}px"

async def _tool_noop(page: Any, params: dict) -> str:
    return ""

async def _tool_press(page: Any, params: dict) -> str:
    key = params.get("key", "Enter")
    await page.keyboard.press(key)
    return f"Pressed {key}"


TOOLS: dict[str, ToolDefinition] = {
    "navigate": ToolDefinition(
        name="navigate",
        description='Navigate to a URL. Params: {"url": "https://..."}.',
        handler=_tool_navigate,
    ),
    "click": ToolDefinition(
        name="click",
        description='Click an element by ref. Params: {"ref": "e3"}.',
        handler=_tool_click,
    ),
    "type": ToolDefinition(
        name="type",
        description='Type text into an element. Params: {"ref": "e5", "text": "query"}.',
        handler=_tool_type,
    ),
    "type_and_submit": ToolDefinition(
        name="type_and_submit",
        description='Type and press Enter. Params: {"ref": "e5", "text": "query"}.',
        handler=_tool_type_and_submit,
    ),
    "scroll": ToolDefinition(
        name="scroll",
        description='Scroll the page. Params: {"direction": "down", "amount": 500}.',
        handler=_tool_scroll,
    ),
    "press": ToolDefinition(
        name="press",
        description='Press a keyboard key. Params: {"key": "Enter"}.',
        handler=_tool_press,
    ),
    "extract": ToolDefinition(
        name="extract",
        description="Extract page content as text. Params: {}.",
        handler=_tool_noop,
    ),
    "done": ToolDefinition(
        name="done",
        description='Finish task with result. Params: {"result": "...", "confidence": "high|medium|low"}.',
        handler=_tool_noop,
    ),
    "step_complete": ToolDefinition(
        name="step_complete",
        description="Advance to the next plan step. Params: {}.",
        handler=_tool_noop,
    ),
}


def parse_plan_step(step_str: str) -> dict | None:
    s = step_str.lower().strip()
    # Remove numbering like "1. ", "step 1: ", etc.
    s = re.sub(r"^(?:step\s*\d+\s*[:\-\.]\s*|\d+\s*[:\-\.]\s*)", "", s).strip()
    
    # Pattern: navigate to/open/go to <url>
    m = re.search(r"(?:navigate to|open|go to|visit)\s+(https?://\S+)", s)
    if m:
        return {"type": "navigate", "url": m.group(1)}
        
    # Pattern: navigate to/open youtube
    if "youtube.com" in s or "youtube" in s:
        if "search" not in s and "click" not in s and "play" not in s:
            return {"type": "navigate", "url": "https://www.youtube.com"}
            
    # Pattern: search for <query>
    m = re.search(r"(?:search for|search|type)\s+['\"]?([^'\"]+)['\"]?", s)
    if m:
        return {"type": "search", "query": m.group(1)}
        
    # Index parsing: 1st/first, 2nd/second, etc.
    m_index = None
    if any(x in s for x in ["1st", "first"]):
        m_index = 0
    elif any(x in s for x in ["2nd", "second"]):
        m_index = 1
    elif any(x in s for x in ["3rd", "third"]):
        m_index = 2
    elif any(x in s for x in ["4th", "fourth"]):
        m_index = 3
    elif any(x in s for x in ["5th", "fifth"]):
        m_index = 4

    # Click result/video
    if any(x in s for x in ["click", "select", "open", "play"]):
        if any(x in s for x in ["video", "result", "song", "thumbnail"]):
            idx = m_index if m_index is not None else 0
            return {"type": "click_result", "index": idx}
            
    if any(x in s for x in ["extract", "get content", "scrape", "copy"]):
        return {"type": "extract"}
        
    return None


async def run_deterministic_step(page: Any, step: dict) -> dict | None:
    stype = step.get("type", "")
    if stype == "navigate":
        url = step.get("url", "")
        if url:
            return {"tool": "navigate", "params": {"url": url}}
            
    elif stype == "search":
        query = step.get("query", "")
        if query:
            selectors = [
                "input[name='search_query']",  # YouTube
                "input[name='q']",             # Google
                "textarea[name='q']",
                "input[type='search']",
                "input[placeholder*='search']",
                "input[placeholder*='Search']"
            ]
            for sel in selectors:
                try:
                    loc = page.locator(sel)
                    count = await loc.count()
                    if count > 0:
                        for i in range(count):
                            el = loc.nth(i)
                            if await el.is_visible():
                                await el.click()
                                await el.fill("")
                                await page.keyboard.insert_text(query)
                                await page.keyboard.press("Enter")
                                await asyncio.sleep(2.0)
                                return {"tool": "step_complete", "params": {}}
                except Exception:
                    continue
            
    elif stype == "click_result":
        index = step.get("index", 0)
        url_lower = page.url.lower()
        if "youtube.com" in url_lower:
            selectors = [
                "ytd-video-renderer a#video-title",
                "ytd-grid-video-renderer a#video-title",
                "a#video-title",
                "h3 a"
            ]
            for sel in selectors:
                try:
                    loc = page.locator(sel)
                    count = await loc.count()
                    if count > index:
                        visible_count = 0
                        for i in range(count):
                            el = loc.nth(i)
                            if await el.is_visible():
                                if visible_count == index:
                                    await el.click()
                                    await asyncio.sleep(2.0)
                                    return {"tool": "step_complete", "params": {}}
                                visible_count += 1
                except Exception:
                    continue
        elif "google.com" in url_lower:
            try:
                loc = page.locator("div#search a[href]:has(h3), .result__a, .tF2Cxc a")
                count = await loc.count()
                if count > index:
                    await loc.nth(index).click()
                    await asyncio.sleep(2.0)
                    return {"tool": "step_complete", "params": {}}
            except Exception:
                pass
                
    elif stype == "extract":
        return {"tool": "extract", "params": {}}
        
    return None


async def execute_action(page: Any, action: dict, cancel_token: asyncio.Event | None = None) -> str:
    """Compatibility wrapper — dispatches via TOOLS registry."""
    try:
        if cancel_token and cancel_token.is_set():
            return "CANCELLED"

        tool = action.get("tool", "")
        params = action.get("params", {})

        entry = TOOLS.get(tool)
        if entry is None or entry.handler is None:
            return f"ERROR: unknown tool '{tool}'"

        return await entry.handler(page, params)

    except Exception as e:
        return f"ERROR: {e}"

# ── Skill functions ───────────────────────────────────────────────────

async def skill_search_google(page: Any, query: str) -> str:
    await page.goto("https://www.google.com", wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(1.0)
    for sel in ["textarea[name='q']", "input[name='q']"]:
        try:
            loc = page.locator(sel)
            if await loc.count() > 0:
                await loc.first.click()
                await loc.first.fill("")
                await page.keyboard.insert_text(query)
                await page.keyboard.press("Enter")
                await asyncio.sleep(2.0)
                break
        except Exception:
            continue
    results = []
    try:
        result_links = page.locator("div#search a[href]:has(h3)")
        count = min(await result_links.count(), 5)
        for i in range(count):
            el = result_links.nth(i)
            title = (await el.locator("h3").first.inner_text(timeout=2000)).strip()
            href = await el.get_attribute("href")
            if title and href and href.startswith("http"):
                results.append(f"{i+1}. {title}\n   {href}")
    except Exception as e:
        logger.warning("search_google result extraction error: %s", e)
    if results:
        return f"Google search results for '{query}':\n" + "\n".join(results)
    return f"Searched for '{query}' \u2014 no results extracted (page may have blocked)"

async def skill_open_url(page: Any, url: str) -> str:
    await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(1.5)
    title = await page.title()
    return f"Opened {url} \u2014 title: {title}"

async def skill_extract_main_content(page: Any) -> str:
    return await extract_page_content(page)

async def skill_find_text_on_page(page: Any, query: str) -> str:
    try:
        loc = page.locator(f"text={query}")
        if await loc.count() > 0:
            parent = loc.first
            context = (await parent.inner_text(timeout=2000)).strip()[:300]
            return f"Found '{query}' on page. Context:\n{context}"
        return f"Text '{query}' not found on current page"
    except Exception as e:
        return f"ERROR finding text: {e}"

async def skill_click_search_result(page: Any, index: int) -> str:
    try:
        result_links = page.locator("div#search a[href]:has(h3), .result__a, .tF2Cxc a")
        count = await result_links.count()
        if count == 0:
            return "ERROR: No search results found on page"
        actual_index = min(index, count - 1)
        await result_links.nth(actual_index).click()
        await asyncio.sleep(1.5)
        title = await page.title()
        return f"Clicked result {index} \u2014 navigated to: {title} ({page.url})"
    except Exception as e:
        return f"ERROR clicking result {index}: {e}"

async def skill_extract_product_info(page: Any) -> str:
    result = {}
    # Try JSON-LD schema.org/Product first
    try:
        ld_data = await page.evaluate("""
            () => {
                const scripts = document.querySelectorAll('script[type="application/ld+json"]');
                for (const s of scripts) {
                    try {
                        const d = JSON.parse(s.textContent);
                        if (d['@type'] === 'Product' || (Array.isArray(d['@graph']) &&
                            d['@graph'].some(g => g['@type'] === 'Product'))) {
                            return JSON.stringify(d);
                        }
                    } catch(e) {}
                }
                return null;
            }
        """)
        if ld_data:
            parsed = json.loads(ld_data)
            if "@graph" in parsed:
                product = next((g for g in parsed["@graph"] if g.get("@type") == "Product"), {})
            else:
                product = parsed
            name = product.get("name", "")
            offers = product.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            price = offers.get("price", "") or offers.get("lowPrice", "")
            currency = offers.get("priceCurrency", "")
            availability = offers.get("availability", "").replace("https://schema.org/", "")
            if name or price:
                result["name"] = name
                result["price"] = f"{currency} {price}".strip() if price else "not found"
                result["availability"] = availability or "unknown"
                return f"Product info (from structured data):\n{json.dumps(result, indent=2)}"
    except Exception:
        pass
    # Fallback: regex price search
    try:
        body_text = await page.locator("body").inner_text(timeout=5000)
        price_matches = re.findall(r"[\$\u00a3\u20ac]\s*\d[\d,]*\.?\d*", body_text)
        if price_matches:
            result["price_candidates"] = list(set(price_matches[:5]))
            result["note"] = "Multiple price candidates found \u2014 verify manually"
            return f"Product info (heuristic extraction):\n{json.dumps(result, indent=2)}"
    except Exception:
        pass
    return await extract_page_content(page)

async def skill_scroll_and_find(page: Any, text: str, max_scrolls: int = 5) -> str:
    for i in range(max_scrolls):
        loc = page.locator(f"text={text}")
        try:
            if await loc.count() > 0:
                return f"Found '{text}' after {i} scroll(s)"
        except Exception:
            pass
        await page.evaluate("window.scrollBy(0, 800)")
        await asyncio.sleep(0.5)
    return f"Text '{text}' not found after {max_scrolls} scrolls"

# ── dispatch_skill ────────────────────────────────────────────────────

SKILLS: dict[str, ToolDefinition] = {
    "search_google": ToolDefinition(
        name="search_google",
        description='Search Google. Args: {"query": "..."}.',
        handler=lambda p, a: skill_search_google(p, a.get("query", "")),
    ),
    "open_url": ToolDefinition(
        name="open_url",
        description='Open a URL. Args: {"url": "https://..."}.',
        handler=lambda p, a: skill_open_url(p, a.get("url", "")),
    ),
    "extract_main_content": ToolDefinition(
        name="extract_main_content",
        description="Extract main article text from current page. Args: {}.",
        handler=lambda p, a: skill_extract_main_content(p),
    ),
    "find_text_on_page": ToolDefinition(
        name="find_text_on_page",
        description='Find text on current page. Args: {"query": "..."}.',
        handler=lambda p, a: skill_find_text_on_page(p, a.get("query", "")),
    ),
    "click_search_result": ToolDefinition(
        name="click_search_result",
        description='Click a search result by index. Args: {"index": 0}.',
        handler=lambda p, a: skill_click_search_result(p, int(a.get("index", 0))),
    ),
    "extract_product_info": ToolDefinition(
        name="extract_product_info",
        description="Extract product info from current page. Args: {}.",
        handler=lambda p, a: skill_extract_product_info(p),
    ),
    "scroll_and_find": ToolDefinition(
        name="scroll_and_find",
        description='Scroll and find text. Args: {"text": "...", "max_scrolls": 5}.',
        handler=lambda p, a: skill_scroll_and_find(p, a.get("text", ""), int(a.get("max_scrolls", 5))),
    ),
}

async def dispatch_skill(page: Any, name: str, args: dict, cancel_token: asyncio.Event | None = None) -> str:
    if cancel_token and cancel_token.is_set():
        return "CANCELLED"
    entry = SKILLS.get(name)
    if entry is None or entry.handler is None:
        return f"ERROR: unknown skill '{name}'"
    try:
        return await entry.handler(page, args)
    except Exception as e:
        return f"ERROR in skill '{name}': {e}"

# ── Site adapter registry ─────────────────────────────────────────────

ADAPTER_REGISTRY = {
    "google.com": {
        "domain": "google.com",
        "known_selectors": {
            "search_box": "textarea[name='q'], input[name='q']",
            "search_results": "div#search a[href]:has(h3)",
        },
        "login_required": False,
        "notes": "Use skill search_google instead of raw browser actions. Google rarely blocks.",
    },
    "wikipedia.org": {
        "domain": "wikipedia.org",
        "known_selectors": {
            "article_body": "#mw-content-text",
            "article_title": "#firstHeading",
            "featured_article": "#mp-tfa",
        },
        "login_required": False,
        "notes": "Wikipedia does not block automation. Use extract_main_content skill directly.",
    },
    "github.com": {
        "domain": "github.com",
        "known_selectors": {
            "readme": "#readme article",
            "issue_body": ".comment-body",
            "file_content": ".blob-code",
            "repo_description": "[data-pjax='#js-repo-pjax-container'] .f4",
        },
        "login_required": False,
        "notes": "Public repos accessible without login. Private repos require /web-do-login.",
    },
    "reddit.com": {
        "domain": "reddit.com",
        "known_selectors": {
            "post_content": "[data-testid='post-content']",
            "comment": "[data-testid='comment']",
        },
        "login_required": True,
        "notes": "Reddit requires login for most useful content. Use /web-do-login first.",
    },
    "amazon.com": {
        "domain": "amazon.com",
        "known_selectors": {
            "product_title": "#productTitle",
            "product_price": ".a-price .a-offscreen, #priceblock_ourprice",
            "search_box": "#twotabsearchtextbox",
        },
        "login_required": False,
        "notes": "Amazon frequently triggers Cloudflare. Use skill extract_product_info. Retry on block.",
    },
}

def get_adapter(url: str) -> dict | None:
    url_lower = url.lower()
    for domain, adapter in ADAPTER_REGISTRY.items():
        if domain in url_lower:
            return adapter
    return None

# ── plan_task ─────────────────────────────────────────────────────────

async def plan_task(
    objective: str,
    browser_mgr: Any,
    cancel_token: asyncio.Event | None = None,
) -> list[str]:
    if cancel_token and cancel_token.is_set():
        return []
    planning_prompt = [
        {
            "role": "system",
            "content": (
                "You are a task planner. Given an objective, produce a list of 3\u20135 high-level "
                "steps needed to complete it using a web browser.\n"
                "Respond with ONLY a JSON object: {\"steps\": [\"step1\", \"step2\", ...]}\n"
                "Be specific. Each step should describe one major action (navigate, search, extract, etc.)."
            ),
        },
        {
            "role": "user",
            "content": f"Objective: {objective}\n\nWhat are the steps?",
        },
    ]
    try:
        action = await call_llm(planning_prompt, browser_mgr, cancel_token)
        if action.get("tool") == "done":
            logger.warning("plan_task: LLM returned done action instead of plan \u2014 skipping plan")
            return []
        if "steps" in action:
            steps = action["steps"]
        elif "params" in action and "steps" in action.get("params", {}):
            steps = action["params"]["steps"]
        else:
            logger.warning("plan_task: unexpected response format \u2014 no plan generated")
            return []
        if isinstance(steps, list) and all(isinstance(s, str) for s in steps):
            return steps[:5]
        return []
    except Exception as e:
        logger.warning("plan_task failed (non-fatal): %s", e)
        return []

# ── web_do (main entry point) ─────────────────────────────────────────

async def web_do(
    objective: str,
    browser_mgr: Any,
    cancel_token: asyncio.Event | None = None,
    progress_cb=None,
    max_steps: int | None = None,
    model_name: str | None = None,
    resume: bool = False,
) -> str:
    max_steps = max_steps or browser_mgr.config.agent_max_steps
    time_budget = browser_mgr.config.agent_time_budget

    experience_path = browser_mgr.config.sessions_dir / "agent_experience.json"
    checkpoint_path = browser_mgr.config.sessions_dir / "agent_checkpoint.json"
    traces_dir = browser_mgr.config.downloads_dir / "agent_traces"

    async def progress(msg: str) -> None:
        if progress_cb:
            try:
                elapsed = int(time.time() - start_time)
                full_msg = f"{msg}\n   \u23f1\ufe0f {elapsed}s elapsed"
                await progress_cb(full_msg)
            except Exception:
                pass

    state = None
    if resume:
        state = load_checkpoint(checkpoint_path)

    if state:
        objective = state.get("objective", objective)
        step_start = state.get("step", 1)
        history = state.get("history", [])
        last_extract = state.get("last_extract", "")
        what_succeeded = state.get("what_succeeded", [])
        seen_states = state.get("seen_states", [])
        plan_steps = state.get("plan_steps", [])
        plan_step_idx = state.get("plan_step_index", 0)
        start_time = state.get("start_time", time.time())
        await progress(f"\u267b\ufe0f Resuming task from step {step_start} \u2014 {objective[:60]}")
        clear_checkpoint(checkpoint_path)
    else:
        step_start = 1
        history = []
        last_extract = ""
        what_succeeded = []
        seen_states = []
        plan_steps = []
        plan_step_idx = 0
        start_time = time.time()

    domain = ""
    try:
        url_match = re.search(r"https?://([^/\s]+)", objective)
        if url_match:
            domain = url_match.group(1).replace("www.", "")
        else:
            domain = ""
    except Exception:
        domain = ""

    site_notes = ""
    if domain:
        exp = load_experience(experience_path, domain)
        if exp:
            total = exp.get("success_count", 0) + exp.get("failure_count", 0)
            last_outcome = exp.get("last_outcome", "unknown")
            block_types = exp.get("block_types", [])
            if total > 0:
                site_notes = (
                    f"Site history: {exp.get('success_count',0)} successes, "
                    f"{exp.get('failure_count',0)} failures. "
                    f"Last outcome: {last_outcome}."
                )
                if block_types:
                    site_notes += f" Known blocks: {', '.join(block_types)}."

    await progress(f"\U0001f310 **{STATE_STARTING}** \u2014 {objective[:80]}")

    if not plan_steps and not resume:
        await progress(f"\U0001f5fa\ufe0f Planning task steps...")
        plan_steps = await plan_task(objective, browser_mgr, cancel_token)
        if plan_steps:
            plan_text = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(plan_steps))
            await progress(f"\U0001f4cb **Plan:**\n{plan_text}")

    page = await browser_mgr.get_agent_page(objective)

    # Attach console capture
    console_capture = ConsoleCapture(page)

    # Load persistent memory notebook
    notebook_path = browser_mgr.config.agent_notebook_path
    notebook = load_notebook(notebook_path)
    prior = notebook_lookup(notebook, objective, current_url=page.url)
    notebook_context = ""
    if prior:
        notebook_context = (
            f"\n\nNote: You have previously visited this site or a similar one. "
            f"Prior result (may be stale): {prior.get('result', '')[:300]}\n"
            f"URLs that worked: {', '.join(prior.get('good_urls', [])[:3])}\n"
            f"Last attempted: {prior.get('date', 'unknown')}"
        )
        logger.info("Notebook domain match found, prepending context")

    # Task 6: inject the most similar past *successful* plans for this domain as
    # few-shot examples (from the persistent SQLite memory). Derive a domain for
    # lookup from the objective URL, else the current page's netloc; if neither
    # yields a domain this is a cheap no-op.
    fewshot_domain = domain
    if not fewshot_domain:
        try:
            import urllib.parse as _up
            fewshot_domain = _up.urlparse(page.url).netloc.replace("www.", "")
        except Exception:
            fewshot_domain = ""
    try:
        memory_fewshot = await fetch_memory_fewshot(fewshot_domain, objective)
        if memory_fewshot:
            notebook_context += memory_fewshot
            logger.info("Injected %d past plan(s) from memory.db for domain '%s'",
                        memory_fewshot.count("Query:"), fewshot_domain)
    except Exception as e:
        logger.warning("memory.db few-shot retrieval failed: %s", e)

    trace_entries = []
    agent_ctx = AgentContext(
        page=page,
        objective=objective,
        history=history,
        notebook=notebook,
        config=browser_mgr.config,
        screenshots_dir=str(browser_mgr.config.screenshots_dir),
        console_capture=console_capture,
        cancel_token=cancel_token,
        trace_entries=trace_entries,
        what_succeeded=what_succeeded,
        last_extract=last_extract,
        seen_states=seen_states,
    )
    current_url = page.url
    outcome = "failed"

    # Task 6: record this run into the persistent SQLite memory at each exit.
    # Local closure (blueprint's record_task_run(outcome)); reads the current
    # `domain`/`plan_steps` at call time (both can evolve during the run) and
    # captures objective/start_time. Delegates to the async module wrapper so
    # the blocking sqlite3 insert runs off the event loop.
    async def _persist_run(run_outcome: str) -> None:
        try:
            await record_task_run(
                domain or current_url, objective, plan_steps,
                run_outcome, time.time() - start_time,
            )
        except Exception as e:
            logger.warning("record_task_run failed: %s", e)
        # Task 8 telemetry: one run-summary line. Captures how much of the run
        # was fast/deterministic vs paid the remote-LLM cost, and the split of
        # wall-time between LLM reasoning and everything else (page I/O, sleeps).
        _telemetry_emit({
            "kind": "run",
            "ts": start_time,
            "outcome": run_outcome,
            "objective": objective[:120],
            "domain": domain or "",
            "total_s": round(time.time() - start_time, 2),
            "steps": _tel["steps"],
            "det_steps": _tel["det_steps"],
            "llm_steps": _tel["llm_steps"],
            "llm_total_s": round(_tel["llm_total_s"], 2),
            "llm_pct_of_wall": (round(100 * _tel["llm_total_s"] / max(time.time() - start_time, 0.001), 1)),
        })

    # Task 8 telemetry accumulators (per run).
    _tel = {"steps": 0, "det_steps": 0, "llm_steps": 0, "llm_total_s": 0.0}

    # --- Loop detection & backtracking state (Task 5) -----------------------
    # We recover from navigation loops / off-topic drift by backtracking BEFORE
    # the existing seen_states 3-repeat guard (~below) can hard-fail the run.
    # NOTE on the design: the original blueprint triggered on "current URL ==
    # previous URL", but that fires on every legitimate same-page interaction
    # (typing into a search box, opening a modal, scrolling, extract — all keep
    # the URL constant). Instead we trigger on a *no-progress signature* (url +
    # title + a hash of the accessibility tree all unchanged from the prior
    # step), which is a real stuck state, OR on a blacklisted URL pattern when
    # the objective is about viewing content. State is intentionally NOT
    # persisted in the checkpoint — a resumed run cold-starts the detector so it
    # never instantly mis-flags the page it resumes on.
    backtrack_count = 0          # consecutive backtracks for the current loop
    backtrack_limit = 2
    total_backtracks = 0         # run-level cap so a pathological page can't
    total_backtrack_cap = 6      #   ping-pong forever invisibly
    prev_sig = None              # no-progress signature of the PREVIOUS step
    loop_warning = ""            # carried into the LLM system prompt this step
    force_llm_replan = False     # gates the deterministic block this step

    # Objective keywords that make /hashtag/ & /channel/ drift suspicious.
    # Word-boundary matched to avoid substring false positives (e.g. "content"
    # in "table of contents", "play" in "display").
    _CONTENT_VIEW_RE = re.compile(
        r"\b(video|watch|clip|reel|episode|movie|youtube|tiktok|stream)\b",
        re.IGNORECASE)
    _BLACKLIST_FRAGMENTS = ("/hashtag/", "/channel/")
    _is_content_objective = bool(_CONTENT_VIEW_RE.search(objective or ""))

    def _norm_url(u: str) -> str:
        return (u or "").split("#")[0].rstrip("/")

    # Save agent context cookies after the run so they persist across starts
    for step in range(step_start, max_steps + 1):
        elapsed = time.time() - start_time
        if elapsed > time_budget:
            failure_msg = f"Time budget of {time_budget:.0f}s exceeded after {step-1} steps"
            trace_entries.append(f"Step {step}: TIME BUDGET EXCEEDED")
            outcome = "failed"
            save_trace(traces_dir, trace_entries, objective, outcome)
            save_experience(experience_path, domain or current_url, outcome, "time_budget")
            await _persist_run(outcome)
            return build_failure_report(what_succeeded, failure_msg, current_url)

        if cancel_token and cancel_token.is_set():
            await progress(f"\u23f9\ufe0f **{STATE_CANCELLED}** \u2014 stopped at step {step-1}")
            trace_entries.append(f"Step {step}: CANCELLED")
            outcome = "cancelled"
            save_trace(traces_dir, trace_entries, objective, outcome)
            save_experience(experience_path, domain or current_url, outcome, None)
            await _persist_run(outcome)
            return f"Task cancelled by operator at step {step-1}.\nLast URL: {current_url}"

        block = await detect_block(page)
        if block:
            await progress(f"\U0001f6ab **{STATE_BLOCKED}** \u2014 {block}")
            screenshot_path = None
            if browser_mgr.config.agent_screenshots_enabled:
                screenshot_path = await take_error_screenshot(
                    page, browser_mgr.config.screenshots_dir, label="blocked"
                )
            trace_entries.append(f"Step {step}: BLOCK DETECTED \u2014 {block}")
            outcome = "blocked"
            save_trace(traces_dir, trace_entries, objective, outcome)
            save_experience(experience_path, domain or current_url, outcome, block)
            await _persist_run(outcome)
            report = build_failure_report(what_succeeded, block, page.url)
            if screenshot_path:
                report += f"\n\n\U0001f4f8 Screenshot: `{screenshot_path}`"
            return report

        adapter = get_adapter(page.url)
        current_site_notes = adapter["notes"] if adapter else site_notes
        if not domain and adapter:
            domain = adapter["domain"]

        if adapter and adapter.get("login_required") and not site_notes:
            await progress("\u26a0\ufe0f This site requires login. Use `/web-do-login` first if task fails.")

        await progress(f"\U0001f50d Step {step}/{max_steps} \u2014 {STATE_THINKING}")
        try:
            await inject_refs(page)
            ax = await extract_accessibility_tree(page)
        except Exception as snap_err:
            logger.warning("Step %d snapshot failed: %s", step, snap_err)
            history.append(f"snapshot failed: {snap_err}")
            trace_entries.append(f"Step {step}: SNAPSHOT FAILED \u2014 {snap_err}")
            await asyncio.sleep(1.0)
            continue

        current_url = page.url
        title = await page.title()

        if not domain:
            try:
                import urllib.parse
                parsed = urllib.parse.urlparse(current_url)
                domain = parsed.netloc.replace("www.", "")
            except Exception:
                pass

        # --- Loop detection & backtracking (Task 5) ------------------------
        # Reset per-step transient flags BEFORE evaluating, so a prior step's
        # replan flag can't leak forward.
        force_llm_replan = False
        loop_warning = ""

        # No-progress signature: same url + title + same accessibility tree as
        # the previous step => the agent did something that changed nothing.
        # (ax can be large; hash it so the signature stays small.)
        try:
            ax_hash = hashlib.sha1((ax or "").encode("utf-8", "ignore")).hexdigest()[:12]
        except Exception:
            ax_hash = str(len(ax or ""))
        progress_sig = f"{_norm_url(current_url)}|{title}|{ax_hash}"
        no_progress = prev_sig is not None and progress_sig == prev_sig

        url_blacklisted = any(frag in current_url.lower() for frag in _BLACKLIST_FRAGMENTS)
        trigger_backtrack = no_progress or (_is_content_objective and url_blacklisted)

        if trigger_backtrack and total_backtracks < total_backtrack_cap:
            if backtrack_count < backtrack_limit:
                reason = "no-progress repeat" if no_progress else f"blacklisted path ({current_url})"
                url_before = page.url
                navigated = False
                try:
                    resp = await page.go_back()
                    await asyncio.sleep(2.0)
                    after = page.url
                    # go_back returns None (no exception) when there's no
                    # history — rely on the URL actually changing, not on resp.
                    navigated = (
                        bool(after) and after != "about:blank"
                        and _norm_url(after) != _norm_url(url_before)
                    )
                except Exception as e:
                    logger.warning("[Executor] go_back failed: %s", e)
                    navigated = False

                if navigated:
                    backtrack_count += 1
                    total_backtracks += 1
                    logger.warning("[Executor] Loop or invalid page state detected. Backtracking...")
                    await progress(f"↩️ Backtracking ({backtrack_count}/{backtrack_limit}) — {reason}")
                    history.append(f"[backtrack {backtrack_count}/{backtrack_limit}] {reason}: {url_before} → {page.url}")
                    trace_entries.append(f"Step {step}: BACKTRACK ({reason})")
                    plan_step_idx = max(0, plan_step_idx - 1)
                    # Record a sentinel so the 3-repeat safety net below still
                    # sees activity even though we 'continue' past it, and clear
                    # prev_sig so the page we returned to isn't instantly
                    # re-flagged as a no-progress repeat.
                    seen_states.append(f"{page.url}|<backtrack>")
                    prev_sig = None
                    continue
                # go_back unusable (no history / about:blank / no move) — don't
                # spin; fall through to forcing an LLM replan instead.
                logger.info("[Executor] go_back unusable; forcing LLM replan.")

            # Within-objective backtrack budget exhausted (or go_back unusable):
            # hand control to the frontier LLM with an explicit recovery hint.
            loop_warning = (
                "\n⚠️ WARNING: The agent got stuck in a navigation loop/invalid "
                "state and backtracked multiple times. Please revise your plan or choose "
                "different selectors. Do NOT call done merely because the page repeated — "
                "that repeat IS the problem to escape; pick a concretely different "
                "navigation or action.\n"
            )
            force_llm_replan = True
            backtrack_count = 0

        state_sig = f"{current_url}|{title}"
        if len(seen_states) >= 2 and seen_states[-1] == state_sig and seen_states[-2] == state_sig:
            failure_msg = f"Stuck in loop \u2014 same page for 3 consecutive steps: {title}"
            trace_entries.append(f"Step {step}: STUCK LOOP")
            outcome = "failed"
            save_trace(traces_dir, trace_entries, objective, outcome)
            save_experience(experience_path, domain, outcome, "stuck_loop")
            await _persist_run(outcome)
            return build_failure_report(what_succeeded, failure_msg, current_url)
        seen_states.append(state_sig)
        # Record this step's no-progress signature for the NEXT step's detector.
        prev_sig = progress_sig

        save_checkpoint(checkpoint_path, {
            "objective": objective, "step": step, "history": history,
            "last_extract": last_extract, "what_succeeded": what_succeeded,
            "seen_states": seen_states, "plan_steps": plan_steps,
            "plan_step_index": plan_step_idx, "start_time": start_time,
        })

        # --- Deterministic local step execution (bypass LLM) --------
        # force_llm_replan (Task 5) suppresses the fast path so a stuck plan
        # step hands control to the frontier LLM instead of re-running blindly.
        det_executed = False
        if plan_steps and plan_step_idx < len(plan_steps) and not force_llm_replan:
            det_label = plan_steps[plan_step_idx]
            parsed = parse_plan_step(det_label)
            if parsed:
                det_action = await run_deterministic_step(page, parsed)
                if det_action:
                    action = det_action
                    tool = action.get("tool", "unknown")
                    params = action.get("params", {})
                    det_executed = True
                    logger.info(
                        "Deterministic step %d: %s → %s",
                        plan_step_idx + 1, det_label, tool,
                    )
                    await progress(
                        f"\u26a1 Step {step}/{max_steps} \u2014 fast: {det_label}"
                    )
                    trace_entries.append(
                        f"Step {step}: DETERMINISTIC '{det_label}' \u2192 {tool}"
                    )
                    history.append(f"[fast] {det_label} \u2192 {tool}")
                    # Pre-advance plan index for actions that won't trigger
                    # step_complete (navigate, extract go through execute_action)
                    if tool not in ("step_complete",):
                        plan_step_idx += 1

        # Task 8 telemetry: count this step and which path decided it.
        _tel["steps"] += 1
        if det_executed:
            _tel["det_steps"] += 1

        if not det_executed:
            # --- Standard LLM decision path ---
            # Task 5: prepend any loop-recovery warning to the notebook context
            # so the frontier LLM sees it in the system prompt this step.
            effective_extra_context = (
                loop_warning + notebook_context if loop_warning else notebook_context
            )
            messages = build_decision_prompt(
                objective, current_url, title, ax, history,
                step, max_steps, plan_steps, plan_step_idx, current_site_notes,
                extra_context=effective_extra_context,
            )
            _t_llm = time.time()
            action = await call_llm(messages, browser_mgr, cancel_token, model_name=model_name)
            _tel["llm_steps"] += 1
            _tel["llm_total_s"] += time.time() - _t_llm
            _telemetry_emit({
                "kind": "step",
                "ts": _t_llm,
                "step": step,
                "url": current_url[:120],
                "ax_chars": len(ax or ""),
                "llm_s": round(time.time() - _t_llm, 3),
                "plan_step_idx": plan_step_idx,
            })

        tool = action.get("tool", "unknown")
        params = action.get("params", {})

        if cancel_token and cancel_token.is_set():
            await progress(f"\u23f9\ufe0f **{STATE_CANCELLED}**")
            trace_entries.append(f"Step {step}: CANCELLED after LLM call")
            outcome = "cancelled"
            save_trace(traces_dir, trace_entries, objective, outcome)
            save_experience(experience_path, domain, outcome, None)
            await _persist_run(outcome)
            return f"Task cancelled by operator at step {step}.\nLast URL: {current_url}"

        valid_tools = set(TOOLS.keys()) | {"skill"}
        if tool not in valid_tools:
            history.append(f"invalid tool '{tool}' \u2014 skipped")
            trace_entries.append(f"Step {step}: INVALID TOOL '{tool}'")
            await progress(f"\u26a0\ufe0f Step {step}/{max_steps} \u2014 invalid action received, retrying")
            continue

        if tool == "step_complete":
            if plan_steps and plan_step_idx < len(plan_steps) - 1:
                plan_step_idx += 1
                await progress(f"\u2705 Plan step done \u2014 moving to: {plan_steps[plan_step_idx]}")
                history.append(f"step_complete \u2014 advancing to plan step {plan_step_idx+1}")
                trace_entries.append(f"Step {step}: STEP_COMPLETE \u2192 plan step {plan_step_idx+1}")
            else:
                history.append("step_complete \u2014 no more plan steps")
                trace_entries.append(f"Step {step}: STEP_COMPLETE (no more plan steps)")
            await asyncio.sleep(0.2)
            continue

        if tool == "done":
            if browser_mgr.config.agent_save_cookies:
                try:
                    await browser_mgr.save_agent_cookies()
                    await browser_mgr.save_all_provider_cookies()
                except Exception:
                    pass
            result = params.get("result", "")
            confidence = params.get("confidence", "medium")
            confidence_emoji = {"high": "\U0001f7e2", "medium": "\U0001f7e1", "low": "\U0001f534"}.get(confidence, "\U0001f7e1")
            if not result and last_extract:
                result = last_extract
            if not result:
                result = f"Task completed in {step} steps but no result text was returned."
            elapsed_final = time.time() - start_time
            unique_pages = len(set(s.split("|")[0] for s in seen_states))
            summary = (
                f"{confidence_emoji} **Task complete** (confidence: {confidence})\n\n"
                f"{result}\n\n"
                f"*Visited {unique_pages} page(s) in {step} step(s), "
                f"{elapsed_final:.0f}s elapsed*"
            )
            await progress(f"\u2705 **{STATE_COMPLETED}** \u2014 {step} steps, {elapsed_final:.0f}s")
            trace_entries.append(f"Step {step}: DONE \u2014 confidence={confidence}")
            outcome = "success"
            save_trace(traces_dir, trace_entries, objective, outcome)
            save_experience(experience_path, domain, outcome, None)
            await _persist_run(outcome)
            # Save result to notebook for future runs (keyed by domain)
            try:
                good_urls = [s.split("|")[0] for s in seen_states if s.split("|")[0] not in
                             ("", "about:blank", page.url)]
                domain_key = "unknown"
                for url in [page.url] + good_urls:
                    m = re.search(r'https?://([^/]+)', url)
                    if m:
                        domain_key = m.group(1)
                        break
                for d in extract_domains_from_objective(objective):
                    if d not in notebook:
                        notebook[d] = {
                            "result": "", "good_urls": [], "confidence": "low",
                            "steps": 0, "date": "", "timestamp": 0,
                        }
                notebook[domain_key] = {
                    "result": result[:500] if len(result) > 500 else result,
                    "good_urls": list(dict.fromkeys(good_urls))[:5],
                    "confidence": confidence,
                    "steps": step,
                    "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "timestamp": time.time(),
                }
                save_notebook(notebook_path, notebook)
                logger.info("Notebook updated for domain: %s", domain_key)
            except Exception as nb_err:
                logger.warning("Failed to update notebook: %s", nb_err)
            clear_checkpoint(checkpoint_path)
            return summary

        if tool == "extract":
            await progress(f"\U0001f4c4 Step {step}/{max_steps} \u2014 {STATE_EXTRACTING}")
            last_extract = await extract_page_content(page)
            history.append(f"extract \u2192 {len(last_extract)} chars")
            what_succeeded.append(f"Extracted content from {title or current_url}")
            trace_entries.append(f"Step {step}: EXTRACT \u2014 {len(last_extract)} chars")
            await asyncio.sleep(0.2)
            continue

        if tool == "skill":
            skill_name = params.get("name", "")
            skill_args = params.get("args", {})
            await progress(f"\u2699\ufe0f Step {step}/{max_steps} \u2014 Running skill: {skill_name}")
            log_entry = await dispatch_skill(page, skill_name, skill_args, cancel_token)
            history.append(f"skill:{skill_name} {json.dumps(skill_args)} \u2192 {log_entry[:100]}")
            trace_entries.append(f"Step {step}: SKILL {skill_name} \u2192 {log_entry[:80]}")
            if log_entry.startswith("ERROR"):
                if browser_mgr.config.agent_screenshots_enabled:
                    ss = await take_error_screenshot(page, browser_mgr.config.screenshots_dir, label="action_error")
                    if ss:
                        history.append(f"screenshot saved: {ss}")
                await progress(f"\u26a0\ufe0f Step {step} \u2014 skill error: {log_entry}")
            else:
                what_succeeded.append(f"Used {skill_name} skill")
                if "extract" in skill_name or "search" in skill_name:
                    last_extract = log_entry
            await asyncio.sleep(0.2)
            continue

        action_label = {
            "navigate":        f"{STATE_NAVIGATING} to {params.get('url','')[:50]}",
            "click":           f"Clicking element {params.get('ref','')}",
            "type":            f"{STATE_SEARCHING} \u2014 typing into {params.get('ref','')}",
            "type_and_submit": f"{STATE_SEARCHING} \u2014 '{params.get('text','')[:40]}'",
            "scroll":          f"Scrolling {params.get('direction','down')}",
        }.get(tool, f"Action: {tool}")

        await progress(f"\u2699\ufe0f Step {step}/{max_steps} \u2014 {action_label}")

        log_entry = await execute_action(page, action, cancel_token)
        history.append(f"{tool} {json.dumps(params)} \u2192 {log_entry}")
        trace_entries.append(f"Step {step}: {tool} {json.dumps(params)} \u2192 {log_entry[:60]}")

        if log_entry.startswith("ERROR"):
            if browser_mgr.config.agent_screenshots_enabled:
                ss = await take_error_screenshot(page, browser_mgr.config.screenshots_dir, label="action_error")
                if ss:
                    history.append(f"screenshot saved: {ss}")
            await progress(f"\u26a0\ufe0f Step {step} \u2014 {log_entry}")
        elif log_entry == "CANCELLED":
            outcome = "cancelled"
            save_trace(traces_dir, trace_entries, objective, outcome)
            save_experience(experience_path, domain, outcome, None)
            await _persist_run(outcome)
            return f"Task cancelled by operator at step {step}.\nLast URL: {current_url}"
        else:
            if tool == "navigate":
                what_succeeded.append(f"Opened {params.get('url','')[:50]}")
            elif tool in ("type_and_submit", "type"):
                what_succeeded.append(f"Searched for '{params.get('text','')[:40]}'")
            elif tool == "click":
                what_succeeded.append(f"Clicked {params.get('ref','')} on {title}")

        await asyncio.sleep(0.2)

        if step % 3 == 0 and browser_mgr.config.agent_save_cookies:
            try:
                await browser_mgr.save_agent_cookies()
                await browser_mgr.save_all_provider_cookies()
            except Exception:
                pass

    if browser_mgr.config.agent_save_cookies:
        try:
            await browser_mgr.save_agent_cookies()
            await browser_mgr.save_all_provider_cookies()
        except Exception:
            pass
    failure_msg = f"Reached maximum {max_steps} steps without completing objective"
    screenshot_path = None
    if browser_mgr.config.agent_screenshots_enabled:
        try:
            screenshot_path = await take_error_screenshot(
                page, browser_mgr.config.screenshots_dir, label="maxsteps"
            )
        except Exception:
            pass
    trace_entries.append(f"MAX STEPS REACHED \u2014 {max_steps}")
    outcome = "failed"
    save_trace(traces_dir, trace_entries, objective, outcome)
    save_experience(experience_path, domain, outcome, None)
    await _persist_run(outcome)
    clear_checkpoint(checkpoint_path)
    report = build_failure_report(what_succeeded, failure_msg, current_url)
    if screenshot_path:
        report += f"\n\n\U0001f4f8 Screenshot: `{screenshot_path}`"
    return report
