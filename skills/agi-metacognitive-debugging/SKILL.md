---
name: agi-metacognitive-debugging
description: "Use when a bug resists initial fixes, the AGI Loop Guard pauses a repeated failing tool call, tests fail intermittently or mysteriously, or a Stop Gate warning indicates unmet verification criteria requiring falsification-driven root-cause diagnosis."
---

# AGI Metacognitive Debugging

Falsification-first debugging protocol designed to break doom loops, defeat confirmation bias, and turn hard bugs into permanent immunity.

## Quick Reference

| Symptom / Trigger | Immediate Action | MCP Tools / Subagents |
| :--- | :--- | :--- |
| `AGI Loop Guard` triggered (`PreToolUse` `ask`) | STOP retrying identical command; pivot to diagnostic hypothesis | `memory_recall`, `hypothesis_record` |
| Unexplained test or runtime failure | Form 2+ competing hypotheses with discriminating tests | `hypothesis_record`, `graph_query` |
| Suspected stale assumption or doc mismatch | Check conflicting claims in Knowledge Graph | `graph_contradictions`, `agi-researcher` |
| Test passed or failed on diagnostic probe | Update Bayesian confidence immediately | `hypothesis_evaluate(supports=true|false)` |
| Fix applied; tempted to declare victory | Verify independently with real command + regression test | `agi-verifier`, `goal_update` |
| Root cause resolved | Immunize future sessions against recurrence | `memory_store` (`episodic` + `semantic`), `graph_upsert_edge` |

## 5-Step Falsification Protocol

### Step 1 — Freeze & Recall (Break the Loop)
When a command or edit fails twice with the same signature (or triggers Loop Guard):
1. Do NOT rerun the same call or apply speculative shotgun edits.
2. Recall past failures and module couplings:
```json
memory_recall(query="<error message or failing symbol>", workspace="<workspace_path>", limit=6)
graph_query(entity_name="<failing module>", workspace="<workspace_path>", max_hops=2)
```

### Step 2 — Record Competing Hypotheses
Write at least two mutually exclusive root-cause hypotheses with explicit falsification tests:
```json
hypothesis_record(
  statement="Hook fails because stdin JSON contains camelCase toolCall.args while parser reads snake_case",
  workspace="<workspace_path>",
  predictions=["Inspecting parsed dict shows args==None when stdin uses camelCase"],
  falsification_test="Run hook with minimal camelCase fixture and assert parsed args dict",
  confidence=0.55
)
hypothesis_record(
  statement="Hook fails because sys.path lacks plugin root when launched from workspace cwd",
  workspace="<workspace_path>",
  predictions=["Running python3 hooks/pre_tool_use.py from /tmp raises ModuleNotFoundError: core"],
  falsification_test="Run hook subprocess with cwd=/tmp and inspect stderr",
  confidence=0.45
)
```

### Step 3 — Run the Cheapest Discriminating Test
Execute a single read-only or isolated diagnostic command that falsifies at least one hypothesis. Immediately update confidence:
```json
hypothesis_evaluate(
  hypothesis_id="<hyp_id_1>",
  evidence="Minimal camelCase fixture parsed args cleanly; parser already handles camelCase.",
  supports=false,
  confidence_delta=0.4
)
hypothesis_evaluate(
  hypothesis_id="<hyp_id_2>",
  evidence="Subprocess with cwd=/tmp failed with ModuleNotFoundError: No module named 'core'.",
  supports=true,
  confidence_delta=0.35
)
```
Note: `confidence <= 0.15` auto-marks `refuted`; `confidence >= 0.85` auto-marks `supported`.

### Step 4 — Minimal Fix + Independent Verification
Apply the smallest fix addressing the supported root cause, add a regression test covering the exact failure mode, and delegate verification to `agi-verifier` (updating `goal_update` with observed pass output).

### Step 5 — Immunize Future Sessions
Record the failure pattern and invariant so the cognitive OS recalls it before a future agent hits the same trap:
```json
memory_store(
  tier="episodic",
  title="Fix: hook ModuleNotFoundError when invoked outside plugin root",
  content="Root cause: hooks launched with workspace cwd lacked plugin root on sys.path. Fix: insert Path(__file__).resolve().parent.parent at sys.path[0]. Verified via subprocess test from temp cwd.",
  workspace="<workspace_path>",
  tags=["hooks", "sys.path", "bugfix"],
  importance=0.85,
  confidence=0.95
)
```
If the same debugging class recurs across multiple tasks, invoke `agi-evolver` to distill a reusable skill.

## Concrete Example

Loop Guard fires on 3rd failing `python3 -m unittest tests/test_hooks.py`:
1. Agent pauses instead of re-running; calls `memory_recall` and inspects stderr.
2. Records H1 ("temp `AGI_DATA_DIR` not isolated between tests") and H2 ("`stop_gate.py` returns extra key rejected by strict schema test").
3. Runs single test `test_stop_gate_schema` → output shows `AssertionError: Unexpected key 'status'` → evaluates H1 `supports=False` (`refuted`), H2 `supports=True` (`supported`).
4. Removes extra key in `stop_gate.py`, runs full suite via `agi-verifier` (exit 0), stores `episodic` lesson + `semantic` rule on strict ProtoJSON hook output keys.

## Common Mistakes & Anti-Patterns

| Mistake | Why It Fails | Correct Action |
| :--- | :--- | :--- |
| Fighting the Loop Guard by retrying the same call | Wastes turns and never reveals the hidden variable | Stop immediately; formulate competing hypotheses and run a discriminating probe |
| Chasing only one hypothesis (confirmation bias) | Misinterprets ambiguous output as confirmation | Write at least 2 competing hypotheses and seek falsifying evidence |
| Editing multiple subsystems at once before reproducing | Makes causality impossible to isolate and introduces new bugs | Reproduce minimally first, change one variable, verify |
| Skipping `memory_store` after fixing a gnarly bug | Future sessions hit the identical trap from scratch | Persist root cause + fix in `episodic` and durable invariant in `semantic` |
| Calling `external_reason` blindly before reading local errors | Wastes latency without concrete evidence | Gather exact stack trace and minimal repro first; use `external_reason` only for genuine second opinions |
