---
name: agi-cognitive-loop
description: "Use when starting a complex multi-step engineering task, planning a feature or refactor with non-trivial verification requirements, recovering from fragmented ad-hoc edits, or when active goals in the Metacognitive Stop Gate require structured decomposition and empirical closure."
---

# AGI Cognitive Loop

Operational runbook for driving complex work through the 6-stage Cognitive Loop using the `antigravity-agi` MCP server and specialist subagents.

## Quick Reference

| Stage | Objective | Primary MCP Tools / Subagents | Exit Condition |
| :--- | :--- | :--- | :--- |
| **1. Recall** | Load workspace facts, past fixes, and invariants | `memory_recall`, `graph_query`, `graph_contradictions`, `cognitive_status` | Prior constraints & known traps surfaced |
| **2. Hypothesize** | State falsifiable claims before making risky bets | `hypothesis_record` | Hypothesis has predictions + `falsification_test` |
| **3. Decompose** | Build verifiable Goal DAG with explicit criteria | `goal_create`, `goal_tree` (or delegate to `agi-architect`) | Leaf goals have `acceptance_criteria` & `verification_command` |
| **4. Execute** | Implement in small increments; share state | `blackboard_post`, `memory_store` (`working`) | Implementation ready for adversarial audit |
| **5. Verify** | Red-team design/code and prove criteria empirically | `agi-critic`, `agi-verifier`, `goal_update`, `hypothesis_evaluate` | Zero `CRITICAL` critiques; all criteria `done` via command evidence |
| **6. Consolidate** | Persist durable lessons and distill reusable skills | `memory_store`, `graph_upsert_node`, `graph_upsert_edge`, `memory_consolidate`, `agi-evolver` | Lessons saved; working noise compacted |

## Exact MCP Tool Sequence

### Stage 1 — Recall
```json
memory_recall(query="<task keywords>", workspace="<workspace_path>", limit=8, include_global=true, expand_graph=true)
graph_query(entity_name="<core module or subsystem>", workspace="<workspace_path>", max_hops=2)
graph_contradictions(workspace="<workspace_path>")
```

### Stage 2 — Hypothesize
```json
hypothesis_record(
  statement="<falsifiable claim about architecture or behavior>",
  goal_id="<parent_goal_id>",
  workspace="<workspace_path>",
  predictions=["<observable prediction 1>", "<observable prediction 2>"],
  falsification_test="<exact test/command that would disprove this>",
  confidence=0.6
)
```

### Stage 3 — Decompose
```json
goal_create(
  title="<milestone or subgoal title>",
  description="<scope and interface contract>",
  acceptance_criteria=["<binary check 1>", "<binary check 2>"],
  verification_command="<exact shell command returning exit 0>",
  parent_id="<optional parent goal id>",
  depends_on=["<prerequisite goal id>"],
  workspace="<workspace_path>",
  conversation_id="<conversation_id>",
  priority=8,
  status="active"
)
goal_tree(workspace="<workspace_path>", conversation_id="<conversation_id>", include_done=false)
```

### Stage 5 — Adversarial Verify & Close
```json
hypothesis_evaluate(hypothesis_id="<hyp_id>", evidence="<observed output>", supports=true, confidence_delta=0.25)
goal_update(
  goal_id="<goal_id>",
  status="done",
  criteria_updates=[{"index": 0, "done": true}, {"index": 1, "done": true}],
  notes="Verified via pytest: 24/24 passed (exit 0)."
)
```

### Stage 6 — Consolidate & Evolve
```json
memory_store(
  tier="semantic",
  title="<concise invariant or architecture decision>",
  content="<verified fact + file/symbol references>",
  workspace="<workspace_path>",
  tags=["architecture", "<subsystem>"],
  importance=0.8,
  confidence=0.9
)
memory_consolidate(workspace="<workspace_path>", working_ttl_hours=24.0)
```

## Concrete Example

Task: Add WAL concurrency hardening to `core/store.py` without breaking existing callers.

1. **Recall**: `memory_recall(query="sqlite WAL locking store", workspace="/repo")` returns prior note on `busy_timeout=5000`.
2. **Hypothesize**: `hypothesis_record(statement="Enabling WAL + busy_timeout=5000 eliminates multi-thread OperationalError under 16 concurrent writers", falsification_test="Run 16-thread stress test with 500 writes each")`.
3. **Decompose**: `goal_create(title="Harden SQLite concurrency", acceptance_criteria=["WAL and foreign_keys enabled on connect", "16-thread stress test passes with 0 lock errors"], verification_command="python3 -m unittest tests/test_memory_graph.py -v")`.
4. **Execute**: Implement `connect()` pragmas and context-managed transactions.
5. **Verify**: Delegate to `agi-critic` (checks rollback on exception & connection leak) and `agi-verifier` (runs `verification_command`, marks both criteria `done`, evaluates hypothesis `supports=True`, transitions goal to `done`).
6. **Consolidate**: Store verified WAL invariant in `semantic` memory and run `memory_consolidate`.

## Common Mistakes & Anti-Patterns

| Mistake | Why It Fails | Correct Action |
| :--- | :--- | :--- |
| Skipping `memory_recall` before planning | Repeats dead ends or violates recorded workspace invariants | Always recall workspace + global memories first |
| Creating goals without `acceptance_criteria` | Metacognitive Stop Gate cannot verify completion; vague "done" claims | Write binary, testable criteria and a `verification_command` |
| Passing `force=True` on `goal_update(..., status="done")` | Bypasses dependency and criterion enforcement, hiding defects | Verify unmet criteria empirically or mark goal `blocked`/`failed` |
| Self-certifying high-risk changes | Confirmation bias misses edge cases and coupling bugs | Invoke `agi-critic` for red-teaming and `agi-verifier` for execution |
| Dumping raw logs into `semantic` memory | Pollutes high-signal recall with noisy transient text | Put traces in `working` or `episodic`; reserve `semantic` for distilled facts |
