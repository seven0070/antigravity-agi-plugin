---
name: agi-ruminate
description: "Use when mining past Antigravity or compatible JSONL conversation transcripts to uncover uncaptured user corrections, recurring preferences, codebase gotchas, workflow friction, or skill gaps that were never persisted to the brain vault."
---

# AGI Ruminate

Mine archived conversation transcripts for durable, brain-worthy knowledge that was never captured during live sessions. Complements `agi-reflect` (current session) and `agi-meditate` (vault audit) by scanning historical conversations across the workspace.

## Process

### 1. Snapshot Existing Brain Knowledge

Build a single brain snapshot so batch analysts know what is already captured and skip known topics without loading the whole vault into the orchestrator's context:

```json
vault_audit(
  workspace="<workspace_path>",
  max_lines=60,
  snapshot_path="/tmp/agi-brain-snapshot-ruminate.md"
)
```

Read `agi://brain/index` to note the top-level topic list.

### 2. Locate Transcripts & Extract Batches via `ruminate_extract`

Identify the transcript archive directory — typically Antigravity conversation logs under `~/.gemini/jetski/brain/` or `~/.gemini/antigravity*/` (containing `transcript.jsonl`), or another exported JSONL conversation directory.

Run `ruminate_extract` to parse JSONL files into clean `[USER]` / `[ASSISTANT]` text logs, redact common secret/token patterns, skip redundant `transcript_full.jsonl` siblings, and divide conversations into balanced batch manifests:

```json
ruminate_extract(
  source_dir="<transcripts_dir>",
  output_dir="/tmp/agi-ruminate-out",
  batches=5,
  from_date="2026-01-01",
  min_size=200
)
```

**Choosing `batches` (`N`):** roughly 1 batch per 20 conversations, minimum `2`, maximum `10`. Omit `from_date`/`to_date` to scan the entire archive.

### 3. Dispatch Parallel Read-Only Batch Analysts

Spawn `N` parallel read-only analysts (one per batch manifest) using `invoke_subagent` (`agi-researcher` or `research`), or Antigravity Swarm workers if operating inside an active Swarm.

Provide every analyst with:
- Its assigned batch manifest path (`/tmp/agi-ruminate-out/batches/batch_<k>.txt`)
- Its output path (`/tmp/agi-ruminate-out/findings_<k>.md`) — or request structured markdown returned directly
- The existing brain snapshot (`/tmp/agi-brain-snapshot-ruminate.md`) so already-captured knowledge is skipped
- Explicit extraction targets:
  - **User corrections**: exact moments the user corrected an approach, code choice, or misunderstanding (**quote the user verbatim**)
  - **Recurring preferences**: style, tooling, or architectural choices the user repeatedly asked for or pushed back on
  - **Technical learnings**: codebase-specific invariants, architecture truths, and gotchas
  - **Workflow patterns**: how the user prefers planning, testing, delegation, or reviews to run
  - **Frustrations**: repeated friction points, wasted effort, or failure loops
  - **Skills wished for**: recurring workflows or capabilities the user asked for repeatedly

### 4. Synthesize & Filter Aggressively

Once all batch analysts finish, read all batch findings, deduplicate across batches, and cross-reference against `brain/` and `memory_recall`.

Apply strict signal filters before presenting anything:
- **Frequency**: Did this recur across multiple conversations, or did the user correct the same mistake more than once? Capture *patterns*, not one-off incidents.
- **Factual accuracy**: Contradictions where an existing `brain/` note is now wrong are always worth fixing regardless of frequency.
- **Impact**: Would leaving this uncaptured cause repeated wasted effort or production risk in future sessions?

**Discard aggressively.** Presenting 3 crisp, high-signal findings beats presenting 9 noisy ones.

### 5. Present Findings Table & Apply Approved Changes Only

Present a concise findings table and confirm with the user via `ask_question` (or direct approval) before writing anything. Be candid about which items are recurring patterns vs. notable one-offs.

```markdown
| # | Finding | Frequency / Evidence (User Quotes) | Proposed Destination & Action |
| :--- | :--- | :--- | :--- |
| 1 | ... | 3 sessions — *"never mock location data"* | Update `codebase/...` via `vault_write` |
```

Apply **only** user-approved items, routing each to the highest-leverage destination:
- **Structural check first**: if enforceable via lint/test/hook (`[[principles/encode-lessons-in-structure]]`), implement or file via `goal_create`.
- **Brain vault**: update existing notes before creating new ones via `vault_write(..., sync_memory=true)` (`< 50` lines, `[[wikilinks]]`).
- **Skill improvements**: read the target skill first, then evolve via `skill_propose` → `skill_validate` → `skill_promote` (see `agi-skill-evolution`).
- **SQLite memory**: supersede outdated facts via `memory_forget(superseded_by=...)` or record distilled episodes via `memory_store`.

Run `vault_reindex(workspace="<workspace_path>")` if any vault files were modified outside `vault_write`.

### 6. Clean Up Temporary Artifacts

Remove temporary extraction outputs and snapshots (e.g., `/tmp/agi-ruminate-out` and `/tmp/agi-brain-snapshot-ruminate.md`) and ensure any spawned Swarm helpers are shut down cleanly.

## Guidelines

- **Quote the user**: direct user corrections carry the highest signal — preserve their exact wording in the evidence column.
- **Prefer reduction**: when a finding is a specific instance of an existing principle, strengthen the existing note instead of creating a new one.
- **Never leak secrets**: `ruminate_extract` redacts common keys, and you must also verify zero credentials or PII enter `brain/` notes or SQLite memory.
