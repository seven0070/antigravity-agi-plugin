---
name: agi-council-orchestration
description: "Use when coordinating multiple specialist subagents (agi-researcher, agi-architect, agi-critic, agi-verifier, agi-evolver) on a high-stakes design, migration, audit, or complex feature using the shared cognitive blackboard to prevent blind spots and confirmation bias."
---

# AGI Council Orchestration

Operational runbook for convening the 5-agent Cognitive Council (`agi-researcher`, `agi-architect`, `agi-critic`, `agi-verifier`, `agi-evolver`) around a shared blackboard topic.

## Quick Reference

| Council Role | Subagent | Access | Blackboard `entry_type` | Primary Responsibility |
| :--- | :--- | :--- | :--- | :--- |
| Investigator | `agi-researcher` | Read-only + Web + MCP | `evidence` | Primary-source codebase/web findings, `semantic` memories, KG triples |
| Designer | `agi-architect` | Read + Specs + MCP | `proposal` | First-principles architecture, trade-offs, `goal_create` DAG |
| Red-Teamer | `agi-critic` | Read-only + MCP | `critique` | Adversarial flaw-hunting, security/edge-case audit, `graph_contradictions` |
| Verifier | `agi-verifier` | Read + Commands + MCP | `evidence` | Execute verification commands, update `goal_update` & `hypothesis_evaluate` |
| Reflector | `agi-evolver` | Read + Commands + MCP | `decision` / skills | Run `memory_consolidate`, distill/validate/promote/rollback skills |

## Orchestration Protocol (4 Phases)

### Phase 1 — Open Topic & Parallel Discovery
Choose a deterministic topic slug (e.g., `migration-sqlite-wal` or `design-auth-v2`) and post the problem brief:
```json
blackboard_post(
  topic="design-auth-v2",
  author="coordinator",
  entry_type="question",
  content="Design stateless session refresh with zero token replay. Constraints: stdlib only, <10ms overhead.",
  workspace="/path/to/repo"
)
```
Dispatch `agi-researcher` (to map existing auth modules into KG + `semantic` memory + blackboard `evidence`) and `agi-architect` (to draft the design + `goal_create` DAG + blackboard `proposal`).

### Phase 2 — Adversarial Gate (`agi-critic`)
Before writing production code, delegate to `agi-critic` pointing at `topic="design-auth-v2"`:
- `agi-critic` calls `blackboard_read(topic="design-auth-v2")`, inspects real source files, checks `graph_contradictions`, and posts `blackboard_post(..., entry_type="critique", parent_id="<proposal_id>")`.
- If `agi-critic` returns `BLOCK` (`CRITICAL` finding): iterate with `agi-architect` to patch the proposal and re-audit. Do not code around unresolved `CRITICAL` flaws.

### Phase 3 — Resolve Decision, Execute & Independently Verify
Record the converged decision and mirror it to `semantic` memory:
```json
blackboard_resolve(
  topic="design-auth-v2",
  decision_summary="Adopted rotating HMAC-signed refresh tokens with single-use jti table; mitigated replay flaw from critique #c_01.",
  author="coordinator",
  workspace="/path/to/repo",
  mirror_to_memory=true
)
```
Implement the approved design. Then delegate to `agi-verifier` to execute every goal's `verification_command`, mark verified `acceptance_criteria` via `goal_update`, and evaluate hypotheses via `hypothesis_evaluate`.

### Phase 4 — Post-Task Evolution (`agi-evolver`)
Once `agi-verifier` reports `PASS`, optionally dispatch `agi-evolver` to consolidate episodic lessons and stage/validate any repeatable procedural skill discovered during the council run.

## Concrete Example

High-risk database migration:
1. Coordinator posts `question` on `topic="db-migration-v3"`.
2. `agi-researcher` inspects all SQL queries, upserts module→table edges into KG, posts `evidence`.
3. `agi-architect` creates 3-step `goal_create` DAG (`backup`, `migrate`, `verify-rollback`) and posts `proposal`.
4. `agi-critic` finds missing `PRAGMA foreign_keys=ON` check during table rebuild → posts `CRITICAL` `critique`.
5. `agi-architect` updates proposal & acceptance criteria; coordinator calls `blackboard_resolve(topic="db-migration-v3", ..., mirror_to_memory=true)`.
6. Implementer applies migration; `agi-verifier` runs migration + rollback test suite, updates `goal_tree` to `done`.

## Common Mistakes & Anti-Patterns

| Mistake | Why It Breaks | Correct Practice |
| :--- | :--- | :--- |
| Convening all 5 subagents for a 3-line typo fix | Excessive latency and token cost | Reserve full Council for multi-file, architectural, security, or high-risk tasks |
| Letting the implementer skip `agi-critic` and `agi-verifier` | Confirmation bias hides edge cases and unverified assumptions | Separate authoring (`architect`/builder) from critique (`agi-critic`) and proof (`agi-verifier`) |
| Never calling `blackboard_resolve` | Stale `open` debates accumulate and decisions never mirror into `semantic` memory | Always close converged topics with `blackboard_resolve(..., mirror_to_memory=true)` |
| Allowing two subagents to edit the same file | Overwrites and merge conflicts | Keep `agi-critic`/`agi-researcher` strictly read-only and assign disjoint ownership |
| Passing vague prompts to subagents without topic/workspace | Subagents miss blackboard history and workspace-scoped memories | Always pass exact `topic`, `workspace`, and relevant `goal_id` in delegation briefs |
