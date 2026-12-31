"""Autonomous skill validation, staging, atomic promotion, rollback, and telemetry."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from core.store import CognitiveStore, new_id, now_iso

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")

VALID_SKILL_STATUSES: tuple[str, ...] = (
    "draft",
    "staged",
    "promoted",
    "rolled_back",
    "rejected",
)

_SECURITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Catastrophic recursive root deletion (`rm -rf /`)",
        re.compile(
            r"\brm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|--recursive\s+--force|--force\s+--recursive)\s+/(?:\*|(?=[\s\"'`;|&)]|$))",
            re.IGNORECASE,
        ),
    ),
    (
        "Remote script piped to shell (`curl ... | sh`)",
        re.compile(r"\bcurl\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.IGNORECASE),
    ),
    (
        "Remote script piped to shell (`wget ... | bash`)",
        re.compile(r"\bwget\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.IGNORECASE),
    ),
    (
        "Dynamic shell evaluation (`eval $(...)`)",
        re.compile(r"\beval\s+[\"']?\$\(", re.IGNORECASE),
    ),
    (
        "Hardcoded secret key (`sk-...`)",
        re.compile(r"\bsk-[A-Za-z0-9_-]{10,}\b"),
    ),
    (
        "Hardcoded Google API key (`AIza...`)",
        re.compile(r"\bAIza[0-9A-Za-z_-]{12,}\b"),
    ),
    (
        "Hardcoded GitHub token",
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    ),
    (
        "Hardcoded AWS access key",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    ),
    (
        "Embedded private key block",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ),
)


def _strip_yaml_quotes(value: str) -> str:
    val = value.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        inner = val[1:-1]
        if val[0] == '"':
            inner = (
                inner.replace('\\"', '"')
                .replace("\\n", "\n")
                .replace("\\t", "\t")
                .replace("\\\\", "\\")
            )
        return inner
    return val


def _parse_frontmatter(content: str) -> tuple[dict[str, Any] | None, str, list[str]]:
    """Parse YAML frontmatter delimited by --- lines using pure Python stdlib."""
    errors: list[str] = []
    if not isinstance(content, str):
        return None, "", ["Skill content must be a string"]

    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, content, ["Missing opening YAML frontmatter delimiter ('---')"]

    closing_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_idx = idx
            break

    if closing_idx is None:
        return None, "", ["Missing closing YAML frontmatter delimiter ('---')"]

    fm_lines = lines[1:closing_idx]
    body = "\n".join(lines[closing_idx + 1 :])

    parsed: dict[str, Any] = {}
    i = 0
    while i < len(fm_lines):
        raw = fm_lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        if raw[0].isspace():
            errors.append(f"Unexpected indentation in frontmatter line {i + 2}: {raw!r}")
            i += 1
            continue

        if ":" not in raw:
            errors.append(f"Invalid YAML frontmatter line {i + 2}: {raw!r}")
            i += 1
            continue

        key_part, val_part = raw.split(":", 1)
        key = key_part.strip()
        if not key or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            errors.append(f"Invalid YAML frontmatter key {key!r} on line {i + 2}")
            i += 1
            continue

        val = val_part.strip()
        if val in ("|", "|-", ">", ">-"):
            block_lines: list[str] = []
            i += 1
            while i < len(fm_lines):
                nxt = fm_lines[i]
                if nxt.strip() == "":
                    block_lines.append("")
                    i += 1
                elif nxt[0].isspace():
                    block_lines.append(nxt.lstrip())
                    i += 1
                else:
                    break
            joiner = "\n" if val.startswith("|") else " "
            parsed[key] = joiner.join(line for line in block_lines).strip()
            continue

        if val == "":
            # Could be a YAML list on following indented lines
            list_items: list[str] = []
            j = i + 1
            while j < len(fm_lines):
                nxt = fm_lines[j]
                nxt_strip = nxt.strip()
                if not nxt_strip or nxt_strip.startswith("#"):
                    j += 1
                    continue
                if nxt_strip.startswith("- ") and (nxt[0].isspace() or nxt_strip.startswith("- ")):
                    list_items.append(_strip_yaml_quotes(nxt_strip[2:]))
                    j += 1
                else:
                    break
            if list_items:
                parsed[key] = list_items
                i = j
            else:
                parsed[key] = ""
                i += 1
            continue

        parsed[key] = _strip_yaml_quotes(val)
        i += 1

    return parsed, body, errors


def _assert_no_symlink_escape(base_dir: Path, target_path: Path) -> Path:
    """Verify target_path stays inside base_dir with no symlink traversal."""
    resolved_base = base_dir.resolve()
    try:
        rel_parts = target_path.relative_to(base_dir).parts
    except ValueError as exc:
        raise ValueError(
            f"Path {target_path} escapes base directory {base_dir}"
        ) from exc

    cursor = resolved_base
    for part in rel_parts:
        if part in ("", ".", ".."):
            raise ValueError(f"Invalid path component {part!r} in {target_path}")
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"Symlink escape detected at {cursor}")

    resolved_target = cursor.resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise ValueError(
            f"Resolved path {resolved_target} escapes base directory {resolved_base}"
        )
    return resolved_target


def _atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically using a same-directory temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _row_to_skill(row: sqlite3.Row) -> dict[str, Any]:
    success_count = int(row["success_count"] or 0)
    failure_count = int(row["failure_count"] or 0)
    total = success_count + failure_count
    failure_rate = round(failure_count / total, 4) if total > 0 else 0.0
    needs_attention = total >= 3 and failure_rate > 0.4
    return {
        "id": row["id"],
        "name": row["name"],
        "version": int(row["version"]),
        "status": row["status"],
        "description": row["description"],
        "content": row["content"],
        "validation_report": json.loads(row["validation_report_json"] or "{}"),
        "target_path": row["target_path"],
        "source_episodes": json.loads(row["source_episodes_json"] or "[]"),
        "success_count": success_count,
        "failure_count": failure_count,
        "total_runs": total,
        "failure_rate": failure_rate,
        "needs_attention": needs_attention,
        "created_at": row["created_at"],
        "promoted_at": row["promoted_at"],
    }


class SkillEvolutionEngine:
    """Validates, stages, promotes, rolls back, and monitors self-evolved skills."""

    def __init__(
        self,
        store: CognitiveStore,
        staging_root: Path | None = None,
    ) -> None:
        self.store = store
        self.staging_root = (
            Path(staging_root)
            if staging_root is not None
            else (self.store.data_dir / "staged_skills")
        )
        self.default_promoted_dir = self.store.data_dir / "evolved_skills"

    def validate_skill_spec(self, name: str, content: str) -> dict[str, Any]:
        """Validate skill slug, YAML frontmatter, body substance, and security rules."""
        errors: list[str] = []
        warnings: list[str] = []

        if not isinstance(name, str) or not name:
            errors.append("Skill name must be a non-empty string")
        else:
            if "/" in name or "\\" in name or ".." in name:
                errors.append(
                    f"Skill name {name!r} contains forbidden path traversal characters"
                )
            elif not SLUG_RE.fullmatch(name):
                errors.append(
                    f"Skill name {name!r} must match {SLUG_RE.pattern} (lowercase alphanumeric and hyphens, 2-63 chars)"
                )

        parsed_fm, body, fm_errors = _parse_frontmatter(content)
        errors.extend(fm_errors)
        fm: dict[str, Any] = parsed_fm if isinstance(parsed_fm, dict) else {}

        if parsed_fm is not None:
            fm_name = fm.get("name")
            if not isinstance(fm_name, str) or not fm_name.strip():
                errors.append("Frontmatter must declare a non-empty 'name'")
            elif isinstance(name, str) and fm_name.strip() != name:
                errors.append(
                    f"Frontmatter name {fm_name!r} does not match skill name {name!r}"
                )

            fm_desc = fm.get("description")
            if not isinstance(fm_desc, str) or not fm_desc.strip():
                errors.append("Frontmatter must declare a non-empty 'description'")
            elif len(fm_desc.strip()) > 1024:
                errors.append(
                    f"Frontmatter description exceeds 1024 chars ({len(fm_desc.strip())})"
                )
            elif not fm_desc.strip().lower().startswith("use when"):
                warnings.append(
                    "Recommended: frontmatter description should start with 'Use when...'"
                )

        if len(body.strip()) < 40:
            errors.append(
                f"Skill body must contain at least 40 actionable characters after frontmatter (got {len(body.strip())})"
            )

        if isinstance(content, str):
            for label, pattern in _SECURITY_PATTERNS:
                if pattern.search(content):
                    errors.append(f"Security lint failed: {label}")

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "parsed_frontmatter": fm,
        }

    def propose(
        self,
        name: str,
        description: str,
        content: str,
        *,
        source_episodes: list[str] | None = None,
    ) -> dict[str, Any]:
        """Validate a skill proposal, stage valid versions on disk, and record in SQLite."""
        report = self.validate_skill_spec(name, content)
        episodes = [str(e).strip() for e in (source_episodes or []) if str(e).strip()]
        status = "staged" if report["valid"] else "rejected"
        clean_desc = str(description or "").strip() or str(
            report["parsed_frontmatter"].get("description", "")
        ).strip()
        skill_id = new_id("skill")
        ts = now_iso()
        staged_path: str | None = None

        with self.store.transaction() as conn:
            row_ver = conn.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS next_ver FROM evolved_skills WHERE name = ?",
                (str(name),),
            ).fetchone()
            next_version = int(row_ver["next_ver"])

            if report["valid"]:
                self.staging_root.mkdir(parents=True, exist_ok=True)
                candidate = self.staging_root / name / f"v{next_version}" / "SKILL.md"
                resolved_staged = _assert_no_symlink_escape(self.staging_root, candidate)
                _atomic_write_text(candidate, content)
                staged_path = str(resolved_staged)

            conn.execute(
                """
                INSERT INTO evolved_skills (
                    id, name, version, status, description, content,
                    validation_report_json, target_path, source_episodes_json,
                    success_count, failure_count, created_at, promoted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, 0, 0, ?, NULL)
                """,
                (
                    skill_id,
                    str(name),
                    next_version,
                    status,
                    clean_desc,
                    str(content),
                    json.dumps(report),
                    json.dumps(episodes),
                    ts,
                ),
            )
            row = conn.execute(
                "SELECT * FROM evolved_skills WHERE id = ?", (skill_id,)
            ).fetchone()

        result = _row_to_skill(row)
        result["staged_path"] = staged_path
        return result

    def promote(
        self,
        name: str,
        *,
        version: int | None = None,
        target_skills_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Atomically promote a validated staged/rolled-back skill version to target dir."""
        if not isinstance(name, str) or not SLUG_RE.fullmatch(name):
            raise ValueError(f"Invalid skill name: {name!r}")

        target_dir = (
            Path(target_skills_dir)
            if target_skills_dir is not None
            else self.default_promoted_dir
        )
        target_dir.mkdir(parents=True, exist_ok=True)

        with self.store.transaction() as conn:
            if version is not None:
                row = conn.execute(
                    "SELECT * FROM evolved_skills WHERE name = ? AND version = ?",
                    (name, int(version)),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM evolved_skills
                    WHERE name = ? AND status IN ('staged', 'rolled_back')
                    ORDER BY version DESC LIMIT 1
                    """,
                    (name,),
                ).fetchone()

            if row is None:
                raise ValueError(
                    f"No promotable skill version found for {name!r}"
                    + (f" v{version}" if version is not None else "")
                )

            if row["status"] not in ("staged", "rolled_back"):
                raise ValueError(
                    f"Skill {name!r} v{row['version']} has status {row['status']!r} and cannot be promoted"
                )

            recheck = self.validate_skill_spec(name, row["content"])
            if not recheck["valid"]:
                raise ValueError(
                    f"Skill {name!r} v{row['version']} failed validation: {'; '.join(recheck['errors'])}"
                )

            skill_dir = target_dir / name
            skill_file = skill_dir / "SKILL.md"
            resolved_target = _assert_no_symlink_escape(target_dir, skill_file)

            _atomic_write_text(skill_file, row["content"])

            ts = now_iso()
            conn.execute(
                """
                UPDATE evolved_skills
                SET status = 'staged'
                WHERE name = ? AND status = 'promoted' AND version != ?
                """,
                (name, int(row["version"])),
            )
            conn.execute(
                """
                UPDATE evolved_skills
                SET status = 'promoted',
                    promoted_at = ?,
                    target_path = ?
                WHERE id = ?
                """,
                (ts, str(resolved_target), row["id"]),
            )
            updated = conn.execute(
                "SELECT * FROM evolved_skills WHERE id = ?", (row["id"],)
            ).fetchone()

        return _row_to_skill(updated)

    def rollback(
        self,
        name: str,
        *,
        target_version: int | None = None,
        target_skills_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Atomically roll back a promoted skill to a previous version or remove v1."""
        if not isinstance(name, str) or not SLUG_RE.fullmatch(name):
            raise ValueError(f"Invalid skill name: {name!r}")

        with self.store.transaction() as conn:
            current = conn.execute(
                """
                SELECT * FROM evolved_skills
                WHERE name = ? AND status = 'promoted'
                ORDER BY version DESC LIMIT 1
                """,
                (name,),
            ).fetchone()

            if current is None:
                raise ValueError(f"No currently promoted skill found for {name!r}")

            if target_skills_dir is not None:
                target_dir = Path(target_skills_dir)
            elif current["target_path"]:
                target_dir = Path(current["target_path"]).parent.parent
            else:
                target_dir = self.default_promoted_dir

            target_dir.mkdir(parents=True, exist_ok=True)
            skill_dir = target_dir / name
            skill_file = skill_dir / "SKILL.md"
            resolved_target = _assert_no_symlink_escape(target_dir, skill_file)

            if target_version is not None:
                restore_row = conn.execute(
                    """
                    SELECT * FROM evolved_skills
                    WHERE name = ? AND version = ? AND version != ?
                    """,
                    (name, int(target_version), int(current["version"])),
                ).fetchone()
                if restore_row is None:
                    raise ValueError(
                        f"Target rollback version v{target_version} not found for {name!r}"
                    )
                if restore_row["status"] == "rejected":
                    raise ValueError(
                        f"Cannot roll back to rejected version v{target_version} of {name!r}"
                    )
            else:
                restore_row = conn.execute(
                    """
                    SELECT * FROM evolved_skills
                    WHERE name = ?
                      AND version < ?
                      AND status IN ('staged', 'rolled_back')
                    ORDER BY (promoted_at IS NOT NULL) DESC, version DESC
                    LIMIT 1
                    """,
                    (name, int(current["version"])),
                ).fetchone()

            conn.execute(
                "UPDATE evolved_skills SET status = 'rolled_back' WHERE id = ?",
                (current["id"],),
            )

            if restore_row is not None:
                recheck = self.validate_skill_spec(name, restore_row["content"])
                if not recheck["valid"]:
                    raise ValueError(
                        f"Restore target {name!r} v{restore_row['version']} failed validation"
                    )
                _atomic_write_text(skill_file, restore_row["content"])
                ts = now_iso()
                conn.execute(
                    """
                    UPDATE evolved_skills
                    SET status = 'promoted',
                        promoted_at = ?,
                        target_path = ?
                    WHERE id = ?
                    """,
                    (ts, str(resolved_target), restore_row["id"]),
                )
                active_row = conn.execute(
                    "SELECT * FROM evolved_skills WHERE id = ?", (restore_row["id"],)
                ).fetchone()
                return {
                    "name": name,
                    "action": "restored",
                    "rolled_back_version": int(current["version"]),
                    "active_version": int(restore_row["version"]),
                    "target_path": str(resolved_target),
                    "skill": _row_to_skill(active_row),
                }

            # No prior version to restore: clean up disk file and empty dir
            skill_file.unlink(missing_ok=True)
            try:
                if skill_dir.exists() and not any(skill_dir.iterdir()):
                    skill_dir.rmdir()
            except OSError:
                pass

            return {
                "name": name,
                "action": "removed",
                "rolled_back_version": int(current["version"]),
                "active_version": None,
                "target_path": str(resolved_target),
                "skill": None,
            }

    def record_telemetry(
        self,
        name: str,
        *,
        success: bool,
        notes: str = "",
    ) -> dict[str, Any]:
        """Record execution outcome telemetry and flag degraded skills."""
        with self.store.transaction() as conn:
            row = conn.execute(
                """
                SELECT * FROM evolved_skills
                WHERE name = ?
                ORDER BY (status = 'promoted') DESC, version DESC
                LIMIT 1
                """,
                (name,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Skill not found: {name!r}")

            if success:
                conn.execute(
                    "UPDATE evolved_skills SET success_count = success_count + 1 WHERE id = ?",
                    (row["id"],),
                )
            else:
                conn.execute(
                    "UPDATE evolved_skills SET failure_count = failure_count + 1 WHERE id = ?",
                    (row["id"],),
                )

            updated = conn.execute(
                "SELECT * FROM evolved_skills WHERE id = ?", (row["id"],)
            ).fetchone()

        result = _row_to_skill(updated)
        result["notes"] = str(notes or "")
        return result

    def list_skills(self, *, status: str | None = None) -> list[dict[str, Any]]:
        """List evolved skill versions optionally filtered by status."""
        if status is not None and status not in VALID_SKILL_STATUSES:
            raise ValueError(
                f"Invalid skill status {status!r}; expected one of {VALID_SKILL_STATUSES}"
            )
        conn = self.store.connect()
        try:
            if status is not None:
                rows = conn.execute(
                    "SELECT * FROM evolved_skills WHERE status = ? ORDER BY name ASC, version DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM evolved_skills ORDER BY name ASC, version DESC"
                ).fetchall()
        finally:
            conn.close()
        return [_row_to_skill(r) for r in rows]
