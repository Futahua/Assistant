---
name: kanban
description: Use Hermes Kanban to coordinate multi-agent work: create/triage tasks, manage assignees, review handoffs, and orchestrate Codex/OpenCode implementation lanes. Absorbs kanban-orchestrator, kanban-worker, kanban-codex-lane. Load before creating or dispatching Kanban cards.
version: 1.0.0
author: Hermes Agent + Curator
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [kanban, multi-agent, orchestration, worktrees, codex, opencode, opencode-relay, desktop-relay]
    related_skills:
      - kanban-worker
      - kanban-orchestrator
      - kanban-codex-lane
      - requesting-code-review
      - opencode
---

# Kanban — Multi-Agent Work Queue Umbrella

Hermes Kanban is a durable SQLite-backed board for coordinating multi-profile/multi-worker collaboration. Cards persist forever, dependencies are enforced by the dispatcher, and workers exchange handoffs via `kanban_*` tools rather than `delegate_task`.

Three concerns make this umbrella:

| Concern | Absorbed skill |
|---------|---------------|
| Orchestrator routing, decomposition playbook, goal-mode cards, recovery | kanban-orchestrator |
| Worker lifecycle: workspace kinds, handoff shapes, retry diagnostics | kanban-worker |
| Codex lane: using Codex CLI as an isolated implementation lane inside a worker | kanban-codex-lane |

---

## §1 Orchestrator Routing

### When to use the board (vs. just doing the work)

Create Kanban tasks when any of the following are true:

1. **Multiple specialists** are needed (research → analysis → writing).
2. **Work should survive** a crash or restart.
3. **Human-in-the-loop** is expected.
4. **Parallelism** is useful — independent lanes can fan out.
5. **Iteration/review** is expected.
6. **Audit trail** matters — board rows persist in SQLite forever.

Otherwise use `delegate_task` or answer the user directly.

### Step 0 — Discover profiles before planning

Run `hermes profile list` and cache the result. The dispatcher silently fails
to spawn unknown assignees — the card just sits in `ready` forever.

**If no specialist fits the available profiles**, ask the user which profile to
use. Do not invent assignee names.

### Anti-temptation rules

- **Do not execute** — route; don't do the work yourself.
- **Create a Kanban card for every concrete task**.
- **Split multi-lane requests** before creating cards; one card per lane.
- **Run independent lanes in parallel** — leave them unlinked; link only true data deps.
- **Use `parents=[...]`** for dependencies at creation time — not prose like "wait for T1".
- **Tenant inheritance** — pass `tenant=os.environ.get("HERMES_TENANT")` on every `kanban_create` call.

### Decomposition playbook

1. Understand — ask clarifying questions before spawning.
2. Sketch graph out loud (lanes, parent links, assigned profiles); let the user correct it.
3. Create parent cards first, capture returned ids, include in children via `parents=[...]`.
4. Complete your own task with `metadata.task_graph` if spawned yourself.

### Common patterns

| Pattern | Shape |
|---------|-------|
| fan-out + fan-in | N research cards, one synthesis card |
| parallel impl + validate | implementer + explorer, reviewer depends on both |
| pipeline | planner → implementer → reviewer |
| same-profile queue | N independent tasks, dispatcher serializes |
| human-in-the-loop | `kanban_block`; dispatcher respawns after `/unblock` |

---

## §2 Worker Lifecycle

### Workspace kinds

| Kind | How to work |
|------|-------------|
| `scratch` | Fresh tmp dir, yours alone; GC'd when archived. |
| `dir:<path>` | Shared persistent dir; path is absolute. |
| `worktree` | Git worktree; create branch if missing, then commit. |

### Handoff shapes (kanban_complete metadata)

Coding: `changed_files`, `tests_run/tests_passed`, `decisions`.
Research: `sources_read`, `recommendation`, `benchmarks`.
Review: `pr_number`, `approval` bool, `findings` list.

### Block reasons

Bad: `"stuck"` (no context for operator).
Good: one sentence naming the specific decision; use `kanban_comment` for longer context.

### Heartbeats

Name progress (e.g. `epoch 12/50, loss 0.31`). Skip for tasks under ~2 minutes.

### Retry diagnostics

| Prior `outcome` | Response |
|-----------------|---------|
| `timed_out` | Chunk / shorten the work |
| `crashed` | Reduce memory footprint |
| `spawn_failed` | Profile issue (missing credential, bad PATH) — `kanban_block` and ask |
| `reclaimed` | Operator archived task — stop and verify |
| `blocked` | Unblock comment present — resume |

### Goal-mode cards

