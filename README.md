# Antigravity AGI — Cognitive OS Plugin (v1.1.0)

**Antigravity AGI** (`antigravity-agi`) is a native, zero-dependency (Python 3.12 stdlib) Cognitive Operating System plugin for Antigravity. It combines a persistent 4-tier SQLite/FTS5 memory and typed knowledge graph MCP server with an Obsidian-compatible **Brainmaxxing** markdown vault (`brain/`) pre-seeded with 16 battle-tested engineering principles, six reflective/planning/review cognitive workflows, five native lifecycle hooks, a five-agent Cognitive Council with a shared blackboard, and an autonomous skill self-evolution pipeline.

---

## Architecture & The 6 Pillars

```text
antigravity-agi-plugin/
├── plugin.json             # Native Antigravity plugin manifest (v1.1.0)
├── mcp_config.json         # Stdio MCP server registration ("antigravity-agi")
├── hooks.json              # 5 native ProtoJSON lifecycle hooks
├── NOTICE                  # MIT attribution for poteto/brainmaxxing
├── rules/AGENTS.md         # Cognitive Operating Protocol (< 8 KB)
├── brain_template/         # Starter Obsidian brain/ vault + 16 engineering principles
├── core/                   # Pure Python 3.12 SQLite-WAL cognitive engines
│   ├── store.py            # SQLite WAL + FTS5 schema & atomic transactions
│   ├── memory.py           # 4-tier hybrid recall & memory consolidation
│   ├── graph.py            # Typed Knowledge Graph, BFS & contradiction detection
│   ├── goals.py            # Goal DAG enforcement & Bayesian hypotheses
│   ├── blackboard.py       # Multi-agent shared blackboard + memory mirroring
│   ├── evolution.py        # Skill validation, staging, atomic promotion & rollback
│   ├── vault.py            # Obsidian brain/ vault engine, auto-index & SQLite/KG sync
│   ├── ruminate.py         # Antigravity & Claude JSONL transcript extractor/batcher
│   └── adapters.py         # Optional Gemini / NVIDIA NIM external reasoning
├── hooks/                  # Native lifecycle hook scripts
├── server/                 # Pure-stdlib JSON-RPC 2.0 stdio MCP server (29 tools, 6 resources)
├── agents/                 # 5 specialist Antigravity subagents
├── skills/                 # 11 progressive-disclosure cognitive skills (5 OS + 6 Brainmaxxing)
├── scripts/                # install.sh and doctor.py diagnostics
└── tests/                  # End-to-end unittest suite
```

1. **Persistent 4-Tier Memory & Typed Knowledge Graph**: SQLite WAL + FTS5 (`porter unicode61`) hybrid retrieval combining BM25, token/trigram TF-IDF cosine similarity, Ebbinghaus recency/access reinforcement, importance weighting, and 1-hop Knowledge Graph entity expansion—plus contradiction detection and memory consolidation.
2. **Obsidian-Compatible Brainmaxxing Vault & 16 Starter Principles**: Human-readable markdown second brain (`brain/` in workspace or `$PLUGIN_DATA/brain/`) using `[[wikilinks]]`, deterministic auto-indexing, programmatic vault auditing, and 100% idempotent mirroring into SQLite `MemoryEngine` (`procedural` for principles, `semantic` for notes) and `KnowledgeGraph` (`brain_note` nodes + `links_to` edges).
3. **Metacognitive Goal DAG & Hypothesis Engine**: Hierarchical goals with dependency enforcement (`depends_on`), binary `acceptance_criteria`, executable `verification_command`s, and falsification-driven Bayesian hypotheses (`open` → `supported` / `refuted`).
4. **Native Lifecycle Hooks**: Automatic cognitive OS boot (`SessionStart`), debounced contextual memory recall (`PreInvocation`), catastrophic command blocking + doom-loop detection (`PreToolUse` / `PostToolUse`), and a guaranteed one-shot Metacognitive Stop Gate (`Stop`).
5. **Multi-Agent Cognitive Council & Blackboard**: Five specialist native subagents (`agi-architect`, `agi-critic`, `agi-researcher`, `agi-verifier`, `agi-evolver`) coordinating proposals, critiques, evidence, and decisions on a persistent blackboard.
6. **Autonomous Skill Self-Evolution**: Versioned skill lifecycle (`draft` → `staged` → `promoted` → `rolled_back`) with strict slug/frontmatter validation, security linting, path-confinement checks, atomic file replacement, usage telemetry, and instant rollback on regression.

---

## Brainmaxxing Obsidian Vault & 16 Starter Principles

Calling `vault_init` non-destructively initializes `brain/` (preferring `<workspace>/brain/` when present, otherwise `<data_dir>/brain/`) with 16 portable engineering principles organized into five categories:

