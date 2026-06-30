---
name: github-skills
version: 1.0.0
description: |
  Comprehensive GitHub workflow umbrella covering authentication, pull requests, code review,
  issue management, repository administration, and REST API / GitHub CLI usage.
  Absorbs: github-auth, github-pr-workflow, github-code-review, github-issues, github-repo-management.
author: Hermes Curator
license: MIT
platforms:
  - linux
  - macos
  - windows-wsl
metadata:
  tags:
    - github
    - pr
    - code-review
    - issues
    - api
    - gh-cli
  related_skills:
    - github-code-review
    - github-issues
    - github-pr-workflow
    - github-repo-management
    - github-auth
---

# GitHub Skills — Umbrella Reference

Use this skill for every GitHub interaction that goes beyond a one-shot `gh` command.
It covers five sub-domains: **Authentication**, **Pull Request Workflow**, **Code Review**, **Issue Management**, and **Repository Management**.

---

## §1 Authentication

Before any `git push` to a protected branch, or any `gh`/`curl` call, verify your auth
state. The repo-understanding workflow (see Appendix §Repo Landscape) also requires
read access to default branches.

### 1.1 Required tokens / environment variables

| Skill | Token / Variable | Permission profile |
|-------|------------------|--------------------|
| General GitHub API | `GITHUB_TOKEN` or `GH_TOKEN` | `repo`, `read:org` |
| Create repos | `GITHUB_TOKEN` | `repo` + `delete_repo` |
| Invite members | `GITHUB_TOKEN` | `admin:org` |
| Manage topics / projects | `GITHUB_TOKEN` | `repo` + `public_repo` |

### 1.2 Verify auth before write operations

Run `source scripts/gh-env.sh` (or `scripts/gh-env.ps1` on Windows) to populate
`$GH_OWNER`, `$GH_REPO`, `$GH_OWNER_REPO`, and `$GITHUB_TOKEN`.

Then confirm:

```bash
gh auth status
# or
curl -s -H "Authorization: token $GITHUB_TOKEN" \
  https://api.github.com/user | python3 -c "import sys,json; print(json.load(sys.stdin)['login'])"
```

### 1.3 Fail-loud contract

Authentication issues require immediate escalation to the user — do **not** print a
helpful tip and keep going. State: (a) which credential is missing, (b) the exact
environment variable/setting to fix, and (c) whether a `gh auth login` retry is viable.

---

## §2 Pull Request Workflow

### 2.1 Branch strategy

| Pattern | Branch off | Merge via |
|---------|------------|-----------|
| Feature | `develop` or `main` | PR → `develop` / `main` |
| Hotfix | `main` | PR → `main` + `develop` back-port |
| Dependency bump | `main` | PR → `main` |

*If the project declares a strategy in `CONTRIBUTING.md` or `.github/workflows/`,
use that strategy instead of these defaults.*

### 2.2 PR body conventions

Follow the templates in `templates/pr-body-feature.md` or `templates/pr-body-bugfix.md`.
At minimum every PR body must contain:

1. **What** — summary of changes.
2. **Why** — problem statement or motivation.
3. **How** — high-level approach and any gotchas.
4. **Testing** — commands run, files added, manual test steps.
5. **Risk / blast radius** — who/what this touches.

If the user supplies a checklist, inline each checkbox as a markdown task list (`- [ ]`).

### 2.3 Conventional commits

Adhere to the rules in `references/conventional-commits.md`. Key rules:

- Format: `type(scope): description`
- `BREAKING CHANGE:` footer for incompatible changes.
- No trailing period in the description.

### 2.4 CI troubleshooting

Before pinging reviewers for a green re-check, consult `references/ci-troubleshooting.md`.
Common fixes:

| Symptom | Likely cause | Quick fix |
|---------|-------------|-----------|
| "resource temporarily unavailable" on Linux | YAML anchor collision | Re-run; if persistent, split workflow |
| "disk space" during setup-node | Cache bloat | `gh cache delete <sha>` |
| "rate limit" in dependency install | Unauthenticated pip/npm | Tokenize the URL |
| "401 Unauthorized" in private-submodule step | Missing `GITHUB_TOKEN` scope | Re-generate with `repo` scope |

Never mark a failing job as skipped without explicit user / CODEOWNERS approval.

### 2.5 Merge hygiene

- Use `--rebase` merges unless the project `PREFER_SQUASH=true` is set.
- After merge, delete the remote branch unless `--no-delete` is requested.
- Update `CHANGELOG.md` / release notes before closing the milestone.

---

## §3 Code Review

### 3.1 Review checklist (agent)

Apply this checklist to every PR you review:

1. **Correctness** — does the code do what the PR claims?
2. **Scope** — is the diff proportional to the problem?
3. **Style / conventions** — linters pass, naming matches project.
4. **Security** — new endpoints authenticated? Inputs validated? Secrets absent?
5. **Docs** — `README`, docstrings, inline comments updated where behavior changed.
6. **Tests** — new paths tested, existing tests still green.

### 3.2 Verdict categories

Use `references/review-output-template.md` for the exact output format. Verdicts:

| Verdict | Meaning | Action |
|---------|---------|--------|
| `APPROVE` | Ready to merge as-is | Gate CI, assign reviewer sign-off |
| `REQUEST_CHANGES` | Blocking issues found — do not re-request review until addressed | List fixes in body |
| `COMMENT` | Non-blocking suggestions | Optional follow-up |
| `PENDING` | Cannot assess yet (missing infra, need runtime data) | Comment with blockers |

