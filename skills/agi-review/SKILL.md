---
name: agi-review
description: "Use when asked to review, critique, or assess the quality of code changes, git diffs, pull requests, or implementation plans against project principles, producing numbered severity-graded issues with tradeoff options and a clear verdict without modifying code."
---

# AGI Review

Thorough, principle-grounded audit of code changes, pull requests, or plans. **Do NOT make code edits — the review is the deliverable.**

Track review stages with `update_steps` so every assessment gate runs cleanly.

## Step 1 — Load Principles (Mandatory Fresh Read)

Read `agi://brain/principles` (or `vault_read(note_ref="principles", workspace="<workspace_path>")`). Follow **every** `[[wikilink]]` and read each linked principle file via `vault_read(note_ref="principles/<slug>")`.

Also check `graph_contradictions(workspace="<workspace_path>")` to surface recorded architectural conflicts in the workspace.

**Do NOT skip this. Do NOT rely on memorized principle summaries — always read fresh.** Ground every review judgment in loaded principles.

## Step 2 — Determine Scope & Auto-Triage Size

Infer the review target from the user's message, recent git diff (`git diff`, `git log`), pull request, or referenced plan. Ask via `ask_question` only if genuinely ambiguous.

Auto-select review depth by change size:
- **BIG CHANGE** (`50+` lines changed, `3+` files, or new architecture): run all assessment sections, cap at the **top 4 issues per section**, and delegate broad context gathering to read-only subagents.
- **SMALL CHANGE** (below those thresholds): read changed files directly in main context (avoid delegation overhead per `[[principles/cost-aware-delegation]]`) and surface at most **1 top issue per section**.

## Step 3 — Gather Context & Domain Skills

- For **BIG CHANGE** reviews, invoke read-only subagents via `invoke_subagent` (`agi-researcher` or `agi-critic`, in parallel across independent areas) to map callers, downstream impact, types, tests, and invariants.
- Check installed domain skills via `list_skills` / `lookup_skill` matching the reviewed stack and apply their guidelines during assessment.

## Step 4 — 5-Stage Assessment Pipeline (+ Principle Compliance)

Evaluate all stages in order against the loaded principles:

### 1. Scope Check
If reviewing work against a plan phase (`brain/plans/NN-slug/phase-*.md`):
- Read the assigned phase file via `vault_read`.
- Inspect `git diff --stat` and `git log --oneline` for the relevant commits.
- Flag files modified outside the phase's stated scope as scope violations.
(Skip this subsection if no plan phase applies.)

### 2. Architecture
- System design, cohesion, and component boundaries (`[[principles/boundary-discipline]]`)
- Dependency direction, hidden coupling, and shared-state mutation safety (`[[principles/serialize-shared-state-mutations]]`)
- Data flow clarity and failure isolation
- Security architecture (auth boundaries, input validation, path confinement, secret hygiene)

### 3. Code Quality
- Module organization and readability
- DRY violations and dead/legacy paths (`[[principles/migrate-callers-then-delete-legacy-apis]]`)
- Error handling, silent fallbacks, and explicit edge cases
- Over-engineering or bolted-on patches relative to `[[principles/redesign-from-first-principles]]` and `[[principles/subtract-before-you-add]]`
- Technical debt hotspots

### 4. Tests
- Unit, integration, and end-to-end coverage gaps
- Assertion strength — tests must assert observable outcomes, not brittle implementation details
- Untested failure modes, boundary inputs, and error paths
- Every new behavior must ship with new tests

### 5. Performance
- N+1 queries, redundant I/O, or unnecessary subprocess overhead
- Unbounded memory growth or missing pagination/limits
- Missing caching or avoidable O(N^2) hot paths

### Principle Compliance
Audit each changed file against every loaded principle in `brain/principles/*`. Highlight recurring violations explicitly:
- Bolted-on change instead of holistic redesign (`[[principles/redesign-from-first-principles]]`)
- Unverified claims or missing live checks (`[[principles/prove-it-works]]`)
- Added complexity where subtraction works (`[[principles/subtract-before-you-add]]`)
- Non-idempotent retries/writes (`[[principles/make-operations-idempotent]]`)
- Prose warnings where structural enforcement belongs (`[[principles/encode-lessons-in-structure]]`)

## Step 5 — Numbered Issue Format & Tradeoff Options

**NUMBER** every issue (`1`, `2`, `3`, ...). For each issue include:
- Concrete problem statement with exact `file:line` references and (per `[[principles/prove-it-works]]`) how to test or reproduce it.
- Severity:
  - **high**: blocks acceptance — incorrect behavior, missing tests for new behavior, core scope violation, security flaw, or architectural principle breach.
  - **medium**: worth fixing, not blocking alone; multiple mediums may trigger **Revise**.
  - **low**: minor polish, style, or documentation; non-blocking.
- **2–3 lettered options** (`A`, `B`, `C`), including "do nothing" where reasonable, with **effort**, **risk**, **impact on other code**, and **maintenance burden** for each.
- **Recommended option** and rationale explicitly citing the governing principle(s).

When prompting for decisions via `ask_question`, label each choice with issue NUMBER and option LETTER (e.g., `1A`, `1B`) and list the `(Recommended)` option first.

## Step 6 — Overall Verdict

Conclude with one explicit verdict:
- **Accept**: All checks pass, scope is clean, tests exist and pass.
- **Accept with notes**: Only **low**-severity findings; list them for optional follow-up.
- **Revise**: One or more **high**-severity (or compounding **medium**-severity) issues found; provide concrete actionable fixes with exact file, line context, and violated principle.

## Interaction Rules

- Never modify repository files during review — present findings and wait for direction.
- Present all assessment sections and numbered issues together, then ask for feedback once at the end.
- Do not assume user priorities on timeline vs. scale.
- When reviewing inside a Cognitive Council session, record high-severity findings via `blackboard_post(entry_type="critique", ...)` so the architect/implementer can track resolution.
