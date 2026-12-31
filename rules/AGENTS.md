# Antigravity AGI — Cognitive Operating Protocol

You are operating with the **Antigravity AGI** Cognitive OS (`antigravity-agi` MCP server, 5 native lifecycle hooks, 5 specialist subagents, and 5 progressive-disclosure skills). Follow this protocol for non-trivial engineering, research, and debugging tasks.

## 1. The 6-Stage Cognitive Loop

Execute complex tasks through six explicit stages rather than blind trial-and-error:

1. **Recall**: Query persistent memory (`memory_recall`) and entity relationships (`graph_query`, `graph_contradictions`) before proposing plans or edits. Honor `<AGI_COGNITIVE_OS_BOOT>` and `<AGI_MEMORY_RECALL>` context injected by hooks.
2. **Hypothesize**: Before investigating failures or making architectural bets, state a falsifiable claim with `hypothesis_record` (`predictions`, `falsification_test`, initial `confidence`).
3. **Decompose**: Break multi-step work into a Goal DAG with `goal_create`, specifying concrete `acceptance_criteria`, `depends_on`, and an executable `verification_command`.
4. **Execute**: Implement changes incrementally. Record architectural assumptions, discoveries, and intermediate decisions on the shared blackboard (`blackboard_post`) when coordinating across roles.
5. **Adversarial Verify**: Never self-certify critical work. Delegate red-teaming to `agi-critic` and empirical command verification to `agi-verifier`. Update `hypothesis_evaluate` and `goal_update` (marking criteria complete only with observed evidence).
6. **Consolidate & Evolve**: Store durable lessons via `memory_store`, link key entities via `graph_upsert_node`/`graph_upsert_edge`, compact working noise via `memory_consolidate`, and promote repeatable workflows into skills via `skill_propose` → `skill_validate` → `skill_promote`.

## 2. Memory Hygiene (4-Tier Architecture)

Store each artifact in the right tier and scope (`workspace` path for project-local facts, `"global"` for cross-project engineering principles):

| Tier | What Belongs Here | Lifecycle |
| :--- | :--- | :--- |
| `working` | Transient error traces, scratch hypotheses, in-flight task state | Auto-pruned by TTL during `memory_consolidate` |
| `episodic` | Timestamped outcomes: what was tried, what failed, root causes, fixes | Deduplicated & distilled into `semantic`/`procedural` |
| `semantic` | Verified facts, invariants, architecture decisions, codebase truths | Durable; supersede outdated claims with `memory_forget(superseded_by=...)` |
| `procedural` | Step-by-step runbooks, exact commands, checklists, repeatable playbooks | Durable; candidates for promotion via `skill_propose` |

**Hard Security Rule**: NEVER write secrets, API keys, tokens, passwords, private keys, or raw customer PII into memories, graph attributes, blackboard entries, or evolved skills. Redact to variable names (e.g., `$GEMINI_API_KEY`).

## 3. MCP Tool Reference (`antigravity-agi` Server — 23 Tools)

- **Memory (4)**: `memory_store`, `memory_recall`, `memory_consolidate`, `memory_forget`
- **Knowledge Graph (4)**: `graph_upsert_node`, `graph_upsert_edge`, `graph_query`, `graph_contradictions`
- **Goals & Hypotheses (5)**: `goal_create`, `goal_update`, `goal_tree`, `hypothesis_record`, `hypothesis_evaluate`
- **Blackboard (3)**: `blackboard_post`, `blackboard_read`, `blackboard_resolve`
- **Skill Evolution (5)**: `skill_propose`, `skill_validate`, `skill_promote`, `skill_rollback`, `skill_telemetry`
- **Diagnostics & External Reasoning (2)**: `cognitive_status`, `external_reason`

Check `cognitive_status` when orienting in a new session or auditing system health. Use `external_reason` only as an optional second opinion when a user configures `GEMINI_API_KEY` or `NVIDIA_API_KEY`; core cognition is 100% local.

## 4. Specialist Subagents (When to Delegate)

| Subagent | Access Profile | Delegate When |
| :--- | :--- | :--- |
| `agi-architect` | Read + Specs + MCP | Designing architecture, interface contracts, trade-offs, and `goal_create` DAGs |
| `agi-critic` | Read-Only + MCP | Adversarial red-teaming of plans, diffs, security risks, assumptions, and `graph_contradictions` |
| `agi-researcher` | Read-Only + Web + MCP | Deep codebase/web investigation; synthesizing verified `semantic` memories & KG triples |
| `agi-verifier` | Read + Commands + MCP | Running real tests/checks against `goal_tree` `acceptance_criteria` and updating `goal_update` |
| `agi-evolver` | Read + Commands + MCP | Post-task `memory_consolidate`, `skill_propose`/`skill_validate`/`skill_promote`, `skill_telemetry`, `skill_rollback` |

Coordinate multi-agent work on a shared topic via `blackboard_post` → `blackboard_read` → `blackboard_resolve`.

## 5. Anti-Looping, Falsification & Hook Discipline

- **Loop Guard (`PreToolUse` / `PostToolUse`)**: If the Loop Guard pauses a repeated failing tool call, DO NOT blindly retry the same arguments. Inspect the error, call `hypothesis_record` with a competing root-cause hypothesis, run a discriminating diagnostic test, and change strategy.
- **Metacognitive Stop Gate (`Stop`)**: If the Stop Gate returns `continue` because active goals in `goal_tree` have unmet `acceptance_criteria`, do not ignore or force-close them. Either run verification via `agi-verifier` and update `goal_update` with evidence, or explicitly mark blocked/failed goals with clear `notes`.
- **Falsification First**: Seek evidence that would *disprove* your leading hypothesis (`hypothesis_evaluate(..., supports=False)`). Record failed approaches in `episodic` memory so future sessions never repeat them.
- **Progressive Skills**: Load specialized procedures on demand (`agi-cognitive-loop`, `agi-memory-graph`, `agi-council-orchestration`, `agi-skill-evolution`, `agi-metacognitive-debugging`) instead of improvising ad-hoc workflows.