### 3.3 Severity guide

- **1 — Critical**: crash, data loss, security hole. Request changes immediately.
- **2 — Major**: incorrect behavior, performance regression. Request changes.
- **3 — Moderate**: style, edge case, test coverage gap. Comment or request changes
  depending on project maturity.
- **4 — Minor**: typos, naming preferences, optional cleanup. Comment only.

When in doubt between 2 and 3, prefer **2** to keep the bar honest.

### 3.4 Edge cases

- **Dependency-only PRs** (lockfile bumps): verify digest match in `--dry-run` diff and
  confirm no lockfile churn (e.g. `package-lock.json` regenerated by a different OS).
- **Generated files**: never edit in-line. Flag and suggest generator config instead.
- **Large binary assets** (> 1 MB): require LFS-track or a mention in `.gitattributes`.

---

## §4 Issue Management

### 4.1 Creation

Use the templates in `templates/bug-report.md` and `templates/feature-request.md` as
canonical shapes. Custom labels help triage later:

| Label category | Examples |
|----------------|----------|
| Type | `bug`, `feature`, `docs`, `refactor`, `chore` |
| Priority | `p0-critical`, `p1-high`, `p2-medium`, `p3-low` |
| Area | `auth`, `api`, `ui`, `ci`, `infra` |
| Status | `needs-triage`, `blocked`, `ready`, `postponed` |

### 4.2 Triage heuristics

1. If no `area` label exists, infer from touched paths (`src/auth/*` → `area:auth`).
2. If the issue is user-reported with reproduction steps, mark `bug` + `needs-repro`.
3. If it is a roadmap item with no implementation plan, mark `enhancement` +
   `needs-design`.
4. Duplicates: close with `Duplicate of #NNN` and a "same root cause" explanation.

### 4.3 Issue ↔ PR linking

Refer to issues in PR bodies with `Closes #NNN` or `Fixes #NNN` so GitHub auto-closes
the issue on merge. Reference (but do not close) with `Refs #NNN`.

---

## §5 Repository Management

This section is a thin driver over the REST API cheat-sheet in
`references/github-api-cheatsheet.md`. Load that file for the full endpoint table.

### 5.1 Common repo admin tasks

| Task | `gh` equivalent | REST endpoint |
|------|-----------------|---------------|
| Get repo info | `gh repo view` | `GET /repos/{owner}/{repo}` |
| List workflows | `gh workflow list` | `GET /repos/{owner}/{repo}/actions/workflows` |
| Re-run failed CI | `gh run rerun --failed` | `POST /.../rerun-failed-jobs` |
| Download CI logs | `gh run download` | `GET /.../runs/{id}/logs` |
| Set topics | — | `PUT /.../topics` (JSON body `["tag1"]`) |
| Update description | `gh repo edit --description` | `PATCH /repos/{owner}/{repo}` |

### 5.2 Branch protection checklist

When asked to set up branch protection, require at minimum:

- Require pull request reviews before merging
- Dismiss stale pull request approvals when new commits are pushed
- Require review from Code Owners
- Require status checks to pass before merging (CI workflow)
- Require branches to be up to date before merging
- Do not allow bypassing the above settings

### 5.3 Fork management

| Scenario | Recommended action |
|----------|--------------------|
| Contributing back to upstream | Fork → feature branch → PR. Keep fork `git remote add upstream` in sync. |
| One-off experiment | Clone directly (no fork) |
| Template-based repo | Use `POST /repos/{template}/generate` — see API cheat-sheet |

---

## §6 GitHub CLI (`gh`) Quick Reference

The `gh` CLI is the preferred high-level interface; fall back to the REST API via
`curl` only when `gh` lacks the needed endpoint.

### 6.1 Auth

```bash
gh auth status
gh auth login          # interactive
gh auth token          # prints raw token only if --with-token flag used
```

### 6.2 PR operations

```bash
gh pr create --title "feat: x" --body-file .body.md
gh pr checkout 4242
gh pr view --web
gh pr merge --squash --delete-branch
```

### 6.3 Issue operations

```bash
gh issue create --title "Bug" --label bug --body-file body.md
gh issue list --label bug --state open
gh issue close 123
```

### 6.4 Run / CI operations

```bash
gh run list --branch feature/x
gh run view 12345 --log-failed
```

---

## Appendix — Repo Landscape (Pre-compute Step)

When first working in a repository, gather this substrate before changing anything:

```bash
git branch --show-current
git log --oneline -5
gh label list
gh repo view --json name,isPrivate,defaultBranchRef
gh project list --owner @me 2>/dev/null || true
gh run list --limit 3 --json status,conclusion,workflowName 2>/dev/null || true
```

Store the result in your context and reference it when reasoning about which branch to
push to or which CI job to re-run.

---

## Support Files

| Path | Purpose |
|------|---------|
| `references/ci-troubleshooting.md` | CI failure pattern library and decision tree |
| `references/conventional-commits.md` | Commit format reference |
| `references/review-output-template.md` | Review verdict and severity guide |
| `references/github-api-cheatsheet.md` | REST endpoint table, curl patterns, rate limits |
| `templates/pr-body-bugfix.md` | Bugfix PR body template |
| `templates/pr-body-feature.md` | Feature PR body template |
| `templates/bug-report.md` | Bug report issue template |
| `templates/feature-request.md` | Feature request issue template |
| `scripts/gh-env.sh` | Cross-platform env detection (bash) |
