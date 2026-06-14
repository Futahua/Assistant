# Project Notes

Hard-won facts and decisions captured during development, mirrored from the
assistant's working memory so the knowledge lives with the repo. Each note is a
single concern. Start with [STATUS.md](../../STATUS.md) for the big picture.

| Note | What it covers |
|------|----------------|
| [unified-spine-plan.md](unified-spine-plan.md) | The current build: one Action/Observation contract + loop driving web/code/desktop via `reason()`. Build order, verified Hermes seam, the milestone, the team-of-engineers north star. |
| [webdo-latency-findings.md](webdo-latency-findings.md) | The `opencode.exe` stdin-hang bug (fixed), the 8.4s/step subprocess overhead, why local vision is the *wrong* fix. Telemetry harness + analyzer. |
| [phone-revive-recovery.md](phone-revive-recovery.md) | `!revive` from Discord, Task Scheduler watchdog + revive_watcher, the PowerShell encoding / RepetitionDuration gotchas. |
| [desktop-vision-arch-decisions.md](desktop-vision-arch-decisions.md) | Tasks 8–10 architecture: Ollama (not bespoke PyTorch) for vision; UIA-first hybrid + in-process input lock for the DesktopAgent. |
| [hermes-memory-format.md](hermes-memory-format.md) | Hermes memory/skills conventions (§ block format, sidecar locks, context format). |
| [tri-agent-plan.md](tri-agent-plan.md) | The earlier tri-agent implementation plan context (largely superseded by the spine). |
