# Project Notes

Hard-won facts and decisions captured during development, mirrored from the
assistant's working memory so the knowledge lives with the repo. Each note is a
single concern. Start with [STATUS.md](../../STATUS.md) for the big picture.

| Note | What it covers |
|------|----------------|
| [the-actual-vision.md](the-actual-vision.md) | **The North Star.** Prompt once → it researches, does the real work, ingrains skills (approve-once gate), you sleep. "Invisible complexity, not dumbed down." Reliability + memory are the skeleton. Read this to understand *why* everything else exists. |
| [skill-ingraining-verified.md](skill-ingraining-verified.md) | **Verified:** Hermes genuinely learns → persists → recalls skills across sessions (the keystone is real). The skill system, and where the approve-once gate belongs (`skills_guard`). |
| [restart-storm-root-cause.md](restart-storm-root-cause.md) | **Why agents kept dying** (solved): competing auto-restart keepers + accumulating immortal `start_all -Monitor` colliding on the Discord token. Fix = single-instance mutex + 2-strike debounce + visible guardian health light. |
| [unified-spine-plan.md](unified-spine-plan.md) | The spine: one Action/Observation contract + loop driving web/code/desktop via `reason()`. Build order, verified Hermes seam, the "one agent, any surface" milestone. |
| [webdo-latency-findings.md](webdo-latency-findings.md) | The `opencode.exe` stdin-hang bug (fixed), the 8.4s/step subprocess overhead, why local vision is the *wrong* fix. Telemetry harness + analyzer. |
| [phone-revive-recovery.md](phone-revive-recovery.md) | `!revive` from Discord, Task Scheduler watchdog + revive_watcher, the PowerShell encoding / RepetitionDuration gotchas. |
| [desktop-vision-arch-decisions.md](desktop-vision-arch-decisions.md) | DesktopAgent architecture: Ollama (not bespoke PyTorch) for vision; UIA-first hybrid + in-process input lock. |
| [hermes-memory-format.md](hermes-memory-format.md) | Hermes memory/skills conventions (§ block format, sidecar locks, context format). |
| [tri-agent-plan.md](tri-agent-plan.md) | The earlier tri-agent implementation plan context (largely superseded). |