- **Core (6)**: `foundational-thinking`, `redesign-from-first-principles`, `subtract-before-you-add`, `outcome-oriented-execution`, `experience-first`, `exhaust-the-design-space`
- **Architecture (4)**: `boundary-discipline`, `make-operations-idempotent`, `migrate-callers-then-delete-legacy-apis`, `serialize-shared-state-mutations`
- **Verification (2)**: `prove-it-works`, `fix-root-causes`
- **Delegation (3)**: `cost-aware-delegation`, `guard-the-context-window`, `never-block-on-the-human`
- **Meta (1)**: `encode-lessons-in-structure`

Every write via `vault_write` enforces lowercase hyphenated slugs, blocks path/symlink escapes, rebuilds `brain/index.md` atomically, and syncs the note + `[[wikilinks]]` into SQLite and the Knowledge Graph.

---

## Installation & Verification

### Install

```bash
bash scripts/install.sh
```

The installer registers the `antigravity-agi` plugin in your Antigravity configuration (`~/.gemini/config/`), ensures the persistent data directory exists, and wires the stdio MCP server and root `hooks.json`.

### Health Check (`doctor.py`)

```bash
python3 scripts/doctor.py
```

Verifies Python 3.12+, SQLite FTS5 support, manifest and `hooks.json` schema integrity, `rules/AGENTS.md` size cap, agent/skill frontmatter validity, MCP server handshake across all 29 tools and 6 resources, and data directory permissions.

---

## Environment Variables

Core functionality operates **100% locally** with zero external API keys or third-party packages.

| Variable | Required | Default / Behavior |
| :--- | :--- | :--- |
| `PLUGIN_DATA` | Optional | Primary data directory path (set automatically by Antigravity plugin runtime). |
| `AGI_DATA_DIR` | Optional | Fallback override for data directory if `PLUGIN_DATA` is unset (defaults to `~/.gemini/config/antigravity-agi/data`). |
| `GEMINI_API_KEY` | Optional | Enables optional `external_reason(provider="gemini"\|"auto")` via Gemini REST `generateContent`. Never logged or stored. |
| `NVIDIA_API_KEY` | Optional | Enables optional `external_reason(provider="nvidia"\|"auto")` via NVIDIA NIM chat completions. Never logged or stored. |

Data resolution precedence: explicit argument → `$PLUGIN_DATA` → `$AGI_DATA_DIR` → `~/.gemini/config/antigravity-agi/data`.

---

## MCP Server Reference (`antigravity-agi`)

### 29 MCP Tools

