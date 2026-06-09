# Roket Browser — Multi-Step Workflows with Replanning Loop

## Goal

Let Roket decompose complex prompts into **chains of search → extract → web_llm → browse → answer** steps, with a **replanner** that re-evaluates after every few steps and decides whether to continue gathering information or produce the final answer.

## Architecture

```
Prompt
  ↓
Planner (plan_workflow) — LLM decomposes prompt into step list
  ↓
WorkflowPlan { steps: [WorkflowStep] }
  ↓
WorkflowExecutor loop:
  for each step in plan:
    execute step → store result in WorkflowContext
    if check-point reached:
      call replanner with current context
      replanner decides:
        "continue" → append more steps
        "enough" → produce final answer
  ↓
WorkflowContext { outputs: {step_id: result} }
  ↓
Final response
```

## New Dataclasses (separate file `workflow_planner.py`)

```python
@dataclass
class WorkflowStep:
    id: str                    # unique name, e.g. "search_news"
    action: str                # search | extract | browse | web_llm | answer
    params: dict               # {"query": "..."} or {"provider": "gemini", "input": "search_news"}

@dataclass
class WorkflowPlan:
    steps: list[WorkflowStep]

@dataclass
class WorkflowContext:
    outputs: dict[str, Any]    # step id → result string
```

## New File: `workflow_executor.py`

`WorkflowExecutor` class with `execute(plan) -> str` method. Loop:

1. Pop next step from plan
2. Resolve `params.input` references via `context.outputs`
3. Dispatch to handler: `search()` / `extract()` / `browse()` / `web_llm()` / `answer()`
4. Store result in `context.outputs[step.id]`
5. If check-point reached (every 2 steps, or step is `answer`), call replanner
6. Replanner returns `{"decision": "continue", "plan": [...]}` or `{"decision": "enough", "summary": "..."}`
7. If continue, append new steps to remaining steps
8. Repeat until answer or `MAX_STEPS = 8` exceeded

## Constraints (per auditor)

| Rule | Reason |
|------|--------|
| `web_llm` is text-only, no tools, no planning, no recursion | Prevents infinite loops via Gemini asking Gemini |
| `MAX_STEPS = 8` hard cap | Safety limit across all replan passes |
| `MAX_REPLANS = 3` cap | Prevents fruitless replan loops with no meaningful progress |
| Named step IDs (`"search_news"`), not `<from_step_N_result>` | Scales to branching workflows |
| Planner separate from `_browse_decision` | Different abstraction (step list vs single mode) |
| `WorkflowExecutor` separate from `TaskExecutor` | Different abstraction (plan vs mode) |
| Legacy single-mode fallback preserved | Planner failures degrade gracefully |
| `WorkflowStep`/`WorkflowPlan`/`WorkflowContext` are typed dataclasses | No raw JSON floating around |

## Replanning Rules

- Check-point frequency: every 2 steps (configurable)
- Replanner receives full `WorkflowContext` (all outputs so far)
- Replanner returns either `continue` with more steps, or `enough` with a summary
- Replanner uses the same LLM as the planner
- `MAX_STEPS = 8` counts ALL steps across ALL replan passes (prevents infinite loops)
- `MAX_REPLANS = 3` prevents fruitless replan cycles
- Replanner prompt includes current context + remaining steps + instruction to decide if enough information has been gathered
- **Deferred**: Planner confidence score (`"confidence": 0.91` alongside plan) — would gate execution vs fallback when confidence < 0.6. Not needed for v1.

## Integration in `on_message`

```python
if prompt and not message.content.startswith("/"):
    plan = await plan_workflow(prompt, browser_mgr)
    if plan:
        executor = WorkflowExecutor(browser_mgr, model_name=MODEL_NAME)
        result = await executor.execute(plan)
        await message.channel.send(result)
    else:
        # Fallback to single-mode TaskExecutor (legacy path)
        mode, result = await TaskExecutor(browser_mgr, model_name=MODEL_NAME).execute(prompt)
        ...
```

## Example Workflow

**User**: "Tìm tin tài chính hôm nay, dịch sang tiếng Việt, và tóm tắt"

| Step | Action | Input | Output |
|------|--------|-------|--------|
| 1 | `search_news` | search("world finance news June 2026") | [3 results] |
| 2 | `extract_first` | extract(result[0].url) | Article text |
| 3 | `translate` | web_llm("gemini", "Tóm tắt bằng tiếng Việt: {extract_first}") | Vietnamese summary |
| *Replan* | check context | "Do I have enough?" → yes | |
| 4 | `answer` | format final response | Done |

## Total New Code

| File | Est. Lines | 
|------|-----------|
| `workflow_planner.py` | ~80 |
| `workflow_executor.py` | ~120 |
| Modifications to `agent_controller.py` | ~30 |
| Modifications to `main.py` | ~20 |
| **Total** | **~250** |
