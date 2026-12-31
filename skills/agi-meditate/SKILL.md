---
name: agi-meditate
description: "Use when auditing and pruning the brain/ Obsidian vault, removing outdated or low-signal notes, discovering missing wikilinks and independent engineering principles, reviewing skills against project principles for structural enforcement, or housekeeping memory and rules."
---

# AGI Meditate

Periodic vault hygiene, synthesis, principle distillation, and skill alignment pass. Keeps the `brain/` Obsidian vault, `rules/AGENTS.md`, SQLite memory, and skills lean, accurate, and structurally enforced.

**Quality Bar:** A note earns its place only by being **high-signal** (an agent would reliably get this wrong without it), **high-frequency** (comes up in most sessions or tasks of a type), or **high-impact** (getting it wrong causes real damage or wasted work). Everything else is noise. A lean, precise brain outperforms a comprehensive, bloated one.

## Process

### 1. Run Programmatic Audit & Build Snapshots

Invoke `vault_audit` with a snapshot path to gather deterministic vault diagnostics and build a single readable `=== path ===` snapshot in one step:

```json
vault_audit(
  workspace="<workspace_path>",
  max_lines=60,
  snapshot_path="/tmp/agi-brain-snapshot.md"
)
cognitive_status(workspace="<workspace_path>")
graph_contradictions(workspace="<workspace_path>")
```

Record the programmatic counts (`orphans`, `broken_wikilinks`, `oversized_notes`, `index_in_sync`) and read `agi://memory/recent` for Stage 1.

### 2. Stage 1 — Auditor (Blocking; Feeds Stage 2)

Invoke a read-only `agi-critic` (or `research`) subagent via `invoke_subagent` using the **Stage 1 Auditor** prompt spec in `references/agents.md`.

Inputs to pass:
- Brain snapshot path (`/tmp/agi-brain-snapshot.md`) + `vault_audit` JSON summary
- `rules/AGENTS.md` path (verify `< 8,000` bytes and no stale tool/skill drift)
- Recent SQLite memories (`agi://memory/recent`) and `graph_contradictions` output

The Auditor flags outdated, redundant, low-value, verbose (`> 50–60` lines), and orphaned notes, plus stale `rules/AGENTS.md` sections and duplicated/stale SQLite memories.

**Early-Exit Gate:** If the Auditor report plus programmatic `vault_audit` yields **fewer than 3 actionable items**, skip Step 3 (Stage 2 Reviewer) and jump directly to Step 4.

### 3. Stage 2 — Reviewer (Runs Only When >= 3 Actionable Items)

Invoke one read-only `agi-critic` (or `agi-architect`) subagent via `invoke_subagent` using the **Stage 2 Reviewer** prompt spec in `references/agents.md`.

Inputs to pass:
- Brain snapshot path (`/tmp/agi-brain-snapshot.md`)
- Installed/evolved skills list (`skills/*/SKILL.md` and `<data_dir>/evolved_skills/*/SKILL.md`)
- Stage 1 Auditor report
- `agi://brain/principles` (`brain/principles.md`)

Combines three passes in a single read-only run:
- **Synthesis**: Proposes missing `[[wikilinks]]`, flags principle tensions, suggests boundary clarifications (does not merge intentionally independent principles).
- **Principle Distillation**: Surfaces unstated recurring principles that are **(1) genuinely independent**, **(2) evidenced by 2+ separate notes**, and **(3) actionable**.
- **Skill Review**: Cross-references skills against `brain/principles.md` for contradictions, missed structural enforcement (`encode-lessons-in-structure`), duplicated mechanics, and frontmatter description bloat.

### 4. Present Consolidated Summary

Present the consolidated report to the user using the **Report Template** in `references/agents.md`.

### 5. Route Skill-Specific Learnings

Inspect all findings that belong in skill instructions rather than `brain/`:
- Read the target skill first to avoid duplication or contradiction.
- For evolved skills, route changes through `skill_propose` → `skill_validate` → `skill_promote` (see `agi-skill-evolution`).
- For workspace/plugin skills, apply targeted edits and validate frontmatter (`name`, `"Use when..."` description, zero security lint issues).

### 6. Apply Vault, Rules, and Memory Changes

Apply approved cleanup directly (or present the diff for user review):
- **Outdated notes**: Update via `vault_write` or delete.
- **Redundant notes**: Merge into the stronger note via `vault_write`, delete the weaker.
- **Low-value notes**: Delete ruthlessly.
- **Verbose notes**: Condense in place to `< 50` lines.
- **New connections / tensions**: Add `[[wikilinks]]` and clarify principle boundaries.
- **New principles**: Only from Stage 2 Distillation, strictly independent and backed by `2+` notes; write to `principles/<slug>.md` via `vault_write` and add a wikilink in `principles.md`.
- **`rules/AGENTS.md` issues**: Condense or fix drift while staying strictly under `8,000` bytes.
- **Stale SQLite memories**: Supersede via `memory_forget(memory_id=..., superseded_by=...)` and compact via `memory_consolidate(workspace="<workspace_path>")`.

### 7. Housekeep & Sync

Run final deterministic reindexing and verification:

```json
vault_reindex(workspace="<workspace_path>")
vault_audit(workspace="<workspace_path>", max_lines=60)
```

Remove the temporary `/tmp/agi-brain-snapshot.md` file once housekeeping is complete.

## Meditate Summary Template

```markdown
## Meditate Summary
- **Pruned**: [N notes deleted, M condensed, K merged]
- **Extracted**: [N new principles, with one-line summary + evidence count each]
- **Skill Review**: [N findings, M applied via `skill_propose`/`skill_promote` or workspace edits]
- **Housekeep**: [index synced, SQLite memories compacted, broken links resolved]
```
