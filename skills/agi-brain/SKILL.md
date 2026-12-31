---
name: agi-brain
description: "Use when initializing, reading, writing, reindexing, or auditing the persistent Obsidian-compatible brain/ markdown vault, persisting durable cross-session codebase knowledge or engineering principles, or syncing vault notes into the SQLite Memory and Knowledge Graph store."
---

# AGI Brain Vault (Obsidian-Compatible Persistent Knowledge)

Operational runbook for maintaining the human-readable, Obsidian-compatible `brain/` markdown vault alongside the `antigravity-agi` SQLite Memory and Knowledge Graph store.

The brain vault is the foundation of the entire cognitive workflow — every agent, subagent, skill, and session reads it. Low-quality or speculative notes degrade every downstream decision. Before writing anything, ask: **"Does this genuinely improve how the system operates?"** If the answer isn't a clear yes, don't write it.

## Vault Location & Initialization

`BrainVaultEngine` resolves the vault directory in order:
1. Explicit `vault_dir` parameter (when provided)
2. `<workspace>/brain/` if the workspace already contains a `brain/` directory
3. Global fallback `<data_dir>/brain/` (`$PLUGIN_DATA/brain/` or `$AGI_DATA_DIR/brain/`)

Bootstrap a workspace or global vault non-destructively (seeds the 16 starter engineering principles without overwriting existing user notes):

```json
vault_init(workspace="<workspace_path>", seed_principles=true, force=false)
```

## Before Writing (Mandatory Read-First Rule)

Always read the vault index before creating or editing any note so you update existing notes instead of duplicating knowledge:

1. Read `agi://brain/index` (or call `vault_read(note_ref="index", workspace="<workspace_path>")`).
2. Read the relevant topic entrypoint — for principles, read `agi://brain/principles` (or `vault_read(note_ref="principles")`).
3. For directories without a dedicated index file yet, scan nearby notes via `vault_read` and prefer editing an existing note over creating a new file.

## Vault Structure & Conventions

```text
brain/
├── index.md              <- root entrypoint; auto-maintained link-only index
├── principles.md         <- link-only index for principles/
├── principles/           <- engineering and design principles (16 starter notes)
├── codebase/             <- project-specific architecture, invariants, and gotchas
└── plans/                <- phased implementation plans (plans/index.md + NN-slug/)
```

**Structural rules:**
- **One topic per file**: `codebase/deploy-gotchas.md`, never a sprawling mega-file.
- **File naming**: lowercase, hyphenated slugs (`^[a-z0-9][a-z0-9-]*$`), e.g. `worktree-gotchas.md`.
- **Link-only indexes**: keep `index.md`, `principles.md`, and `plans/index.md` scannable with `[[wikilinks]]` only — no inlined prose.
- **Never edit `index.md` directly**: `vault_write` and `vault_reindex` rebuild `brain/index.md` deterministically so every note on disk stays reachable from the root.
- **New top-level categories**: if you introduce a new category directory, add a link-only entrypoint for it and run `vault_reindex`.

## Wikilinks & Knowledge Graph Sync

- Format: `[[section/file-name]]` (e.g., `[[principles/prove-it-works]]`, `[[codebase/sqlite-wal]]`).
- Heading anchors (`[[section/file-name#heading]]`) are stripped automatically during resolution.
- When `vault_write(..., sync_memory=true)` or `vault_reindex(...)` runs, every note is idempotently mirrored into:
  - **MemoryEngine**: `procedural` tier for `principles/*`, `semantic` tier for all other notes (keyed by `source="brain_vault:<stem>"`, zero duplicates).
  - **KnowledgeGraph**: node `(kind="brain_note", name="<stem>")` with directed `links_to` edges for every `[[wikilink]]`.

## Writing Style

- Bullets over prose; zero preamble or filler.
- Plain markdown starting with `# Title` — no Obsidian YAML frontmatter inside brain notes.
- Keep notes **under 50 lines**; split into focused sibling notes if longer (`vault_audit` flags notes over `max_lines=60`).
- **Hard Security Rule**: never store API keys, tokens, credentials, private keys, or raw customer PII in vault notes — use environment variable placeholders (`$VAR_NAME`).

## Durability Test (Decide Where Knowledge Belongs)

Before writing to `brain/`, ask: **"Would I include this in a prompt for a *different* task?"**

| Answer | Destination | Tool |
| :--- | :--- | :--- |
| **Yes — durable cross-task knowledge** | `brain/` vault (unless structurally enforceable first!) | `vault_write` |
| **No — plan-specific detail** | Active plan under `brain/plans/NN-slug/` | `vault_write(relative_path="plans/...")` |
| **No — skill workflow or edge case** | Evolve the relevant skill | `skill_propose` → `skill_validate` → `skill_promote` |
| **No — follow-up engineering work** | Tracked goal in Goal DAG | `goal_create` |
| **No — transient trace or incident log** | `working` or `episodic` SQLite memory | `memory_store` |

Check `[[principles/encode-lessons-in-structure]]` before writing a prose note: if a lesson can be enforced by a lint rule, test, hook, or script, encode it structurally instead.

## Exact MCP Tool Sequence

```json
vault_init(workspace="<workspace_path>", seed_principles=true)
vault_read(note_ref="[[principles/prove-it-works]]", workspace="<workspace_path>")
vault_write(
  relative_path="codebase/sqlite-wal-locking.md",
  content="# SQLite WAL Locking\n\n- Always set `PRAGMA busy_timeout=5000` on every connection.\n- See [[principles/serialize-shared-state-mutations]].\n",
  workspace="<workspace_path>",
  sync_memory=true
)
vault_reindex(workspace="<workspace_path>")
vault_audit(workspace="<workspace_path>", max_lines=60)
```

## Maintenance

- Delete outdated or subsumed notes rather than letting stale facts accumulate.
- Merge overlapping notes before adding new ones, then run `vault_reindex` and `vault_audit`.
- Use `agi-meditate` periodically to prune low-signal notes, repair broken wikilinks, and distill new principles.