| Category | Tool | Purpose |
| :--- | :--- | :--- |
| **Brain Vault & Rumination (6)** | `vault_init` | Initialize `brain/` (`codebase/`, `plans/`, `principles/`), non-destructively seed the 16 starter principles, and build `index.md`. |
| | `vault_read` | Read a vault note by `[[wikilink]]`, `[[wikilink#heading]]`, or relative path with strict path/symlink confinement. |
| | `vault_write` | Atomically write a slug-validated markdown note, deterministically rebuild `index.md`, and idempotently sync to SQLite + KG. |
| | `vault_reindex` | Rebuild `brain/index.md` deterministically and idempotently sync all vault notes and `[[wikilinks]]` to SQLite + KG. |
| | `vault_audit` | Programmatically detect orphans, broken wikilinks, oversized notes (`> max_lines`), index drift, and emit a `=== path ===` snapshot. |
| | `ruminate_extract` | Parse Antigravity (`transcript.jsonl`) and compatible JSONL chat logs, redact secrets, and emit balanced batch manifests for parallel mining. |
| **Memory (4)** | `memory_store` | Store a `working`, `episodic`, `semantic`, or `procedural` memory with workspace scope, tags, importance, and confidence. |
| | `memory_recall` | Hybrid recall (FTS5 BM25 + TF-IDF cosine + Ebbinghaus recency + 1-hop KG boost) with hostile-query sanitization. |
| | `memory_consolidate` | Deduplicate near-identical episodes (Jaccard > 0.85), promote recurring patterns, and prune stale `working` memories. |
| | `memory_forget` | Soft-supersede (`superseded_by`) or hard-delete an outdated memory. |
| **Knowledge Graph (4)** | `graph_upsert_node` | Upsert a canonicalized entity node (`kind`, `name`, `attributes`, `confidence`). |
| | `graph_upsert_edge` | Upsert a typed directed relationship between two entities with `weight` and `evidence`. |
| | `graph_query` | Multi-hop BFS neighborhood traversal returning `{root, nodes, edges, paths}`. |
| | `graph_contradictions` | Detect explicit `contradicts` edges and conflicting active `semantic` memories. |
| **Goals & Hypotheses (5)** | `goal_create` | Create a goal node with `acceptance_criteria`, `verification_command`, `parent_id`, `depends_on`, and `priority`. |
| | `goal_update` | Update status, confidence, criteria completion, and notes (enforces unmet dependencies/criteria unless `force=true`). |
| | `goal_tree` | Retrieve nested active/verifying goal DAG with parsed `acceptance_criteria` and `unmet_criteria`. |
| | `hypothesis_record` | Record a falsifiable hypothesis with `predictions`, `falsification_test`, and initial `confidence`. |
| | `hypothesis_evaluate` | Append empirical evidence and update bounded Bayesian confidence (`>= 0.85` → `supported`, `<= 0.15` → `refuted`). |
| **Blackboard (3)** | `blackboard_post` | Post a typed entry (`proposal`, `critique`, `evidence`, `decision`, `question`) to a shared topic. |
| | `blackboard_read` | Read entries filtered by `topic`, `workspace`, `status`, and `limit`. |
| | `blackboard_resolve` | Mark open entries on a topic `resolved`, record final `decision`, and optionally mirror to `semantic` memory. |
| **Skill Evolution (5)** | `skill_propose` | Validate and stage a new versioned skill (`<data_dir>/staged_skills/<name>/v<N>/SKILL.md`). |
| | `skill_validate` | Lint a candidate skill for slug safety, YAML frontmatter, body depth, and dangerous shell/secret patterns. |
| | `skill_promote` | Atomically promote a validated staged skill to `<data_dir>/evolved_skills/<name>/SKILL.md`. |
| | `skill_rollback` | Atomically restore a prior promoted version or cleanly remove a rolled-back v1 skill. |
| | `skill_telemetry` | Record success/failure outcomes; flags `needs_attention: true` if `total >= 3` and `failure_rate > 0.4`. |
| **Diagnostics & Adapter (2)** | `cognitive_status` | Return unified health metrics across memory tiers, graph size, active goals, contradictions, and evolved skills. |
| | `external_reason` | Optional second-opinion reasoning via Gemini or NVIDIA NIM; degrades cleanly offline when unconfigured. |

### 6 MCP Resources

| Resource URI | Format | Description |
| :--- | :--- | :--- |
| `agi://status` | `application/json` | Live cognitive OS health snapshot (memory counts, graph summary, active goals, contradictions, evolved skills). |
| `agi://goals/active` | `application/json` | Current nested Goal DAG of unfinished (`pending`, `active`, `blocked`, `verifying`) goals and unmet criteria. |
| `agi://memory/recent` | `application/json` | Most recently created/reinforced memories across tiers for rapid situational awareness. |
| `agi://graph/summary` | `application/json` | Knowledge Graph entity/edge distribution, top hubs, and open contradictions summary. |
| `agi://brain/index` | `text/markdown` | Current `brain/index.md` root wikilink directory of the active Obsidian vault. |
| `agi://brain/principles` | `text/markdown` | Current `brain/principles.md` entrypoint listing all active engineering principles. |

---

## Native Lifecycle Hooks (`hooks.json`)

All hooks execute in pure Python 3.12 stdlib, emit strict camelCase ProtoJSON, and fail open safely on malformed input or storage errors.

| Event | Script | Timeout | Behavior |
| :--- | :--- | :---: | :--- |
| `SessionStart` | `hooks/session_start.py` | `10s` | Boots `CognitiveStore` (and brain vault awareness) and injects `<AGI_COGNITIVE_OS_BOOT>` (top memories, active goals, contradictions, evolved skill count). |
| `PreInvocation` | `hooks/pre_invocation.py` | `10s` | On `invocationNum == 0`, debounces by prompt hash, runs hybrid `MemoryEngine.recall` + active goal check, and injects `<AGI_MEMORY_RECALL>`. |
| `PreToolUse` | `hooks/pre_tool_use.py` | `5s` | Blocks catastrophic shell commands (`deny`), requires confirmation for high-risk irreversible git/SQL actions (`ask`), and triggers **AGI Loop Guard** (`ask`) on the 3rd+ consecutive identical failing tool call. |
| `PostToolUse` | `hooks/post_tool_use.py` | `5s` | Tracks per-signature `failure_streaks` in atomic scratch state, logs deduplicated `working` failure memories on error, and clears streaks on success. |
| `Stop` | `hooks/stop_gate.py` | `10s` | Checks `GoalEngine.get_goal_tree` on `NO_TOOL_CALL` termination; fires a guaranteed one-shot `continue` prompt if active/verifying goals still have unmet `acceptance_criteria`. |

