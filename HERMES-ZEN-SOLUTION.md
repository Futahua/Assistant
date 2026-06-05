HERMES / ZEN MODEL ROUTING ISSUE — COMPLETE SOLUTION
=====================================================

Root Cause
----------
The issue is NOT in Hermes itself.

Your provider wiring is functioning correctly because:
- `big-pickle` returns HTTP 200
- authentication works
- routing works
- `normalize_opencode_model_id()` works
- the Zen provider profile works

That isolates the failure to the upstream model endpoint:
    deepseek-v4-flash-free

The Zen backend is returning:
    HTTP 503 Service Unavailable

That means:
- the model server is down
- overloaded
- removed
- temporarily disabled
- or quota-gated internally

This is NOT a Hermes parsing bug.


Immediate Fix (Recommended)
---------------------------
Change the default model to a known working free model.

File:
    C:\Users\admin\.hermes\config.yaml

Replace:

model:
  provider: opencode-zen
  default: opencode/deepseek-v4-flash-free

With:

model:
  provider: opencode-zen
  default: opencode/big-pickle


Why This Works
---------------
`big-pickle` already returns:
    HTTP 200

through the SAME:
- provider
- API key
- endpoint
- request path
- auth flow

So the infrastructure is confirmed healthy.


Add Automatic Fallback Logic (Best Long-Term Fix)
-------------------------------------------------
Right now Hermes hard-fails when a model returns 503.

Instead:
1. detect 5xx
2. retry
3. fallback to another model automatically

Recommended fallback order:

PRIMARY:
    opencode/deepseek-v4-flash-free

FALLBACK 1:
    opencode/big-pickle

FALLBACK 2:
    groq/llama-3.1-8b-instant


Suggested Python Patch
----------------------

In:
    hermes_cli/models.py

Add something similar:

--------------------------------------------------
FALLBACK_MODELS = [
    "opencode/big-pickle",
    "groq/llama-3.1-8b-instant",
]

def safe_completion(request_fn, model):
    try:
        return request_fn(model)
    except HTTPError as e:
        if e.response.status_code >= 500:
            for fallback in FALLBACK_MODELS:
                try:
                    print(f"Fallback -> {fallback}")
                    return request_fn(fallback)
                except Exception:
                    pass
        raise
--------------------------------------------------


Add Retry Logic
---------------
503s are often temporary overloads.

Add exponential backoff:

--------------------------------------------------
import time

for attempt in range(3):
    try:
        return call_model()
    except Exception:
        time.sleep(2 ** attempt)
--------------------------------------------------


Better Error Surfacing
----------------------
Current behavior:
- hangs
- silent timeout
- no visible explanation

Bad UX.

Instead surface:

--------------------------------------------------
Model unavailable (503):
deepseek-v4-flash-free

Automatically switched to:
big-pickle
--------------------------------------------------

This massively improves reliability perception.


How To Verify The Problem
-------------------------
Run:

GET https://opencode.ai/zen/v1/models

Check if:
    deepseek-v4-flash-free

still exists.

If missing:
- model was removed
- renamed
- deprecated

If present:
- backend likely overloaded/down


Manual CURL Test
----------------

Working:
--------------------------------------------------
curl https://opencode.ai/zen/v1/chat/completions ^
  -H "Authorization: Bearer YOUR_KEY" ^
  -H "Content-Type: application/json" ^
  -d "{\"model\":\"big-pickle\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}]}"
--------------------------------------------------

Broken:
--------------------------------------------------
curl https://opencode.ai/zen/v1/chat/completions ^
  -H "Authorization: Bearer YOUR_KEY" ^
  -H "Content-Type: application/json" ^
  -d "{\"model\":\"deepseek-v4-flash-free\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}]}"
--------------------------------------------------


Architecture Recommendation
---------------------------
Do NOT depend on a single free-tier endpoint.

Best setup:

PRIMARY:
    Groq
    - fastest
    - stable
    - generous free tier

SECONDARY:
    OpenCode Zen

TERTIARY:
    OpenRouter/OpenAI-compatible providers


Recommended Production Routing
------------------------------

FAST:
    groq/llama-3.1-8b-instant

CHEAP:
    opencode/big-pickle

SMART:
    paid DeepSeek/Gemini/Claude

AUTO FALLBACK:
    enabled


Suggested Final Config
----------------------

model:
  provider: groq
  default: groq/llama-3.1-8b-instant

fallback_models:
  - opencode/big-pickle
  - opencode/deepseek-v4-flash
  - openrouter/deepseek/deepseek-chat


Why Groq Is Better For Agent Work
---------------------------------
Agents do many rapid calls.

Groq advantages:
- extremely low latency
- reliable uptime
- good free tier
- stable API
- less random throttling than hobby endpoints

Free Zen models are more experimental and unstable.


What NOT To Waste Time Debugging
--------------------------------
Do NOT spend hours debugging:
- YAML
- normalize_opencode_model_id()
- auth headers
- request body formatting
- Hermes provider registration

Those are already proven functional by `big-pickle`.


Actual Failure Domain
---------------------
The problem exists HERE:

    OpenCode Zen backend
        ->
    deepseek-v4-flash-free deployment

not inside Hermes.


Best Final Action Plan
----------------------

1. Switch immediately to:
       opencode/big-pickle

2. Add fallback logic

3. Add retry logic

4. Add visible error reporting

5. Move primary inference to Groq

6. Treat free-tier models as unreliable


Final Diagnosis
---------------
Hermes is functioning correctly.

The failing component is:
    deepseek-v4-flash-free
on the OpenCode Zen backend.

The correct engineering solution is:
- fallback routing
- retries
- provider redundancy

NOT deeper debugging inside Hermes.
