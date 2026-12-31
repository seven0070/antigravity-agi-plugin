"""Obsidian-compatible Brain Vault engine synchronized with CognitiveStore.

Provides deterministic wikilink indexing, path-safe note reading/writing,
idempotent synchronization into MemoryEngine + KnowledgeGraph, vault auditing,
and flat snapshot generation.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .graph import KnowledgeGraph
from .memory import MemoryEngine
from .store import CognitiveStore, new_id, now_iso

WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = PLUGIN_ROOT / "brain_template"

_SLUG_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_H1_RE = re.compile(r"^\s*#\s+(.+?)\s*$")
_SKIP_SYNC_PATHS: frozenset[str] = frozenset({"index.md", "plans/index.md"})


def _atomic_write_text(target: Path, content: str) -> None:
    """Atomically write UTF-8 text to target using a sibling temp file + os.replace."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _normalize_wikilink_target(raw_target: str) -> str:
    """Normalize a raw wikilink inner target to a clean relative stem."""
    cleaned = raw_target.strip().replace("\\", "/")
    if cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    return cleaned.strip("/")


def _extract_wikilinks(content: str) -> list[str]:
    """Extract unique normalized wikilink targets preserving order of appearance."""
    seen: set[str] = set()
    links: list[str] = []
    for raw in WIKILINK_RE.findall(content or ""):
        norm = _normalize_wikilink_target(raw)
        if norm and norm not in seen:
            seen.add(norm)
            links.append(norm)
    return links


def _extract_all_wikilinks(content: str) -> list[str]:
    """Extract all normalized wikilink targets (including duplicates, for index verification)."""
    links: list[str] = []
    for raw in WIKILINK_RE.findall(content or ""):
        norm = _normalize_wikilink_target(raw)
        if norm:
            links.append(norm)
    return links


def _extract_title(content: str, rel_stem: str) -> str:
    """Extract first Markdown H1 title or derive a readable title from the note stem."""
    for line in (content or "").splitlines():
        match = _H1_RE.match(line)
        if match:
            title = match.group(1).strip()
            if title:
                return title
    leaf = rel_stem.rsplit("/", 1)[-1]
    return leaf.replace("-", " ").replace("_", " ").strip().title() or rel_stem


def _has_hidden_part(rel_path: Path) -> bool:
    """Return True if any path segment starts with a dot (e.g. .obsidian, .tmp)."""
    return any(part.startswith(".") for part in rel_path.parts)


def _iter_vault_markdown_files(vault_root: Path) -> list[tuple[str, Path]]:
    """Return sorted (relative_posix_path, full_path) for safe .md files inside vault_root."""
    resolved_root = vault_root.resolve()
    if not resolved_root.is_dir():
        return []

    found: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        # Prune hidden directories and symlinks pointing outside the vault
        kept_dirs: list[str] = []
        current_dir = Path(dirpath)
        for dname in sorted(dirnames):
            if dname.startswith("."):
                continue
            dpath = current_dir / dname
            if dpath.is_symlink():
                try:
                    if not dpath.resolve(strict=False).is_relative_to(resolved_root):
                        continue
                except OSError:
                    continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            if fname.startswith(".") or not fname.endswith(".md"):
                continue
            fpath = current_dir / fname
            try:
                resolved_file = fpath.resolve(strict=True)
            except OSError:
                continue
            if not resolved_file.is_relative_to(resolved_root):
                continue
            if not resolved_file.is_file():
                continue
            rel = fpath.relative_to(resolved_root)
            if _has_hidden_part(rel):
                continue
            found.append((rel.as_posix(), fpath))

    found.sort(key=lambda item: item[0])
    return found


def _assert_inside_vault(candidate: Path, vault_root: Path) -> None:
    """Verify candidate and all existing parent components stay within vault_root."""
    resolved_root = vault_root.resolve()
    # Walk from vault_root down to candidate checking existing symlinks
    try:
        rel = candidate.relative_to(vault_root)
    except ValueError as exc:
        raise ValueError(f"Path escapes vault root: {candidate}") from exc

    cur = resolved_root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink() or cur.exists():
            resolved_cur = cur.resolve(strict=False)
            if not resolved_cur.is_relative_to(resolved_root):
                raise ValueError(f"Symlink escape outside vault rejected: {rel.as_posix()}")

    resolved_target = candidate.resolve(strict=False)
    if not resolved_target.is_relative_to(resolved_root):
        raise ValueError(f"Resolved path escapes vault root: {rel.as_posix()}")