---

## Specialist Subagents (`agents/`)

| Subagent | File | Access Profile | Role |
| :--- | :--- | :--- | :--- |
| `agi-architect` | `agents/agi-architect.md` | Read + Specs + MCP | First-principles architecture, trade-offs, interface contracts, recursive `goal_create` DAGs, blackboard proposals. |
| `agi-critic` | `agents/agi-critic.md` | Read-Only + MCP | Adversarial red-teamer auditing edge cases, security flaws, principle compliance (`agi-review`), vault/skill audits (`agi-meditate`), and `graph_contradictions`. |
| `agi-researcher` | `agents/agi-researcher.md` | Read-Only + Web + MCP | Deep codebase/web exploration (`agi-plan`), parallel transcript batch mining (`agi-ruminate`), synthesized into verified `semantic` memories and KG triples. |
| `agi-verifier` | `agents/agi-verifier.md` | Read + Commands + MCP | Independent empirical verifier executing real commands against `goal_tree` criteria (`prove-it-works`) and updating `goal_update` / `hypothesis_evaluate`. |
| `agi-evolver` | `agents/agi-evolver.md` | Read + Commands + MCP | Post-task `memory_consolidate`, reusable skill distillation/validation/promotion, telemetry tracking, and regression rollback. |

---

## Progressive-Disclosure Cognitive Skills (`skills/` — 11 Skills)

### Cognitive OS Skills (5)

| Skill | Path | Trigger Scope |
| :--- | :--- | :--- |
| `agi-cognitive-loop` | `skills/agi-cognitive-loop/SKILL.md` | Complex multi-step tasks, verifiable goal decomposition, and structured end-to-end execution. |
| `agi-memory-graph` | `skills/agi-memory-graph/SKILL.md` | Cross-session memory persistence, KG entity modeling, multi-hop impact queries, supersession, and compaction. |
| `agi-council-orchestration` | `skills/agi-council-orchestration/SKILL.md` | Coordinating multiple specialist subagents on the shared blackboard for high-stakes designs or audits. |
| `agi-skill-evolution` | `skills/agi-skill-evolution/SKILL.md` | Distilling repeatable solutions into versioned skills, validating/promoting specs, and rolling back regressions. |
| `agi-metacognitive-debugging` | `skills/agi-metacognitive-debugging/SKILL.md` | Breaking doom loops after Loop Guard triggers and running falsification-first root-cause diagnosis. |

### Brainmaxxing Vault & Cognitive Workflow Skills (6)

| Skill | Path | Trigger Scope |
| :--- | :--- | :--- |
| `agi-brain` | `skills/agi-brain/SKILL.md` | Initializing, reading, writing, reindexing, and auditing the Obsidian `brain/` vault with the Durability Test and SQLite/KG sync. |
| `agi-reflect` | `skills/agi-reflect/SKILL.md` | Post-session / post-correction reflection prioritizing structural enforcement (`encode-lessons-in-structure`) before routing to vault, memory, skills, or goals. |
| `agi-meditate` | `skills/agi-meditate/SKILL.md` | Periodic vault/rules/memory/skill audit via programmatic `vault_audit`, Stage 1 Auditor with `< 3` early-exit gate, and Stage 2 Synthesis + Distillation + Skill Review. |
| `agi-ruminate` | `skills/agi-ruminate/SKILL.md` | Mining archived Antigravity & compatible JSONL conversation transcripts via `ruminate_extract` and parallel batch analysts to surface recurring corrections. |
| `agi-plan` | `skills/agi-plan/SKILL.md` | Principle-grounded planning into small, independently shippable phases under `brain/plans/NN-slug/` with complexity triage, alternatives check, and static+runtime verification. |
| `agi-review` | `skills/agi-review/SKILL.md` | Principle-grounded review of diffs, PRs, or plans with BIG/SMALL auto-triage, 5-stage pipeline, numbered severity-graded issues with A/B/C tradeoffs, and verdict. |

---

## Running Tests

Run the full pure-stdlib `unittest` suite from the plugin root:

```bash
python3 -m unittest discover -s tests -v
```

---

## License & Attribution

Licensed under the **MIT License**.

The Obsidian-compatible `brain/` vault methodology, 16 starter engineering principles (`brain_template/`), and the `agi-brain`, `agi-reflect`, `agi-meditate`, `agi-ruminate`, `agi-plan`, and `agi-review` cognitive workflows are adapted for Antigravity from [`poteto/brainmaxxing`](https://github.com/poteto/brainmaxxing) (Copyright (c) 2026 Lauren Tan, MIT License). See [`NOTICE`](NOTICE) for full attribution details.
