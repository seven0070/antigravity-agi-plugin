---
name: agi-plan
description: "Use when breaking down medium-to-large features, multi-file refactors, or architectural changes into small, independently shippable phased plans under brain/plans/ grounded in loaded project principles. Planning only — does not implement."
---

# AGI Plan

Produce principle-grounded, phased implementation plans under `brain/plans/`. **Do NOT implement anything — the plan is the deliverable.**

Track progress across the steps below with `update_steps` so every gate is explicitly completed.

## Step 0 — Triage Complexity

Before running the full planning workflow, decide whether the task genuinely requires a plan:

- **Trivially small (1–2 files, obvious approach)**: Tell the user this change does not need a formal plan and suggest implementing directly without `agi-plan`. **Stop here — do not implement.**
- **Needs planning (proceed to Step 1)** when any of the following hold:
  - Spans 3+ files or introduces new architecture / data models
  - Has multiple viable approaches where tradeoffs matter
  - Involves unclear scope, migrations, or cross-cutting invariants
  - The user explicitly asks for a plan

## Step 1 — Load Principles (Mandatory Fresh Read)

Read `agi://brain/principles` (or `vault_read(note_ref="principles", workspace="<workspace_path>")`). Follow **every** `[[wikilink]]` and read each linked principle file via `vault_read(note_ref="principles/<slug>")`.

Also run `memory_recall(query="<task keywords>", workspace="<workspace_path>", limit=6)` and `graph_contradictions(workspace="<workspace_path>")` to surface workspace invariants.

**Do NOT skip this. Do NOT rely on memorized principle summaries — always read fresh.** Every architectural choice in the plan must reconcile with these principles.

## Step 2 — Define Scope & Constraints

Use `ask_question` to resolve ambiguity before reading the codebase:
- What is explicitly in scope vs. explicitly out of scope?
- What constraints apply (runtime, dependencies, backward compatibility, existing conventions)?
- What observable outcome defines "done"?

Present concrete options with a `(Recommended)` default when tradeoffs exist. If the user's request is already unambiguous, briefly confirm scope boundaries and move on.

## Step 3 — Explore Context with Subagents & Domain Skills

Protect the main context window (`[[principles/guard-the-context-window]]`): delegate broad codebase exploration via `invoke_subagent` (`agi-researcher` or `research`), running multiple subagents in parallel for independent subsystems.

Have explorers map:
- Affected files, call sites, and module boundaries
- Existing conventions, types, schemas, and dependencies
- Current test suites and verification infrastructure

Check installed domain skills via `list_skills` / `lookup_skill` for any skill matching the task's stack or domain; read and incorporate its constraints into the plan's **Applicable Skills** section.

## Step 4 — Write Phased Plan in `brain/plans/`

Create the plan via `vault_write` (which automatically keeps `brain/index.md` updated and mirrors notes into SQLite/KG):
- **Small plans (1–2 phases)**: single file `plans/NN-slug.md`.
- **Medium/large plans (3+ phases)**: directory `plans/NN-slug/`:

```text
brain/plans/42-feature-slug/
├── overview.md
├── phase-1-types-and-schema.md
├── phase-2-core-logic.md
└── phase-3-integration.md
```

### Phase Sizing Rules
- **1 function/type + tests** per phase, or **1 focused bug fix** — not vague "one file" or "one component" buckets.
- **Max 2–3 files touched** per phase whenever possible.
- **Prefer 8–10 small phases** over 3–4 oversized ones; split any phase listing `> 5` test cases or `> 3` functions.
- Sequence infrastructure, schemas, and shared types first; features and callers after. Each phase must be independently shippable.

### Overview File (`plans/NN-slug/overview.md`)
Must include:
- **Context**: problem statement and why it matters
- **Scope**: included vs. explicitly excluded
- **Constraints & Alternatives**: technical/platform constraints plus the **Alternatives Check** (briefly sketch 2–3 viable designs, state which was chosen and why per `[[principles/exhaust-the-design-space]]`)
- **Applicable Skills**: matched Antigravity skills implementers should invoke
- **Phases**: ordered wikilinks (`[[plans/NN-slug/phase-1-...]]`)
- **Verification**: end-to-end project verification commands

### Phase Files (`plans/NN-slug/phase-K-*.md`)
Must include:
- Back-link: `Back to [[plans/NN-slug/overview]]`
- **Goal**: concrete outcome of this phase
- **Changes**: affected files and high-level *what* and *why* (no code dumps or pseudocode — write a clear engineering brief)
- **Data Structures**: one-line sketches of key types/schemas before behavior
- **Verification**: static + runtime checks (Step 5)

**Skill-editing phases**: if a phase creates or updates a skill, require the implementer to use `agi-skill-evolution` (`skill_validate` / `skill_propose` / `skill_promote`).

### First-Principles Redesign Check
Whenever modifying existing code, apply `[[principles/redesign-from-first-principles]]`:
> *"If we were building this from scratch with this requirement, what would we build?"*

Redesign cleanly rather than bolting workarounds onto brittle interfaces.

## Step 5 — Static + Runtime Verification (`prove-it-works`)

Every phase MUST specify both verification layers per `[[principles/prove-it-works]]` ("it compiles" is never verification):
- **Static**: type checking, linting, formatting/convention checks, unit tests written and passing.
- **Runtime**: exact command or live execution path proving real behavior end-to-end, edge cases and failure paths tested, and visual/UI verification when applicable.

## Step 6 — Update Plans Index, Present & Stop

1. Add a wikilink to the new plan in `plans/index.md` via `vault_write(relative_path="plans/index.md", ...)` (do not edit `brain/index.md`; `vault_write`/`vault_reindex` maintain it automatically).
2. Summarize the phases, scope boundaries, chosen architecture, applicable skills, and verification plan for the user.
3. **Stop here.** Do NOT start implementing. Wait for the user to review and decide when to execute (or convert approved phases into a Goal DAG via `goal_create` when execution begins).