Pass `goal_mode=True` for open-ended / long multi-step cards. Judge evaluates
each turn against title + body (acceptance criteria). Budget: `goal_max_turns`
(default 20). Write the body as **explicit acceptance criteria**.

### Recovery

1. **Reclaim** (`hermes kanban reclaim <id>`) — abort, reset to ready.
2. **Reassign** (`--reclaim`) — switch to a different existing profile.
3. **Change model** — `hermes -p <profile> model`, then Reclaim.

### NOT to do

- Never call `delegate_task` as a substitute for `kanban_create`.
- Never call `clarify` in a worker (headless) — use `kanban_comment` + `kanban_block`.
- Never modify files outside `$HERMES_KANBAN_WORKSPACE` unless told to.
- Never claim cards you did not actually create in `kanban_complete(created_cards=[...])`.

---

## §3 Codex Lane (Isolated Implementation Lane)

### Ownership rules

Hermes always owns the Kanban lifecycle; Codex is an **input lane** only.

- Hermes owns lifecycle, acceptance, tests, safety, cleanup.
- Treat Codex diffs as untrusted until Hermes reviews them.

### When to use

Coding / refactor / test / mechanical migration with clear acceptance criteria.
Repo isolatable in a worktree. Bounded diff can be reviewed in one Hermes run.

Skip for research-only, secrets, or when direct edit is smaller/safer.

### Worktree and branch pattern

```bash
TASK_ID="${HERMES_KANBAN_TASK:-t_manual}"
REPO="/path/to/repo"
BASE="$(git -C "$REPO" rev-parse --abbrev-ref HEAD)"
SAFE_TASK="$(printf '%s' "$TASK_ID" | tr -cd '[:alnum:]_-')"
BRANCH="codex/${SAFE_TASK}/$(date -u +%Y%m%d%H%M%S)"
WORKTREE="/tmp/${SAFE_TASK}-codex-lane"

git -C "$REPO" fetch --all --prune
git -C "$REPO" worktree add -b "$BRANCH" "$WORKTREE" "$BASE"
```

Cleanup: `git worktree remove "$WORKTREE" && git branch -D "$BRANCH"`.

### Launching Codex

```python
terminal(command="codex exec --full-auto '$(cat /tmp/codex_prompt.md)'",
         workdir=WORKTREE, background=True, pty=True, notify_on_complete=True)
```

Use `codex --enable goals` for broader multi-step work.

### Reconciliation checklist

- [ ] `git status --short` shows only expected files.
- [ ] `git diff` reviewed for safety boundary changes.
- [ ] No secrets, creds, unrelated rewrites, upstream dep churn.
- [ ] Hermes ran canonical tests independently.
- [ ] `metadata.codex_lane` follows the schema below.

Outcomes: `accepted`, `partial`, `rejected`, `timed_out`.

### Codex lane metadata schema

```json
{
  "codex_lane": {
    "used": true,
    "mode": "exec | goal | skipped",
    "worktree": "/abs/path",
    "result": "accepted | rejected | partial | timed_out",
    "accepted_commits": ["<sha>"],
    "rejected_reason": "empty if accepted",
    "tests_run": [{"command": "...", "exit_code": 0, "owner": "hermes"}],
    "artifacts": ["/abs/path/to/patch-or-log"]
  }
}
```

### Kanban / OpenCode interaction

A worker can delegate code generation to OpenCode via its headless REST API
server. In non-interactive or containerized backends — or when running on
Windows (where Git-bash background processes die with the shell session) —
prefer the headless server + Python polling pattern over `terminal(opencode run ...)`.
The opencode_helper.py script already implements that pattern and shares state
with the Discord bridge. Documented in the `opencode` skill:
`references/rest-api-polling-pattern.md`.

---

## §4 Quick Reference

### Triage

Tags: `bug | feature | docs | refactor | chore`.
Priority: `p0-critical | p1-high | p2-medium | p3-low`.
Area: `auth | api | ui | ci | infra`.

### Duplicates

Close with `Duplicate of #NNN` + one-sentence same-root-cause explanation.

### Review gating

`kanban_comment` for the full handoff + `kanban_block(reason="review-required: ...")`.
Operator unblocks with `hermes kanban unblock <id>`.

### Verification checklist

- [ ] Every `parents=[A,B]` references tasks that already exist.
- [ ] Every `assignee` matches a profile from `hermes profile list`.
- [ ] Goal-mode cards have bodies written as explicit acceptance criteria.
- [ ] All blocking tasks have `kanban_comment` context before `kanban_block`.
- [ ] Codex lanes include `metadata.codex_lane` with a concrete outcome.
- [ ] Workspace kind matches the task shape (scratch / dir / worktree).
- [ ] Tenant isolation applied (prefix memory keys, pass `tenant=...`).
