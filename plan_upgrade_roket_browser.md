# Roket Browser — Agent-Loop Workflow Engine

## Goal

Roket decomposes complex prompts into an agent-loop:
**decide → dispatch → observe → decide → dispatch → observe → ... → answer**

Each step, an LLM decides the next action based on all previous step outputs.

## Architecture

```
User prompt
  ↓
WorkflowContext { outputs: [], last_result, step_count }
  ↓
while step_count < MAX_STEPS (8):
  ↓
  decide_next_step(context) → WorkflowStep(action, params)
  ↓
  action == "answer" → return params.response
  ↓
  dispatch(step) → search | extract | browse | web_llm
  ↓
  context.store(result)
  ↓
  step_count++
  ↓
(loop)
```

## Dataclasses (`workflow_planner.py`)

```python
@dataclass
class WorkflowStep:
    action: str       # search | extract | browse | web_llm | answer
    params: dict

@dataclass
class WorkflowContext:
    outputs: list[str]
    last_result: str
    step_count: int
```

## Core loop (`workflow_executor.py`)

```python
async def execute(self, initial_prompt: str) -> str:
    context = WorkflowContext()
    context.last_result = initial_prompt
    while context.step_count < MAX_STEPS:
        decision = await decide_next_step(context, ...)
        context.step_count += 1
        if decision.action == "answer":
            return decision.params["response"]
        result = await self._dispatch(decision, context)
        context.outputs.append(result)
        context.last_result = result
    return context.last_result
```

## Constraints

| Rule | Reason |
|------|--------|
| `MAX_STEPS = 8` | Safety cap — prevents infinite loops |
| `web_llm` is text-only, no tools, no recursion | Prevents LLM spawning sub-agents |
| Legacy `TaskExecutor` fallback preserved | Control group for A/B comparison |

## Dispatch Handlers

| Action | Handler | Uses |
|--------|---------|------|
| `search` | `web_search()` from `search_providers.py` | DuckDuckGo/SerpAPI/Google CSE |
| `extract` | `extract_url()` from `extract.py` | HTTP fetch + markdown |
| `browse` | `web_do()` from `agent_controller.py` | Full Playwright browser agent |
| `web_llm` | `browser_mgr.query(provider, prompt)` | ChatGPT/Gemini/Claude/DeepSeek |
| `answer` | Returns `params.response` | Final output |

## Integration

```python
if not message.content.startswith("/"):
    result = await WorkflowExecutor(browser_mgr).execute(prompt)
    if result:
        await message.channel.send(result)
        return
# fallback to TaskExecutor
```

## Total New Code

| File | Lines |
|------|-------|
| `workflow_planner.py` | ~110 |
| `workflow_executor.py` | ~110 |
| Modifications to `main.py` | ~15 |
| **Total** | **~235** |
