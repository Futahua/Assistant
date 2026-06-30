---
name: project-documentation-triage
description: >
  Triage layered project documentation to identify authoritative sources,
  superseded artifacts, and the correct reading order before implementation
  or auditing. Use when a project contains multiple overlapping docs
  (architecture plans, codebase dumps, auditor briefs, target designs) and
  you need to know which one to trust.
---

# Project Documentation Triage

## Trigger

You're dropped into a project with several documentation files covering the same domain — architecture plans, code dumps, handoff notes, target designs — and you need to determine what's current versus stale before acting on it.

Common signals:
- Multiple files in a `docs/` or `docs/`-like directory
- Files named `master`, `revised`, `final`, `target`, `current`, `latest`
- Explicit "superseded", "replaced by", "cancelled", or "now being replaced" markers inside docs
- Auditor/implementer handoff pairs (brief vs plan vs codebase dump)

## Steps

1. **List the doc inventory.** Find all markdown/text files in the docs directory. Note names, sizes, and modification dates if available.

2. **Read the newest "master" candidate first.** Start with the file that claims to be the current plan — typically named `revised_*`, `current_*`, or `master*`. Do not start with the largest file (it may be a raw code dump).

3. **Identify supersession markers.** Scan for lines like:
   - "superseded"
   - "replaced by"
   - "deleted"
   - "not implemented"
   - "cancelled"
   - Comparison tables showing "Current" vs "Target"
   
   These tell you which other docs to downgrade or skip for implementation decisions.

4. **Build the dependency map.** The authoritative doc usually contains a "what stays / gets deleted / gets created" inventory. Use it to understand file layout and priorities (P0/P1/P2/P3).

5. **Read supporting docs contextually.** Only read older docs when:
   - The current one explicitly references them for background
   - You need to understand why something was changed
   - You're auditing implementation gaps against an older brief

   Do not treat older docs as authoritative even if they contain more detailed code examples.

6. **Check for actual vs planned state.** Look for test results, status markers, and "Working"/"Broken"/"Not implemented" notes. The planned architecture may differ from the live code.

## Pitfalls

- **Largest file != authoritative.** `full_codebase.txt` is usually a raw dump for auditors, not the design doc.
- **Linear names are misleading.** `target_architecture.txt` may describe a cancelled linear pipeline.
- **Do not implement from a superseded doc.** Even if it has detailed code examples, if the current plan says "cancelled" or "replaced by", follow the current plan.
- **Read routing/integration points carefully.** The file `main.py` routing block often remains unchanged across architecture revisions — it's the stable integration seam.

## Output

After triage, you should be able to answer:
- Which doc is the current source of truth?
- Which docs are superseded and why?
- What files exist in the live codebase vs what the plan says should exist?
- What's in scope for implementation vs what's deferred?

Do not start coding until you can answer all four.
