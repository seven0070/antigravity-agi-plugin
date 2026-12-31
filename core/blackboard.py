"""Multi-agent deliberation blackboard with decision resolution and memory mirroring."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from core.store import CognitiveStore, new_id, now_iso

VALID_ENTRY_TYPES: tuple[str, ...] = (
    "proposal",
    "critique",
    "evidence",
    "decision",
    "question",
)

VALID_STATUSES: tuple[str, ...] = (
    "open",
    "resolved",
    "superseded",
)


def _row_to_entry(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "topic": row["topic"],
        "workspace": row["workspace"],
        "author": row["author"],
        "entry_type": row["entry_type"],
        "content": row["content"],
        "parent_id": row["parent_id"],
        "status": row["status"],
        "metadata": json.loads(row["metadata_json"] or "{}"),
        "created_at": row["created_at"],
    }


class BlackboardEngine:
    """Shared structured deliberation board for specialist agents."""

    def __init__(self, store: CognitiveStore) -> None:
        self.store = store

    def post(
        self,
        topic: str,
        author: str,
        entry_type: str,
        content: str,
        *,
        workspace: str = "global",
        parent_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Post a structured entry to a blackboard topic."""
        clean_topic = str(topic).strip()
        clean_author = str(author).strip()
        clean_content = str(content).strip()
        if not clean_topic:
            raise ValueError("Blackboard topic must be non-empty")
        if not clean_author:
            raise ValueError("Blackboard author must be non-empty")
        if not clean_content:
            raise ValueError("Blackboard content must be non-empty")
        if entry_type not in VALID_ENTRY_TYPES:
            raise ValueError(
                f"Invalid entry_type {entry_type!r}; expected one of {VALID_ENTRY_TYPES}"
            )

        meta = dict(metadata) if metadata is not None else {}
        entry_id = new_id("bb")
        ts = now_iso()

        with self.store.transaction() as conn:
            if parent_id is not None:
                parent_row = conn.execute(
                    "SELECT id FROM blackboard_entries WHERE id = ?", (parent_id,)
                ).fetchone()
                if parent_row is None:
                    raise ValueError(f"Parent blackboard entry not found: {parent_id}")

            conn.execute(
                """
                INSERT INTO blackboard_entries (
                    id, topic, workspace, author, entry_type, content,
                    parent_id, status, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
                """,
                (
                    entry_id,
                    clean_topic,
                    (workspace or "global").strip() or "global",
                    clean_author,
                    entry_type,
                    clean_content,
                    parent_id,
                    json.dumps(meta),
                    ts,
                ),
            )
            row = conn.execute(
                "SELECT * FROM blackboard_entries WHERE id = ?", (entry_id,)
            ).fetchone()

        return _row_to_entry(row)

    def read(
        self,
        topic: str | None = None,
        *,
        workspace: str | None = None,
        status: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """Read blackboard entries filtered by topic, workspace, and status."""
        if status is not None and status not in VALID_STATUSES:
            raise ValueError(
                f"Invalid blackboard status {status!r}; expected one of {VALID_STATUSES}"
            )
        safe_limit = max(1, int(limit))

        clauses: list[str] = []
        params: list[Any] = []
        if topic is not None:
            clauses.append("topic = ?")
            params.append(topic)
        if workspace is not None:
            clauses.append("workspace = ?")
            params.append(workspace)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM ("
            f"  SELECT * FROM blackboard_entries {where_sql} "
            f"  ORDER BY created_at DESC LIMIT ?"
            f") ORDER BY created_at ASC"
        )
        params.append(safe_limit)

        conn = self.store.connect()
        try:
            rows = conn.execute(sql, tuple(params)).fetchall()
        finally:
            conn.close()

        return [_row_to_entry(r) for r in rows]

    def resolve(
        self,
        topic: str,
        decision_summary: str,
        *,
        author: str = "coordinator",
        workspace: str = "global",
        mirror_to_memory: bool = True,
    ) -> dict[str, Any]:
        """Mark open topic entries resolved, log decision, and optionally mirror to semantic memory."""
        clean_topic = str(topic).strip()
        clean_summary = str(decision_summary).strip()
        clean_author = str(author).strip() or "coordinator"
        clean_ws = (workspace or "global").strip() or "global"

        if not clean_topic:
            raise ValueError("Blackboard topic must be non-empty")
        if not clean_summary:
            raise ValueError("Decision summary must be non-empty")

        decision_id = new_id("bb")
        ts = now_iso()

        with self.store.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE blackboard_entries
                SET status = 'resolved'
                WHERE topic = ? AND workspace = ? AND status = 'open'
                """,
                (clean_topic, clean_ws),
            )
            resolved_count = cur.rowcount

            conn.execute(
                """
                INSERT INTO blackboard_entries (
                    id, topic, workspace, author, entry_type, content,
                    parent_id, status, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, 'decision', ?, NULL, 'resolved', ?, ?)
                """,
                (
                    decision_id,
                    clean_topic,
                    clean_ws,
                    clean_author,
                    clean_summary,
                    json.dumps({"resolved_entries": resolved_count}),
                    ts,
                ),
            )
            decision_row = conn.execute(
                "SELECT * FROM blackboard_entries WHERE id = ?", (decision_id,)
            ).fetchone()

        decision_entry = _row_to_entry(decision_row)
        mirrored_memory_id: str | None = None

        if mirror_to_memory:
            mirrored_memory_id = self._mirror_decision_to_memory(
                topic=clean_topic,
                decision_summary=clean_summary,
                author=clean_author,
                workspace=clean_ws,
            )

        return {
            "topic": clean_topic,
            "workspace": clean_ws,
            "resolved_count": resolved_count,
            "decision_entry": decision_entry,
            "mirrored_memory_id": mirrored_memory_id,
        }

    def _mirror_decision_to_memory(
        self,
        *,
        topic: str,
        decision_summary: str,
        author: str,
        workspace: str,
    ) -> str:
        """Persist a resolved blackboard decision into semantic memory."""
        title = f"Decision: {topic}"
        tags = ["blackboard", "decision", topic]
        source = f"blackboard:{author}"

        try:
            from core.memory import MemoryEngine  # type: ignore[import-not-found]
        except ImportError:
            MemoryEngine = None

        if MemoryEngine is not None:
            mem = MemoryEngine(self.store).store_memory(
                "semantic",
                title,
                decision_summary,
                workspace=workspace,
                tags=tags,
                importance=0.8,
                confidence=0.9,
                source=source,
            )
            return str(mem["id"])

        memory_id = new_id("mem")
        ts = now_iso()
        tags_text = " ".join(tags)
        with self.store.transaction() as conn:
            conn.execute(
                """
                INSERT INTO memories (
                    id, tier, workspace, title, content, tags_json,
                    importance, confidence, access_count,
                    created_at, updated_at, last_accessed_at,
                    superseded_by, source
                ) VALUES (?, 'semantic', ?, ?, ?, ?, 0.8, 0.9, 0, ?, ?, ?, NULL, ?)
                """,
                (
                    memory_id,
                    workspace,
                    title,
                    decision_summary,
                    json.dumps(tags),
                    ts,
                    ts,
                    ts,
                    source,
                ),
            )
            conn.execute(
                """
                INSERT INTO memories_fts (memory_id, title, content, tags)
                VALUES (?, ?, ?, ?)
                """,
                (memory_id, title, decision_summary, tags_text),
            )
        return memory_id
