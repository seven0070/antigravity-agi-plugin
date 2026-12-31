---
name: agi-reflect
description: "Use when wrapping up a session, after mistakes or user corrections, when significant codebase architecture or tool quirks were discovered, or when asked to reflect or remember durable lessons across the brain vault, SQLite memory, skills, or structural enforcement."
---

# AGI Reflect

Post-session and post-correction reflection workflow. Review what happened in the current conversation and route durable learnings to the highest-leverage destination — structural enforcement first, then the `brain/` vault, SQLite memory/knowledge graph, evolved skills, or tracked follow-up goals.

## Process

1. **Orient in Existing Knowledge**
   - Read `agi://brain/index` (or `vault_read(note_ref="index", workspace="<workspace_path>")`).
   - Run `memory_recall(query="<session topic keywords>", workspace="<workspace_path>", limit=6)` to avoid duplicating existing notes or memories.
2. **Scan the Conversation for High-Signal Learnings**
   - Mistakes made and direct user corrections received
   - User preferences, style expectations, and workflow patterns
   - Codebase architecture, invariants, hidden coupling, and gotchas discovered
   - Tool, SDK, runtime, or library quirks encountered
   - Architectural decisions made and their rationale
   - Friction in skill execution, subagent delegation, or verification
   - Repeated manual steps that could be automated or structurally enforced
3. **Filter Ruthlessly**
   - Skip anything trivial, session-ephemeral, or already captured in `brain/` or `semantic` memory.
   - Apply the `agi-brain` **Durability Test**: *"Would I include this in a prompt for a different task?"*
4. **Route Each Learning** to the highest-leverage destination (see Routing below).
5. **Sync & Compact**
   - `vault_write(..., sync_memory=true)` automatically rebuilds `brain/index.md` and syncs into SQLite/KG. If files were removed or edited on disk, run `vault_reindex(workspace="<workspace_path>")`.
   - Call `memory_consolidate(workspace="<workspace_path>")` if transient `working` error traces accumulated during the session.

## Routing Decision Tree

Not everything belongs in prose notes. Route each learning in strict priority order:

### 1. Structural Enforcement Check (Check First!)
Before writing a brain note, read `vault_read(note_ref="principles/encode-lessons-in-structure")` and ask:
> **Can this lesson become a lint rule, unit test, runtime assertion, hook check, schema constraint, or script?**

If **yes**, implement (or file a goal for) the structural check and **skip the prose brain note**. Code and automated checks never drift or get skipped under context pressure.

### 2. Brain Vault (`brain/` via `vault_write`)
Default destination for durable cross-session codebase truths, invariants, gotchas, and engineering principles that cannot be purely enforced structurally. Follow `agi-brain` rules:
- One topic per file, lowercase hyphenated slug (`codebase/<topic>.md` or `principles/<slug>.md`).
- Bullets over prose, `< 50` lines, plain `# Title`, `[[wikilinks]]` to related notes.
- Prefer updating an existing note over creating a new one.

```json
vault_write(
  relative_path="codebase/fts5-sanitization.md",
  content="# FTS5 Query Sanitization\n\n- Strip raw boolean/punctuation operators before MATCH queries.\n- Related: [[principles/boundary-discipline]].\n",
  workspace="<workspace_path>",
  sync_memory=true
)
```

### 3. SQLite Memory & Knowledge Graph (`memory_store` / `graph_upsert_edge`)
Use SQLite + KG when capturing:
- **Episodic outcomes**: what failed, why, and the verified fix (`memory_store(tier="episodic", ...)`).
- **Entity dependencies or contradictions**: module coupling or conflicting claims (`graph_upsert_node`, `graph_upsert_edge`).
- **Superseding outdated facts**: retire stale semantic memories cleanly (`memory_forget(memory_id="...", superseded_by="...")`).

### 4. Skill Improvements (`skill_propose` → `skill_validate` → `skill_promote`)
If a learning reveals a gap, ambiguity, or missing edge case in a specific skill's workflow or prompts, evolve that skill via `agi-skill-evolution` (read the existing skill first to avoid duplication or contradiction). Record negative telemetry (`skill_telemetry(name="...", success=false)`) if an existing evolved skill misled execution.

### 5. Follow-Up Goals (`goal_create`)
Non-trivial follow-up work that should not be crammed into reflection — bugs, structural refactors, or missing automation — should be captured as a concrete goal with `acceptance_criteria` via `goal_create`.

## Reflect Summary Template

Always end reflection with a crisp summary of persisted actions:

```markdown
## Reflect Summary
- **Structural**: [lint rules, tests, hooks, or scripts added — or "none"]
- **Brain Vault**: [notes created/updated via `vault_write`, one-line each]
- **Memory & KG**: [episodes stored, memories superseded, or KG edges added]
- **Skills**: [skills proposed/updated via `skill_propose`, one-line each]
- **Goals**: [follow-up items created via `goal_create`]
```