def _parse_read_note_ref(note_ref: str) -> str:
    """Parse wikilink/stem/path reference into a validated relative .md POSIX path."""
    if not isinstance(note_ref, str):
        raise ValueError("Note reference must be a string")

    raw = note_ref.strip()
    if raw.startswith("[[") and raw.endswith("]]"):
        raw = raw[2:-2].strip()

    # Strip optional wikilink alias and heading anchor
    if "|" in raw:
        raw = raw.split("|", 1)[0].strip()
    if "#" in raw:
        raw = raw.split("#", 1)[0].strip()

    if not raw or "\x00" in raw:
        raise ValueError("Note reference must be non-empty")
    if "\\" in raw:
        raise ValueError(f"Backslashes are not allowed in note reference: {note_ref!r}")
    if raw.startswith("/") or Path(raw).is_absolute():
        raise ValueError(f"Absolute paths are not allowed: {note_ref!r}")

    parts = raw.split("/")
    for part in parts:
        if not part or part in (".", ".."):
            raise ValueError(f"Path traversal or empty segment rejected: {note_ref!r}")

    rel_posix = "/".join(parts)
    if not rel_posix.endswith(".md"):
        rel_posix = f"{rel_posix}.md"
    return rel_posix


def _validate_write_relative_path(relative_path: str) -> str:
    """Validate and normalize relative_path for write_note with lowercase slug enforcement."""
    if not isinstance(relative_path, str):
        raise ValueError("relative_path must be a string")

    raw = relative_path.strip()
    if not raw or "\x00" in raw:
        raise ValueError("relative_path must be non-empty")
    if "\\" in raw:
        raise ValueError(f"Backslashes are not allowed in relative_path: {relative_path!r}")
    if raw.startswith("/") or Path(raw).is_absolute():
        raise ValueError(f"Absolute paths are not allowed: {relative_path!r}")

    parts = raw.split("/")
    for part in parts:
        if not part or part in (".", ".."):
            raise ValueError(f"Invalid path segment in relative_path: {relative_path!r}")

    # Directory segments must all be valid lowercase slugs
    for dir_seg in parts[:-1]:
        if not _SLUG_SEGMENT_RE.match(dir_seg):
            raise ValueError(
                f"Invalid directory slug {dir_seg!r}; must match ^[a-z0-9][a-z0-9-]*$"
            )

    leaf = parts[-1]
    if leaf.lower().endswith(".md"):
        if not leaf.endswith(".md"):
            raise ValueError(f"Markdown extension must be lowercase .md: {relative_path!r}")
        stem = leaf[:-3]
    else:
        stem = leaf

    if not _SLUG_SEGMENT_RE.match(stem):
        raise ValueError(
            f"Invalid note filename slug {stem!r}; must match ^[a-z0-9][a-z0-9-]*$"
        )

    rel_posix = "/".join([*parts[:-1], f"{stem}.md"])
    if rel_posix.lower() == "index.md":
        raise ValueError(
            "Direct overwrite of index.md is disallowed; index.md is managed by rebuild_index()"
        )
    return rel_posix


