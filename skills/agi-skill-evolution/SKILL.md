---
name: agi-skill-evolution
description: "Use when recurring multi-step solutions or debugging workflows have proven effective across tasks and should be distilled into a versioned skill, when validating or promoting staged skills, or when telemetry flags a degraded evolved skill requiring atomic rollback."
---

# AGI Autonomous Skill Evolution

Operational runbook for safely distilling verified experience into versioned skills (`draft` → `staged` → `promoted` → `rolled_back`) with strict validation, security linting, telemetry tracking, and atomic rollback.

## Quick Reference

| Action | MCP Tool | Safety Guardrail |
| :--- | :--- | :--- |
| Mine recurring patterns | `memory_consolidate`, `memory_recall(tiers=["episodic","procedural"])` | Require verified, repeatable leverage (not one-off fixes) |
| Stage new skill version | `skill_propose(name, description, content, source_episodes=[...])` | Enforces slug regex, frontmatter, path confinement, security lint |
| Check spec before promoting | `skill_validate(name, content)` | Reports blocking `errors` and non-blocking `warnings` |
| Activate skill atomically | `skill_promote(name, version=..., target_skills_dir=...)` | Atomic `.tmp` + `os.replace`; blocks symlink/path escapes |
| Record outcome telemetry | `skill_telemetry(name, success=true|false, notes=...)` | Sets `needs_attention: true` when `total >= 3` and `failure_rate > 0.4` |
| Revert regressed skill | `skill_rollback(name, target_version=...)` | Atomically restores prior version (or cleans up v1 cleanly) |

## Skill Specification Requirements (Enforced by `skill_validate`)

1. **Slug**: `name` MUST match `^[a-z0-9][a-z0-9-]{1,62}$` (lowercase letters, digits, hyphens; no `..`, `/`, spaces, or uppercase).
2. **YAML Frontmatter**: Delimited by `---` with exact `name` matching the skill slug and a non-empty third-person `description` (`<= 1024` chars) starting with `"Use when..."`.
3. **Security Lint**: Zero destructive shell operations (e.g., recursive root deletion, piping remote downloads directly into a shell, or dynamic shell `eval` substitution) and zero hardcoded credentials or provider API keys.
4. **Actionable Body**: At least `40` characters of concrete procedural steps, verification commands, and anti-patterns after frontmatter.

## Exact MCP Workflow

### 1. Validate & Propose
```json
skill_validate(
  name="sqlite-wal-recovery",
  content="---\nname: sqlite-wal-recovery\ndescription: \"Use when diagnosing SQLite WAL lock contention or checkpoint bloat.\"\n---\n\n# SQLite WAL Recovery\n\n1. Check `PRAGMA journal_mode` and `PRAGMA busy_timeout`...\n"
)
skill_propose(
  name="sqlite-wal-recovery",
  description="Use when diagnosing SQLite WAL lock contention or checkpoint bloat.",
  content="---\nname: sqlite-wal-recovery\ndescription: \"Use when diagnosing SQLite WAL lock contention or checkpoint bloat.\"\n---\n\n# SQLite WAL Recovery\n\n1. Check `PRAGMA journal_mode` and `PRAGMA busy_timeout`...\n",
  source_episodes=["mem_a1b2c3d4e5f6", "mem_9876543210ab"]
)
```
If validation fails, `skill_propose` records `status="rejected"` and returns `validation_report.errors`—fix all errors before re-proposing.

### 2. Promote Atomically
```json
skill_promote(name="sqlite-wal-recovery", version=1)
```

### 3. Monitor Telemetry & Rollback on Regression
```json
skill_telemetry(name="sqlite-wal-recovery", success=false, notes="Checkpoint command failed on read-only mount")
```
Whenever `skill_telemetry` returns `needs_attention: true` (or a human/verifier reports bad guidance):
```json
skill_rollback(name="sqlite-wal-recovery")
```
Then store an `episodic` memory explaining why vN failed before proposing vN+1.

## Concrete Example

After resolving SQLite FTS5 query syntax crashes twice in different workspaces:
1. `agi-evolver` runs `memory_consolidate()` and finds 2 recurring `episodic` memories.
2. Drafts `fts5-query-sanitization` with exact tokenization rules and test assertions; runs `skill_validate` → `valid: true`.
3. Calls `skill_propose(..., source_episodes=[id1, id2])` → staged as `v1`.
4. Calls `skill_promote(name="fts5-query-sanitization", version=1)` → atomically written to `<data_dir>/evolved_skills/fts5-query-sanitization/SKILL.md`.
5. Across 4 subsequent uses, `skill_telemetry` records 4 successes (`needs_attention: false`).

## Common Mistakes & Anti-Patterns

| Mistake | Why It Fails | Fix |
| :--- | :--- | :--- |
| Proposing a skill after a single trivial fix | Bloats skill inventory with low-leverage noise | Require recurring value or high-cost failure prevention backed by `source_episodes` |
| Embedding workspace-specific absolute paths or secrets | Fails portability or triggers security-lint rejection | Parameterize paths (`<workspace>`) and env var names (`$VAR`) |
| Ignoring `needs_attention: true` in telemetry | Broken procedural advice repeatedly misleads future turns | Immediately call `skill_rollback` and diagnose the root cause |
| Hand-editing promoted files directly on disk | Breaks DB version history and rollback integrity | Always go through `skill_propose` → `skill_validate` → `skill_promote` |
| Writing workflow summaries into `description` | Causes agents to follow the short description instead of loading `SKILL.md` | Keep `description` strictly to trigger symptoms (`"Use when..."`) |
