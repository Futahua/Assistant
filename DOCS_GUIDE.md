# How docs work here — read before writing ANY doc

This project accumulated ~29 overlapping markdown/text docs across sessions
(twelve "roadmaps", three "architectures", duplicate status files, resolved
incident write-ups, plaintext secrets). That bloat actively *misled* agents —
several docs each claimed to be "the source of truth" and described the same
subsystem three different (and stale) ways.

This guide exists so it never happens again. **The rule of thumb: update the
existing canonical doc, don't create a new one.** A new `.md` is almost always
the wrong instinct.

---

## The single source of truth

**[STATUS.md](STATUS.md) is THE doc.** It holds: what the project is, what's
built/proven, what's next, and the doc map (the *only* index). Anyone — human or
agent — picking this up reads STATUS.md first and nothing else is required.

Every other doc is a **scoped reference for exactly one subsystem**, and must say
so at the top ("for current state see STATUS.md"). The full canonical set:

| Doc | Scope — the ONE thing it covers |
|-----|--------------------------------|
| `STATUS.md` | **Current state. The source of truth.** Update this, first, always. |
| `DOCS_GUIDE.md` | This file — the rules. |
| `UNIFIED_SPINE_DESIGN.md` | Spine architecture spec + build order. |
| `CURRENT-WORKFLOW.md` | Operational reference: start/stop/monitor, message + relay flow. |
| `HERMES-SETUP.md` | Windows install + troubleshooting. |
| `replication.md` | Bring the whole stack up on a new machine. |
| `REMOTE_ACCESS_SETUP.md` | Reach the Web UI from a phone. |
| `docs/notes/the-actual-vision.md` | The "why" — the north-star vision. |
| `discord/RELAY.md` | Turn-state machine + Antigravity CDP relay (subsystem). |
| `discord/agent_requirements.md` | Browser `/web-do` agent feature spec (subsystem). |

If a doc isn't in this table, it's either upstream/vendored (don't touch —
`hermes-agent/`, `hermes-webui/`, their `website/`, `RELEASE_*`, translations) or
it's bloat that should not exist.

---

## The rules (follow these and it stays clean by itself)

1. **Finished something? Update STATUS.md.** Don't write `WHAT-I-DID-TODAY.md`.
   STATUS.md's "What's done" and "What's next" are where progress lives.

2. **One source of truth per fact.** Never let two docs describe the same
   subsystem. If you're tempted to, the other doc is stale — update it in place
   or delete it. No doc may claim to be "the source of truth" except STATUS.md
   (others are "operational reference", "design spec", etc.).

3. **Don't create a new top-level doc** unless it's a genuinely new subsystem
   with no home. If you do, add it to the table above and to STATUS.md's doc map
   in the same change. A doc not in the map is invisible and will rot.

4. **Working notes live in persistent memory, not here.** The owner's memory at
   `C:\Users\admin\.claude\projects\D--LapSlop-brotherhood-Programs\memory\` is
   the canonical home for cross-session notes. `docs/notes/` is a *mirror* of it —
   don't author originals there.

5. **Plans are temporary; code is truth.** Once a plan ships, it's history. Delete
   it (the code IS the record) or, if it has lasting design rationale, move it to
   `docs/archive/` with a one-line "SHIPPED <date> — historical" header. Never
   leave a shipped plan looking like a to-do — that's what confuses the next agent.

6. **Never commit secrets to a doc.** No PINs, API keys, tokens, recovery codes in
   any `.md`/`.txt`. (This repo had a WEBUI_PIN and API keys sitting in plaintext
   planning docs — all deleted. If you must reference one, write `[REDACTED]`.)

7. **Date load-bearing claims.** "Proven 2026-06-15", "shipped", "VERIFIED" — so a
   future reader can judge staleness at a glance.

8. **When in doubt, delete — don't archive-hoard.** If the work shipped and the
   code records it, the doc is noise. Archiving everything just recreates the
   bloat one folder down. `docs/archive/` is for rare records with real future
   reference value, not a junk drawer.

---

## How to keep it self-maintaining

The clean state holds *only* if every session ends by reconciling STATUS.md with
what actually changed. Concretely, before wrapping up work that changed the
system:

- Did I build/prove/fix something? → add it to STATUS.md "What's done".
- Did that complete or reorder a "What's next" item? → update that list.
- Did I make a plan doc that's now shipped? → delete it or archive with a SHIPPED header.
- Did I touch a subsystem a scoped doc describes? → fix that doc's stale lines.

That's the whole discipline. One source of truth, updated in place, with scoped
references that point back to it. Resist the urge to add doc #30.