class BrainVaultEngine:
    """Obsidian-compatible Brain Vault manager backed by CognitiveStore."""

    def __init__(
        self,
        store: CognitiveStore,
        *,
        template_dir: Path | None = None,
    ) -> None:
        self.store = store
        self.memory = MemoryEngine(store)
        self.graph = KnowledgeGraph(store)
        self.template_dir = Path(template_dir) if template_dir else TEMPLATE_DIR

    def resolve_vault_dir(
        self,
        *,
        workspace: str | None = None,
        explicit_dir: str | Path | None = None,
    ) -> Path:
        """Resolve the target vault directory with explicit -> workspace/brain -> data_dir/brain precedence."""
        if explicit_dir is not None and str(explicit_dir).strip():
            return Path(explicit_dir).expanduser().resolve()

        if workspace is not None and str(workspace).strip():
            ws_str = str(workspace).strip()
            if ws_str != "global":
                ws_path = Path(ws_str).expanduser()
                if ws_path.is_dir() and (ws_path / "brain").is_dir():
                    return (ws_path / "brain").resolve()

        return (self.store.data_dir / "brain").resolve()

    def init_vault(
        self,
        *,
        vault_dir: str | Path | None = None,
        workspace: str | None = None,
        seed_principles: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        """Initialize vault subdirectories, seed starter templates without overwriting existing notes, and index."""
        vdir = self.resolve_vault_dir(workspace=workspace, explicit_dir=vault_dir)
        vdir.mkdir(parents=True, exist_ok=True)
        for subdir in ("codebase", "plans", "principles"):
            (vdir / subdir).mkdir(parents=True, exist_ok=True)

        seeded_files: list[str] = []
        if seed_principles and self.template_dir.is_dir():
            template_files = _iter_vault_markdown_files(self.template_dir)
            for rel_posix, src_path in template_files:
                dst_path = vdir / rel_posix
                if dst_path.exists() and not force:
                    continue
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src_path, dst_path)
                seeded_files.append(rel_posix)

        idx_res = self.rebuild_index(vault_dir=vdir)
        index_rebuilt = bool(idx_res["changed"] or "index.md" in seeded_files)
        return {
            "vault_dir": str(vdir),
            "seeded_files": seeded_files,
            "total_notes": int(idx_res["indexed_count"]),
            "index_rebuilt": index_rebuilt,
        }

    def read_note(
        self,
        note_ref: str,
        *,
        vault_dir: str | Path | None = None,
        workspace: str | None = None,
    ) -> dict[str, Any]:
        """Read a vault note by wikilink, stem, or relative path with strict traversal/symlink guards."""
        rel_path = _parse_read_note_ref(note_ref)
        vdir = self.resolve_vault_dir(workspace=workspace, explicit_dir=vault_dir)
        target = vdir / rel_path
        _assert_inside_vault(target, vdir)

        if not target.exists():
            raise FileNotFoundError(f"Vault note not found: {rel_path}")
        if not target.is_file():
            raise ValueError(f"Vault note path is not a file: {rel_path}")

        content = target.read_text(encoding="utf-8")
        rel_stem = rel_path[:-3]
        return {
            "path": rel_path,
            "full_path": str(target.resolve()),
            "title": _extract_title(content, rel_stem),
            "content": content,
            "wikilinks": _extract_wikilinks(content),
            "line_count": len(content.splitlines()),
        }

    def write_note(
        self,
        relative_path: str,
        content: str,
        *,
        vault_dir: str | Path | None = None,
        workspace: str = "global",
        sync_memory: bool = True,
    ) -> dict[str, Any]:
        """Validate path, atomically write a vault note, rebuild index, and optionally sync to CognitiveStore."""
        rel_path = _validate_write_relative_path(relative_path)
        vdir = self.resolve_vault_dir(workspace=workspace, explicit_dir=vault_dir)
        vdir.mkdir(parents=True, exist_ok=True)
        target = vdir / rel_path
        _assert_inside_vault(target, vdir)

        text = str(content)
        _atomic_write_text(target, text)

        idx_res = self.rebuild_index(vault_dir=vdir)
        wikilinks = _extract_wikilinks(text)
        line_count = len(text.splitlines())

        synced = False
        if sync_memory and rel_path not in _SKIP_SYNC_PATHS:
            norm_ws = (str(workspace).strip() if workspace is not None else "") or "global"
            self._sync_single_note(
                rel_path=rel_path,
                content=text,
                workspace=norm_ws,
            )
            synced = True

        return {
            "path": rel_path,
            "full_path": str(target.resolve()),
            "line_count": line_count,
            "index_rebuilt": bool(idx_res["changed"]),
            "synced": synced,
            "wikilinks": wikilinks,
        }

    def rebuild_index(
        self,
        *,
        vault_dir: str | Path | None = None,
        workspace: str | None = None,
    ) -> dict[str, Any]:
        """Deterministically rebuild brain/index.md with bare wikilinks if disk differs from index."""
        vdir = self.resolve_vault_dir(workspace=workspace, explicit_dir=vault_dir)
        vdir.mkdir(parents=True, exist_ok=True)

        files = _iter_vault_markdown_files(vdir)
        disk_stems = sorted(rel[:-3] for rel, _ in files if rel != "index.md")

        index_path = vdir / "index.md"
        if index_path.is_file():
            existing_text = index_path.read_text(encoding="utf-8")
            indexed_stems = sorted(_extract_all_wikilinks(existing_text))
            if disk_stems == indexed_stems:
                return {
                    "vault_dir": str(vdir),
                    "changed": False,
                    "indexed_count": len(disk_stems),
                }

        sections: dict[str, list[str]] = {}
        standalone: list[str] = []
        for stem in disk_stems:
            if "/" in stem:
                section = stem.split("/", 1)[0]
                sections.setdefault(section, []).append(stem)
            else:
                standalone.append(stem)

        lines: list[str] = ["# Brain"]
        for section in sorted(sections):
            header = section[:1].upper() + section[1:]
            lines.append("")
            lines.append(f"## {header}")
            for stem in sections[section]:
                lines.append(f"- [[{stem}]]")

        if standalone:
            lines.append("")
            lines.append("## Other")
            for stem in standalone:
                lines.append(f"- [[{stem}]]")

        rendered = "\n".join(lines) + "\n"
        _atomic_write_text(index_path, rendered)
        return {
            "vault_dir": str(vdir),
            "changed": True,
            "indexed_count": len(disk_stems),
        }

    def _sync_single_note(
        self,
        *,
        rel_path: str,
        content: str,
        workspace: str,
    ) -> tuple[bool, int]:
        """Idempotently upsert one note into memories (+ FTS5) and KnowledgeGraph.

        Returns (created_new_memory, edges_synced_count).
        """
        rel_stem = rel_path[:-3] if rel_path.endswith(".md") else rel_path
        title = _extract_title(content, rel_stem)
        wikilinks = _extract_wikilinks(content)
        line_count = len(content.splitlines())

        tier = "procedural" if rel_stem.startswith("principles/") else "semantic"
        section = rel_stem.split("/", 1)[0] if "/" in rel_stem else "root"
        tags = ["brain_vault", section]
        if tier == "procedural" and "principle" not in tags:
            tags.append("principle")

        source_key = f"brain_vault:{rel_stem}"
        importance = 0.85 if tier == "procedural" else 0.7
        confidence = 0.9
        ts = now_iso()
        tags_json = json.dumps(tags)
        tags_text = " ".join(tags)

        created = False
        with self.store.transaction() as conn:
            existing = conn.execute(
                """
                SELECT id FROM memories
                WHERE source = ? AND workspace = ? AND superseded_by IS NULL
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (source_key, workspace),
            ).fetchone()

            if existing is not None:
                mem_id = existing["id"]
                conn.execute(
                    """
                    UPDATE memories
                    SET tier = ?,
                        title = ?,
                        content = ?,
                        tags_json = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (tier, title, content, tags_json, ts, mem_id),
                )
                conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (mem_id,))
                conn.execute(
                    "INSERT INTO memories_fts (memory_id, title, content, tags) VALUES (?, ?, ?, ?)",
                    (mem_id, title, content, tags_text),
                )
            else:
                mem_id = new_id("mem")
                conn.execute(
                    """
                    INSERT INTO memories (
                        id, tier, workspace, title, content, tags_json,
                        importance, confidence, access_count,
                        created_at, updated_at, last_accessed_at,
                        superseded_by, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, NULL, ?)
                    """,
                    (
                        mem_id,
                        tier,
                        workspace,
                        title,
                        content,
                        tags_json,
                        importance,
                        confidence,
                        ts,
                        ts,
                        ts,
                        source_key,
                    ),
                )
                conn.execute(
                    "INSERT INTO memories_fts (memory_id, title, content, tags) VALUES (?, ?, ?, ?)",
                    (mem_id, title, content, tags_text),
                )
                created = True

        src_node = self.graph.upsert_node(
            "brain_note",
            rel_stem,
            workspace=workspace,
            attributes={
                "title": title,
                "path": rel_path,
                "line_count": line_count,
            },
            confidence=confidence,
        )

        # Prune stale outgoing links_to edges from this note that no longer appear in content
        desired_targets = {t.lower() for t in wikilinks if t != rel_stem}
        with self.store.transaction() as conn:
            existing_edges = conn.execute(
                """
                SELECT e.id, d.canonical_key AS dst_key
                FROM kg_edges e
                JOIN kg_nodes d ON d.id = e.dst_id
                WHERE e.workspace = ? AND e.src_id = ? AND e.relation = 'links_to'
                """,
                (workspace, src_node["id"]),
            ).fetchall()
            for erow in existing_edges:
                if str(erow["dst_key"]).lower() not in desired_targets:
                    conn.execute("DELETE FROM kg_edges WHERE id = ?", (erow["id"],))

        edges_synced = 0
        for target in wikilinks:
            if target == rel_stem:
                continue
            self.graph.upsert_edge(
                rel_stem,
                "brain_note",
                "links_to",
                target,
                "brain_note",
                workspace=workspace,
                weight=1.0,
                evidence=f"wikilink in {rel_path}",
            )
            edges_synced += 1

        return created, edges_synced

    def sync_to_cognitive_store(
        self,
        *,
        vault_dir: str | Path | None = None,
        workspace: str = "global",
    ) -> dict[str, Any]:
        """Idempotently synchronize all vault notes into MemoryEngine and KnowledgeGraph."""
        vdir = self.resolve_vault_dir(workspace=workspace, explicit_dir=vault_dir)
        norm_ws = (str(workspace).strip() if workspace is not None else "") or "global"

        files = _iter_vault_markdown_files(vdir)
        notes_synced = 0
        notes_created = 0
        notes_updated = 0
        edges_synced = 0

        for rel_path, full_path in files:
            if rel_path in _SKIP_SYNC_PATHS:
                continue
            content = full_path.read_text(encoding="utf-8")
            created, edge_count = self._sync_single_note(
                rel_path=rel_path,
                content=content,
                workspace=norm_ws,
            )
            notes_synced += 1
            if created:
                notes_created += 1
            else:
                notes_updated += 1
            edges_synced += edge_count

        return {
            "vault_dir": str(vdir),
            "notes_synced": notes_synced,
            "notes_updated": notes_updated,
            "notes_created": notes_created,
            "edges_synced": edges_synced,
        }

    def audit_vault(
        self,
        *,
        vault_dir: str | Path | None = None,
        workspace: str | None = None,
        max_lines: int = 60,
        snapshot_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Audit vault hygiene: orphans, broken wikilinks, oversized notes, index sync, and optional snapshot."""
        vdir = self.resolve_vault_dir(workspace=workspace, explicit_dir=vault_dir)
        files = _iter_vault_markdown_files(vdir)

        existing_stems: set[str] = {rel[:-3] for rel, _ in files}
        disk_non_index_stems = sorted(rel[:-3] for rel, _ in files if rel != "index.md")

        incoming_targets: set[str] = set()
        broken_wikilinks: list[dict[str, str]] = []
        oversized_notes: list[dict[str, Any]] = []
        index_in_sync = False

        for rel_path, full_path in files:
            content = full_path.read_text(encoding="utf-8")
            rel_stem = rel_path[:-3]
            line_count = len(content.splitlines())

            if rel_path != "index.md" and line_count > max_lines:
                oversized_notes.append({"path": rel_path, "lines": line_count})

            links = _extract_wikilinks(content)
            for target in links:
                if target != rel_stem:
                    incoming_targets.add(target)
                if target not in existing_stems:
                    broken_wikilinks.append({"source": rel_path, "target": target})

            if rel_path == "index.md":
                indexed_all = sorted(_extract_all_wikilinks(content))
                index_in_sync = indexed_all == disk_non_index_stems

        orphans: list[str] = []
        for rel_path, _ in files:
            if rel_path == "index.md":
                continue
            rel_stem = rel_path[:-3]
            if rel_stem not in incoming_targets:
                orphans.append(rel_path)

        resolved_snapshot: str | None = None
        if snapshot_path is not None and str(snapshot_path).strip():
            snap_target = Path(snapshot_path).expanduser().resolve()
            self.build_snapshot(vdir, snap_target)
            resolved_snapshot = str(snap_target)

        return {
            "vault_dir": str(vdir),
            "total_notes": len(disk_non_index_stems),
            "orphans": orphans,
            "broken_wikilinks": broken_wikilinks,
            "oversized_notes": oversized_notes,
            "index_in_sync": index_in_sync,
            "snapshot_path": resolved_snapshot,
        }

    @staticmethod
    def build_snapshot(
        source_dir: str | Path,
        output_path: str | Path | None = None,
    ) -> str:
        """Concatenate all .md files under source_dir sorted by relative path into a single snapshot."""
        src_root = Path(source_dir).expanduser().resolve()
        files = _iter_vault_markdown_files(src_root)

        parts: list[str] = []
        for rel_path, full_path in files:
            text = full_path.read_text(encoding="utf-8")
            body = text if text.endswith("\n") else f"{text}\n"
            parts.append(f"=== {rel_path} ===\n{body}")

        snapshot = "\n".join(parts)
        if output_path is not None and str(output_path).strip():
            out_path = Path(output_path).expanduser().resolve()
            _atomic_write_text(out_path, snapshot)
        return snapshot
