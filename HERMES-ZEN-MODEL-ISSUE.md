# Zen API Model Routing Issue

## Symptom
`opencode/deepseek-v4-flash-free` returns **503 Service Unavailable** on the OpenCode Zen API (`https://opencode.ai/zen/v1`). The gateway's agent cannot generate responses — it spins until timeout, then fails silently.

## Evidence
```
POST https://opencode.ai/zen/v1/chat/completions
Authorization: Bearer sk-Capnx...
Body: {"model": "deepseek-v4-flash-free", "messages": [...]}
→ 503 (no response body)

POST https://opencode.ai/zen/v1/chat/completions
Body: {"model": "big-pickle", "messages": [...]}
→ 200 {"choices": [{"message": {"content": "..."}}]}
```

## Model Availability (as of 2026-06-03)
Working (200): `big-pickle`
Broken (503): `deepseek-v4-flash-free`
Paywalled (401 CreditsError): `deepseek-v4-flash`, `gemini-3-flash`, `gpt-5.4-mini`, `claude-*` (everything except big-pickle)

Full Zen model list at `GET https://opencode.ai/zen/v1/models` (requires API key).

## Current Config
File: `C:\Users\admin\.hermes\config.yaml`
```yaml
model:
  provider: opencode-zen
  default: opencode/deepseek-v4-flash-free
```

The `opencode/` prefix is stripped by `normalize_opencode_model_id()` in `hermes_cli/models.py:3073` before reaching the API. The bare slug `deepseek-v4-flash-free` is what gets sent.

Zen provider profile in `hermes-agent/plugins/model-providers/opencode-zen/__init__.py`:
```python
opencode_zen = ProviderProfile(
    name="opencode-zen",
    base_url="https://opencode.ai/zen/v1",
    env_vars=("OPENCODE_ZEN_API_KEY",),
)
```

Env key in `C:\Users\admin\.hermes\.env`:
```
OPENCODE_ZEN_API_KEY=sk-Capnx5OB1ldQ0q3YhKssoklNLbhySu3KbdLUkR2fOtDO78a9yHtFWok9jinspWsc
```

## Works With `big-pickle`
Changing config to `default: opencode/big-pickle` routes through the same provider and returns 200. The provider infrastructure is correct — only the specific model endpoint is down.

## Possible Causes
1. **Zen API free-tier backend down** — the deepseek free inference pod may be overloaded or removed
2. **Model renamed/decommissioned** — `deepseek-v4-flash-free` may have been replaced by a newer version on Zen's backend
3. **Free-tier rate limit exhausted** — the daily free quota for this specific model may be hit (big-pickle may have a separate quota)

## Next Steps
1. Check Zen API status page or contact OpenCode support
2. Switch default to a working free model: `opencode/big-pickle`
3. If deepseek must be used, try `deepseek-v4-flash` (requires payment method on Zen account)
4. Alternatively, switch provider to Groq (`groq/llama-3.1-8b-instant`) which already has a working key in `.env`
