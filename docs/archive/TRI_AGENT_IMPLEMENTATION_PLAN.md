# Tri-Agent Unified Workspace + Risograph Zine Overhaul — Implementation Plan

**Audience:** the execution agent. Every claim below was verified against the live codebase on 2026-06-12. File:line references are exact. Follow phases in order — each phase is independently shippable and testable.

---

## 0. VERIFIED GROUND TRUTH (read before writing any code)

### 0.1 ⚠️ CRITICAL DISCOVERY #1 — Hermes context is silently DEAD in both bots today

Both bots default `HERMES_HOME` to a path that **does not exist** (missing `Assistant\`):

- `discord/discord-bridge/main.py:105-107` → default `D:\LapSlop brotherhood\Programs\HermesAI\.hermes` ❌
- `discord/discord-openclaw/main.py:47` → same wrong default ❌
- Neither `discord-bridge/.env` nor `discord-openclaw/.env` sets `HERMES_HOME` (verified: bridge .env keys are DISCORD_BOT_TOKEN, CHANNEL_ID, OPENSERVER_URL, OPENCODE_EXE, OPENCODE_MODEL, OPENCODE_SERVER_USERNAME, OPENCODE_SERVER_PASSWORD, WEBUI_PIN; openclaw .env keys are DISCORD_BOT_TOKEN, CEREBRAS_*, CHANNEL_ID, OPENROUTER_API_KEY).
- The real path is `D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes` (verified: contains `memories/`, `skills/` with 99 SKILL.md files, `gateway.pid`, `SOUL.md`).
- `build_system_context()` in bridge main.py:162-235 guards every read with `os.path.exists()` → it silently builds an **empty context**. RoketPunchaBluu and FASHION have been running without memories.

**This one-line fix is the highest-value change in the entire plan.** The Gateway bot (Im Minkook / hermes-agent) already uses the correct dir (its `gateway.pid`, `gateway.lock`, `state.db` live there) — verify with `hermes doctor` but do not change it.

### 0.2 ⚠️ CRITICAL DISCOVERY #2 — internet exposure vs. full-machine explorer

`webui_server.py` (now 993 lines) was changed by a prior session: the file explorer is **full-machine** — `/api/files` with empty path enumerates all drive letters; non-empty paths are arbitrary absolute paths gated only by `is_valid_path()` (:134-139) which merely checks `Path(...).exists()`. `/api/download` serves any file on any drive. The only protection is the PIN cookie — and **`/api/login` has no rate limiting**, so a 6-digit PIN is brute-forceable over a Cloudflare Tunnel.

**USER DIRECTIVE: zero security friction on the owner's end.** No PIN rotation, no re-logins, no prompts, nothing that can ever lock the owner out. All hardening must be invisible to the owner and bite only attackers:

- **Per-IP lockout only** (0-B) — keyed on `CF-Connecting-IP`, so an attacker hammering the tunnel can never lock out the owner's phone/desktop (different IPs). Generous thresholds so even fat-fingering the PIN repeatedly never triggers it for a human.
- **Log in once per device, ever** (0-D) — year-long cookies + tokens persisted to disk. Today the owner gets logged out on every bridge restart (in-memory `AUTH_TOKENS`); that existing friction gets REMOVED.
- PIN stays `140308` per owner preference; the compensating controls above carry the load.

### 0.3 Memory file format (verified by reading the live files)

`HermesAI/.hermes/memories/` contains: `USER.md` (1,232 B), `MEMORY.md` (1,924 B), and **zero-byte sidecar lock files `USER.md.lock` and `MEMORY.md.lock`** — the lock convention already exists in the Hermes ecosystem.

Format: plain UTF-8 markdown, blocks separated by a line containing only `§`:

```
User is Discord-only, prefers concise intros, no task progress summaries.
§
User has a limited Google AI / Antigravity API key and wants it wired into...
§
...
```

Blocks can be multi-line (MEMORY.md has dated multi-paragraph entries). Join with `\n§\n`.

### 0.4 The canonical context format (replicate, don't invent)

`build_system_context()` at `discord-bridge/main.py:162-235` is the authoritative format the Web UI must replicate so all agents share one personality:

1. `## Persistent Memory (Environment & Conventions)\n` + full `MEMORY.md`
2. `## User Profile (Preferences & Identity)\n` + full `USER.md`
3. `## Available Skills (Hermes Agent)\n` + one line per skill: `- [{category}] {relpath}: {description}`
4. Sections joined with `\n\n`; mtime-cached (module globals `_LAST_MEM_MTIME` etc.).

Skill frontmatter parsing there is a **naive line parser** (`description:` / `category:` prefixes, strip quotes) — PyYAML is NOT a dependency; keep it that way.

### 0.5 Skills layout (verified)

`HermesAI/.hermes/skills/<category>/<skill>/SKILL.md` — 99 SKILL.md files across category dirs (`research`, `devops`, `productivity`, `red-teaming`, …). Skip dot-entries: `.curator_backups`, `.hub`, `.bundled_manifest`, `.curator_state`, `.usage.json`. Frontmatter sample (apple-notes):

```yaml
---
name: apple-notes
description: "Manage Apple Notes via memo CLI: create, search, edit."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [macos]
metadata:
  hermes:
    tags: [Notes, Apple, macOS, note-taking]
prerequisites:
  commands: [memo]
---
```

**There is no `category:` key** — category = first path segment under `skills/`. Some categories have a `DESCRIPTION.md` at category level.

### 0.6 Locking & atomic-write precedents already in the repo (copy these patterns)

- **Cross-process lock**: `hermes-agent/hermes_cli/auth.py:945-1018` — sidecar `.lock` file + `msvcrt.locking(fd, LK_NBLCK, 1)` with retry. **Windows quirk handled at auth.py:985-988: `msvcrt.locking` requires the lock file to be non-empty — write a byte first.** (The existing USER.md.lock files are 0 bytes; your helper must handle that.)
- **Atomic write**: `discord/state_manager.py:93-114` — `tempfile.mkstemp(dir=same_dir)` → `os.write` → `os.fsync` → `os.replace`, with PermissionError retry + exponential backoff + jitter (:147-150). Windows `os.replace` can fail transiently when another process has the file open — the retry loop is mandatory, not optional.

### 0.7 Turn state (for the Bot Network panel and future bus)

`discord/state_manager.py` (264 lines): `network_state.json` in `discord/` holds `{active_turn: user|gateway|bridge|openclaw, requester, last_updated, hop_count}`. Bot IDs: gateway=1497085263288074350, bridge=1511680739559739392, openclaw=1512128614777360454. 180s turn timeout, MAX_BOT_HOPS=4.

### 0.8 Current Web UI state (post-modification, verified)

- `webui_server.py:648` — `effective_prompt = context_prompt or prompt` inside `run_agent_workflow` is the **single chokepoint** all three execution paths share (local OpenCode / research+files direct provider / AgentRuntime). Inject context here. Slash commands (`run_command_workflow`) bypass it — that's correct, commands don't need memories.
- Auth: PIN → `secrets.compare_digest` (:336) → token in in-memory `AUTH_TOKENS`, httpOnly cookie, 401/302 on HTTP, WS close 4001. All endpoints + WS handshake gated.
- `_send_json` (:166-178) already sets `Cache-Control: no-store...` + CORS allowlist via `_apply_cors` (:151-161).
- Frontend: `app.js` (~1,300 lines, IIFE) — marked@4.3.0 + highlight.js CDN, merged send/stop button (`➔`/`■` via `applyUIStepState`), settings modal (`#settings-overlay`, localStorage `webui_settings` = `{lightTheme, researchModeDefault, providerPriority}`), file badges/upload, conversation localStorage cap 50, debounced saves, WS protocol: client→ `query|command|stop`; server→ `sync|state|answer|error`.
- `style.css` ~1,300 lines, dark-default with `body.light-theme` override; 44px touch targets; safe-area insets.
- `sw.js`: `CACHE_NAME = 'research-assistant-v2'`; asset version strings at `?v=1.2.0`.

### 0.9 Zine template (verified, read in full)

`D:\botanical-zine-assistant\src\style.css` (757 lines) and `App.tsx` (763 lines).

- Palette `:root`: `--canvas-bg:#f0ead8`, `--ink-black:#1a1a18`, `--dusty-rose:#c97b8a`, `--olive-green:#7a8c5e`, `--turmeric-saffron:#d4a853`, `--slate-periwinkle:#7b85b0`, `--aged-cream:#e8e0cc`, plus derived swatches (`--card-bg`, `--input-bg:#fffcef`, `--label-bg`, `--th-bg`, …) and compat aliases (`--neon-pink:var(--dusty-rose)` etc.).
- **Dark mode**: `body.dark-mode` swaps the same variables (canvas `#1c1c1e`, ink `#eee5cf`, …) — light/parchment is the DEFAULT. This **inverts** the current app (dark default). See migration note in Phase 3.
- Grain: `--paper-grain` = inline data-URI SVG `feTurbulence fractalNoise baseFrequency=0.65 numOctaves=3` at opacity 0.038, layered with a 12px radial-dot grid on `body` (style.css:44, :92-93).
- Brutalist reset: `* { border-radius: 0 !important; text-shadow: none !important; }` (:71-77). Circles that must stay round re-declare `border-radius:50% !important` later (:595).
- Key components: `.header-banner`, `.section-tag` (ink stamp w/ `box-shadow: 2px 2px 0 var(--dusty-rose)`), `.specimen-card` (+`.active` = saffron, `rotate(-1.2deg)`, `4px 4px 0` ink shadow), `.message-bubble-user` (dusty rose), `.message-bubble-agent` (aged cream, `rotate(-0.8deg)`), `.thinking-block` (**periwinkle console — same class name as our existing thinking block, convenient**), `.chat-input-row` with `.chat-input-label` ("INPUT") + `.chat-interactive-input` + `.execute-input-btn` ("EXECUTE", serif italic), `.meta-matrix-grid`/`.meta-bento-cell`, `.status-gauge-bar`, `.punk-drop-box`, `.status-footer-bar` (26px mono footer), `#retro-neon-toast`.
- Desktop grid: `grid-template-columns: 310px 1fr 340px; grid-template-rows: 56px 1fr 26px` (:114-121).
- Fonts: `Playfair Display`/`Lora` (serif), `Space Grotesk`/`DM Sans` (grotesque), `JetBrains Mono`/`iA Writer Mono` (mono). **Not loaded by our index.html yet — add Google Fonts links.**
- ⚠️ `App.tsx` markup is saturated with **Tailwind utility classes** (`flex`, `px-3`, `text-[10px]`, `hidden md:flex`…). Our app has no Tailwind. **Never copy class strings from App.tsx** — translate each into semantic rules in our style.css.
- ⚠️ `App.tsx` has **no mobile layout** — the user's three mobile screenshots are the mobile spec (see Phase 3.4).

---

## PHASE 0 — Critical fixes (do first, ~30 min, independently shippable)

### 0-A. Fix HERMES_HOME everywhere

1. `discord/discord-bridge/main.py:105-107` and `discord/discord-openclaw/main.py:47`: change the default to
   `r"D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes"`.
2. Append to **both** `.env` files (explicit beats default):
   ```
   HERMES_HOME=D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes
   ```
   (Remember the lesson already recorded in MEMORY.md: bridge uses `load_dotenv(override=True)`, so .env wins over inherited env — good.)
3. In both bots, add a loud startup log if the resolved path is missing:
   ```python
   if not os.path.isdir(HERMES_HOME):
       log(f"!! HERMES_HOME does not exist: {HERMES_HOME} — context injection DISABLED")
   ```
4. Verify: restart bridge, confirm log line `Hermes context loaded (N chars, ...)` at main.py:2766 reports **N > 0** (it currently reports ~0).

### 0-B. Login brute-force lockout (webui_server.py) — attacker-only by design

Design rules (the zero-friction contract):
- Keyed **per attacker IP** via `CF-Connecting-IP` — never global, so a brute-force flood can never affect the owner's devices.
- Thresholds a human can't trip: 10 wrong PINs inside 10 minutes → that IP waits 5 minutes. Nobody fat-fingers a 6-digit PIN 10 times; a bot trying 1M combos at 10/5-min-per-IP needs a botnet and years.
- A **correct** PIN always clears that IP's failure history instantly — no residual penalty.
- An already-authenticated cookie never goes near this code path (auth check precedes it).
- ⚠️ **NEVER add a localhost/LAN auth bypass** "for convenience": `cloudflared` runs on this machine and proxies all internet traffic to `127.0.0.1:5000`, so trusting local IPs would trust the entire internet. The once-per-device cookie (0-D) is the frictionless path instead.

Insert near the auth section (~line 36):

```python
import time as _time
LOGIN_FAILURES = {}           # ip -> [fail_timestamps]
LOGIN_LOCKOUT_THRESHOLD = 10  # fails within window...
LOGIN_LOCKOUT_WINDOW = 600    # ...of 10 minutes
LOGIN_LOCKOUT_SECONDS = 300   # locks that ip for 5 minutes

def _client_ip(handler):
    # Cloudflare Tunnel forwards the real client ip
    return (handler.headers.get("CF-Connecting-IP")
            or handler.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or handler.client_address[0])

def _login_locked(ip):
    now = _time.time()
    fails = [t for t in LOGIN_FAILURES.get(ip, []) if now - t < max(LOGIN_LOCKOUT_WINDOW, LOGIN_LOCKOUT_SECONDS)]
    LOGIN_FAILURES[ip] = fails
    recent = [t for t in fails if now - t < LOGIN_LOCKOUT_WINDOW]
    return len(recent) >= LOGIN_LOCKOUT_THRESHOLD and (now - max(fails)) < LOGIN_LOCKOUT_SECONDS
```

In `_handle_login` (:327): check `_login_locked(ip)` first → `self._send_json(429, {"ok": False, "error": "Too many attempts. Try again in a few minutes."})`; on wrong PIN append `_time.time()` to `LOGIN_FAILURES[ip]`; on success `LOGIN_FAILURES.pop(ip, None)`. Frontend login page: show the 429 message verbatim.

### 0-C. Hygiene

- Bump `sw.js` `CACHE_NAME` to `research-assistant-v3` and all `?v=` strings to `1.3.0` **in the same commit as any frontend change** (precedent already established at v2).
- `WEBUI_PIN` stays as-is per the owner's zero-friction directive — do not propose rotation again.

### 0-D. Zero-friction sessions: log in once per device, EVER

Current behavior is the real friction: `AUTH_TOKENS` is an in-memory set (webui_server.py:37), so **every bridge restart logs every device out** — and `start_all.ps1` restarts are routine. Fix by persisting tokens and extending the cookie to a year:

```python
# Define HERMES_HOME here in Phase 0 (Phase 1 reuses it) — see 1.1 for the value.
AUTH_TOKENS_FILE = HERMES_HOME / "webui" / "auth_tokens.json"   # .hermes/webui/ already exists; OUTSIDE the git repo
AUTH_COOKIE_MAX_AGE = 31536000  # 365 days

def _load_auth_tokens() -> dict:
    """token -> created_ts; prunes tokens older than the cookie lifetime."""
    try:
        data = json.loads(AUTH_TOKENS_FILE.read_text(encoding="utf-8"))
        now = _time.time()
        return {t: ts for t, ts in data.items() if now - ts < AUTH_COOKIE_MAX_AGE}
    except Exception:
        return {}

AUTH_TOKENS = _load_auth_tokens()   # NOTE: was a set — now a dict. `token in AUTH_TOKENS` still works.

def _save_auth_tokens():
    try:
        AUTH_TOKENS_FILE.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(AUTH_TOKENS_FILE, json.dumps(AUTH_TOKENS))
    except Exception as e:
        logger.warning("Could not persist auth tokens: %s", e)   # non-fatal: worst case = re-login after restart
```

In `_handle_login` success path: `AUTH_TOKENS[token] = _time.time()` then `_save_auth_tokens()` (replaces `AUTH_TOKENS.add(token)` at :337-338). Executor: `atomic_write_text` is defined in Phase 1.2 — if shipping 0-D before Phase 1, inline a plain `write_text` fallback or land 0-D together with Phase 1 (recommended).

Result: each device authenticates exactly once in its lifetime; restarts, redeploys, and phone reboots never show the PIN screen again. Tokens are 64-hex `secrets.token_hex(32)` — unguessable; the persisted file lives in `.hermes/` (never committed; the repo root tracks `Assistant/` so verify `.hermes` isn't tracked — `HermesAI/.hermes` contains `auth.json` etc. already, so it must already be ignored; confirm with `git check-ignore`).

---

## PHASE 1 — Backend: shared store helpers + 3 new APIs + context injection

All inside `webui_server.py` (it has no sibling-module import precedent; keep single-file to avoid package/__init__ risk).

### 1.1 Constants

```python
HERMES_HOME = Path(os.environ.get(
    "HERMES_HOME",
    r"D:\LapSlop brotherhood\Programs\Assistant\HermesAI\.hermes"))
MEMORIES_DIR = HERMES_HOME / "memories"
SKILLS_DIR = HERMES_HOME / "skills"
NETWORK_STATE_FILE = Path(__file__).resolve().parents[2] / "discord" / "network_state.json"
# parents[2] from webui/ = browser_automation/../ = discord/ — VERIFY this resolves to
# D:\...\Assistant\discord\network_state.json at runtime; if not, compute from WORKSPACE_ROOT:
# NETWORK_STATE_FILE = WORKSPACE_ROOT / "discord" / "network_state.json"
MEMORY_FILES = {"MEMORY": MEMORIES_DIR / "MEMORY.md", "USER": MEMORIES_DIR / "USER.md"}
MAX_MEMORY_FILE_BYTES = 512 * 1024
```

Use `WORKSPACE_ROOT / "discord" / "network_state.json"` — it's already correct (`WORKSPACE_ROOT` = Assistant root, webui_server.py:18).

### 1.2 Cross-process lock + atomic write (copy the two proven patterns)

```python
import contextlib
try:
    import msvcrt
except ImportError:
    msvcrt = None

@contextlib.contextmanager
def hermes_file_lock(target: Path, timeout: float = 5.0):
    """Sidecar .lock (e.g. USER.md.lock) with msvcrt byte-lock.
    Mirrors hermes-agent/hermes_cli/auth.py:945-1018 so we interoperate
    with hermes-agent's own locking. Windows quirk: msvcrt.locking needs
    a non-empty file (auth.py:985-988)."""
    lock_path = target.with_suffix(target.suffix + ".lock")
    if msvcrt and (not lock_path.exists() or lock_path.stat().st_size == 0):
        lock_path.write_text("L", encoding="utf-8")
    f = open(lock_path, "r+" if msvcrt else "a+", encoding="utf-8")
    acquired = False
    try:
        deadline = _time.time() + timeout
        while True:
            try:
                if msvcrt:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                acquired = True
                break
            except OSError:
                if _time.time() > deadline:
                    raise TimeoutError(f"Could not lock {target.name} within {timeout}s")
                _time.sleep(0.05 + random.uniform(0, 0.05))
        yield
    finally:
        if acquired and msvcrt:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        f.close()

def atomic_write_text(path: Path, text: str):
    """state_manager.py:93-114 pattern: mkstemp + fsync + os.replace, retried."""
    data = text.encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".swp")
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            _time.sleep(0.02 * (2 ** attempt) + random.uniform(0, 0.01))
    os.remove(tmp)
    raise PermissionError(f"Could not replace {path} after retries")
```

Add `import random, tempfile` at the top (tempfile/random not yet imported in webui_server.py — check).

### 1.3 Memory block parse/serialize (the `§` round-trip)

```python
import re as _re
_SECTION_SPLIT = _re.compile(r"\r?\n\s*§\s*\r?\n")

def parse_memory_blocks(raw: str) -> list[str]:
    # utf-8-sig read upstream strips a BOM if present
    blocks = [b.strip() for b in _SECTION_SPLIT.split(raw)]
    return [b for b in blocks if b]

def serialize_memory_blocks(blocks: list[str]) -> str:
    clean = [b.strip().replace("\r\n", "\n") for b in blocks if b and b.strip()]
    return "\n§\n".join(clean) + "\n"
```

**Validation rule (server-side, reject with 400):** a block may not itself contain a line that is exactly `§` — it would split into two blocks on the next read (silent corruption). Check: `any(_re.search(r"(^|\n)\s*§\s*(\n|$)", b) for b in blocks)`.

### 1.4 `/api/memories` — GET + POST (auth-gated; add to do_GET/do_POST dispatch)

GET (`path == "/api/memories"`):

```python
result = {}
for key, fpath in MEMORY_FILES.items():
    if fpath.exists():
        raw = fpath.read_text(encoding="utf-8-sig")
        result[key] = {"blocks": parse_memory_blocks(raw),
                       "mtime": fpath.stat().st_mtime}
    else:
        result[key] = {"blocks": [], "mtime": 0}
self._send_json(200, result)
```

POST body: `{"file": "USER"|"MEMORY", "blocks": [...], "expected_mtime": <float from GET>}`.

```python
key = body.get("file")
if key not in MEMORY_FILES:
    return self._send_json(400, {"error": "file must be USER or MEMORY"})
blocks = body.get("blocks")
if not isinstance(blocks, list) or not all(isinstance(b, str) for b in blocks):
    return self._send_json(400, {"error": "blocks must be a list of strings"})
# § validation (1.3); size cap
text = serialize_memory_blocks(blocks)
if len(text.encode("utf-8")) > MAX_MEMORY_FILE_BYTES:
    return self._send_json(413, {"error": "Memory file too large"})
fpath = MEMORY_FILES[key]
MEMORIES_DIR.mkdir(parents=True, exist_ok=True)
with hermes_file_lock(fpath):
    # Lost-update guard: two tabs / a bot edited since the client's GET
    current_mtime = fpath.stat().st_mtime if fpath.exists() else 0
    expected = body.get("expected_mtime")
    if expected is not None and abs(current_mtime - float(expected)) > 1e-6:
        return self._send_json(409, {"error": "File changed on disk since you loaded it. Reload and re-apply.",
                                     "mtime": current_mtime})
    # Backup before overwrite (rotation depth 1 is enough)
    if fpath.exists():
        shutil.copy2(fpath, fpath.with_suffix(".md.bak"))
    atomic_write_text(fpath, text)
self._send_json(200, {"ok": True, "mtime": fpath.stat().st_mtime})
```

(`import shutil` — already used? verify; add if missing.) Also invalidate the context cache (1.6) after a successful write.

### 1.5 `/api/skills` — GET

Walk `SKILLS_DIR`, skipping any path segment starting with `.`. For each `SKILL.md`, naive-parse frontmatter exactly like bridge main.py:215-229, plus `name:` and a tags line. Category = first path segment. Cache with a **30s TTL** (NOT directory-mtime — Windows dir mtime does not change on nested file edits; the bridge's mtime cache at main.py:177 has this latent bug, don't copy it).

```python
_SKILLS_CACHE = {"ts": 0.0, "data": None}

def scan_skills_catalog():
    if _SKILLS_CACHE["data"] is not None and _time.time() - _SKILLS_CACHE["ts"] < 30:
        return _SKILLS_CACHE["data"]
    catalog = []
    if SKILLS_DIR.is_dir():
        for root, dirs, files in os.walk(SKILLS_DIR):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            if "SKILL.md" not in files:
                continue
            rel = Path(root).relative_to(SKILLS_DIR)
            parts = rel.parts
            entry = {"path": str(rel).replace("\\", "/"),
                     "category": parts[0] if parts else "uncategorized",
                     "name": parts[-1], "description": "", "tags": [], "version": ""}
            try:
                raw = (Path(root) / "SKILL.md").read_text(encoding="utf-8-sig")
            except OSError:
                continue
            if raw.startswith("---"):
                end = raw.find("---", 3)
                if end != -1:
                    for line in raw[3:end].splitlines():
                        s = line.strip()
                        if s.startswith("description:"):
                            entry["description"] = s[12:].strip().strip('"\'')
                        elif s.startswith("name:"):
                            entry["name"] = s[5:].strip().strip('"\'')
                        elif s.startswith("version:"):
                            entry["version"] = s[8:].strip()
                        elif s.startswith("tags:"):
                            entry["tags"] = [t.strip() for t in s[5:].strip(" []").split(",") if t.strip()]
            catalog.append(entry)
    catalog.sort(key=lambda e: (e["category"], e["name"]))
    _SKILLS_CACHE.update(ts=_time.time(), data=catalog)
    return catalog
```

GET returns `{"skills": scan_skills_catalog(), "count": len(...)}`. Optional `?full=<path>` param returns one skill's full SKILL.md body (validate the path resolves under `SKILLS_DIR` — reuse the `resolved.parents` containment idiom from `validate_upload_paths` :500-514) for the collapsible doc view.

### 1.6 Context injection — `build_hermes_context()`

Replicate bridge format (0.4), mtime-cached on the two memory files + skills TTL:

```python
_HERMES_CTX = {"text": None, "mem_mtime": 0, "user_mtime": 0, "ts": 0}
MAX_CONTEXT_CHARS = 24000  # defensive cap; current real size ≈ 3KB memories + ~99 skill lines

def build_hermes_context() -> str:
    mem, usr = MEMORY_FILES["MEMORY"], MEMORY_FILES["USER"]
    m_mt = mem.stat().st_mtime if mem.exists() else 0
    u_mt = usr.stat().st_mtime if usr.exists() else 0
    if (_HERMES_CTX["text"] is not None and _HERMES_CTX["mem_mtime"] == m_mt
            and _HERMES_CTX["user_mtime"] == u_mt and _time.time() - _HERMES_CTX["ts"] < 60):
        return _HERMES_CTX["text"]
    parts = []
    if mem.exists():
        c = mem.read_text(encoding="utf-8-sig").strip()
        if c: parts.append("## Persistent Memory (Environment & Conventions)\n" + c)
    if usr.exists():
        c = usr.read_text(encoding="utf-8-sig").strip()
        if c: parts.append("## User Profile (Preferences & Identity)\n" + c)
    skills = scan_skills_catalog()
    if skills:
        lines = [f"- [{s['category']}] {s['path']}: {s['description']}" for s in skills if s["description"]]
        parts.append("## Available Skills (Hermes Agent)\n" + "\n".join(lines))
    text = "\n\n".join(parts)[:MAX_CONTEXT_CHARS]
    _HERMES_CTX.update(text=text, mem_mtime=m_mt, user_mtime=u_mt, ts=_time.time())
    return text
```

**Injection point** — `run_agent_workflow`, replacing line :648:

```python
effective_prompt = context_prompt or prompt
if inject_context:                      # new parameter, default True
    hermes_ctx = build_hermes_context()
    if hermes_ctx:
        effective_prompt = f"[Hermes System Context:\n{hermes_ctx}]\n\n{effective_prompt}"
        last_state["logs"].append(f"Hermes context injected ({len(hermes_ctx)} chars)")
```

Thread `inject_context` from the WS message: `data.get("injectContext", True)` in `ws_handler` → `handle_query_request(..., inject_context=...)` → `run_agent_workflow(...)`. Frontend sends it from a new settings toggle (Phase 2).

**Privacy — SETTLED by owner directive:** context injection defaults ON everywhere, including Research Mode where prompts reach public web LLMs (parity with FASHION, which already sends context to Cerebras/OpenRouter). The settings toggle exists as a quiet opt-out — plain label "Hermes context injection", no warning text, no confirmation prompts.

### 1.7 `/api/bots` — best-effort network status

```python
def get_bot_network_status():
    status = {"turn": None, "bots": {}, "opencode": {"online": False}}
    try:
        status["turn"] = json.loads(NETWORK_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    # gateway: pid file + liveness
    pid_file = HERMES_HOME / "gateway.pid"
    gw = {"online": False, "pid": None}
    try:
        pid = int(pid_file.read_text().strip())
        gw["pid"] = pid
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            gw["online"] = True
            ctypes.windll.kernel32.CloseHandle(h)
    except Exception:
        pass
    status["bots"]["gateway"] = gw
    # bridge: it hosts this very server — report own pid
    status["bots"]["bridge"] = {"online": True, "pid": os.getpid()}
    # openclaw: heuristic — log freshness (<5 min)
    oc_log = WORKSPACE_ROOT / "discord" / "discord-openclaw" / "openclaw.log"
    oc = {"online": False, "log_age_s": None}
    try:
        age = _time.time() - oc_log.stat().st_mtime
        oc = {"online": age < 300, "log_age_s": round(age)}
    except Exception:
        pass
    status["bots"]["openclaw"] = oc
    # opencode server (port 4099)
    try:
        import urllib.request as _rq
        _rq.urlopen(os.environ.get("OPENSERVER_URL", "http://127.0.0.1:4099"), timeout=1.5)
        status["opencode"]["online"] = True
    except Exception:
        pass
    return status
```

Cache 5s. Caveat for the executor: the bridge `online: True` is honest only when the Web UI runs embedded in the bridge (it does — `discord-bridge/main.py` starts it). The OpenCode probe may return non-200 yet still prove the port is alive — treat any response (including HTTPError) as online; only URLError/timeout = offline.

### 1.8 Phase 1 verification (write `audit/_smoke_test_phase1.py`, modeled on existing `audit/_smoke_test.py`)

1. GET /api/memories without cookie → 401; with cookie → both files, blocks > 0, mtime present.
2. **Round-trip integrity**: GET → POST the same blocks unchanged with correct expected_mtime → GET again → byte-identical blocks; `.md.bak` created.
3. POST with stale expected_mtime → 409. POST block containing a bare `§` line → 400. POST `file: "../evil"` → 400.
4. **Concurrency**: two threads POSTing simultaneously → both succeed serially or one gets a clean 409/timeout — file never corrupted (assert parse_memory_blocks succeeds and no interleaved content).
5. GET /api/skills → count == 99 (±, if user added skills), every entry has category + path; `?full=` path traversal (`..\..`) → 400/403.
6. Query injection: stub `run_agent_workflow`, send a WS query, assert the effective prompt starts with `[Hermes System Context:` and contains "## User Profile"; send `injectContext: false` → assert absent.
7. /api/login lockout: 10 wrong PINs from one (spoofed `CF-Connecting-IP`) address → 11th returns 429; a different `CF-Connecting-IP` with the correct PIN succeeds immediately (owner unaffected); correct PIN clears the failure history.
8. Session persistence: log in → assert token present in `auth_tokens.json` → simulate restart (re-import module / reload AUTH_TOKENS) → old cookie still passes `is_authorized`.
9. /api/bots → JSON with turn + 3 bots keys.

---

## PHASE 2 — Frontend: tabbed settings dashboard (works on the OLD skin — do before the reskin)

### 2.1 index.html — replace the settings modal body with tabs

```html
<div class="settings-panel">
  <div class="settings-header">
    <h2>Settings</h2>
    <button class="icon-btn" id="close-settings-btn" aria-label="Close settings">✕</button>
  </div>
  <div class="settings-tabs" role="tablist">
    <button class="settings-tab active" data-tab="general">General</button>
    <button class="settings-tab" data-tab="user">User Profile</button>
    <button class="settings-tab" data-tab="memory">System Learnings</button>
    <button class="settings-tab" data-tab="skills">Skills</button>
    <button class="settings-tab" data-tab="bots">Bot Network</button>
  </div>
  <div class="settings-body">
    <div class="settings-tab-pane active" id="tab-general"><!-- existing 3 rows + new row: Hermes context toggle --></div>
    <div class="settings-tab-pane" id="tab-user"><div class="memory-editor" id="memory-editor-USER"></div></div>
    <div class="settings-tab-pane" id="tab-memory"><div class="memory-editor" id="memory-editor-MEMORY"></div></div>
    <div class="settings-tab-pane" id="tab-skills">
      <input type="search" class="settings-input" id="skills-search" placeholder="Filter skills…">
      <div id="skills-catalog"></div>
    </div>
    <div class="settings-tab-pane" id="tab-bots"><div id="bot-network-status"></div></div>
  </div>
</div>
```

General tab gains: `Hermes context injection` switch (`settings.injectContext`, default `true`; include in every WS query message).

### 2.2 app.js — tab + editor logic (all vanilla; new functions, ~250 lines)

- `initSettingsTabs()`: click delegation on `.settings-tabs`; toggling `.active` on tab + pane. **Lazy-load per tab on first open**: `user`/`memory` → `loadMemories()`, `skills` → `loadSkills()`, `bots` → `loadBotStatus()` + 10s refresh interval while the tab is visible (clear interval on close — don't leak).
- `loadMemories()`: `fetch('/api/memories')` (handle 401 → redirect `/login`, pattern already in `loadDirectory`). Store `{blocks, mtime}` per file in module state.
- `renderMemoryEditor(key)`: one card per block — `<textarea>` (auto-grow, reuse the chat-input resize listener pattern) + per-card `Delete` button + footer `+ Add block` and `Save USER.md` buttons. Edits mutate local state only; **Save** POSTs `{file, blocks, expected_mtime}`.
  - On 409: toast "File changed on disk (a bot wrote a memory). Reloading — re-apply your edit." then `loadMemories()` + re-render. Do NOT silently overwrite.
  - On save success: update stored mtime, toast confirmation.
  - Client-side validation mirror: block containing a lone `§` line → inline error before POSTing.
  - Delete needs `confirm()` (destructive, writes to the shared brain of 3 bots).
- `loadSkills()` + `renderSkillsCatalog(filter)`: group by category; each entry = name, version badge, description; click → expand, fetch `?full=` lazily, render through the existing `formatMarkdown()` + `enhanceCodeBlocks()`. Filter input: case-insensitive match on name+description+tags, `input` event, no debounce needed at 99 items.
- `loadBotStatus()`: render 3 bot cards (name, online dot, PID/log-age) + OpenCode server card + current turn from `network_state.json` data (`active_turn`, `hop_count`, seconds since `last_updated`).
- Settings migration: `settings.injectContext ??= true`.

### 2.3 style.css — minimal tab styles now (restyled in Phase 3)

`.settings-tabs` (flex, scrollable-x on mobile), `.settings-tab` (44px min-height), `.settings-tab-pane { display:none } .settings-tab-pane.active { display:block }`, `.memory-block-card`, `.skill-entry`, `.bot-card`. Settings panel: widen to `min(640px, 100%)` and `max-height: 90dvh` — the editor needs room.

### 2.4 Phase 2 verification

Use the existing harness: `audit/_run_ui_server.py` + `.claude/launch.json` (`preview_start webui`, port 5010). Add a stub `/api/*` passthrough is NOT needed — the real handlers work against the real `.hermes` dir; just confirm the stub server module-loads the new code. Checks: tabs switch; USER tab shows the real blocks; edit a block → Save → verify on disk (`Get-Content USER.md`) → **restore it**; 409 path (touch the file between GET and POST); skills filter narrows; bots tab renders; everything ≥44px touch on mobile resize; zero console errors.

---

## PHASE 3 — Risograph Zine visual overhaul (biggest, riskiest — last)

**Strategy: re-theme, don't re-architect.** Keep our DOM/JS skeleton (it carries WS protocol, typewriter, thinking blocks, uploads, auth — all battle-tested). Port the zine *palette, textures, typography and component skins* onto our existing class names, adding zine structural elements (header banner, status footer, mobile tab bar). Copy CSS **from style.css only**; use App.tsx solely as a visual reference (its Tailwind classes don't exist here).

### 3.1 Foundations

1. **Fonts** (index.html `<head>`):
   ```html
   <link rel="preconnect" href="https://fonts.googleapis.com">
   <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
   <link href="https://fonts.googleapis.com/css2?family=Playfair+Display:ital,wght@0,700;0,900;1,700&family=Lora:ital@0;1&family=Space+Grotesk:wght@500;700&family=DM+Sans:wght@500;700&family=JetBrains+Mono:wght@400;700&display=swap" rel="stylesheet">
   ```
2. **Variables**: replace our `:root` palette with the zine `:root` block (template style.css:7-45 verbatim, including `--paper-grain` and the compat aliases) and `body.dark-mode` block (:48-68). Then **map our old var names as aliases** so 1,300 lines of existing rules keep working before incremental cleanup:
   ```css
   :root {
     /* ...zine vars... */
     --bg-primary: var(--canvas-bg); --bg-secondary: var(--aged-cream);
     --bg-tertiary: var(--card-bg);  --border-color: var(--ink-black);
     --text-primary: var(--ink-black); --text-secondary: var(--subheading-color);
     --accent-glow: var(--dusty-rose); --accent-blue: var(--slate-periwinkle);
     --accent-purple: var(--dusty-rose); --accent-red: #a84343;
     --accent-green: var(--olive-green);
   }
   ```
   This single block converts ~80% of the app on day one; per-component polish follows.
3. **Theme inversion + migration** (app.js): zine default = light parchment; dark = `body.dark-mode`. Replace `applyTheme()`:
   ```js
   function applyTheme() { document.body.classList.toggle('dark-mode', settings.theme === 'dark'); }
   // migration: settings.theme ??= (settings.lightTheme === true ? 'light' : 'dark');
   ```
   Note the migration keeps existing users on dark ("SOOT_INK") since that's what they had. Settings label: "SOOT_INK mode". **FOUC guard**: tiny inline script in `<head>` before the stylesheet applies `dark-mode` from localStorage so parchment doesn't flash.
4. **Brutalist reset**: add `* { border-radius: 0 !important; text-shadow: none !important; }` — then audit every circle: `.icon-btn`, `.send-btn`, `.slider`/`.slider:before` (switch knob), `.status-indicator::before`, `.neon-dot` stays square. Decide per element: send-btn becomes a square EXECUTE block (see 3.3); switches become square-knob zine toggles; spinner keeps `border-radius:50% !important` if circular.
5. **Grain**: body gets `background-image: var(--paper-grain), radial-gradient(var(--dot-color) 1.5px, transparent 0); background-size: auto, 12px 12px;` (template :92-93). Panels with `.padded-panel-content`-style sections get `background-image: var(--paper-grain)`.
6. **hljs theme clash**: `github-dark.min.css` looks wrong on parchment. Load BOTH `github.min.css` (id=`hljs-light`) and `github-dark.min.css` (id=`hljs-dark`) and toggle their `disabled` property in `applyTheme()`. Code block `pre` background: `var(--input-bg)` light / `#151516` dark instead of hardcoded `#0d0d0f`.
7. **PWA**: `theme-color` meta → `#f0ead8` (and update in `applyTheme()` for dark `#1c1c1e`); manifest colors if defined; bump sw CACHE_NAME `v3` + `?v=1.3.0`.

### 3.2 Desktop layout mapping (existing element → zine skin)

| Existing | Zine treatment (classes from template style.css) |
|---|---|
| `.navbar` | `.header-banner`: parchment, `border-bottom: 2.5px solid var(--ink-black)`; title becomes `.stencil-title` serif "RESEARCH_ASSISTANT" + `[TRI_AGENT_V3]` in dusty rose; right side: SOOT_INK toggle button (template App.tsx:377-390 style), clock, blinking LIVE dot |
| `.sidebar` | olive green panel (:170-178) + `.rainbow-strip` spine + `.section-tag` "[TAG_RESEARCH_LOG]"; history items become `.specimen-card`s — `[REF_xxx]` mono id = conv id suffix, `.specimen-title` = conversation title, subheading = date; `.active` = saffron + rotate(-1.2deg); bottom `.status-gauge-bar` = localStorage usage % |
| `.message.user-message .message-content` | `.message-bubble-user` (dusty rose, ink border, 3px offset shadow) + mono header row `DATA_SOURCE: AUTHOR_INPUT / timestamp` |
| `.message.agent-message .message-content` | `.message-bubble-agent` (aged cream, rotate(-0.8deg), 4px shadow, grain) + `.botanical-header-card` dashed header `RESEARCH_EXCERPT // REFERENCE_DATA / TIME_REF`; `.answer-container` typography = `.botanical-body-serif` (Playfair/Lora 15px/1.7); tables get the ink-border mono style (:387-406) |
| `.thinking-block` (ours) | the zine `.thinking-block` periwinkle console (:457-497) — same class name, near drop-in: title bar "THINKING_LOGS::CONSOLE" + STABLE badge; our `.thinking-logs-console` text → ink-on-periwinkle, `> ` prompt prefix via `.console-entry` |
| `.chat-input-form` | `.chat-input-row`: "INPUT" `.chat-input-label` band + `.chat-interactive-input` (mono, paper-cream bg) + **EXECUTE** `.execute-input-btn` (serif italic). File badges keep working above it |
| send/stop merge | EXECUTE button dual-state: running → text `■ HALT`, `background: var(--dusty-rose)`; keep `applyUIStepState` logic, only swap classes/labels. NEVER disabled (existing invariant) |
| `.ops-panel` (file explorer) | `.ops-panel` zine right rail + `.section-tag` "[TAG_FILE_MATRIX]"; file rows = thin bento cells; preview modal = aged-cream card with ink border |
| settings modal | `.settings-panel` = aged-cream card, ink border, offset shadow; tabs = zine tab blocks (active = saffron like mobile nav); memory blocks = `.meta-bento-cell`-style cards |
| toasts/system msgs | `#retro-neon-toast` style (:740-756) for transient toasts; system messages = dashed-border stamp blocks |
| scrollbars | template :96-111 (ink thumb, rose hover) |
| NEW: `.status-footer-bar` | add to index.html after `.workspace-content`: left `● SECURE DIRECTORY CONNECTED` (green dot = WS online; reuse `updateStatus()` to also update this) + `CONVERSATIONS: N ITEMS ACTIVE`; right `ZINE_MATRIX_GRID_LOCK: S-M778 / PIN_AUTH: ON|OFF`. 26px, mono, always visible (mobile too — screenshots confirm) |

Desktop grid: adopt `grid-template-columns: 310px 1fr 340px; grid-template-rows: calc(56px + env(safe-area-inset-top)) 1fr 26px` on `.app-container` at ≥1024px, replacing the flex layout. Keep the existing flex/overlay behavior at <1024px (it's the mobile base the tab system builds on).

### 3.3 Markdown/answer styling

Port `.botanical-body-serif` rules onto `.answer-container`: serif body, mono ink-border tables, blockquote = dashed-left ink rule with rose accent, `code` = `var(--label-bg)` chips. Keep `enhanceCodeBlocks()` copy buttons — restyle `.copy-code-btn` as a `.zine-action-pill` (ink block, uppercase mono, rose shadow on hover). `.file-card` → bento cell with a `.zine-action-pill` "DOWNLOAD" button.

### 3.4 Mobile layout — **the three screenshots are the spec** (≤1023px)

Structure (top→bottom): compact header (SOOT_INK toggle + LIVE_UPDATE dot) → **full-width 3-tab nav** → single visible panel → (WORKSPACE only: INPUT/EXECUTE row pinned bottom) → status footer bar.

1. New markup (index.html, inside `.main-workspace`, hidden ≥1024px):
   ```html
   <nav class="mobile-tab-nav" id="mobile-tab-nav">
     <button class="mobile-tab" data-view="archive">[ .DAT ] ARCHIVE</button>
     <button class="mobile-tab active" data-view="workspace">[ .CHAT ] WORKSPACE</button>
     <button class="mobile-tab" data-view="diag">[ .DIAG ] PROFILE</button>
   </nav>
   ```
2. CSS: `.mobile-tab` — aged-cream block, 1.5px ink border, mono uppercase 10-11px, **min-height 44px**, flex 1; `.active` = `var(--turmeric-saffron)` + 2px ink border + `box-shadow: 2px 2px 0 var(--ink-black)` (matches screenshot 1). Hidden at ≥1024px; the old hamburger/files icon buttons hidden at <1024px (tabs replace them).
3. JS `setMobileView(view)`:
   - `archive` → sidebar visible as the full panel (not an overlay): add `body.mobile-view-archive` etc. classes; CSS shows exactly one of sidebar / chat-panel / ops+diag per class. Selecting a conversation switches to `workspace` automatically (keep the existing `< 1024` check, retarget it to `setMobileView('workspace')`).
   - `diag` → a new diagnostics pane (mobile reuses it; on desktop its contents live in the right rail): live `THINKING_LOGS::CONSOLE` periwinkle block fed by the **current conversation's `state.logs`** (we already hold them — `currentStepsData`/`convo.logs`), bento cells (PROVIDER, RESEARCH MODE, STEP COUNT, ELAPSED — map of the screenshot's habitat/toxicity/family/alkaloid cells), and the bot-network mini status. Console line format: `[h:mm:ss] > MOBILE NAV: ENGAGED CONVERSATION VIEW` style — log nav events too (cheap, matches screenshots).
   - Footer + tab nav always visible; chat input only in `workspace` view.
4. Keep all existing mobile guarantees: 44px targets, `env(safe-area-inset-*)`, `dvh` heights, body `overflow:hidden` already present. **Do not copy the template's `font-size: 13px` body on mobile inputs** — iOS zooms inputs under 16px; keep `.chat-interactive-input` ≥16px on mobile.

### 3.5 Porting hazards (adversarial checklist for the executor)

1. **Tailwind**: any `className` copied from App.tsx will silently do nothing. Translate to semantic CSS.
2. **`border-radius:0 !important` global** will square the toggle-switch knobs, spinner, status dots — restyle each deliberately (square zine toggles are correct per template; circles need `!important` re-override).
3. **Inline styles in our JS** (`previewFile` modal ~40 inline style lines, file-list `li.innerHTML` styles, old `#0d0d0f` console colors in app.js + style.css) bypass CSS vars — grep app.js for `#0d0d0f`, `style.backgroundColor`, `rgba(18, 18, 20` and re-point to vars.
4. **Typewriter + rotated bubbles**: `transform: rotate(-0.8deg)` on a container that re-renders innerHTML every 25ms is fine, but `scrollToBottom` measurement jitter can occur — if jitter appears, apply rotation to an inner wrapper, not the scroll container child.
5. **`.thinking-block` name collision** is a feature (drop-in) but the zine version has no `.thinking-details` collapse — keep our Show/Hide Details toggle, restyle the button as a mono `.zine-action-pill`.
6. **Old hardcoded dark hexes** in style.css (`#121214`, `#1a1a1f`, `#0d0d0f`, `#2e2e38`) — grep and eliminate; they will look broken on parchment.
7. **Login page** is inline HTML in `webui_server.py` (LOGIN_PAGE_HTML) with its own hardcoded dark palette — restyle it to the zine theme too (parchment card, ink border, EXECUTE-style Unlock button), or it'll be a jarring first screen.
8. **Service worker**: any forgotten `?v=` bump = stale UI on the phone for days. Bump `CACHE_NAME` + every asset query string in the same commit.
9. **`maximum-scale=1.0, user-scalable=no`** in our viewport meta + 13px zine type hurts accessibility on mobile — keep base font ≥14px and inputs ≥16px.

### 3.6 Phase 3 verification

`preview_start webui` (stub harness on :5010 already exists):
1. Desktop screenshot: 3-column zine grid, header banner, footer bar, olive sidebar with specimen-style history cards.
2. Send stub query → user bubble rose / agent bubble cream+rotated; markdown table renders ink-bordered; periwinkle console; EXECUTE→`■ HALT` flip and back; typewriter + click-skip still work.
3. Toggle SOOT_INK: variables flip, hljs sheet swaps, localStorage `theme` persists, no FOUC on reload.
4. `preview_resize mobile` (375×812): 3-tab nav renders per screenshots; tab cycle ARCHIVE→WORKSPACE→DIAG shows exactly one panel; input row only in WORKSPACE; footer always visible; all touch targets ≥44px (re-run the measuring eval from the previous session); no horizontal scroll.
5. Settings dashboard (Phase 2) restyled and functional in both themes.
6. `preview_console_logs` → zero errors/warnings in the whole pass.
7. Real-device pass over the Cloudflare Tunnel on the phone (user does this; everything else is automatable).

---

## PHASE 4 — Multi-agent coordination upgrades (follow-on; spec'd, build after 0-3 ship)

These come from the community strategies the user endorsed. They touch the bots, not just the Web UI — keep them as a separate changeset.

### 4.1 File-based message bus — `HermesAI/.hermes/bus/`

- One JSON file per message: `bus/<unix_ms>_<sender>.json` → `{"id", "sender": "gateway|bridge|openclaw|webui", "recipient", "status": "idle|busy|done|error", "task", "output", "ts"}`.
- **Write atomically** (mkstemp + os.replace — state_manager pattern; never partial-read a half-written JSON).
- Consumers poll (2s) or use `watchdog` (already a bridge dependency: `discord-bridge/watchdog.py` exists — verify it's the pypi watchdog vs a custom script before reusing). Processed messages move to `bus/.archive/` (don't delete — debuggability).
- This *complements* `state_manager.py` (who holds the floor) with *what was asked/produced* (payload passing). The Web UI gets a read-only `/api/bus` view later in the Bot Network tab.

### 4.2 Command whitelist pre-hook (bridge side)

In the bridge's execution layer: parse proposed shell commands; allow-list (`git status|diff|log`, `pytest`, `python -m unittest`, `dir/ls`, …) runs immediately; anything else writes a pending-approval entry to the bus + Discord ping; deny by default after timeout. (The Antigravity relay at bridge main.py already has the per-user authorization + atomic `antigravity_in.json` pattern to copy.)

### 4.3 Self-documenting skills

Add a `/skill-save` inline command to the Web UI (reuses the existing command pipeline): takes the current conversation, asks the local OpenCode agent to distill it into SKILL.md frontmatter+body, writes to `skills/<category>/<name>/SKILL.md` (same containment validation as `?full=`), invalidates the skills cache. All three bots inherit it automatically via the shared catalog.

### 4.4 High↔low model orchestration

Already operational practice (this document is the artifact): premium model plans/audits → local OpenCode executes. Encode it as a SKILL.md ("plan-then-execute-locally") rather than code.

---

## EXECUTION ORDER & COMMIT PLAN

| # | Scope | Files | Gate |
|---|---|---|---|
| 0 | HERMES_HOME fix + attacker-only lockout + persistent sessions | 2× main.py, 2× .env, webui_server.py, sw.js | bridge log shows non-zero context; lockout smoke test; cookie survives restart |
| 1 | Store helpers + /api/memories + /api/skills + /api/bots + injection | webui_server.py | `_smoke_test_phase1.py` all green |
| 2 | Tabbed dashboard + editors (old skin) | index.html, app.js, style.css | preview pass on :5010, disk round-trip verified |
| 3 | Zine overhaul desktop + mobile tabs | style.css, index.html, app.js, webui_server.py (login page), sw.js | screenshot matrix + zero console errors + phone check |
| 4 | Bus / whitelist / skill-save | bots + webui | separate plan review before starting |

Rules for the executor: phases are sequential; never combine Phase 3 styling commits with Phase 1 logic commits (revertability); restore any memory blocks touched during testing; **never commit `.env` values**; never add security that can prompt, delay, or lock out the owner (zero-friction directive — see 0.2).

---

## SETTLED DECISIONS (owner directives — do not re-litigate)

1. **Zero security friction for the owner**: PIN stays `140308`; no rotation; no re-login (0-D persistent year-long sessions); lockout is per-attacker-IP only and can never affect the owner; no drive allow-list — full-machine explorer stays.
2. **Hermes context injection**: default ON everywhere including Research Mode (parity with FASHION, which already sends context to external APIs). The settings toggle exists for the rare opt-out, with no warnings or nag prompts.

## OPEN ITEMS FOR THE USER (decisions, not blockers)

1. Theme migration keeps current users in SOOT_INK (dark) — say the word if parchment-by-default is preferred.
