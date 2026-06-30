---
name: skill-ingraining-verified
description: "VERIFIED that Hermes genuinely learns→persists→recalls skills across sessions — the keystone of the owner's \"learn once, keep forever\" vision is real, not aspirational."
metadata: 
  node_type: memory
  type: project
  originSessionId: a276fe74-4710-4763-afde-1c98ff581d9e
---

VERIFIED 2026-06-14 (the keystone of [[the-actual-vision]]): Hermes's skill-ingraining loop genuinely works end-to-end — learn from doing → persist to disk → recall & reuse in a FRESH session with zero re-learning. This is the part the owner's whole "prompt → it does it → ingrains the skill → never re-learns" dream rests on, and it is REAL, not just a claim in Hermes's description.

**Evidence:** Asked Hermes (headless, `python -m hermes_cli.main -z "..."`) to create a skill via its skill manager. Ground-truth confirmed: skill count went 99→100, a real structured `SKILL.md` (frontmatter: name/description/version/tags + body) was written to `HermesAI\.hermes\skills\spine-test-skill\`. Then a SEPARATE fresh session correctly recalled the skill by name and its details — proving cross-session persistence + recall, not just in-session memory. (Test skill deleted after; count back to 99.)

**The skill system (real, well-built):**
- `hermes-agent/skills/` — 99 skills across categories (apple, devops, email, creative, domain, ...). File-based = genuinely persistent.
- `tools/skill_manager_tool.py` — agent creates/updates/deletes skills (create/update/delete/view modes); new skills land in ~/.hermes/skills/. "Turns successful approaches into reusable procedural knowledge."
- `agent/background_review.py` — forks after a turn to auto-save skills/memory (the AUTO-learning path; learns without being told).
- `tools/skills_guard.py` + config `skills.guard_agent_created` (default OFF) — security scans agent-created skills. This is the natural home for the owner's APPROVE-ONCE gate: a new agent-created skill can be gated/scanned before it's trusted/used. Wiring the owner's "approve the first time" decision onto this guard is the concrete next step when building toward the vision.

**So:** the body (Hermes harness) stays alive (guardian, verified) AND remembers (skills, verified). The two prerequisites for the spaceship are both real. Remaining toward the vision: (1) make the auto-learn → approve-once → ingrain flow the owner's explicit loop, (2) the automatic research/collaboration loop, (3) connectors it learns once. Relates to [[the-actual-vision]], [[restart-storm-root-cause]] (the staying-alive half).
