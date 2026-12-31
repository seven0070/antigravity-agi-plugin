---
name: agi-memory-graph
description: "Use when persisting cross-session lessons, indexing architecture entities and dependencies into the knowledge graph, querying multi-hop relationships, resolving conflicting facts or outdated memories, or compacting noisy working/episodic memory."
---

# AGI Memory & Knowledge Graph

Operational playbook for the 4-tier hybrid memory engine (FTS5 BM25 + TF-IDF cosine + Ebbinghaus recency + graph expansion) and typed Knowledge Graph.

## Quick Reference

| Need | Tier / Structure | Exact MCP Tool |
| :--- | :--- | :--- |
| Save scratch trace or in-flight state | `working` | `memory_store(tier="working", ...)` |
| Record what happened (bug, fix, experiment) | `episodic` | `memory_store(tier="episodic", ...)` |
| Record verified invariant, spec, or fact | `semantic` | `memory_store(tier="semantic", ...)` |
| Save reusable step-by-step runbook | `procedural` | `memory_store(tier="procedural", ...)` |
| Retrieve relevant context across tiers | Hybrid search + 1-hop KG | `memory_recall(query=..., expand_graph=true)` |
| Deduplicate, promote patterns, prune TTL | Maintenance | `memory_consolidate(workspace=..., working_ttl_hours=24.0)` |
| Supersede or delete outdated memory | Lifecycle | `memory_forget(memory_id=..., superseded_by=...)` |
| Register entity (module, API, concept, bug) | KG node | `graph_upsert_node(kind=..., name=...)` |
| Connect entities with typed evidence edge | KG edge | `graph_upsert_edge(src_name=..., relation=..., dst_name=...)` |
| Traverse N-hop dependencies / impact radius | KG BFS | `graph_query(entity_name=..., max_hops=2)` |
| Detect conflicting claims or `contradicts` edges | Consistency audit | `graph_contradictions(workspace=...)` |

## Exact MCP Tool Patterns

### 1. Scoped Hybrid Recall
```json
memory_recall(
  query="authentication token refresh race condition",
  workspace="/path/to/repo",
  tiers=["semantic", "procedural", "episodic"],
  limit=8,
  include_global=true,
  expand_graph=true
)
```
Note: `memory_recall` safely sanitizes hostile punctuation/operators (`foo:bar`, `a/b-c`, `NOT`, `OR`), excludes superseded records, and reinforces `access_count`.

### 2. Clean Supersession (Updating Outdated Truths)
Never leave two conflicting `semantic` memories active:
```json
# Step 1: Write the updated truth
memory_store(
  tier="semantic",
  title="SQLite busy timeout raised to 5000ms",
  content="core/store.py sets PRAGMA busy_timeout=5000 (updated from 1000ms).",
  workspace="/path/to/repo",
  tags=["sqlite", "concurrency"],
  importance=0.8,
  confidence=0.95
)
# Step 2: Supersede the old record using the returned new_id
memory_forget(memory_id="<old_memory_id>", hard_delete=false, superseded_by="<new_memory_id>")
```

### 3. Typed Knowledge Graph Modeling
Use consistent lowercase node kinds (`module`, `service`, `api`, `invariant`, `bug`, `decision`, `skill`) and verb relations (`depends_on`, `implements`, `calls`, `owns`, `mitigates`, `contradicts`, `supersedes`):
```json
graph_upsert_node(
  kind="module",
  name="core/memory.py",
  workspace="/path/to/repo",
  attributes={"responsibilities": ["hybrid recall", "FTS5 sanitization", "consolidation"]},
  confidence=0.95
)
graph_upsert_edge(
  src_name="core/memory.py",
  src_kind="module",
  relation="depends_on",
  dst_name="core/store.py",
  dst_kind="module",
  workspace="/path/to/repo",
  weight=1.0,
  evidence="Imports CognitiveStore, new_id, now_iso"
)
```

### 4. Impact Analysis & Contradiction Detection
```json
graph_query(entity_name="core/store.py", workspace="/path/to/repo", max_hops=2, limit=25)
graph_contradictions(workspace="/path/to/repo")
```

## Concrete Example

Auditing a schema change in `core/store.py`:
1. Call `graph_query(entity_name="core/store.py", max_hops=2)` → returns 2-hop dependents (`core/memory.py`, `core/goals.py`, `hooks/session_start.py`, `server/mcp_server.py`).
2. Call `graph_contradictions(workspace="/repo")` → flags a `semantic` memory claiming "`goals` table omits `verification_command`" contradicting a newer memory noting "`goals` table includes `verification_command`".
3. Verify `core/store.py`, call `memory_forget(memory_id="<stale_id>", superseded_by="<current_id>")`, and store the verified schema invariant.

## Common Mistakes & Anti-Patterns

| Mistake | Impact | Fix |
| :--- | :--- | :--- |
| Storing secrets, API keys, or raw user PII | Permanent sensitive data leakage in local SQLite DB | Redact to env var names (e.g., `$NVIDIA_API_KEY`) before calling `memory_store` |
| Tagging project-specific quirks with `workspace="global"` | Pollutes unrelated repositories during `include_global=true` recall | Use exact workspace root path for repo facts; `"global"` only for universal principles |
| Using `hard_delete=true` instead of `superseded_by` | Loses audit trail of why an assumption changed | Prefer `memory_forget(memory_id=..., superseded_by=new_id)` |
| Creating fragmented entity names (`Store`, `core.store`, `store.py`) | Splits graph neighborhoods across duplicate nodes | Standardize canonical names (e.g., repo-relative file path `core/store.py`) |
| Never running `memory_consolidate` | Duplicate episodes and stale `working` errors degrade recall signal | Run `memory_consolidate` at milestone wrap-up or via `agi-evolver` |
