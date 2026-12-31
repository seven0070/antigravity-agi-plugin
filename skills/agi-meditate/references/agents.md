# Meditate Subagent Prompt Specs

All subagents are dispatched via Antigravity `invoke_subagent` (`agi-critic`, `agi-architect`, or `research`) in **read-only mode** — they inspect snapshots and verify against the codebase, returning structured markdown reports with zero file edits.

## Common Prompt Inclusions

Include these in both Stage 1 and Stage 2 prompts:
- **Brain snapshot path**: `/tmp/agi-brain-snapshot.md` (read this single `=== path ===` file for all vault content — do not read individual brain notes one by one).
- **Brain vault path**: resolved `brain/` directory path.
- **Codebase verification scope**: use search/read tools only to verify claims against live workspace code, never to re-walk the brain vault.
- **Read-only constraint**: return a structured markdown report; do not modify files or call mutating MCP tools.

---

## Stage 1 — Auditor (`agi-critic` or `research`)

**Inputs:**
- `/tmp/agi-brain-snapshot.md`
- Programmatic `vault_audit` JSON output (`orphans`, `broken_wikilinks`, `oversized_notes`, `index_in_sync`)
- `rules/AGENTS.md` path
- Recent SQLite memories (`agi://memory/recent`) and `graph_contradictions` output

**Prompt spec:**
1. Parse `/tmp/agi-brain-snapshot.md` (`=== rel_path ===` headers) and the `vault_audit` report to build the wikilink map and note inventory.
2. Cross-reference note claims against the live codebase (verify referenced files, symbols, commands, tools, and architectural decisions still exist).
3. Categorize every brain note finding as:
   - **Outdated**: references code, tools, schemas, or decisions that changed or no longer exist.
   - **Redundant**: duplicates another brain note or a principle.
   - **Low-value**: fails the bar — *"Would an agent reliably get this wrong without this note, AND does it occur frequently or cause significant damage?"*
   - **Verbose**: exceeds ~50 lines or can convey the same signal in half the space.
   - **Orphaned / Broken Links**: unlinked from `index.md` / sibling notes, or points to missing `[[wikilinks]]`.
4. **Audit `rules/AGENTS.md`**: flag outdated tool/skill/agent listings, content duplicated in brain notes, bloat risking the `8,000`-byte cap, or drift from workspace structure.
5. **Audit SQLite Memory & Knowledge Graph**: inspect `agi://memory/recent` and `graph_contradictions`. Flag:
   - **Stale session state**: finished tasks, obsolete errors, or superseded facts still active.
   - **Duplicated in brain**: redundant semantic/procedural rows that duplicate `brain_vault:*` entries.
   - **Unresolved contradictions**: conflicting semantic claims or `contradicts` edges.
6. Return separate sections for **Brain**, **`rules/AGENTS.md`**, and **SQLite Memory & KG**. Every item must list: what is flagged, exact reason, and recommended action (`update`, `merge`, `condense`, `supersede`, or `delete`). Count total actionable items explicitly for the `< 3` early-exit gate.

---

## Stage 2 — Reviewer (`agi-critic` or `agi-architect`)

**Trigger:** Run ONLY when Stage 1 produces `>= 3` actionable items.

**Inputs:**
- `/tmp/agi-brain-snapshot.md`
- Skills inventory (`skills/*/SKILL.md` and `<data_dir>/evolved_skills/*/SKILL.md`)
- Stage 1 Auditor report
- `agi://brain/principles` (`brain/principles.md`)

**Prompt spec:**
Read the brain snapshot, skills, and Auditor report in one pass (skip notes Stage 1 flagged for deletion). Produce three sections:

### Section 1 — Synthesis
- Propose missing `[[wikilinks]]` between notes covering overlapping concepts or gotchas.
- Identify principles or notes that appear to conflict; propose concrete wording to clarify their boundaries.
- Clarify notes whose relationship to a guiding principle is implicit.
- Do **not** propose merging principles that are intentionally independent.

### Section 2 — Principle Distillation
- Focus on `codebase/` notes, gotchas, and recurring decisions.
- Identify recurring patterns revealing an unstated engineering principle.
- Every proposed principle MUST satisfy all three criteria:
  1. **Genuinely independent**: not a restatement or narrow special case of an existing principle in `brain/principles.md`.
  2. **Evidenced by 2+ separate notes**: cite the exact note paths.
  3. **Actionable**: changes concrete decisions on future tasks.
- For each proposed principle, output: concise statement, evidence notes (count `>= 2`), why independent, and suggested `principles/<slug>.md` path.

### Section 3 — Skill Review
- Cross-reference every active skill against `brain/principles.md`:
  - Does any instruction contradict a loaded principle?
  - Does it miss a structural enforcement opportunity (`encode-lessons-in-structure` — lint rule, hook, script, schema check)?
  - Does it duplicate behavior already guaranteed by MCP tools or hooks?
  - Is it missing a principle that would materially increase reliability?
- Audit each skill's YAML `description` frontmatter for context bloat — trim workflow summaries that belong in the body; keep `"Use when..."` trigger conditions crisp and well under `1024` chars.
- Always prioritize structural enforcement over extra prose instructions.

---

## Consolidated Report Template

Present Stage 1 (and Stage 2, if triggered) to the user in this structure:

```markdown
## Audit Results — Brain Vault
- X notes flagged (Y outdated, Z redundant, V low-value, U verbose, W orphaned/broken links)
- [list each with path, reason, and action]

## Audit Results — rules/AGENTS.md
- X sections flagged (current size: B / 8,000 bytes)
- [list each with one-line reason and action]

## Audit Results — SQLite Memory & Knowledge Graph
- X entries flagged (Y stale, Z duplicated, V unresolved contradictions)
- [list each with memory/entity id and action]

## Synthesis Results (skipped if Stage 1 < 3 items)
- M new wikilink connections found; T principle tensions identified
- [list each with one-line summary]

## Distiller Results (skipped if Stage 1 < 3 items)
- P new principles proposed
- [list each with insight, evidence notes (2+), and suggested path]

## Skill Review Results (skipped if Stage 1 < 3 items)
- S skills reviewed, N findings
- [list each with: skill name, principle gap or structural opportunity, proposed fix]
```
