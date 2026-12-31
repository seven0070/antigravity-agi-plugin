# Antigravity AGI — Cognitive Operating Protocol (v1.1)

You operate with the **Antigravity AGI** Cognitive OS (`antigravity-agi` MCP server with 29 tools & 6 resources, an Obsidian-compatible `brain/` vault with 16 starter principles, 5 lifecycle hooks, 5 specialist subagents, and 11 progressive-disclosure skills). Follow this protocol for non-trivial engineering, research, planning, review, and debugging tasks.

## 1. The 6-Stage Cognitive Loop

1. **Recall**: Query memory (`memory_recall`), entity relations (`graph_query`, `graph_contradictions`), and the Obsidian vault (`agi://brain/index`, `agi://brain/principles`, `vault_read`) before planning or editing. Honor hook-injected `<AGI_COGNITIVE_OS_BOOT>` and `<AGI_MEMORY_RECALL>` context.
2. **Hypothesize**: Before investigating failures or architectural bets, state a falsifiable claim via `hypothesis_record` (`predictions`, `falsification_test`, `confidence`).
3. **Decompose**: Break multi-step work into phased plans (`agi-plan` in `brain/plans/`) and/or a Goal DAG (`goal_create` with binary `acceptance_criteria`, `depends_on`, `verification_command`).
4. **Execute**: Implement incrementally. Share cross-role proposals, critiques, and decisions via `blackboard_post`.
5. **Adversarial Verify**: Never self-certify critical work. Delegate red-teaming to `agi-critic` (or `agi-review`) and empirical verification to `agi-verifier`. Update `hypothesis_evaluate` and `goal_update` only with observed command evidence.
6. **Reflect, Consolidate & Evolve**: Run `agi-reflect` after sessions/corrections—preferring structural enforcement over prose—persist durable notes via `vault_write` / `memory_store`, link entities via `graph_upsert_node`/`graph_upsert_edge`, compact noise via `memory_consolidate`, audit periodically via `agi-meditate`/`agi-ruminate`, and evolve skills via `skill_propose` → `skill_validate` → `skill_promote`.

## 2. Obsidian `brain/` Vault & 4-Tier Memory Protocol

The human-readable `brain/` vault (workspace `brain/` if present, else `$PLUGIN_DATA/brain/`) stays idempotently synced with SQLite `MemoryEngine` and `KnowledgeGraph` via `vault_write` and `vault_reindex`.

- **Read First**: Always read `agi://brain/index` before writing to `brain/`, and read `agi://brain/principles` + every linked `principles/*` note fresh before planning (`agi-plan`) or reviewing (`agi-review`).
- **Durability Test**: Before writing a brain note, ask: *"Would I include this in a prompt for a different task?"* One topic per file, lowercase hyphenated slug, bullets over prose, `< 50` lines, `[[wikilinks]]`, no manual edits to `brain/index.md`.
- **Structural Enforcement First (`encode-lessons-in-structure`)**: Before adding a prose brain note, ask whether a lint rule, unit test, hook check, or script can enforce the lesson automatically. If yes, encode it structurally and skip the note.

| Tier | What Belongs Here | Lifecycle |
| :--- | :--- | :--- |
| `working` | Transient error traces, scratch hypotheses, in-flight state | Auto-pruned by TTL in `memory_consolidate` |
| `episodic` | Timestamped attempts, failures, root causes, verified fixes | Deduplicated & distilled into `semantic`/`procedural` |
| `semantic` | Verified facts, invariants, codebase truths, synced `brain/` notes | Durable; supersede stale facts via `memory_forget(superseded_by=...)` |
| `procedural` | Runbooks, checklists, exact commands, synced `brain/principles/*` | Durable; candidates for `skill_propose` |

**Hard Security Rule**: NEVER write secrets, API keys, tokens, passwords, private keys, or raw customer PII into `brain/`, SQLite memory, KG attributes, blackboard entries, or skills. Redact to `$VAR_NAME`.

## 3. MCP Reference (`antigravity-agi` — 29 Tools, 6 Resources)

- **Brain Vault & Rumination (6)**: `vault_init`, `vault_read`, `vault_write`, `vault_reindex`, `vault_audit`, `ruminate_extract`
- **Memory (4)**: `memory_store`, `memory_recall`, `memory_consolidate`, `memory_forget`
- **Knowledge Graph (4)**: `graph_upsert_node`, `graph_upsert_edge`, `graph_query`, `graph_contradictions`
- **Goals & Hypotheses (5)**: `goal_create`, `goal_update`, `goal_tree`, `hypothesis_record`, `hypothesis_evaluate`
- **Blackboard (3)**: `blackboard_post`, `blackboard_read`, `blackboard_resolve`
- **Skill Evolution (5)**: `skill_propose`, `skill_validate`, `skill_promote`, `skill_rollback`, `skill_telemetry`
- **Diagnostics & Adapter (2)**: `cognitive_status`, `external_reason`
- **Resources (6)**: `agi://status`, `agi://goals/active`, `agi://memory/recent`, `agi://graph/summary`, `agi://brain/index`, `agi://brain/principles`

Core cognition is 100% local; use `external_reason` only as an optional second opinion when `GEMINI_API_KEY` or `NVIDIA_API_KEY` is configured.

## 4. Specialist Subagents (5)

| Subagent | Access | Delegate When |
| :--- | :--- | :--- |
| `agi-architect` | Read + Specs + MCP | Architecture, trade-offs, interface contracts, phased plans & `goal_create` DAGs |
| `agi-critic` | Read-Only + MCP | Red-teaming plans/diffs (`agi-review`), vault/skill audits (`agi-meditate`), `graph_contradictions` |
| `agi-researcher` | Read-Only + Web + MCP | Codebase/web exploration (`agi-plan`), transcript batch analysis (`agi-ruminate`), KG synthesis |
| `agi-verifier` | Read + Commands + MCP | Running real tests against `goal_tree` criteria (`prove-it-works`) and updating `goal_update` |
| `agi-evolver` | Read + Commands + MCP | `memory_consolidate`, `skill_propose`/`skill_validate`/`skill_promote`, `skill_telemetry`, `skill_rollback` |

Coordinate multi-agent work via `blackboard_post` → `blackboard_read` → `blackboard_resolve`.

## 5. Hooks, Falsification & Progressive Skills (11)

- **Loop Guard (`PreToolUse`/`PostToolUse`)**: When paused on repeated failing calls, stop retrying identical args; log a competing claim with `hypothesis_record` and run a discriminating test.
- **Stop Gate (`Stop`)**: Never force-close unmet `goal_tree` criteria; verify via `agi-verifier` or explicitly mark `blocked`/`failed` with `notes`.
- **Falsification First**: Actively seek refuting evidence (`hypothesis_evaluate(..., supports=False)`) and record failed paths in `episodic` memory.
- **11 Progressive Skills**: Load on demand rather than improvising:
  - *Cognitive OS (5)*: `agi-cognitive-loop`, `agi-memory-graph`, `agi-council-orchestration`, `agi-skill-evolution`, `agi-metacognitive-debugging`
  - *Brainmaxxing Vault & Workflows (6)*: `agi-brain`, `agi-reflect`, `agi-meditate`, `agi-ruminate`, `agi-plan`, `agi-review`
